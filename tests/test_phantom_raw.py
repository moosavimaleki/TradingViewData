import json
from pathlib import Path
import subprocess
import sys

import pandas as pd
import pyarrow.parquet as pq
import pytest

from collector.pipeline.raw_archive import RawArchive, RawArchiveError, verify_archive
from scripts.collect_phantom_raw import collect_phantom


def normal_archive(tmp_path):
    config = tmp_path / 'jobs.json'
    config.write_text('{"jobs": []}')
    root = tmp_path / 'raw'
    with RawArchive(root, config_path=config) as archive:
        for symbol, tf, count in [('GOLD', '100R', 2), ('GOLD', '100R', 4),
                                  ('GOLD', '1', 10), ('BAD', '10R', 2), ('SILVER', '10R', 2)]:
            with archive.request(source='tradingview', symbol=symbol, broker='BROKER',
                                 timeframe=tf, requested_bars=count) as capture:
                capture.message('original message')
    return root, config, archive


def factory(calls, *, fail=False, broken=False):
    class Fetcher:
        def __init__(self, *, raw_archive, phantom_bars, **kwargs):
            assert phantom_bars is True
            self.archive = raw_archive

        def fetch_latest_range(self, *, symbol, broker, timeframe, n_bars):
            calls.append((symbol, timeframe, n_bars))
            with self.archive.request(source='tradingview', symbol=symbol, broker=broker,
                                      timeframe=timeframe, requested_bars=n_bars) as capture:
                capture.message('phantom wire before parsing')
                if broken:
                    raise RawArchiveError('disk failure')
                if fail and symbol == 'BAD':
                    raise RuntimeError('server failure')
                frame = pd.DataFrame({'timestamp': [1794551912.001]*2,
                    'open': [2., 3.], 'high': [3., 4.], 'low': [1., 2.],
                    'close': [2., 3.], 'volume': [0., 4.], 'bar_index': [1, 2]})
                capture.frame(frame)
                return frame
    return Fetcher


def test_separate_immutable_archive_pairs_latest_depth_and_excludes_time(tmp_path):
    root, config, normal = normal_archive(tmp_path)
    before = (normal.run_dir / 'data.parquet').read_bytes()
    primary = tmp_path / 'tradingview' / '2026.parquet'
    primary.parent.mkdir(); primary.write_bytes(b'untouched merged prices')
    calls = []
    summary = collect_phantom(root, config, fetcher_factory=factory(calls))
    assert calls == [('GOLD', '100R', 4), ('BAD', '10R', 2), ('SILVER', '10R', 2)]
    assert not summary['failed']
    directory = Path(summary['archives'][0])
    assert directory.is_relative_to(root / 'phantom')
    verify_archive(directory)
    rows = pq.read_table(directory / 'data.parquet').to_pylist()
    mode = json.loads(next(r['payload'] for r in rows if r['kind']=='capture_mode'))
    assert mode['phantomBars'] is True
    assert mode['normal_archive_sha256'] == verify_archive(normal.run_dir)['sha256']
    pairs = [json.loads(r['payload']) for r in rows if r['kind']=='paired_request']
    assert pairs[0]['normal_request_id'] == 'r000002'
    assert pairs[0]['phantom_request_id'] == 'r000001'
    assert pairs[0]['pair_id'] == normal.run_id + ':r000002'
    assert (normal.run_dir / 'data.parquet').read_bytes() == before
    assert primary.read_bytes() == b'untouched merged prices'
    # A rerun creates another immutable file, never mutates the previous one.
    sealed = (directory / 'data.parquet').read_bytes()
    again = collect_phantom(root, config, fetcher_factory=factory([]))
    assert again['archives'][0] != str(directory)
    assert (directory / 'data.parquet').read_bytes() == sealed


def test_server_failure_preserves_raw_and_continues(tmp_path):
    root, config, _ = normal_archive(tmp_path)
    calls = []
    summary = collect_phantom(root, config, fetcher_factory=factory(calls, fail=True))
    assert len(summary['failed']) == 1 and len(summary['ok']) == 2
    rows = pq.read_table(Path(summary['archives'][0]) / 'data.parquet').to_pylist()
    assert any(r['symbol']=='BAD' and r['kind']=='ws_text' for r in rows)
    assert len(calls) == 3


def test_raw_failure_is_fatal(tmp_path):
    root, config, _ = normal_archive(tmp_path)
    calls = []
    with pytest.raises(RawArchiveError):
        collect_phantom(root, config, fetcher_factory=factory(calls, broken=True))
    assert len(calls) == 1


def test_finalize_includes_interrupted_phantom(tmp_path):
    root, config, _ = normal_archive(tmp_path)
    phantom = RawArchive(root / 'phantom', config_path=config)
    phantom.record({}, 'capture_mode', b'{"phantomBars":true}')
    subprocess.run([sys.executable, 'scripts/finalize_raw_archive.py', '--raw-root', str(root)],
                   check=True, capture_output=True)
    verify_archive(phantom.run_dir)


def test_raw_upload_filters_copy_both_archives_without_fragments(tmp_path):
    import shutil
    if not shutil.which('rclone'):
        pytest.skip('rclone unavailable')
    root, config, normal = normal_archive(tmp_path)
    summary = collect_phantom(root, config, fetcher_factory=factory([]))
    remote = tmp_path / 'drive' / 'raw'
    subprocess.run(['rclone', 'copy', str(root), str(remote), '--config', '/dev/null',
        '--include', '**/data.parquet', '--include', '**/manifest.json',
        '--immutable', '--checksum'], check=True, capture_output=True)
    paths = sorted(remote.rglob('data.parquet'))
    assert len(paths) == 2
    assert any(p.is_relative_to(remote / 'phantom') for p in paths)
    for path in paths:
        verify_archive(path.parent)
    assert not list(remote.rglob('parts'))
    assert not list(remote.rglob('metadata.json'))


def test_workflow_backs_up_both_modes_after_phantom_failure():
    import yaml
    workflow = yaml.safe_load(Path('.github/workflows/tvdatafeed-collect.yml').read_text())
    steps = workflow['jobs']['run']['steps']
    phantom = next(s for s in steps if s.get('id')=='collect_phantom')
    assert 'always()' in phantom['if'] and '--raw-root "$RAW_ROOT"' in phantom['run']
    seal = next(s for s in steps if s.get('id')=='seal_raw')
    assert 'always()' in seal['if'] and 'collect_phantom.outcome' not in seal['if']
    upload = next(s for s in steps if s.get('id')=='push_raw')
    assert 'weekly_pipeline.py' in upload['run'] and '--kind raw' in upload['run']
    transport = Path('scripts/weekly_pipeline.py').read_text()
    assert 'immutable=True' in transport
    assert "after['Hashes']['md5'] != md5(local)" in transport

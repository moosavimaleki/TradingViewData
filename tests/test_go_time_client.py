from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import time

import pandas as pd
import pyarrow.parquet as pq
import pytest

from collector.pipeline import fetchers, go_time_client as client
from collector.pipeline.raw_archive import RawArchive, RawArchiveError, verify_archive


def history():
    return {
        'type': 'history', 'symbol': 'BLACKBULL:XAUUSD', 'resolution': '1',
        'candles': [
            {'time': 1794182400, 'open': 1.0, 'high': 2.0, 'low': 0.5, 'close': 1.5, 'volume': 10},
            {'time': 1794182460, 'open': 1.5, 'high': 2.1, 'low': 1.0, 'close': 2.0},
        ],
    }


def ndjson(*events):
    return b''.join(json.dumps(event).encode() + b'\n' for event in events)


def fake_process(monkeypatch, stdout=None, returncode=0):
    monkeypatch.setattr(client, 'binary_path', lambda: Path('/not-executed/tvfeed'))
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, returncode, stdout, b'private diagnostic')
    monkeypatch.setattr(client.subprocess, 'run', run)
    return calls


def fetch():
    return client.GoTimeClient().get_hist(symbol='XAUUSD', exchange='BLACKBULL', interval='1', n_bars=2)


@pytest.mark.parametrize('history_first', [False, True])
def test_complete_history_independent_of_quote_order(monkeypatch, history_first):
    quote = {'type': 'quote', 'symbol': 'BLACKBULL:XAUUSD', 'quote': {'price': 2.}}
    events = [history(), quote] if history_first else [quote, history()]
    calls = fake_process(monkeypatch, ndjson(*events))
    monkeypatch.setenv('TV_TIME_TIMEOUT_SEC', '12')
    frame = fetch()
    assert str(frame.index.tz) == 'UTC'
    assert frame.index.name == 'datetime'
    assert frame.index[0] == pd.Timestamp('2026-11-09T00:00:00Z')
    assert frame.volume.tolist() == [10., 0.]
    assert frame.close.tolist() == [1.5, 2.]
    command, kwargs = calls[0]
    assert command == ['/not-executed/tvfeed', '-symbol', 'BLACKBULL:XAUUSD', '-resolution', '1',
                       '-bars', '2', '-output', 'json', '-once', '-startup-timeout', '12s']
    assert kwargs == {'capture_output': True, 'timeout': 17, 'check': False}


@pytest.mark.parametrize('host_tz', ['UTC', 'Asia/Tehran', 'America/New_York'])
def test_server_unix_seconds_are_not_shifted_by_host_timezone(monkeypatch, host_tz):
    fake_process(monkeypatch, ndjson(history()))
    previous = os.environ.get('TZ')
    try:
        os.environ['TZ'] = host_tz
        time.tzset()
        frame = fetchers.TvDatafeedFetcher().fetch_latest(
            symbol='XAUUSD', exchange='BLACKBULL', timeframe='1m', n_bars=2)
        assert frame.index[0].timestamp() == 1794182400
        assert frame.index[-1].timestamp() == 1794182460
    finally:
        if previous is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = previous
        time.tzset()


@pytest.mark.parametrize('bad', [
    {'symbol': 'OTHER:XAUUSD'}, {'resolution': '60'}, {'candles': []}, {'candles': None},
    {'candles': {}}, {'candles': [None]}, {'candles': ['not a candle']},
])
def test_wrong_or_incomplete_history_is_rejected(monkeypatch, bad):
    event = history()
    event.update(bad)
    fake_process(monkeypatch, ndjson(event))
    with pytest.raises(RuntimeError, match='Invalid or incomplete'):
        fetch()


@pytest.mark.parametrize('bad', [
    {'time': None}, {'open': True}, {'high': float('nan')}, {'low': float('-inf')},
    {'close': '1.5'}, {'volume': float('inf')}, {'high': 1.}, {'low': 1.6}, {'forming': True},
])
def test_invalid_candle_is_rejected_not_silently_removed(monkeypatch, bad):
    event = history()
    event['candles'][0].update(bad)
    fake_process(monkeypatch, ndjson(event))
    with pytest.raises(RuntimeError, match='Invalid or incomplete'):
        fetch()


@pytest.mark.parametrize('order', ['duplicate', 'reversed'])
def test_time_history_buckets_are_unique_and_ordered(monkeypatch, order):
    event = history()
    if order == 'duplicate':
        event['candles'][1]['time'] = event['candles'][0]['time']
    else:
        event['candles'].reverse()
    fake_process(monkeypatch, ndjson(event))
    with pytest.raises(RuntimeError, match='Invalid or incomplete'):
        fetch()


@pytest.mark.parametrize('payload', [b'', b'not-json\n', b'null\n', b'[]\n', ndjson(history(), history())])
def test_missing_or_multiple_completed_history_is_rejected(monkeypatch, payload):
    fake_process(monkeypatch, payload)
    with pytest.raises(RuntimeError, match='Invalid or incomplete'):
        fetch()


@pytest.mark.parametrize('failure', ['none', 'parse', 'exit', 'timeout'])
def test_original_stdout_survives_success_and_failure_in_immutable_raw(tmp_path, monkeypatch, failure):
    payload = b'bad-future-format\n' if failure == 'parse' else ndjson(history())
    fake_process(monkeypatch, payload, returncode=1 if failure == 'exit' else 0)
    if failure == 'timeout':
        def timeout(*args, **kwargs):
            raise subprocess.TimeoutExpired('tvfeed', 50, output=payload)
        monkeypatch.setattr(client.subprocess, 'run', timeout)
    config = tmp_path / 'jobs.json'
    config.write_text('{"jobs": []}')
    with RawArchive(tmp_path / 'raw', config_path=config) as archive:
        provider = fetchers.TvDatafeedFetcher(raw_archive=archive)
        if failure == 'none':
            provider.fetch_latest(symbol='XAUUSD', exchange='BLACKBULL', timeframe='1m', n_bars=2)
        else:
            with pytest.raises(RuntimeError):
                provider.fetch_latest(symbol='XAUUSD', exchange='BLACKBULL', timeframe='1m', n_bars=2)
    verify_archive(archive.run_dir)
    rows = pq.read_table(archive.run_dir / 'data.parquet').to_pylist()
    stdout = [row for row in rows if row['kind'] == 'client_stdout']
    assert len(stdout) == 1
    assert stdout[0]['payload'] == payload
    assert stdout[0]['symbol'] == 'XAUUSD'
    kinds = [row['kind'] for row in rows]
    if failure == 'none':
        assert kinds.index('client_stdout') < kinds.index('frame_arrow') < kinds.index('request_end')
    else:
        assert 'frame_arrow' not in kinds
        assert json.loads(rows[-1]['payload'])['status'] == 'failed'


def test_raw_write_failure_is_not_ignored(monkeypatch):
    fake_process(monkeypatch, ndjson(history()))
    class BrokenArchive:
        def record(self, *args):
            raise RawArchiveError('disk full')
    class Request:
        archive = BrokenArchive()
        fields = {}
    with pytest.raises(RawArchiveError, match='disk full'):
        client.GoTimeClient().get_hist(symbol='XAUUSD', exchange='BLACKBULL', interval='1',
                                     n_bars=2, raw_request=Request())


def artifact(tmp_path, monkeypatch):
    binary = b'known executable for checksum tests'
    compressed = gzip.compress(binary, mtime=0)
    root = tmp_path / 'artifact'
    root.mkdir()
    manifest = {'archive': 'binary.gz', 'archive_sha256': hashlib.sha256(compressed).hexdigest(),
                'binary_sha256': hashlib.sha256(binary).hexdigest(), 'binary_bytes': len(binary)}
    (root / 'manifest.json').write_text(json.dumps(manifest))
    (root / 'binary.gz').write_bytes(compressed)
    monkeypatch.setattr(client, 'ARTIFACT_ROOT', root)
    monkeypatch.setattr(client.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(client.platform, 'machine', lambda: 'x86_64')
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
    return root, binary, manifest


def test_binary_is_checked_executable_and_repaired_if_cache_corrupted(tmp_path, monkeypatch):
    _, binary, _ = artifact(tmp_path, monkeypatch)
    target = client.binary_path()
    assert target.read_bytes() == binary
    assert target.stat().st_mode & 0o777 == 0o700
    assert client.binary_path() == target
    target.write_bytes(b'corrupted cache')
    assert client.binary_path().read_bytes() == binary
    assert not list(target.parent.glob('*.tmp'))


def test_cache_symlink_is_replaced_without_modifying_its_destination(tmp_path, monkeypatch):
    _, binary, manifest = artifact(tmp_path, monkeypatch)
    outside = tmp_path / 'outside'
    outside.write_bytes(b'do not change')
    cache = tmp_path / 'cache' / 'tradingviewdata'
    cache.mkdir(parents=True)
    target = cache / ('tvfeed-' + manifest['binary_sha256'])
    target.symlink_to(outside)
    assert client.binary_path() == target
    assert not target.is_symlink()
    assert target.read_bytes() == binary
    assert outside.read_bytes() == b'do not change'


@pytest.mark.parametrize('damage', ['archive', 'binary_digest', 'binary_size'])
def test_corrupt_artifact_is_not_executed(tmp_path, monkeypatch, damage):
    root, _, manifest = artifact(tmp_path, monkeypatch)
    if damage == 'archive':
        (root / 'binary.gz').write_bytes(b'corrupt')
    elif damage == 'binary_digest':
        manifest['binary_sha256'] = '0' * 64
    else:
        manifest['binary_bytes'] += 1
    (root / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match='checksum mismatch'):
        client.binary_path()


@pytest.mark.parametrize('system,machine', [('Darwin', 'arm64'), ('Linux', 'aarch64'), ('Windows', 'AMD64')])
def test_unsupported_platform_fails_explicitly(monkeypatch, system, machine):
    monkeypatch.setattr(client.platform, 'system', lambda: system)
    monkeypatch.setattr(client.platform, 'machine', lambda: machine)
    with pytest.raises(RuntimeError, match='Linux/amd64'):
        client.binary_path()


@pytest.mark.skipif(platform.system() != 'Linux' or platform.machine() != 'x86_64', reason='bundled target')
def test_checked_in_artifact_is_valid_and_runs_without_network_or_go(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path))
    executable = client.binary_path()
    completed = subprocess.run([str(executable), '-h'], capture_output=True, timeout=10, check=True)
    assert b'-resolution' in completed.stderr
    assert b'-once' in completed.stderr


@pytest.mark.parametrize('timeout', ['0', '301', 'invalid'])
def test_invalid_timeout_is_rejected(monkeypatch, timeout):
    monkeypatch.setenv('TV_TIME_TIMEOUT_SEC', timeout)
    with pytest.raises(ValueError):
        client.GoTimeClient()


def test_installation_has_no_private_or_vanished_git_dependency():
    root = Path(__file__).resolve().parents[1]
    assert 'git+' not in (root / 'requirements.txt').read_text()
    source = (root / 'collector/pipeline/fetchers.py').read_text()
    assert 'from tvDatafeed import' not in source
    workflow = (root / '.github/workflows/tvdatafeed-collect.yml').read_text()
    assert 'python scripts/verify_trading_view_client.py' in workflow


def test_supported_time_resolution_mapping():
    assert fetchers.INTERVAL_MAP['1m'] == '1'
    assert fetchers.INTERVAL_MAP['1h'] == '60'
    assert fetchers.INTERVAL_MAP['1d'] == '1D'
    assert fetchers.INTERVAL_MAP['1w'] == '1W'
    assert fetchers.INTERVAL_MAP['1M'] == '1M'
    assert not any(key.upper().endswith('R') for key in fetchers.INTERVAL_MAP)


@pytest.mark.parametrize('interval,bars', [('100R', 10), ('1', 0), ('1', -1)])
def test_time_adapter_cannot_be_used_for_range_or_invalid_depth(interval, bars):
    with pytest.raises(ValueError):
        client.GoTimeClient().get_hist(symbol='XAUUSD', exchange='BLACKBULL', interval=interval, n_bars=bars)

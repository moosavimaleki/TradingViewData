from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import json
from pandas.testing import assert_frame_equal

from collector.pipeline.normalize import normalize_frame
from collector.pipeline.range_guard import plan_update
from collector.pipeline.range_source import classify_snapshot, replay_m1
from collector.simple_tvdatafeed_collector import _fetch_range_with_overlap
from scripts.primary_upload_files import select_files


def sample(n=40):
    frame = pd.DataFrame({'ts': 1794232800.+np.arange(n), 'open': 100.+np.arange(n),
                          'high': 101.+np.arange(n), 'low': 100.+np.arange(n),
                          'close': 101.+np.arange(n), 'volume': 10., 'faraz': 0})
    frame['source_class'] = 'subminute_candidate'
    return frame


def test_newest_wins_from_first_context_not_the_old_two_candle_boundary():
    incoming = sample()
    current = normalize_frame(incoming.iloc[:30], drop_latest_candle=False, is_range=True)
    current.loc[28:, ['open', 'high', 'low', 'close']] += 10
    planned, report = plan_update(current, incoming)
    assert report['replaced_rows'] == 30
    assert_frame_equal(planned.iloc[:28], current.iloc[:28])
    assert_frame_equal(planned, normalize_frame(incoming, drop_latest_candle=False, is_range=True))


@pytest.mark.parametrize('shift', [.001, 1., 60., 3600.])
def test_moved_timestamps_never_authorize_primary_rewrite(shift):
    incoming = sample()
    current = normalize_frame(incoming.iloc[:30], drop_latest_candle=False, is_range=True)
    incoming.ts += shift
    before = current.copy(deep=True)
    planned, report = plan_update(current, incoming)
    assert planned is None and report['decision'] == 'preserve_primary'
    assert_frame_equal(current, before)


def test_older_eligible_context_replaces_the_full_old_suffix():
    incoming = sample()
    current = normalize_frame(incoming.iloc[:30], drop_latest_candle=False, is_range=True)
    current.loc[27:, ['open', 'high', 'low', 'close']] += 10
    planned, report = plan_update(current, incoming)
    assert report['replaced_rows'] == 30
    assert_frame_equal(planned, normalize_frame(incoming, drop_latest_candle=False, is_range=True))


def test_newest_wins_preserves_the_full_same_timestamp_group_and_order():
    incoming = sample()
    incoming.loc[27:29, 'ts'] = incoming.ts.iloc[27]
    current = normalize_frame(incoming.iloc[:30], drop_latest_candle=False, is_range=True)
    planned, report = plan_update(current, incoming)
    assert report['replaced_rows'] == 30
    assert_frame_equal(planned, normalize_frame(incoming, drop_latest_candle=False, is_range=True))


def test_nullable_numeric_m1_does_not_trigger_numpy_isfinite_error():
    n = 140
    opening = 5000.-np.arange(n)*2
    minute = pd.DataFrame({'ts':1794232800.+np.arange(n)*60, 'open':opening,
                           'high':opening+1.4, 'low':opening-1.6, 'close':opening-1.2, 'volume':100.})
    raw = replay_m1(minute, 1.)
    raw['volume'] = 1.
    # Nullable mixed dtypes produce object arrays unless explicitly converted.
    minute = minute.astype({col:'Float64' for col in minute.columns})
    annotated, report = classify_snapshot(raw, minute, run_id='test', request_id='r1',
                                          captured_at_UTC='2026-11-14T00:00:00Z')
    assert report['counts']['m1_replay_match'] > 100
    assert not annotated.copy_candidate.any()


def test_flat_session_before_gap_does_not_poison_m1_replay_numeric_dtype():
    n = 140
    opening = 5000.-np.arange(n)*2
    minute = pd.DataFrame({'ts':1794232800.+np.arange(n)*60, 'open':opening,
                           'high':opening+1.4, 'low':opening-1.6, 'close':opening-1.2, 'volume':100.})
    raw = replay_m1(minute, 1.)
    raw['volume'] = 1.
    # This separate flat segment produces an empty object-typed replay frame.
    # Concatenation in pandas 3 used to make np.allclose fail with isfinite.
    flat = pd.DataFrame({'ts':[minute.ts.iloc[0]-600], 'open':[5001.], 'high':[5001.],
                         'low':[5001.], 'close':[5001.], 'volume':[0.]})
    minute = pd.concat([flat, minute], ignore_index=True)
    annotated, report = classify_snapshot(raw, minute, run_id='test', request_id='r1',
                                          captured_at_UTC='2026-11-14T00:00:00Z')
    assert report['counts']['m1_replay_match'] > 100
    assert not annotated.copy_candidate.any()


def test_protected_download_is_preserved_even_when_timestamp_overlap_is_unavailable():
    old = sample(30)
    raw = sample(40)
    raw.ts += 86400
    class Fetcher:
        def fetch_latest_range(self, **kwargs):
            return raw
    observed = []
    frame, diag = _fetch_range_with_overlap(ws_fetcher=Fetcher(), symbol='TEST', exchange='TEST',
        timeframe='100R', existing_df=old, overlap_bars=2, initial_bars=2000, max_bars=12000,
        inspect_snapshot=observed.append, enforce_timestamp_overlap=False)
    assert len(frame) == 39 and len(observed[0]) == 40
    assert diag['join_policy'] == 'earliest-exact-ohlcv-v2'
    assert diag['cutoff_ts'] is None


@pytest.mark.parametrize('guard_ok', [False, True])
def test_successful_time_outputs_publish_independently_of_range_evidence_failure(tmp_path, guard_ok):
    time = tmp_path/'tradingview/TEST/1m/X/2026.parquet'
    ran = tmp_path/'tradingview/TEST/100R/X/2026.parquet'
    for path in [time,ran]:
        path.parent.mkdir(parents=True); path.write_bytes(b'test output')
    summary = {'ok':[{'file':str(time),'timeframe':'1m'}, {'file':str(ran),'timeframe':'100R'}],
               'failed':[{'file':str(tmp_path/'failed.parquet')}]}
    selected = select_files(summary, tmp_path, range_guard_uploaded=guard_ok)
    assert time.relative_to(tmp_path).as_posix() in selected
    assert (ran.relative_to(tmp_path).as_posix() in selected) == guard_ok
    assert len(selected) == 1+int(guard_ok)


@pytest.mark.skipif(shutil.which('rclone') is None, reason='rclone not installed')
def test_actual_workflow_publishes_successful_time_bar_when_range_guard_upload_fails(tmp_path):
    root = Path(__file__).resolve().parents[1]
    data = tmp_path/'data'
    remote = tmp_path/'drive'
    time = data/'tradingview/TEST/1m/X/2026.parquet'
    ran = data/'tradingview/TEST/100R/X/2026.parquet'
    for path in (time, ran):
        path.parent.mkdir(parents=True)
        path.write_bytes(path.name.encode())
    summary = {'ok':[{'file':str(time), 'timeframe':'1m'}, {'file':str(ran), 'timeframe':'100R'}]}
    (tmp_path/'tvdatafeed_summary.json').write_text(json.dumps(summary))
    source = (root/'.github/workflows/tvdatafeed-collect.yml').read_text()
    block = source.split('      - name: Push updated tvdatafeed files to Drive (optional)\n', 1)[1]
    block = re.split(r'^      - ', block, maxsplit=1, flags=re.M)[0]
    shell = block.split('        run: |\n',1)[1]
    shell = '\n'.join(line[10:] if line.startswith('          ') else line for line in shell.splitlines())
    shell = shell.replace("${{ github.event.inputs.data_root || 'data' }}",str(data))
    shell = shell.replace('python scripts/primary_upload_files.py',
                          f'"{sys.executable}" "{root}/scripts/primary_upload_files.py"')
    env = {**os.environ, 'RCLONE_CONFIG':'/dev/null', 'RCLONE_ENABLED':'1',
           'RCLONE_REMOTE_PATH':str(remote), 'RANGE_GUARD_UPLOADED':'false'}
    result = subprocess.run(['bash','-euo','pipefail','-c',shell],cwd=tmp_path,env=env,capture_output=True,text=True)
    assert result.returncode == 0, result.stderr
    assert (remote/'data'/time.relative_to(data)).read_bytes() == time.read_bytes()
    assert not (remote/'data'/ran.relative_to(data)).exists()

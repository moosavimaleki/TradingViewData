from datetime import date
import json
from pathlib import Path
import zipfile

import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from collector.pipeline.weekly import (week_key, week_start, previous_week, open_week,
    save_week, read_week, carry_tail, assemble_weeks, pack_bundle, unpack_bundle)


def bars(count, start=0, segment='a'):
    return pd.DataFrame({'ts': [1767225600.+start+i for i in range(count)],
        'open': 1., 'high': 2., 'low': 0., 'close': 1.5, 'volume': 3., 'faraz': 0,
        'range_segment': segment})


def test_iso_year_boundary_and_real_previous_week():
    assert previous_week('2027-01') == '2026-53'
    assert previous_week('2026-01') == '2025-52'
    assert week_key('2027-01-01T01:00:00Z') == '2026-53'
    assert week_key('2026-12-28T01:00:00+03:30') == '2026-52'
    with pytest.raises(ValueError):
        week_start('2025-53')


def test_first_week_carries_5000_and_annual_removes_context_by_parent_offsets(tmp_path):
    path, current, meta = open_week(tmp_path, '2026-35', is_range=True)
    old = bars(7000)
    save_week(path, old, meta)
    path2, seed, meta2 = open_week(tmp_path, '2026-36', is_range=True)
    assert len(seed) == 5000
    assert_frame_equal(seed, old.iloc[2000:].reset_index(drop=True))
    updated = pd.concat([seed, bars(200, 7000)], ignore_index=True)
    save_week(path2, updated, meta2)
    result = assemble_weeks([path2, path])
    assert_frame_equal(result, pd.concat([old, bars(200, 7000)], ignore_index=True))


def test_carry_does_not_split_same_timestamp_group():
    frame = bars(6000)
    frame.loc[990:1005, 'ts'] = frame.ts.iloc[990]
    tail, offset = carry_tail(frame)
    assert offset == 990 and len(tail) == 5010


def test_range_duplicate_timestamps_and_even_identical_rows_survive_rollup(tmp_path):
    path, _, meta = open_week(tmp_path, '2026-52', is_range=True)
    old = bars(6)
    old.loc[:, 'ts'] = old.ts.iloc[0]
    save_week(path, old, meta)
    path2, seed, meta2 = open_week(tmp_path, '2026-53', is_range=True)
    save_week(path2, pd.concat([seed, bars(4, 6)], ignore_index=True), meta2)
    result = assemble_weeks([path, path2])
    assert len(result) == 10
    assert result.ts.duplicated().sum() == 5


def test_carry_tail_repaint_is_newest_wins_not_old_plus_new_union(tmp_path):
    path, _, meta = open_week(tmp_path, '2026-35', is_range=True)
    save_week(path, bars(6000), meta)
    path2, seed, meta2 = open_week(tmp_path, '2026-36', is_range=True)
    seed.loc[4999, ['open', 'close']] = 1.7
    save_week(path2, seed, meta2)
    result = assemble_weeks([path, path2])
    assert len(result) == 6000 and result.close.iloc[-1] == 1.7


def test_missing_parent_or_changed_predecessor_cannot_silently_truncate(tmp_path):
    path, _, meta = open_week(tmp_path, '2026-35', is_range=True)
    save_week(path, bars(6000), meta)
    path2, seed, meta2 = open_week(tmp_path, '2026-36', is_range=True)
    save_week(path2, seed, meta2)
    with pytest.raises(ValueError, match='Missing genesis'):
        assemble_weeks([path2])
    old, info = read_week(path)
    old.loc[1, 'close'] = 1.3
    save_week(path, old, info)
    with pytest.raises(ValueError, match='predecessor'):
        assemble_weeks([path, path2])


def test_torn_week_parquet_manifest_is_detected(tmp_path):
    path, _, meta = open_week(tmp_path, '2026-35', is_range=True)
    save_week(path, bars(10), meta)
    path.write_bytes(b'broken')
    with pytest.raises(ValueError, match='checksum'):
        read_week(path)


def test_bundle_roundtrip_verifies_all_paths_and_hashes_before_extract(tmp_path):
    source, output = tmp_path/'source', tmp_path/'output'
    source.mkdir()
    (source/'example.parquet').write_bytes(b'original')
    bundle = tmp_path/'bundle.zip'
    pack_bundle(source, [source/'example.parquet'], bundle, kind='weekly')
    unpack_bundle(bundle, output, kind='weekly')
    assert (output/'example.parquet').read_bytes() == b'original'
    with pytest.raises(ValueError):
        unpack_bundle(bundle, output, kind='raw')
    with zipfile.ZipFile(bundle, 'w') as archive:
        archive.writestr('../outside', b'bad')
        archive.writestr('bundle.json', json.dumps({'version': 1, 'kind': 'weekly',
            'files': {'../outside': {'sha256': 'x', 'bytes': 3}}}))
    with pytest.raises(ValueError, match='Unsafe'):
        unpack_bundle(bundle, output, kind='weekly')


def test_iso_partition_vs_calendar_year_are_not_the_same():
    assert week_start('2026-53') == date(2026, 12, 28)
    assert pd.Timestamp('2027-01-02T00:00:00Z').year == 2027


def test_immutable_bundle_is_byte_identical_despite_changed_local_mtimes(tmp_path):
    import os
    source=tmp_path/'source';source.mkdir()
    path=source/'data.parquet';path.write_bytes(b'unchanged source')
    pack_bundle(source,[path],tmp_path/'a.zip',kind='raw')
    os.utime(path,(123456,123456))
    pack_bundle(source,[path],tmp_path/'b.zip',kind='raw')
    assert (tmp_path/'a.zip').read_bytes()==(tmp_path/'b.zip').read_bytes()


def test_many_weeks_reconstruct_newest_suffix_revisions_without_row_loss(tmp_path):
    import numpy as np
    rng=np.random.default_rng(8152026)
    expected=bars(8000)
    paths=[]
    for week in range(35,51):
        path,seed,metadata=open_week(tmp_path/'B/100R/S',f'2026-{week}',is_range=True)
        if not paths:
            data=expected.copy()
        else:
            cut=int(rng.integers(10,len(seed)-10))
            suffix=seed.iloc[cut:].copy()
            suffix.loc[:,'volume']+=week
            data=pd.concat([seed.iloc[:cut],suffix,bars(int(rng.integers(100,300)),start=len(expected))],ignore_index=True)
            offset=len(expected)-len(seed)
            expected=pd.concat([expected.iloc[:offset],data],ignore_index=True)
        save_week(path,data,metadata)
        paths.append(path)
        assert_frame_equal(assemble_weeks(reversed(paths)),expected)


def test_missing_intermediate_week_is_not_treated_as_genesis(tmp_path):
    folder=tmp_path/'B/100R/S'
    paths=[]
    for week in [35,36,37]:
        p,seed,meta=open_week(folder,f'2026-{week}',is_range=True)
        save_week(p,bars(6000) if not paths else seed,meta)
        paths.append(p)
    with pytest.raises(ValueError,match='predecessor'):
        assemble_weeks([paths[0],paths[2]])

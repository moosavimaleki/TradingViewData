import pandas as pd
import pytest
from collector.pipeline.range_guard import plan_raw_segments
from collector.pipeline.weekly import open_week, save_week, assemble_weeks


def snapshot(start=0, size=20):
    return pd.DataFrame({'ts': [1767225600.+start+i for i in range(size)],
        'open': [float(start+i) for i in range(size)], 'high': [float(start+i+1) for i in range(size)],
        'low': [float(start+i-1) for i in range(size)], 'close': [float(start+i) for i in range(size)],
        'volume': 5., 'faraz': 0, 'source_class': 'subminute_candidate', 'run_id': str(start),
        'request_id': 'r1'})


def test_disjoint_raws_are_labelled_not_falsely_declared_continuous():
    first, _ = plan_raw_segments(pd.DataFrame(), snapshot())
    result, report = plan_raw_segments(first, snapshot(100))
    assert len(result) == 40
    assert result.range_segment.nunique() == 2
    assert report['segments'][0]['decision'] == 'new_discontinuous_segment'


def test_newest_overlapping_raw_replaces_suffix_only_with_exact_context():
    old, _ = plan_raw_segments(pd.DataFrame(), snapshot(size=30))
    incoming = snapshot(10, size=25)
    incoming.loc[22:, ['open','high','low','close']] += .1
    result, _ = plan_raw_segments(old, incoming)
    assert len(result) == 35
    assert result.iloc[-1].close == incoming.iloc[-1].close
    assert result.range_segment.nunique() == 1


def test_unknown_islands_keep_explicit_breaks_and_m1_never_enters_output():
    incoming = snapshot(size=40)
    incoming.loc[12:22, 'source_class'] = 'm1_replay_match'
    result, _ = plan_raw_segments(pd.DataFrame(), incoming)
    assert len(result) == 29
    assert result.range_segment.nunique() == 2
    assert not result.ts.isin(incoming.ts.iloc[12:23]).any()


def test_overlapping_without_exact_context_appends_only_separate_newer_segment():
    old, _ = plan_raw_segments(pd.DataFrame(), snapshot())
    incoming = snapshot(10)
    incoming.loc[:, 'volume'] = 7.
    result, report = plan_raw_segments(old, incoming)
    assert len(result)==30 and result.range_segment.nunique()==2
    assert result.iloc[:20].equals(old)
    assert report['segments'][-1]['decision']=='unjoined_newer_segment'


def test_legacy_unlabelled_range_cannot_sneak_into_raw_recovery():
    with pytest.raises(ValueError, match='legacy'):
        plan_raw_segments(snapshot().drop(columns=['source_class','run_id','request_id']), snapshot(10))


def test_segment_break_survives_week_rollup(tmp_path):
    path, _, meta = open_week(tmp_path, '2026-35', is_range=True)
    first, _ = plan_raw_segments(pd.DataFrame(), snapshot())
    save_week(path, first, meta)
    path2, seed, meta2 = open_week(tmp_path, '2026-36', is_range=True)
    result, _ = plan_raw_segments(seed, snapshot(100))
    save_week(path2, result, meta2)
    annual = assemble_weeks([path,path2])
    assert len(annual) == 40 and annual.range_segment.nunique() == 2

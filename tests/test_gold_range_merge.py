import numpy as np
import pandas as pd
import pytest
import json

from collector.pipeline import gold_range_merge as gold
from collector.pipeline.range_guard import guarded_save
from collector.pipeline.weekly import assemble_weeks, carry_tail, open_week, read_week, save_week
from scripts.merge_phantom import apply_pair
from scripts.rebuild_gold_bridges import rebuild
from collector.pipeline.raw_archive import RawArchive
from backfill.gold_phantom import minute_events, replay


def bars(start, stop):
    idx = np.arange(start, stop)
    opening = (300000 + 101*idx)/100
    return pd.DataFrame(dict(ts=1797901200. + idx, open=opening, high=opening+1, low=opening,
                             close=opening+1, volume=idx+1, faraz=0, source_row=idx-start,
                             copy_candidate=True, source_class='subminute_candidate'))


def m1():
    out = bars(0, 5)
    out['ts'] = 1797901080. + np.arange(5)*60
    return out


def plan(old, new, capture, **kwargs):
    return gold.plan_gold(old, new, source=capture, phantom=kwargs.pop('phantom', False), **kwargs)


def test_larger_snapshot_bridges_both_sides_and_preserves_lineage():
    old, _ = plan(pd.DataFrame(), bars(0, 20), 'old', phantom=True)
    split, _ = plan(old, bars(40, 60), 'right', phantom=True)
    assert split.range_segment.nunique() == 2
    merged, report = plan(split, bars(10, 70), 'long', phantom=True)
    assert report['bridges'] == 1 and len(merged) == 70
    assert merged.source_capture.tolist() == ['old']*10 + ['long']*60
    assert merged.source_row.tolist() == list(range(10))+list(range(60))
    assert merged.range_segment.nunique() == 1
    assert plan(merged, bars(10, 70), 'repeat', phantom=True)[0] is None
    assert plan(merged, bars(0, 60), 'stale')[0] is None


def test_one_sided_witness_does_not_close_gap():
    old, _ = plan(pd.DataFrame(), bars(0, 20), 'left')
    split, _ = plan(old, bars(40, 60), 'right')
    # Only seven candles match on the left.
    result, report = plan(split, bars(13, 70), 'partial')
    assert report['bridges'] == 0 and result.range_segment.nunique() == 2
    assert result.ts.tolist() == bars(0, 20).ts.tolist()+bars(40, 70).ts.tolist()


def test_never_splice_mid_second_or_union_timestamps():
    raw = bars(0, 16)
    raw.loc[1:3, 'ts'] = [raw.ts.iloc[0], raw.ts.iloc[0]+.001, raw.ts.iloc[0]+.002]
    old, _ = plan(pd.DataFrame(), raw.iloc[:15], 'old')
    raw.loc[0, 'volume'] += 3
    raw.loc[13, 'volume'] += 9
    merged, report = plan(old, raw, 'new')
    assert report['source_start'] == 4 and len(merged) == 16
    assert merged.volume.iloc[0] == old.volume.iloc[0]
    assert merged.volume.iloc[13] == raw.volume.iloc[13]
    assert merged.ts.tolist() == raw.ts.tolist()


def test_unanchored_append_skips_entire_tail_second():
    old, _ = plan(pd.DataFrame(), bars(0, 10), 'old')
    raw = bars(9, 21)
    raw.loc[0, 'ts'] += .001
    merged, info = plan(old, raw, 'new')
    assert info['decision'] == 'new_discontinuous_segment'
    assert len(merged) == 21 and not merged.ts.eq(raw.ts.iloc[0]).any()


def test_bridge_rejects_broken_phantom_and_out_of_order_wire():
    broken = bars(0, 20)
    broken.loc[4, 'open'] += .02
    with pytest.raises(ValueError, match='one-tick'):
        plan(pd.DataFrame(), broken, 'bad', phantom=True)
    with pytest.raises(ValueError, match='wire index'):
        gold.classify_gold(bars(0, 22).assign(bar_index=[1]*22), m1(), phantom=False)


def test_filter_drops_forming_bar_and_requires_native_m1():
    frame = bars(10, 31)
    for ref in (None, m1().assign(faraz=1), m1().assign(ts=m1().ts-3600)):
        annotated, _ = gold.classify_gold(frame, ref, phantom=False)
        assert not annotated.copy_candidate.any()
    clean, _ = gold.classify_gold(frame, m1(), phantom=True)
    assert clean.copy_candidate.all() and len(clean) == 20
    # Whole final suspect minute, including the ambiguous boundary, stays in raw.
    frame = bars(0, 36)
    frame.loc[:8, 'ts'] = 1797901080. + np.repeat(np.arange(3)*60, 3) + np.tile([0,.001,.002], 3)
    annotated, _ = gold.classify_gold(frame, m1(), phantom=False)
    assert not annotated.copy_candidate.any()


@pytest.mark.parametrize("phantom", [True, False])
def test_minute_replay_is_evidence_not_a_source_of_primary_prices(phantom):
    minute = bars(0, 60)
    minute['ts'] = 1797901200. + np.arange(60)*60
    minute['high'] += 2
    minute['low'] -= 2
    wire = list(replay(minute_events(gold.grid(minute.iloc[:-1]).tolist()), phantom=phantom))
    coarse = pd.DataFrame(np.array(wire)/gold.SCALE, columns=gold.VALUES)
    fine = bars(10, 31)
    fine.ts += 59*60
    snap = pd.concat([coarse, fine], ignore_index=True)
    annotated, _ = gold.classify_gold(snap, minute, phantom=phantom)
    assert annotated.iloc[:len(coarse)].source_class.eq('m1_replay_match').all()
    assert annotated.copy_candidate.sum() == 20
    assert annotated[annotated.copy_candidate].source_row.min() == len(coarse)


def test_weekly_normal_and_phantom_use_their_own_prices(tmp_path):
    time = pd.Timestamp('2026-12-22T00:01:00Z')
    market = tmp_path/'normal/weekly/BLACKBULL/100R/XAUUSD'
    path, old, meta = open_week(market, '2026-52', is_range=True)
    req = dict(broker='BLACKBULL', symbol='XAUUSD', timeframe='100R', request_id='r1', received_at=time)
    raw = bars(10, 42)
    raw['volume'] *= 3
    guarded_save(path, old, raw, m1(), folder=tmp_path/'evidence',
                 meta=dict(**req, run_id='normal', captured_at_UTC=time.isoformat()),
                 segments=True, save_frame=lambda p, f: save_week(p, f, meta))
    normal, _ = read_week(path)
    assert normal.source_capture.unique().tolist() == ['normal:r1']
    rec = apply_pair((req, {'frame': bars(10, 42)}, {'normal_request_id': 'r1'}, None,
                      {'run_id': 'normal', 'sha256': 'n'}, {'run_id': 'phantom', 'sha256': 'p'},
                      {('BLACKBULL','XAUUSD'): m1()}, tmp_path/'phantom'))
    assert rec['decision']['join_policy'] == gold.POLICY
    phantom, _ = read_week(tmp_path/'phantom/weekly/BLACKBULL/100R/XAUUSD/2026-52.parquet')
    assert phantom.source_capture.unique().tolist() == ['phantom:r1']
    assert (phantom.volume*3).tolist() == normal.volume.tolist()


def test_week_rollover_can_assemble_after_a_deeper_snapshot(tmp_path):
    folder = tmp_path/'weekly/BLACKBULL/100R/XAUUSD'
    parent, old, meta = open_week(folder, '2026-52', is_range=True)
    seed, _ = plan(old, bars(10, 80), 'previous')
    save_week(parent, seed, meta)
    path, carried, meta = open_week(folder, '2026-53', is_range=True)
    result, _ = plan(carried, bars(0, 100), 'deep', protected=min(8, meta['carry_rows']))
    save_week(path, result, meta)
    merged = assemble_weeks([parent, path])
    assert len(merged) == 90
    assert merged.source_capture.tolist()[:8] == ['previous']*8
    assert merged.source_capture.tolist()[8:] == ['deep']*82
    f = bars(0, 5)
    f.loc[2:3,'ts'] = f.ts.iloc[1]+np.array([.001,.002])
    assert carry_tail(f, count=2, whole_seconds=True)[1] == 1


def test_offline_rebuild_all_depths_cross_archive_reference_and_no_overwrite(tmp_path):
    root = tmp_path/'raw'
    config = tmp_path/'jobs.json'
    config.write_text('{"jobs":[]}')
    with RawArchive(root, config_path=config) as archive:
        for a, b in ((0, 20), (40, 60), (10, 70)):
            df = bars(a, b)
            with archive.request(source='tradingview', symbol='XAUUSD', broker='BLACKBULL',
                                 timeframe='100R', requested_bars=len(df)) as req:
                wire = [{'i': i, 'v': values} for i, values in enumerate(df[gold.VALUES].values.tolist())]
                req.message(json.dumps({'m': 'timescale_update', 'p': ['cs', {'s1': {'s': wire}}]}))
                req.message(json.dumps({'m': 'series_completed', 'p': ['cs', 's1']}))
    with RawArchive(root, config_path=config) as archive:
        with archive.request(source='tradingview', symbol='XAUUSD', broker='BLACKBULL',
                             timeframe='1', requested_bars=5) as req:
            req.frame(m1())
    output = tmp_path/'rebuild'
    assert rebuild([root, root], output) == {'normal': 69, 'phantom': 0}
    df = pd.read_parquet(output/'normal.parquet')
    assert df.range_segment.nunique() == 1
    records = [json.loads(s) for s in (output/'decisions.jsonl').read_text().splitlines()]
    assert [r['bridges'] for r in records] == [0, 0, 1]
    with pytest.raises(FileExistsError):
        rebuild([root], output)
    assert not (output/'phantom.parquet').exists()

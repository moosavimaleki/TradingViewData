import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from collector.pipeline.normalize import normalize_frame
from collector.pipeline.range_guard import plan_update


def sample(n=200):
    x=np.arange(n,dtype=float)
    frame=pd.DataFrame({'ts':1794232800.+x,'open':100.+x,'high':101.+x,
                        'low':100.+x,'close':101.+x,'volume':10.+x,'faraz':0})
    frame['source_class']='subminute_candidate'
    return frame


def normalized(frame):
    return normalize_frame(frame,drop_latest_candle=False,is_range=True)


def test_earliest_new_context_replaces_entire_old_suffix_without_two_bar_cap():
    master=sample()
    current=normalized(master.iloc[:150])
    incoming=master.iloc[50:].reset_index(drop=True).copy()
    incoming.loc[60:100,['open','high','low','close']]+=5
    result,decision=plan_update(current,incoming)
    expected=pd.concat([current.iloc[:50],normalized(incoming)],ignore_index=True)
    assert_frame_equal(result,expected)
    assert decision['replaced_rows']==100
    assert decision['accepted_source_rows']==[0,149]


def test_matching_context_itself_is_taken_from_new_not_retained_from_old():
    master=sample()
    current=normalized(master.iloc[:150]);current['faraz']=1
    incoming=master.iloc[50:].reset_index(drop=True).copy()
    result,decision=plan_update(current,incoming)
    assert result.faraz.iloc[:50].eq(1).all()
    assert result.faraz.iloc[50:].eq(0).all()
    assert decision['accepted_source_rows'][0]==0


def test_volume_is_part_of_exact_identity_not_only_prices_and_timestamp():
    incoming=sample(40);current=normalized(incoming.iloc[:30])
    incoming['volume']+=100
    result,_=plan_update(current,incoming)
    assert result is None


def test_sub_rounding_price_difference_is_not_an_exact_context():
    incoming=sample(40);current=normalized(incoming.iloc[:30])
    incoming.loc[:,['open','high','low','close']]+=1e-10
    result,_=plan_update(current,incoming)
    assert result is None


def test_no_fallback_to_older_clean_island_when_latest_block_has_no_anchor():
    incoming=sample(100);current=normalized(incoming.iloc[:40])
    incoming.loc[50:59,'source_class']='m1_replay_match'
    result,decision=plan_update(current,incoming)
    assert result is None
    assert decision['decision']=='preserve_primary'


def test_cleaning_preserves_prior_version_before_anchor_but_never_copies_new_m1():
    incoming=sample(100);current=normalized(incoming.iloc[:80])
    incoming.loc[50:59,'source_class']='m1_replay_match'
    incoming.loc[50:59,['open','high','low','close']]+=1000
    result,decision=plan_update(current,incoming)
    assert decision['accepted_source_rows'][0]==60
    assert_frame_equal(result.iloc[:60],current.iloc[:60])
    assert result['high'].max()<1000


@pytest.mark.parametrize('width',[0,1,-1,2.5])
def test_context_width_must_be_a_whole_sequence_at_least_two(width):
    with pytest.raises(ValueError,match='context'):
        plan_update(normalized(sample(20)),sample(30),context_bars=width)


def test_configured_n_is_not_silently_shortened():
    current=normalized(sample(30));incoming=sample(40)
    incoming.loc[8:,['open','high','low','close']]+=1000
    result,_=plan_update(current,incoming,context_bars=9)
    assert result is None
    result,decision=plan_update(current,incoming,context_bars=8)
    assert result is not None and decision['anchor_rows']==8


def test_hash_collision_is_verified_against_all_original_fields(monkeypatch):
    from collector.pipeline import range_guard
    monkeypatch.setattr(range_guard,'_unique_windows',lambda values,width:(np.array([42],dtype='uint64'),np.array([0])))
    current=normalized(sample(30));incoming=sample(40)
    incoming['volume']+=1
    result,_=plan_update(current,incoming)
    assert result is None


def test_contradictory_matching_order_is_not_resolved_by_guessing():
    old=sample(16);old['ts']=1794232800.
    incoming=pd.concat([old.iloc[8:],old.iloc[:8]],ignore_index=True)
    result,decision=plan_update(normalized(old),incoming)
    assert result is None and 'contradictory' in decision['reason']


def test_repeated_exact_context_is_ambiguous():
    unit=sample(8);unit['ts']=1794232800.
    incoming=pd.concat([unit]*4,ignore_index=True)
    current=normalized(incoming);current['faraz']=1
    result,_=plan_update(current,incoming)
    assert result is None


def test_shared_timestamp_group_is_replaced_only_at_complete_group_start():
    incoming=sample(50);incoming.loc[:2,'ts']=incoming.ts.iloc[0]
    current=normalized(incoming.iloc[:40]);current['faraz']=np.int8(1)
    # The first available new row starts inside the existing group.
    incoming=incoming.iloc[1:].reset_index(drop=True)
    before=current.copy(deep=True)
    result,decision=plan_update(current,incoming)
    assert decision['anchor_old_start']==3 and decision['anchor_source_start']==2
    assert_frame_equal(result.iloc[:3],current.iloc[:3])
    assert_frame_equal(result.iloc[3:].reset_index(drop=True),normalized(incoming.iloc[2:]))
    assert_frame_equal(current,before)


def test_latest_short_clean_island_blocks_fallback_to_older_longer_island():
    incoming=sample(100);incoming.loc[50:96,'source_class']='unknown'
    result,decision=plan_update(normalized(incoming.iloc[:40]),incoming)
    assert result is None and 'shorter' in decision['reason']


def test_newest_clean_block_cannot_truncate_later_known_history():
    incoming=sample(100);incoming.loc[80:,'source_class']='m1_replay_match'
    result,_=plan_update(normalized(sample(90)),incoming)
    assert result is None


def test_matching_search_prunes_large_archive_only_by_exact_time_extent(monkeypatch):
    from collector.pipeline import range_guard
    original=range_guard._unique_windows;lengths=[]
    def observe(values,width):
        lengths.append(len(values))
        return original(values,width)
    monkeypatch.setattr(range_guard,'_unique_windows',observe)
    master=sample(250100);current=normalized(master.iloc[:250000])
    incoming=master.iloc[249000:].reset_index(drop=True)
    result,decision=plan_update(current,incoming)
    assert max(lengths)<=1100
    assert decision['anchor_old_start']==249000
    assert len(result)==250100


def test_workflow_uses_context_length_instead_of_fixed_range_overwrite_budget():
    from pathlib import Path
    import yaml
    workflow=yaml.safe_load(Path('.github/workflows/tvdatafeed-collect.yml').read_text())
    dispatch=workflow.get('on',workflow.get(True))['workflow_dispatch']['inputs']
    assert dispatch['range_context_bars']['default']=='8'
    assert 'range_overlap_bars' not in dispatch
    collect=next(s for s in workflow['jobs']['run']['steps'] if s.get('id')=='collect')
    assert '--range-context-bars "$RANGE_CONTEXT_BARS"' in collect['run']
    assert '--range-overlap-bars' not in collect['run']


def test_collector_cleans_only_merge_and_retains_complete_raw_and_forming_row(tmp_path,monkeypatch,capsys):
    import argparse
    import json
    import pyarrow as pa
    import pyarrow.ipc as ipc
    import pyarrow.parquet as pq
    from collector import simple_tvdatafeed_collector as collector
    from collector.pipeline import range_guard
    from collector.pipeline.raw_archive import verify_archive

    master=sample(201)
    current=normalized(master.iloc[:150])
    raw=master.iloc[50:].reset_index(drop=True).copy()
    raw.loc[:19,['open','high','low','close']]+=10000  # Known reconstructed prefix.
    raw.loc[80:95,['open','high','low','close']]+=7  # Repaint beyond the former two-row limit.
    original=raw.copy(deep=True)
    config=tmp_path/'jobs.json'
    config.write_text(json.dumps({'jobs':[{'source':'tradingview','broker':'TEST',
        'symbol':'TEST','timeframe':'100R'}]}))
    path=tmp_path/'data/tradingview/TEST/100R/TEST/2026.parquet'
    path.parent.mkdir(parents=True)
    current.to_parquet(path,index=False)

    def classify(received,minute,**kwargs):
        annotated=normalized(received).iloc[:-1].reset_index(drop=True)
        annotated['source_class']='subminute_candidate'
        annotated.loc[:19,'source_class']='m1_replay_match'
        return annotated,{'counts':{'m1_replay_match':20,'subminute_candidate':len(annotated)-20}}

    class Fetcher:
        def __init__(self,**kwargs):self.archive=kwargs['raw_archive']
        def fetch_latest_range(self,**kwargs):
            with self.archive.request(source='tradingview',symbol='TEST',broker='TEST',
                    timeframe='100R',requested_bars=kwargs['n_bars']) as request:
                request.frame(raw)
            return raw
        def fetch_latest_time(self,**kwargs):
            reference=pd.DataFrame()
            with self.archive.request(source='tradingview',symbol='TEST',broker='TEST',
                    timeframe='1',requested_bars=kwargs['n_bars']) as request:
                request.frame(reference)
            return reference

    monkeypatch.setattr(range_guard,'classify_snapshot',classify)
    monkeypatch.setattr(collector,'TradingViewWSFetcher',Fetcher)
    monkeypatch.setattr(collector,'TvDatafeedFetcher',lambda **kwargs:None)
    monkeypatch.setenv('RUN_YEAR','2026')
    monkeypatch.setattr(collector,'_parse_args',lambda:argparse.Namespace(config=str(config),
        data_root=str(tmp_path/'data'),log_level='INFO',range_overlap_bars=2,
        range_context_bars=12,range_initial_bars=2000,range_max_bars=12000))
    collector.main()
    summary=json.loads(capsys.readouterr().out)
    assert not summary['failed']
    decision=summary['ok'][0]['details']['source_guard']
    assert decision['anchor_rows']==12 and decision['anchor_old_start']==70
    assert decision['replaced_rows']==80 and decision['cleaning']['m1_excluded_rows']==20
    assert summary['ok'][0]['details']['cutoff_ts'] is None
    expected=pd.concat([current.iloc[:70],normalized(raw).iloc[20:-1]],ignore_index=True)
    assert_frame_equal(pd.read_parquet(path),expected)
    directory=next((tmp_path/'data/raw').glob('tradingview/*/*/manifest.json')).parent
    manifest=verify_archive(directory)
    events=pq.read_table(directory/'data.parquet').to_pylist()
    payload=next(e['payload'] for e in events if e['kind']=='frame_arrow' and e['timeframe']=='100R')
    recovered=ipc.open_stream(pa.BufferReader(payload)).read_all().to_pandas()
    assert_frame_equal(recovered,original)  # M1 prefix AND last forming row remain recoverable.
    assert_frame_equal(raw,original)
    assert verify_archive(directory)['sha256']==manifest['sha256']


def test_identical_repeated_snapshot_is_a_noop():
    incoming=sample(40);old=normalized(incoming)
    result,decision=plan_update(old,incoming)
    assert result is None and 'equals' in decision['reason']


@pytest.mark.parametrize('width',['8','16'])
def test_cli_exposes_context_length(monkeypatch,width):
    from collector import simple_tvdatafeed_collector as collector
    monkeypatch.setattr('sys.argv',['collector','--range-context-bars',width])
    assert collector._parse_args().range_context_bars==int(width)


def test_cli_rejects_one_bar_context(monkeypatch):
    from collector import simple_tvdatafeed_collector as collector
    monkeypatch.setattr('sys.argv',['collector','--range-context-bars','1'])
    with pytest.raises(SystemExit) as exc:
        collector._parse_args()
    assert exc.value.code==2


def test_time_price_and_volume_repainting_after_exact_anchor_uses_new_version():
    master=sample(120);current=normalized(master.iloc[:80])
    incoming=master.iloc[20:].reset_index(drop=True).copy()
    incoming.loc[8:,'ts']+=3600
    incoming.loc[8:,['open','high','low','close']]+=5
    incoming.loc[8:,'volume']+=100
    result,decision=plan_update(current,incoming)
    assert decision['anchor_old_start']==20 and decision['anchor_source_start']==0
    expected=pd.concat([current.iloc[:20],normalized(incoming)],ignore_index=True)
    assert_frame_equal(result,expected)

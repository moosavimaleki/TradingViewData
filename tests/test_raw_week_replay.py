import json
from pathlib import Path
import pandas as pd

from backfill.replay_raw_weeks import load_run
from collector.pipeline.raw_archive import RawArchive


def test_recovery_reparses_regular_wire_not_old_projection_contaminated_frame(tmp_path):
    config=tmp_path/'jobs.json'; config.write_text('{"jobs":[]}')
    with RawArchive(tmp_path/'raw',config_path=config) as archive:
        with archive.request(source='tradingview',symbol='X',broker='B',timeframe='100R',requested_bars=2) as request:
            request.message(json.dumps({'m':'timescale_update','p':['cs',{'s1':{
                's':[{'i':0,'v':[1795168473.001,100,101,100,101,4]}, {'i':1,'v':[1795168474.,101,102,101,102,8]}],
                'ns':{'0':{'i':0,'v':[None,999,999,999,999,0]}}}}]}))
            request.message(json.dumps({'m':'series_completed','p':['cs','s1']}))
            request.frame(pd.DataFrame({'bar_index':[0,1],'ts':[1795168473.001,1795168474.],
                'open':[999,999],'high':[999,999],'low':[999,999],'close':[999,999],'volume':[0,0]}))
    _,items=load_run(archive.run_dir)
    assert len(items)==1
    assert items[0]['frame'].close.tolist()==[101,102]
    assert items[0]['frame'].volume.tolist()==[4,8]
    assert items[0]['frame'].ts.iloc[0]==1795168473.001


def test_recovery_clear_data_does_not_mix_indexes_from_reset_series(tmp_path):
    config=tmp_path/'jobs.json'; config.write_text('{"jobs":[]}')
    with RawArchive(tmp_path/'raw',config_path=config) as archive:
        with archive.request(source='tradingview',symbol='X',broker='B',timeframe='10R',requested_bars=3) as request:
            request.message(json.dumps({'m':'timescale_update','p':['cs',{'s1':{'s':[{'i':0,'v':[1,1,2,1,2,5]},{'i':1,'v':[2,2,3,2,3,5]}]}}]}))
            request.message(json.dumps({'m':'clear_data','p':['cs',{'s1':{'t':'s1'}}]}))
            request.message(json.dumps({'m':'timescale_update','p':['cs',{'s1':{'s':[{'i':0,'v':[3,3,4,3,4,5]}]}}]}))
            request.message(json.dumps({'m':'series_completed','p':['cs','s1']}))
    _,items=load_run(archive.run_dir)
    assert len(items)==1
    assert items[0]['frame'].ts.tolist()==[3]


def test_incomplete_or_gapped_regular_wire_is_not_repaired_by_timestamp_guessing(tmp_path):
    config=tmp_path/'jobs.json'; config.write_text('{"jobs":[]}')
    with RawArchive(tmp_path/'raw',config_path=config) as archive:
        with archive.request(source='tradingview',symbol='X',broker='B',timeframe='10R',requested_bars=3) as request:
            request.message(json.dumps({'m':'timescale_update','p':['cs',{'s1':{'s':[{'i':0,'v':[1,1,2,1,2,5]},{'i':2,'v':[2,2,3,2,3,5]}]}}]}))
            request.message(json.dumps({'m':'series_completed','p':['cs','s1']}))
    _,items=load_run(archive.run_dir)
    assert not items

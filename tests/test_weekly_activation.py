from argparse import Namespace
import json
from pathlib import Path
import shutil

import pandas as pd
import pytest

from collector.pipeline.weekly import open_week, save_week, atomic_json
from scripts import weekly_pipeline as pipeline
from scripts.activate_raw_weeks import activate
from scripts.annual_weekly import publish, quarantine


def small_frame():
    return pd.DataFrame({'ts':[1794182400.+i for i in range(10)], 'open':1.,'high':2.,'low':0.,
                         'close':1.5,'volume':2.,'faraz':0,'range_segment':'source'})


@pytest.mark.skipif(not shutil.which('rclone'),reason='rclone unavailable')
def test_complete_recovery_stage_backup_publication_quarantine_then_activation(tmp_path,monkeypatch):
    monkeypatch.setattr(pipeline,'RATE_FLAGS',[])
    local=tmp_path/'recovery';remote=tmp_path/'drive'
    path,_,info=open_week(local/'weekly/B/10R/S','2026-46',is_range=True)
    save_week(path,small_frame(),info)
    atomic_json(local/'replay_manifest.json',{'raw_only':True,'completed_runs':1,'total_runs':1,'records':[]})
    existing=remote/'data/tradingview/B/10R/S/2026.parquet'
    missing=remote/'data/tradingview/B/100R/S/2026.parquet'
    for p in (existing,missing):
        p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'old-corrupted')
    activate(local,str(remote),stage_only=True)
    first_bytes=(remote/'weekly-v1/2026-46.zip').read_bytes()
    activate(local,str(remote),stage_only=True)
    assert (remote/'weekly-v1/2026-46.zip').read_bytes()==first_bytes
    assert not (remote/'weekly-v1/READY.json').exists()
    with pytest.raises(FileNotFoundError):
        activate(local,str(remote),activate_only=True)
    pipeline.rollup(local,local/'annual')
    publish(Namespace(output=local/'annual',data_root=local,remote=str(remote),confirm_raw_only=True,run_id='test'))
    assert Path(str(existing)+'.backup').read_bytes()==b'old-corrupted'
    assert len(pd.read_parquet(existing))==10
    config=tmp_path/'jobs.json'
    config.write_text(json.dumps({'jobs':[{'broker':'B','symbol':'S','timeframe':'10R'}, {'broker':'B','symbol':'S','timeframe':'100R'}]}))
    quarantine(Namespace(config=config,remote=str(remote),year=2026,output=local/'annual'))
    assert existing.exists() and not missing.exists()
    assert Path(str(missing)+'.backup').read_bytes()==b'old-corrupted'
    activate(local,str(remote),activate_only=True)
    assert json.loads((remote/'weekly-v1/READY.json').read_text())['range_source']=='normal-raw-only'
    with pytest.raises(ValueError,match='already active'):
        activate(local,str(remote),stage_only=True)


@pytest.mark.skipif(not shutil.which('rclone'),reason='rclone unavailable')
def test_live_pull_cannot_start_a_branch_while_recovery_is_staging(tmp_path,monkeypatch):
    monkeypatch.setattr(pipeline,'RATE_FLAGS',[])
    with pytest.raises(ValueError,match='not activated'):
        pipeline.pull(Namespace(date='2026-12-09',data_root=tmp_path/'data',remote=str(tmp_path/'drive'),receipt=tmp_path/'pull.json'))


@pytest.mark.skipif(not shutil.which('rclone'),reason='rclone unavailable')
def test_quiet_market_is_carried_through_global_weeks_before_activation(tmp_path,monkeypatch):
    from collector.pipeline.weekly import unpack_bundle, assemble_weeks
    monkeypatch.setattr(pipeline,'RATE_FLAGS',[])
    local=tmp_path/'recovery';remote=tmp_path/'drive'
    folder=local/'weekly/B/10R/S'
    p,_,m=open_week(folder,'2026-46',is_range=True);save_week(p,small_frame(),m)
    p2,seed,m2=open_week(folder,'2026-48',is_range=True)
    new=small_frame();new.ts+=100
    save_week(p2,pd.concat([seed,new],ignore_index=True),m2)
    other,_,info=open_week(local/'weekly/B/10R/OTHER','2026-47',is_range=True)
    save_week(other,small_frame(),info)
    atomic_json(local/'replay_manifest.json',{'raw_only':True,'completed_runs':1,'total_runs':1,'records':[]})
    expected=assemble_weeks(folder.glob('*.parquet'))
    activate(local,str(remote),stage_only=True)
    restored=tmp_path/'restored'
    for key in ['2026-46','2026-47','2026-48']:
        unpack_bundle(remote/f'weekly-v1/{key}.zip',restored,kind=f'weekly:{key}')
    actual=assemble_weeks((restored/'weekly/B/10R/S').glob('*.parquet'))
    pd.testing.assert_frame_equal(actual,expected)
    assert (restored/'weekly/B/10R/OTHER/2026-48.parquet').exists()


def test_offline_preparation_never_contacts_drive_or_claims_activation(tmp_path,monkeypatch):
    from scripts import activate_raw_weeks as module
    def forbidden(*args,**kwargs):
        raise AssertionError('Offline preparation contacted Drive')
    monkeypatch.setattr(module,'remote_metadata',forbidden)
    monkeypatch.setattr(module,'upload',forbidden)
    path,_,info=open_week(tmp_path/'weekly/B/10R/S','2026-46',is_range=True)
    save_week(path,small_frame(),info)
    atomic_json(tmp_path/'replay_manifest.json',{'raw_only':True,'completed_runs':1,'total_runs':1,'records':[]})
    activate(tmp_path,'unused:remote',prepare_only=True)
    assert (tmp_path/'prepared_manifest.json').exists()
    assert not (tmp_path/'READY.json').exists()
    assert not (tmp_path/'activation_receipts.json').exists()

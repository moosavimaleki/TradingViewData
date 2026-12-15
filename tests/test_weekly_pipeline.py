from argparse import Namespace
import json
from pathlib import Path
import shutil
import subprocess

import pandas as pd
import pytest
import yaml

from collector.pipeline.weekly import open_week, save_week, unpack_bundle, read_week
from scripts import weekly_pipeline as pipeline
from scripts.annual_weekly import backup_range, preserve_misfiled_time_years


def frame(ts):
    return pd.DataFrame({'ts':ts,'open':1.,'high':2.,'low':0.,'close':1.5,'volume':2.,'faraz':0,'range_segment':'source'})


def test_rollup_splits_ISO_week_into_correct_calendar_years(tmp_path):
    folder=tmp_path/'weekly/B/10R/S'
    path,_,info=open_week(folder,'2026-53',is_range=True)
    times=[pd.Timestamp(x).timestamp() for x in ['2026-12-31T23:59:59Z','2027-01-01T00:00:00Z']]
    save_week(path,frame(times),info)
    records=pipeline.rollup(tmp_path,tmp_path/'annual')
    assert len(records)==2
    assert pd.read_parquet(tmp_path/'annual/tradingview/B/10R/S/2026.parquet').ts.tolist()==times[:1]
    assert pd.read_parquet(tmp_path/'annual/tradingview/B/10R/S/2027.parquet').ts.tolist()==times[1:]
    assert not pipeline.rollup(tmp_path,tmp_path/'closed',closed_before='2026-53')


@pytest.mark.skipif(not shutil.which('rclone'),reason='rclone unavailable')
def test_pull_and_push_two_weeks_never_download_annual_and_preserve_minor_omitted_jobs(tmp_path,monkeypatch):
    monkeypatch.setattr(pipeline,'RATE_FLAGS',[])
    source=tmp_path/'source'; remote=tmp_path/'remote'; dest=tmp_path/'working'
    for tf in ['1m','10R']:
        path,_,info=open_week(source/f'weekly/B/{tf}/S','2026-49',is_range=tf.endswith('R'))
        data=frame([1767225600.+i for i in range(6000)])
        if tf=='1m':data=data.drop(columns='range_segment')
        save_week(path,data,info)
    pipeline.pack_week(source,'2026-49',remote/'weekly-v1/2026-49.zip')
    receipt=tmp_path/'pull.json'
    pipeline.pull(Namespace(date='2026-12-09',data_root=dest,remote=str(remote),receipt=receipt,allow_empty_bootstrap=True))
    for tf in ['1m','10R']:
        seeded,_=read_week(dest/f'weekly/B/{tf}/S/2026-50.parquet')
        assert len(seeded)==5000
    assert json.loads(receipt.read_text())['annual_files_downloaded']==0
    assert not (dest/'tradingview').exists()
    for kind in ['raw','evidence']:
        (tmp_path/f'{kind}.json').write_text(json.dumps({'remote':kind,'sha256':'verified'}))
    args=Namespace(date='2026-12-09',data_root=dest,remote=str(remote),
        raw_receipt=tmp_path/'raw.json',evidence_receipt=tmp_path/'evidence.json',
        pull_receipt=receipt,receipt=tmp_path/'push.json')
    pipeline.push(args)
    restored=tmp_path/'restored'
    unpack_bundle(remote/'weekly-v1/2026-50.zip',restored,kind='weekly:2026-50')
    assert len(read_week(restored/'weekly/B/1m/S/2026-50.parquet')[0])==5000
    pipeline.push(args)  # Identical retry is safe, not a lost update.
    (remote/'weekly-v1/2026-50.zip').write_bytes(b'different concurrent generation')
    with pytest.raises(ValueError,match='Concurrent'):
        pipeline.push(args)


@pytest.mark.skipif(not shutil.which('rclone'),reason='rclone unavailable')
def test_backup_is_verified_before_annual_replacement_and_never_overwritten(tmp_path,monkeypatch):
    monkeypatch.setattr(pipeline,'RATE_FLAGS',[])
    target=tmp_path/'remote/2026.parquet'
    target.parent.mkdir()
    target.write_bytes(b'old-corrupted-range-history-kept-byte-for-byte')
    backup_range(str(target))
    backup=Path(str(target)+'.backup')
    assert backup.read_bytes()==target.read_bytes()
    assert Path(str(backup)+'.receipt.json').is_file()
    target.write_bytes(b'first-clean-annual-generation')
    backup_range(str(target))
    assert backup.read_bytes()==b'old-corrupted-range-history-kept-byte-for-byte'
    backup.write_bytes(b'corrupted-backup')
    with pytest.raises(ValueError,match='backup has changed'):
        backup_range(str(target))


@pytest.mark.skipif(not shutil.which('rclone'),reason='rclone unavailable')
def test_misfiled_time_bars_are_saved_to_correct_year_before_trimming_source(tmp_path,monkeypatch):
    monkeypatch.setattr(pipeline,'RATE_FLAGS',[])
    remote=tmp_path/'drive/B/1d/S/2026.parquet'
    remote.parent.mkdir(parents=True)
    times=[pd.Timestamp(t).timestamp() for t in ['2025-12-30T00:00:00Z','2026-01-01T00:00:00Z']]
    old=frame(times).drop(columns='range_segment')
    old.to_parquet(remote,index=False)
    correct=frame(times[:1]).drop(columns='range_segment');correct.close=1.7
    correct.to_parquet(remote.with_name('2025.parquet'),index=False)
    kept=preserve_misfiled_time_years(old,2026,str(remote),tmp_path/'local')
    assert kept.ts.tolist()==times[1:]
    assert len(pd.read_parquet(remote))==2  # Original is not trimmed until the caller publishes.
    prior=pd.read_parquet(remote.with_name('2025.parquet'))
    assert len(prior)==1 and prior.close.iloc[0]==1.7


def test_drive_calls_are_rate_limited_and_do_not_walk_historical_trees(monkeypatch):
    commands=[]
    def run(command,**kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command,0,'{}','')
    monkeypatch.setattr(pipeline.subprocess,'run',run)
    pipeline.remote_metadata('drive:weekly-v1/2026-50.zip')
    command=commands[0]
    assert command[command.index('--tpslimit')+1]=='2'
    assert '--tpslimit-burst' in command and '--drive-pacer-min-sleep' in command
    assert '--recursive' not in command and '--stat' in command


def test_compaction_runs_on_sunday_and_shares_collector_lock():
    workflow=yaml.safe_load(Path('.github/workflows/weekly-to-annual.yml').read_text())
    trigger=workflow.get('on',workflow.get(True))
    assert trigger['schedule'][0]['cron']=='30 4 * * 0'
    assert workflow['concurrency']['group']=='tvdatafeed-collector'
    assert not workflow['concurrency']['cancel-in-progress']
    assert workflow['concurrency']['queue']=='max'


def test_all_workflow_shell_steps_parse_as_bash():
    import re
    count=0
    for path in [Path('.github/workflows/tvdatafeed-collect.yml'),Path('.github/workflows/weekly-to-annual.yml')]:
        workflow=yaml.safe_load(path.read_text())
        for job in workflow['jobs'].values():
            for step in job['steps']:
                if 'run' not in step:
                    continue
                script=re.sub(r'\$\{\{.*?\}\}', 'test-value', step['run'])
                result=subprocess.run(['bash','-n'],input=script,text=True,capture_output=True)
                assert result.returncode==0,(path,step.get('name'),result.stderr)
                count+=1
    assert count>15


def test_workflow_pins_calendar_fields_from_one_UTC_clock_read(tmp_path):
    import os
    workflow=yaml.safe_load(Path('.github/workflows/tvdatafeed-collect.yml').read_text())
    script=next(step['run'] for step in workflow['jobs']['run']['steps'] if step.get('name')=='Pin RUN_YEAR (UTC)')
    clock=tmp_path/'date'
    clock.write_text('#!/bin/sh\ntest "$1" = "-u" || exit 1\nprintf "call\\n" >> "${GITHUB_ENV}.calls"\nprintf "%s\\n" "2026-12-31T23:59:59Z"\n')
    clock.chmod(0o755)
    output=tmp_path/'pinned.env'
    result=subprocess.run(['bash','-euc',script],text=True,capture_output=True,
        env={**os.environ,'PATH':str(tmp_path)+os.pathsep+os.environ['PATH'],
             'GITHUB_ENV':str(output),'TZ':'Pacific/Apia'})
    assert result.returncode==0,result.stderr
    pinned=dict(line.split('=',1) for line in output.read_text().splitlines())
    assert pinned=={'RUN_YEAR':'2026','RUN_DATE_UTC':'2026-12-31',
        'RUN_TS_UTC':'2026-12-31T23:59:59Z','RUN_STAMP_UTC':'2026-12-31T23-59-59Z'}
    assert Path(str(output)+'.calls').read_text().splitlines()==['call']

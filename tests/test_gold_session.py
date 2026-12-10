from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from scripts.gold_session import market_status


@pytest.mark.parametrize('utc,opened',[
    ('2026-12-11T21:59:59Z',True),
    ('2026-12-11T22:00:00Z',False),
    ('2026-12-12T12:00:00Z',False),
    ('2026-12-13T22:59:59Z',False),
    ('2026-12-13T23:00:00Z',True),
    ('2026-12-14T22:00:00Z',False),
    ('2026-12-14T22:30:00Z',False),
    ('2026-12-14T23:00:00Z',True),
    ('2026-07-10T20:59:59Z',True),
    ('2026-07-10T21:00:00Z',False),
    ('2026-07-12T21:59:59Z',False),
    ('2026-07-12T22:00:00Z',True),
    ('2026-03-08T21:59:59Z',False),
    ('2026-03-08T22:00:00Z',True),
    ('2026-11-01T22:59:59Z',False),
    ('2026-11-01T23:00:00Z',True),
])
def test_new_york_weekend_daily_break_and_DST(utc,opened):
    assert market_status(utc)['is_open']==opened


def test_timezone_offsets_are_equivalent_and_naive_time_is_rejected():
    assert market_status('2026-12-14T02:30:00+03:30')==market_status('2026-12-13T23:00:00Z')
    with pytest.raises(ValueError,match='timezone'):
        market_status('2026-12-13T23:00:00')


def test_broker_closures_override_regular_hours():
    closures=[{'start':'2026-12-24T18:00:00Z','end':'2026-12-25T23:00:00Z','reason':'test holiday'}]
    assert market_status('2026-12-24T17:59:59Z',closures)['is_open']
    assert not market_status('2026-12-24T18:00:00Z',closures)['is_open']
    with pytest.raises(ValueError):
        market_status('2026-12-24T18:00:00Z',[{'start':'bad','end':'bad'}])


def test_closed_market_CLI_reports_skip_not_failure(tmp_path):
    target=tmp_path/'output'
    result=subprocess.run([sys.executable,'scripts/gold_session.py','--at','2026-12-12T12:00:00Z',
        '--github-output',str(target)],capture_output=True,text=True)
    assert result.returncode==0,result.stderr
    assert json.loads(result.stdout)['is_open'] is False
    assert 'is_open=false' in target.read_text()


def test_workflow_only_collects_gold_half_hourly_after_market_gate():
    d=yaml.safe_load(Path('.github/workflows/tvdatafeed-collect.yml').read_text())
    trigger=d.get('on',d.get(True))
    assert trigger['schedule']==[{'cron':'0 */6 * * *'},
        {'cron':'0 1-5,7-11,13-17,19-23 * * *'}, {'cron':'*/30 * * * *'}]
    run=d['jobs']['run']
    assert run['needs']=='market_gate'
    assert "needs.market_gate.outputs.is_open == 'true'" in run['if']
    assert 'scripts/gold_session.py' in str(d['jobs']['market_gate'])
    gate=d['jobs']['market_gate']['steps'][1]
    assert "github.event.schedule == '*/30 * * * *'" in gate['env']['GOLD_ONLY']
    assert 'else' in gate['run'] and "echo 'is_open=true'" in gate['run']
    assert 'secrets.RCLONE_WORK_CONF' in str(run)
    steps=run['steps']
    check=next(i for i,s in enumerate(steps) if s.get('id')=='collect_session')
    assert 'if [ "$GOLD_ONLY" = "true" ]' in steps[check]['run']
    assert "echo 'is_open=true'" in steps[check]['run']
    for name in ['Pull current and previous verified weekly bundles (no annual downloads)',
                 'Run simple tvdatafeed collector']:
        index=next(i for i,s in enumerate(steps) if s.get('name')==name)
        assert check<index
        assert "steps.collect_session.outputs.is_open == 'true'" in steps[index]['if']
    config=json.loads(Path('config/collect_jobs_gold_100r.json').read_text())
    assert config['jobs']==[{'enabled':True,'source':'tradingview','symbol':'XAUUSD','broker':'BLACKBULL','timeframe':'100R'}]

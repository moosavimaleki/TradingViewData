"""Execute the workflow shell and verify gold-only half-hourly scheduling."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest
import yaml


WORKFLOW = Path(__file__).resolve().parents[1]/'.github/workflows/tvdatafeed-collect.yml'


def workflow():
    return WORKFLOW.read_text()


def test_each_market_schedule_calls_the_shared_pipeline_with_one_cron():
    shared = yaml.safe_load(workflow())
    triggers = shared.get('on', shared.get(True))
    assert set(triggers) == {'workflow_call', 'workflow_dispatch'}
    assert shared['jobs']['run']['concurrency'] == {
        'group': 'tvdatafeed-collector', 'cancel-in-progress': False, 'queue': 'max',
    }
    for name, cron, mode, config in [
        ('gold', '7,37 * * * *', 'minor', 'config/collect_jobs_gold_100r.json'),
        ('major', '17 */6 * * *', 'major', None),
        ('minor', '17 1-5,7-11,13-17,19-23 * * *', 'minor', None),
    ]:
        caller = yaml.safe_load(WORKFLOW.with_name(f'tvdatafeed-{name}.yml').read_text())
        assert caller.get('on', caller.get(True)) == {'schedule': [{'cron': cron}]}
        assert 'concurrency' not in caller
        job = caller['jobs']['collect']
        assert job['uses'] == './.github/workflows/tvdatafeed-collect.yml'
        assert job['with']['run_mode'] == mode
        assert job['with'].get('config_path') == config
        assert job['secrets'] == 'inherit'
        assert job['permissions']['contents'] == 'write'


@pytest.mark.parametrize('event,schedule,mode,hour,expected', [
    ('schedule', '7,37 * * * *', 'minor', '00', 'minor'),
    ('schedule', '7,37 * * * *', 'minor', '07', 'minor'),
    ('schedule', '7,37 * * * *', 'minor', '06', 'minor'),
    ('schedule', '17 */6 * * *', 'major', '07', 'major'),
    ('schedule', '17 1-5,7-11,13-17,19-23 * * *', 'minor', '06', 'minor'),
    ('workflow_dispatch', '', 'auto', '06', 'major'),
    ('workflow_dispatch', '', 'auto', '08', 'minor'),
    ('workflow_dispatch', '', 'major', '08', 'major'),
    ('workflow_dispatch', '', 'minor', '06', 'minor'),
])
def test_actual_mode_resolution_shell(tmp_path, event, schedule, mode, hour, expected):
    jobs = {'jobs': [
        {'source': 'tradingview', 'broker': 'TEST', 'symbol': 'XAUUSD', 'timeframe': '100R'},
        {'source': 'tv', 'broker': 'TEST', 'symbol': 'XAUUSD', 'timeframe': '10R'},
        {'source': 'tradingview', 'broker': 'TEST', 'symbol': 'XAUUSD', 'timeframe': '1000R'},
        {'source': 'tradingview', 'broker': 'TEST', 'symbol': 'XAUUSD', 'timeframe': '1m'},
        {'source': 'other', 'broker': 'TEST', 'symbol': 'XAUUSD', 'timeframe': '100R'},
    ]}
    config, env_path = tmp_path/'jobs.json', tmp_path/'github-env'
    config.write_text(json.dumps(jobs))
    block = workflow().split('      - name: Resolve run mode and effective config\n', 1)[1]
    block = re.split(r'^      - ', block, maxsplit=1, flags=re.M)[0]
    shell = block.split('        run: |\n', 1)[1]
    shell = '\n'.join(line[10:] if line.startswith('          ') else line for line in shell.splitlines())
    gold = schedule == '7,37 * * * *'
    assert '${{' not in shell
    shell = shell.replace('mktemp /tmp/collect_jobs_minor.XXXXXX.json', f'mktemp {tmp_path}/minor.XXXXXX.json')
    shell = 'date() { printf "%s\\n" "'+hour+'"; }\n'+shell
    result = subprocess.run(['bash', '-euo', 'pipefail', '-c', shell],
        env={**os.environ, 'GITHUB_ENV': str(env_path),
             'BASE_CONFIG_PATH': 'config/collect_jobs_gold_100r.json' if gold else str(config),
             'EVENT_NAME': event, 'EVENT_SCHEDULE': schedule, 'INPUT_MODE': mode,
             'PATH': str(Path(sys.executable).parent)+os.pathsep+os.environ.get('PATH', '')},
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    saved = dict(line.split('=', 1) for line in env_path.read_text().splitlines())
    assert saved['RUN_MODE'] == expected
    assert saved['RUN_EVENT_SCHEDULE'] == schedule
    assert saved['GOLD_ONLY'] == str(gold).lower()
    effective = json.loads(Path(saved['EFFECTIVE_CONFIG_PATH']).read_text())
    if gold:
        assert effective==json.loads(Path('config/collect_jobs_gold_100r.json').read_text())
    elif expected == 'minor':
        assert len(effective['jobs']) == 3
        assert {j['timeframe'] for j in effective['jobs']} == {'10R', '100R', '1000R'}
    else:
        assert effective == jobs


def test_source_guard_is_enabled_and_evidence_precedes_price_publication():
    source = workflow()
    collect = source.split('      - name: Run simple tvdatafeed collector\n', 1)[1].split('\n      - ', 1)[0]
    assert '--range-source-policy protect --range-fallback missing-only' in collect
    guard = source.index('      - name: Preserve primary-write decisions and all range evidence in one immutable bundle')
    publish = source.index('      - name: Publish verified weekly parquet bundle only after raw and evidence backup')
    assert guard < publish
    publish_block = source[publish:].split('\n      - ', 1)[0]
    assert "steps.push_raw.outcome == 'success'" in publish_block
    assert "steps.push_range_guard.outcome == 'success'" in publish_block
    assert 'weekly_pipeline.py' in publish_block and 'push' in publish_block
    assert '--partition weekly' in collect
    assert 'pull_year_parquets.py' not in source
    assert source.count('cancel-in-progress: false') == 1

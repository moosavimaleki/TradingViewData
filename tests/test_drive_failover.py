import configparser
import json
from pathlib import Path
import subprocess

import pytest
import yaml

from scripts.configure_drive_profiles import prepare
from scripts import weekly_pipeline as pipeline


ROOT='189HIU2eouf3Ftzil_0Nmm1fk1yAgs61B'


def config(name,token,root=''):
    return f'[{name}]\ntype = drive\ntoken = {token}\nroot_folder_id = {root}\n'


@pytest.fixture
def profiles(tmp_path,monkeypatch):
    monkeypatch.delenv('RCLONE_PROFILE_MANIFEST',raising=False)
    path=prepare(tmp_path/'credentials',work=config('gdrive_work','WORK_SECRET',ROOT),
                 fallback=config('gdrive','FALLBACK_SECRET','different-old-root'))
    monkeypatch.setenv('RCLONE_PROFILE_MANIFEST',str(path))
    return path


def test_profiles_preserve_separate_credentials_but_pin_one_folder_and_remote(profiles,capsys):
    manifest=json.loads(profiles.read_text())
    assert manifest['root_folder_id']==ROOT
    assert [i['label'] for i in manifest['profiles']]==['work','fallback']
    for item,token in zip(manifest['profiles'],['WORK_SECRET','FALLBACK_SECRET']):
        path=Path(item['config'])
        parser=configparser.ConfigParser(interpolation=None);parser.read(path)
        assert parser.sections()==['gdrive_work']
        assert parser['gdrive_work']['token']==token
        assert parser['gdrive_work']['root_folder_id']==ROOT
        assert path.stat().st_mode & 0o777==0o600
    assert profiles.parent.stat().st_mode & 0o777==0o700
    assert 'SECRET' not in profiles.read_text()+capsys.readouterr().out


def test_rate_limit_switches_once_and_persists_across_calls(profiles,monkeypatch,caplog):
    commands=[]
    def run(command,**kwargs):
        commands.append(command)
        if command[command.index('--config')+1].endswith('work.conf'):
            return subprocess.CompletedProcess(command,1,'','googleapi: Error 403: Quota exceeded for quota metric Queries, RATE_LIMIT_EXCEEDED')
        return subprocess.CompletedProcess(command,0,'{}' if command[1]=='lsjson' else 'READY.json\n','')
    monkeypatch.setattr(pipeline.subprocess,'run',run)
    assert pipeline.remote_metadata('gdrive_work:/weekly-v1/2026-50.zip')=={}
    assert pipeline.remote_metadata('gdrive_work:/weekly-v1/2026-49.zip')=={}
    labels=[Path(c[c.index('--config')+1]).name for c in commands]
    assert labels==['work.conf','fallback.conf','fallback.conf','fallback.conf']
    assert commands[1][1]=='lsf'  # Probe access before treating any fallback 404 as absent.
    assert all(c[c.index('--drive-root-folder-id')+1]==ROOT for c in commands)
    state=json.loads(Path(json.loads(profiles.read_text())['state_path']).read_text())
    assert state['active']=='fallback' and state['reason']=='rate-limit'
    assert 'work' in caplog.text and 'fallback' in caplog.text
    assert 'SECRET' not in caplog.text


@pytest.mark.parametrize('error',[
    'googleapi: Error 403: insufficientPermissions',
    'googleapi: Error 401: invalid credentials',
    'storageQuotaExceeded',
    'downloadQuotaExceeded',
    'immutable file modified',
    'directory not found',
    'i/o timeout',
    'googleapi: Error 500: backendError',
])
def test_non_rate_errors_never_switch_accounts(profiles,monkeypatch,error):
    commands=[]
    def run(command,**kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command,1,'',error)
    monkeypatch.setattr(pipeline.subprocess,'run',run)
    with pytest.raises(RuntimeError):
        pipeline.remote_metadata('gdrive_work:/weekly-v1/2026-50.zip',missing_ok=True)
    assert len(commands)==1


def test_two_limited_profiles_fail_without_loop_or_missing_dataset(profiles,monkeypatch):
    commands=[]
    def run(command,**kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command,3,'','googleapi: Error 429: Too Many Requests; directory not found')
    monkeypatch.setattr(pipeline.subprocess,'run',run)
    with pytest.raises(RuntimeError,match='fallback'):
        pipeline.remote_metadata('gdrive_work:/weekly-v1/2026-50.zip',missing_ok=True)
    assert len(commands)==2
    commands.clear()
    with pytest.raises(RuntimeError,match='fallback'):
        pipeline.remote_metadata('gdrive_work:/weekly-v1/2026-50.zip',missing_ok=True)
    assert len(commands)==1  # Primary is not retried again in this run.
    assert commands[0][commands[0].index('--config')+1].endswith('fallback.conf')


def test_inaccessible_fallback_root_is_not_an_absent_file(profiles,monkeypatch):
    commands=[]
    def run(command,**kwargs):
        commands.append(command)
        if len(commands)==1:
            return subprocess.CompletedProcess(command,1,'','rateLimitExceeded')
        return subprocess.CompletedProcess(command,3,'','directory not found')
    monkeypatch.setattr(pipeline.subprocess,'run',run)
    with pytest.raises(RuntimeError,match='fallback'):
        pipeline.remote_metadata('gdrive_work:/weekly-v1/READY.json',missing_ok=True)
    assert len(commands)==2


def test_429_without_fallback_is_not_treated_as_missing_dataset(tmp_path,monkeypatch):
    manifest=prepare(tmp_path/'one',work=config('gdrive_work','work'))
    monkeypatch.setenv('RCLONE_PROFILE_MANIFEST',str(manifest))
    monkeypatch.setattr(pipeline.subprocess,'run',lambda command,**kw:
        subprocess.CompletedProcess(command,3,'','googleapi: Error 429: Too Many Requests; directory not found'))
    with pytest.raises(RuntimeError):
        pipeline.remote_metadata('gdrive_work:/weekly-v1/READY.json',missing_ok=True)


def test_account_switch_during_upload_retains_same_object_checksums_and_receipt(profiles,monkeypatch,tmp_path):
    source=tmp_path/'raw.zip';source.write_bytes(b'complete immutable raw')
    copied=[False]
    commands=[]
    def run(command,**kwargs):
        commands.append(command)
        if command[1]=='copyto':
            assert '--immutable' in command and '--checksum' in command
            copied[0]=True
            if command[command.index('--config')+1].endswith('work.conf'):
                # The upload may have completed before its final response was rate limited.
                return subprocess.CompletedProcess(command,1,'','rateLimitExceeded')
        if command[1]=='lsjson':
            if not copied[0]:
                return subprocess.CompletedProcess(command,3,'','object not found')
            payload=json.dumps({'Size':source.stat().st_size,'Hashes':{'md5':pipeline.md5(source)}})
        else:
            payload='READY.json\n'
        return subprocess.CompletedProcess(command,0,payload,'')
    monkeypatch.setattr(pipeline.subprocess,'run',run)
    receipt=pipeline.upload(source,'gdrive_work:/raw-bundles/run.zip',immutable=True)
    assert receipt['md5']==pipeline.md5(source)
    assert receipt['drive_profile']=='fallback'
    assert receipt['remote']=='gdrive_work:/raw-bundles/run.zip'
    assert sum(c[1]=='copyto' for c in commands)==2


def test_unknown_remote_and_modified_folder_contract_fail_before_network(profiles,monkeypatch):
    monkeypatch.setattr(pipeline.subprocess,'run',lambda *a,**kw:pytest.fail('Unexpected network request'))
    with pytest.raises(ValueError):
        pipeline.remote_metadata('other:weekly-v1/READY.json')
    manifest=json.loads(profiles.read_text())
    p=Path(manifest['profiles'][1]['config'])
    p.write_text(p.read_text().replace(ROOT,'wrong-folder'))
    with pytest.raises(ValueError):
        pipeline.remote_metadata('gdrive_work:/weekly-v1/READY.json')


def test_work_only_configuration_and_ambiguous_or_malformed_fallback(tmp_path):
    manifest=prepare(tmp_path/'one',work=config('gdrive_work','work'))
    assert len(json.loads(manifest.read_text())['profiles'])==1
    with pytest.raises(ValueError,match='ambiguous'):
        prepare(tmp_path/'many',work=config('gdrive_work','work'),
                fallback=config('a','1')+config('b','2'))
    with pytest.raises(ValueError) as exc:
        prepare(tmp_path/'bad',work='VERY_PRIVATE_BROKEN_SECRET')
    assert 'VERY_PRIVATE_BROKEN_SECRET' not in str(exc.value)


def test_configure_CLI_exports_profile_paths_but_never_secret_values(tmp_path,monkeypatch):
    import os
    import sys
    output=tmp_path/'env'
    monkeypatch.delenv('RCLONE_PROFILE_MANIFEST',raising=False)
    result=subprocess.run([sys.executable,'scripts/configure_drive_profiles.py',
        '--directory',str(tmp_path/'credentials'),'--github-env',str(output)],
        capture_output=True,text=True,env={**os.environ,
        'RCLONE_WORK_CONF':config('gdrive_work','WORK_SECRET'),
        'RCLONE_CONF':config('gdrive','FALLBACK_SECRET')})
    assert result.returncode==0,result.stderr
    assert 'SECRET' not in result.stdout+result.stderr+output.read_text()
    saved=dict(line.split('=',1) for line in output.read_text().splitlines())
    assert saved['RCLONE_REMOTE_PATH']=='gdrive_work:'
    assert saved['RCLONE_ENABLED']=='1'
    assert Path(saved['RCLONE_CONFIG']).name=='work.conf'
    assert len(json.loads(Path(saved['RCLONE_PROFILE_MANIFEST']).read_text())['profiles'])==2


def test_both_publishing_workflows_install_both_secret_profiles():
    for name in ['tvdatafeed-collect.yml','weekly-to-annual.yml']:
        doc=yaml.safe_load((Path('.github/workflows')/name).read_text())
        jobs=doc['jobs']
        job=jobs['run'] if 'run' in jobs else jobs['compact']
        step=next(s for s in job['steps'] if 'configure_drive_profiles.py' in s.get('run',''))
        assert 'secrets.RCLONE_WORK_CONF' in str(step.get('env',{}))+str(job.get('env',{}))
        assert 'secrets.RCLONE_CONF' in str(step.get('env',{}))+str(job.get('env',{}))
        assert 'GITHUB_ENV' in step['run']

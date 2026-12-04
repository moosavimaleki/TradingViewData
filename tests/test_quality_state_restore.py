import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml


def restore_script(tmp_path):
    workflow = yaml.safe_load(Path('.github/workflows/tvdatafeed-collect.yml').read_text())
    step = next(s for s in workflow['jobs']['run']['steps'] if s.get('id')=='pull_quality_state')
    return step['run'].replace("${{ github.event.inputs.data_root || 'data' }}", str(tmp_path/'data'))


@pytest.mark.skipif(not shutil.which('rclone'), reason='rclone unavailable')
@pytest.mark.parametrize('existing', [False, True])
def test_optional_state_restore_with_local_rclone(tmp_path, existing):
    remote = tmp_path / 'drive'
    if existing:
        state = remote/'range_quality_state'/'BROKER'/'latest.parquet'
        state.parent.mkdir(parents=True)
        state.write_bytes(b'previous state')
    result = subprocess.run(['bash','-c',restore_script(tmp_path)], env={**os.environ,
        'RCLONE_REMOTE_PATH':str(remote),'RCLONE_CONFIG':'/dev/null'},capture_output=True,text=True)
    assert result.returncode == 0, result.stderr
    target = tmp_path/'data'/'range_quality_state'/'BROKER'/'latest.parquet'
    if existing:
        assert target.read_bytes() == b'previous state'
    else:
        assert 'fresh observation history' in result.stdout
        assert 'ERROR' not in result.stdout + result.stderr


def test_restore_does_not_hide_network_or_permission_error(tmp_path):
    binary = tmp_path/'bin'/'rclone'
    binary.parent.mkdir()
    binary.write_text('#!/bin/sh\necho "permission denied" >&2\nexit 5\n')
    binary.chmod(0o755)
    result = subprocess.run(['bash','-c',restore_script(tmp_path)], env={**os.environ,
        'PATH':str(binary.parent)+os.pathsep+os.environ['PATH'], 'RCLONE_REMOTE_PATH':'drive:test'},
        capture_output=True,text=True)
    assert result.returncode == 5
    assert 'permission denied' in result.stderr

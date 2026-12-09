from argparse import Namespace
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml
from collector.pipeline.weekly import pack_bundle
from scripts import weekly_pipeline as pipeline


@pytest.mark.skipif(not shutil.which('rclone'), reason='rclone unavailable')
@pytest.mark.parametrize('existing', [False, True])
def test_optional_state_restore_is_in_verified_week_bundle(tmp_path, existing, monkeypatch):
    monkeypatch.setattr(pipeline,'RATE_FLAGS',[])
    remote = tmp_path / 'drive'
    if existing:
        source=tmp_path/'source'
        state = source/'range_quality_state'/'BROKER'/'latest.parquet'
        state.parent.mkdir(parents=True)
        state.write_bytes(b'previous state')
        pack_bundle(source,[state],remote/'weekly-v1/2026-49.zip',kind='weekly:2026-49')
    pipeline.pull(Namespace(date='2026-12-09',data_root=tmp_path/'data',remote=str(remote),receipt=tmp_path/'pull.json',allow_empty_bootstrap=True))
    target = tmp_path/'data'/'range_quality_state'/'BROKER'/'latest.parquet'
    if existing:
        assert target.read_bytes() == b'previous state'
    else:
        assert not target.exists()


def test_restore_never_treats_permission_or_quota_as_empty_dataset(monkeypatch):
    for code,text in [(3,'403 quota exceeded'),(5,'permission denied'),(4,'401 unauthorized')]:
        monkeypatch.setattr(pipeline.subprocess,'run',lambda *a, **k: subprocess.CompletedProcess(a,code,'',text))
        with pytest.raises(RuntimeError):
            pipeline.remote_metadata('drive:test',missing_ok=True)

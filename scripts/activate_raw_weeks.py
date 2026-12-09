#!/usr/bin/env python3
"""One-time cutover: publish verified recovered week bundles; activate LAST."""
import argparse
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from collector.pipeline.weekly import assemble_weeks, atomic_json, sha256, read_week, open_week, save_week
from scripts.weekly_pipeline import pack_week, upload, remote_metadata


def activate(data_root, remote, *, stage_only=False, activate_only=False, prepare_only=False):
    remote=remote.rstrip('/')+'/weekly-v1'
    if activate_only:
        ready=json.loads((data_root/'READY.json').read_text())
        published=json.loads((data_root/'annual/publication_receipts.json').read_text())
        quarantine=json.loads((data_root/'annual/legacy_quarantine_complete.json').read_text())
        if not published or not quarantine.get('complete'):
            raise ValueError('Annual publication and legacy quarantine must finish before activation')
        for item in ready['bundles']:
            info=remote_metadata(item['remote'])
            if info['Hashes']['md5'] != item['md5'] or info['Size'] != item['bytes']:
                raise ValueError('Staged weekly bundle changed; activation refused')
        for item in published:
            if 'remote' in item:
                info=remote_metadata(item['remote'])
                if info['Hashes']['md5'] != item['md5']:
                    raise ValueError('Published annual changed before activation')
        upload(data_root/'READY.json',remote+'/READY.json',immutable=True)
        return
    recovery=json.loads((data_root/'replay_manifest.json').read_text())
    if not recovery['raw_only'] or recovery['completed_runs'] != recovery['total_runs']:
        raise ValueError('Raw replay must complete before activation')
    raw_run=recovery.get('last_completed_run')
    stamp=(datetime.strptime(raw_run.split('-')[0], '%Y%m%dT%H%M%S%fZ').replace(tzinfo=timezone.utc).isoformat()
           if raw_run else '1970-01-01T00:00:00+00:00')
    paths=list((data_root/'weekly').glob('*/*/*/????-??.parquet'))
    if not paths:
        raise ValueError('No verified range recovery output')
    # Validate ALL parent chains before publishing even the first bundle.
    for folder in sorted({p.parent for p in paths}):
        assembled=assemble_weeks(folder.glob('????-??.parquet'))
        if not assembled.faraz.eq(0).all():
            raise ValueError('Legacy/Faraz rows in a raw-only recovery')
    # A quiet market may have no observation in the last global week. The
    # transport still needs its predecessor context when it trades again.
    # Rebase skipped parent links using only already-assembled snapshot data.
    keys=sorted({p.stem for p in paths})
    normalized=data_root/'activation-tree'
    import shutil
    if normalized.exists():
        shutil.rmtree(normalized)
    for folder in sorted({p.parent for p in paths}):
        original={p.stem: read_week(p)[0] for p in folder.glob('????-??.parquet')}
        rel=folder.relative_to(data_root/'weekly')
        first=min(original)
        for key in keys:
            if key<first:
                continue
            path,seed,metadata=open_week(normalized/'weekly'/rel,key,is_range=True)
            if key in original:
                incoming=original[key]
                if metadata['parent']:
                    # Authoritative full history up to this week's snapshot.
                    assembled=assemble_weeks([p for p in folder.glob('????-??.parquet') if p.stem<=key])
                    previous=list((normalized/'weekly'/rel).glob('????-??.parquet'))
                    old=assemble_weeks(previous)
                    prefix_rows=len(old)-len(seed)
                    if not assembled.iloc[:prefix_rows].reset_index(drop=True).equals(old.iloc[:prefix_rows].reset_index(drop=True)):
                        raise ValueError('Cannot rebase a recovered weekly prefix without losing observations')
                    incoming=assembled.iloc[prefix_rows:].reset_index(drop=True)
                save_week(path,incoming,metadata,updated_utc=stamp)
            else:
                save_week(path,seed,metadata,updated_utc=stamp)
    paths=list((normalized/'weekly').glob('*/*/*/????-??.parquet'))
    identity=sha256(data_root/'replay_manifest.json')
    if not prepare_only and remote_metadata(remote+'/READY.json',missing_ok=True) is not None:
        raise ValueError('Weekly storage already active; never overwrite a live generation with offline recovery')
    receipts=[]
    for key in sorted({p.stem for p in paths}):
        catalog=data_root/'weekly_sources'/f'{key}.json'
        records=[r for r in recovery['records'] if r['week']==key]
        atomic_json(catalog, {'version': 1, 'uploads': [], 'recovery': 'normal-raw-only', 'replay_sha256': identity, 'records': records})
        target=data_root/'transport'/f'{key}.zip'
        # Source catalog is included with every week for recovery provenance.
        shutil.copytree(data_root/'weekly_sources',normalized/'weekly_sources',dirs_exist_ok=True)
        pack_week(normalized,key,target)
        if prepare_only:
            from collector.pipeline.weekly import unpack_bundle
            import tempfile
            with tempfile.TemporaryDirectory() as temporary:
                unpack_bundle(target,Path(temporary),kind=f'weekly:{key}')
            receipts.append({'file':str(target),'sha256':sha256(target),'bytes':target.stat().st_size})
            continue
        receipt=upload(target,f'{remote}/{key}.zip',immutable=True)
        receipts.append(receipt)
        atomic_json(data_root/'activation_receipts.json',receipts)
    ready={'version':1,'range_source':'normal-raw-only','replay_sha256':identity,
           'weeks':sorted({p.stem for p in paths}), 'bundles':receipts}
    if prepare_only:
        atomic_json(data_root/'prepared_manifest.json',ready)
        return
    marker=data_root/'READY.json'
    atomic_json(marker,ready)
    if not stage_only:
        raise ValueError('Stage bundles, publish/quarantine annuals, then activate; no implicit early cutover')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root',type=Path,required=True)
    p.add_argument('--remote',required=True)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--stage-only',action='store_true')
    mode.add_argument('--activate-only',action='store_true')
    mode.add_argument('--prepare-only',action='store_true')
    args=p.parse_args()
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    activate(args.data_root,args.remote,stage_only=args.stage_only,activate_only=args.activate_only,prepare_only=args.prepare_only)

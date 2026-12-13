#!/usr/bin/env python3
"""Bounded Drive transfers, weekly snapshot transport and Sunday annual assembly."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.configure_drive_profiles import ROOT_FOLDER_ID, REMOTE
from collector.pipeline.config import load_jobs, normalize_timeframe, resolve_symbol_exchange, is_range_timeframe
from collector.pipeline.normalize import normalize_frame
from collector.pipeline.raw_archive import verify_archive
from collector.pipeline.storage import _write_parquet_atomic
from collector.pipeline.weekly import (week_key, week_start, previous_week, read_week, manifest_path,
    pack_bundle, unpack_bundle, assemble_weeks, sha256, atomic_json)

logger = logging.getLogger(__name__)
RATE_FLAGS = ['--tpslimit', '2', '--tpslimit-burst', '1', '--transfers', '1', '--checkers', '2',
              '--drive-pacer-min-sleep', '1s', '--retries', '8', '--retries-sleep', '30s',
              '--low-level-retries', '10', '--timeout', '120s', '--contimeout', '30s']


def drive_profiles():
    path=os.getenv('RCLONE_PROFILE_MANIFEST')
    if not path:
        return None
    manifest=json.loads(Path(path).read_text())
    if (manifest.get('version')!=1 or manifest.get('remote')!=REMOTE or
            manifest.get('root_folder_id')!=ROOT_FOLDER_ID or
            [p['label'] for p in manifest['profiles']] not in (['work'],['work','fallback'])):
        raise ValueError('Invalid Drive failover profile contract')
    import configparser
    for item in manifest['profiles']:
        parser=configparser.ConfigParser(interpolation=None)
        try:
            parser.read(item['config'])
        except configparser.Error:
            raise ValueError('Malformed Drive profile; credential contents suppressed') from None
        if (parser.sections()!=[REMOTE] or parser[REMOTE].get('type')!='drive' or
                parser[REMOTE].get('root_folder_id')!=ROOT_FOLDER_ID):
            raise ValueError('Drive profiles must point to the same canonical folder')
    manifest['state']=json.loads(Path(manifest['state_path']).read_text())
    if manifest['state']['active'] not in {p['label'] for p in manifest['profiles']}:
        raise ValueError('Invalid active Drive profile')
    return manifest


def active_drive_profile():
    manifest=drive_profiles()
    return manifest['state']['active'] if manifest else None


def rate_limited(output):
    text=output.lower()
    # Storage-full and file-specific download quotas are not account failover.
    if any(word in text for word in ('storagequotaexceeded','downloadquotaexceeded','insufficientpermissions','invalid_grant')):
        return False
    return any(word in text for word in ('ratelimitexceeded','rate_limit_exceeded',
        'quota exceeded for quota metric','rate limit exceeded','error 429','429 too many requests'))


def rclone(*arguments, missing_ok=False):
    arguments=list(map(str,arguments))
    manifest=drive_profiles()
    profiles=manifest['profiles'] if manifest else [{'label':'default'}]
    selected=next((i for i,p in enumerate(profiles) if manifest and p['label']==manifest['state']['active']),0)
    if manifest:
        remotes=[a for a in arguments if re.match(r'^[A-Za-z0-9_.-]+:',a)]
        if not remotes or any(not a.startswith(REMOTE+':') for a in remotes):
            raise ValueError('Failover only supports the canonical gdrive_work remote')
        if '--config' in arguments or '--drive-root-folder-id' in arguments:
            raise ValueError('Cannot override the failover folder/profile contract')
    def invoke(args,profile):
        options=(['--config',profile['config'],'--drive-root-folder-id',ROOT_FOLDER_ID] if manifest else [])
        logger.info('Drive operation=%s target=%s profile=%s rate=2/sec',args[0],args[1],profile['label'])
        return subprocess.run(['rclone',*args,*RATE_FLAGS,*options],capture_output=True,text=True)
    def verify_fallback(profile):
        # A missing destination object is meaningful only if this account can
        # actually list the canonical root; an inaccessible root is NOT empty.
        result=invoke(['lsf',REMOTE+':','--files-only','--max-depth','1'],profile)
        if result.returncode:
            raise RuntimeError(f'Drive fallback root-access check failed: {(result.stdout+result.stderr)[-1800:]}')
        atomic_json(manifest['state_path'],{**manifest['state'],'access_verified':True})
    if manifest and selected and not manifest['state'].get('access_verified'):
        verify_fallback(profiles[selected])
    result=invoke(arguments,profiles[selected])
    if result.returncode and rate_limited(result.stdout+result.stderr) and selected+1<len(profiles):
        previous=profiles[selected]['label']
        selected+=1
        manifest['state']={'active':profiles[selected]['label'],'reason':'rate-limit',
                           'access_verified':False,'switched_at_utc':datetime.now(timezone.utc).isoformat()}
        atomic_json(manifest['state_path'],manifest['state'])
        logger.warning('Drive rate-limit retries exhausted: switching profile=%s -> %s for the rest of this run; same folder',
                       previous,profiles[selected]['label'])
        verify_fallback(profiles[selected])
        result=invoke(arguments,profiles[selected])
    if result.returncode:
        output = result.stdout + result.stderr
        # A quota/auth failure is never interpreted as an absent dataset.
        quota = rate_limited(output) or any(word in output.lower() for word in ('quota', 'ratelimit', '403', '401', 'permission'))
        if missing_ok and result.returncode in (3, 4) and not quota and 'not found' in output.lower():
            return None
        raise RuntimeError(f'Drive {arguments[0]} failed profile={profiles[selected]["label"]} rc={result.returncode}: {output[-1800:]}')
    return result.stdout


def remote_metadata(remote, *, missing_ok=False):
    output = rclone('lsjson', remote, '--stat', '--hash', missing_ok=missing_ok)
    return json.loads(output) if output is not None else None


def md5(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'md5').hexdigest()


def download(remote, local, *, missing_ok=False):
    local = Path(local)
    local.parent.mkdir(parents=True, exist_ok=True)
    temporary = local.with_suffix(local.suffix+'.download')
    info = remote_metadata(remote, missing_ok=missing_ok)
    if info is None:
        return None
    rclone('copyto', remote, temporary, '--checksum')
    if temporary.stat().st_size != info['Size'] or md5(temporary) != info['Hashes']['md5']:
        raise ValueError('Drive download does not match frozen metadata')
    os.replace(temporary, local)
    return info


def upload(local, remote, *, immutable=False, expected_md5=None):
    before = remote_metadata(remote, missing_ok=True)
    if expected_md5 is not None and (before or {}).get('Hashes', {}).get('md5') != expected_md5:
        raise ValueError('Remote changed since pull; refusing a lost update')
    rclone('copyto', local, remote, '--checksum', *(['--immutable'] if immutable else []))
    after = remote_metadata(remote)
    if after['Size'] != Path(local).stat().st_size or after['Hashes']['md5'] != md5(local):
        raise ValueError('Drive upload verification failed')
    receipt={'remote': remote, 'sha256': sha256(local), 'md5': after['Hashes']['md5'], 'bytes': after['Size']}
    profile=active_drive_profile()
    if profile:
        receipt['drive_profile']=profile
    return receipt


def market_folders(config):
    for job in load_jobs(Path(config)):
        if job.source not in ('tradingview', 'tv'):
            continue
        symbol, broker = resolve_symbol_exchange(job)
        yield Path(broker)/normalize_timeframe(job.timeframe)/symbol


def pull(args):
    key = week_key(args.date)
    cache = args.data_root/'transport'
    remote = args.remote.rstrip('/') + '/weekly-v1'
    if not getattr(args, 'allow_empty_bootstrap', False):
        marker = cache/'READY.json'
        if download(f'{remote}/READY.json', marker, missing_ok=True) is None:
            raise ValueError('Weekly storage is not activated: finish verified raw recovery before switching live jobs')
        ready = json.loads(marker.read_text())
        if ready.get('version') != 1 or ready.get('range_source') != getattr(args, 'expected_source', 'normal-raw-only'):
            raise ValueError('Invalid weekly activation contract')
    current = cache/f'{key}.zip'
    current_info = download(f'{remote}/{key}.zip', current, missing_ok=True)
    # One shallow listing of <= one bundle per week, never annual parquet trees.
    listing = rclone('lsf', remote, '--files-only', '--max-depth', '1', missing_ok=True) or ''
    prior = sorted(name for name in listing.splitlines() if re.fullmatch(r'\d{4}-\d{2}\.zip', name)
                   and week_start(name[:-4]) < week_start(key))
    if prior:
        name = prior[-1]
        previous = cache/name
        download(f'{remote}/{name}', previous)
        unpack_bundle(previous, args.data_root, kind=f'weekly:{name[:-4]}')
    if current_info:
        unpack_bundle(current, args.data_root, kind=f'weekly:{key}')
    expected_source = getattr(args, 'expected_source', None)
    if expected_source == 'server-phantom-paired-normal-v1':
        for path in (args.data_root/'weekly').glob('*/*/*/*.parquet'):
            if read_week(path)[1].get('recovery_source') != expected_source:
                raise ValueError('Phantom pull contains a non-phantom weekly snapshot')
    # Carry every market forward, including time jobs omitted by a minor run.
    # Otherwise a missed major run could sever that market's parent lineage.
    from collector.pipeline.weekly import open_week, save_week
    for folder in (args.data_root/'weekly').glob('*/*/*'):
        path, frame, metadata = open_week(folder, key, is_range=is_range_timeframe(folder.parts[-2]))
        if not path.exists() and metadata['parent']:
            if expected_source:
                metadata['recovery_source'] = expected_source
            save_week(path, frame, metadata)
    report = {'status': 'ok', 'run_week': key, 'run_year': pd.Timestamp(args.date).year,
              'current_md5': current_info['Hashes']['md5'] if current_info else None,
              'previous_week_bundle': prior[-1] if prior else None,
              'pulled_count': int(bool(current_info))+int(bool(prior)),
              'bootstrap': not current_info and not prior,
              'annual_files_downloaded': 0}
    atomic_json(args.receipt, report)
    print(json.dumps(report, indent=2))


def pack_week(data_root, key, destination):
    files = list((data_root/'weekly').glob(f'*/*/*/{key}.parquet'))
    if not files:
        raise ValueError('No verified weekly outputs to publish')
    members = []
    for path in files:
        read_week(path)
        members.extend([path, manifest_path(path)])
    members.extend((data_root/'range_quality_state').rglob('*.parquet'))
    catalog = data_root/'weekly_sources'/f'{key}.json'
    if catalog.exists():
        members.append(catalog)
    pack_bundle(data_root, members, destination, kind=f'weekly:{key}')


def push(args):
    if getattr(args, 'expected_source', None) == 'server-phantom-paired-normal-v1':
        for path in (args.data_root/'weekly').glob('*/*/*/*.parquet'):
            _, info = read_week(path)
            if info.get('recovery_source') != args.expected_source:
                raise ValueError('Refusing to publish non-phantom history in phantom namespace')
    # Receipts are generated only after successful hash-verified immutable uploads.
    for receipt in (args.raw_receipt, args.evidence_receipt):
        value = json.loads(receipt.read_text())
        if not value.get('sha256') or not value.get('remote'):
            raise ValueError('Missing verified recovery/evidence receipt')
    key = week_key(args.date)
    catalog = args.data_root/'weekly_sources'/f'{key}.json'
    catalog_data = json.loads(catalog.read_text()) if catalog.exists() else {'version': 1, 'uploads': []}
    sources = catalog_data.setdefault('uploads', [])
    source = {'raw': json.loads(args.raw_receipt.read_text()),
              'evidence': json.loads(args.evidence_receipt.read_text())}
    if source not in sources:
        sources.append(source)
    atomic_json(catalog, catalog_data)
    output = args.data_root/'transport'/f'publish-{key}.zip'
    pack_week(args.data_root, key, output)
    prior = json.loads(args.pull_receipt.read_text())
    if prior['run_week'] != key:
        raise ValueError('Run crossed a week boundary; use pinned UTC run date')
    remote = args.remote.rstrip('/') + f'/weekly-v1/{key}.zip'
    # For first publication, also reject an unexpected concurrent creator.
    before = remote_metadata(remote, missing_ok=True)
    if (before or {}).get('Hashes', {}).get('md5') != prior['current_md5']:
        if before and before['Hashes']['md5'] == md5(output):
            atomic_json(args.receipt, {'remote': remote, 'sha256': sha256(output),
                                      'md5': before['Hashes']['md5'], 'bytes': before['Size']})
            return  # Idempotent retry after upload succeeded but receipt was lost.
        raise ValueError('Concurrent weekly publisher detected')
    receipt = upload(output, remote, expected_md5=prior['current_md5'])
    atomic_json(args.receipt, receipt)


def ship(args):
    files = []
    if args.kind == 'raw':
        for manifest in (args.data_root/'raw').rglob('manifest.json'):
            verify_archive(manifest.parent)
            files.extend([manifest, manifest.parent/'data.parquet'])
    else:
        for folder in ('range_guard', 'range_quality'):
            files.extend(p for p in (args.data_root/folder).rglob('*') if p.is_file())
        reports = args.data_root/'reports'
        reports.mkdir(exist_ok=True)
        for name in ('tvdatafeed_summary.json', 'phantom_raw_summary.json', 'range_source_summary.json', 'range_source_report.md'):
            source = Path(name)
            if source.is_file():
                import shutil
                shutil.copyfile(source, reports/name)
                files.append(reports/name)
    output = args.data_root/'transport'/f'{args.kind}-{args.run_id}.zip'
    pack_bundle(args.data_root, files, output, kind=args.kind)
    # Full read-back/manifest verification happens before any price publication.
    import tempfile
    with tempfile.TemporaryDirectory() as temporary:
        unpack_bundle(output, Path(temporary), kind=args.kind)
    remote = args.remote.rstrip('/') + f'/{args.kind}-bundles/{args.date[:10]}/{args.run_id}.zip'
    receipt = upload(output, remote, immutable=True)
    atomic_json(args.receipt, receipt)


def rollup(data_root, output, *, closed_before=None, existing=None):
    """Annual years are UTC calendar years, not the ISO year in week filenames."""
    reports = []
    for folder in sorted((data_root/'weekly').glob('*/*/*')):
        paths = sorted(folder.glob('????-??.parquet'))
        if closed_before:
            paths = [p for p in paths if week_start(p.stem) < week_start(closed_before)]
        if not paths:
            continue
        frame = assemble_weeks(paths)
        relative = folder.relative_to(data_root/'weekly')
        is_range = is_range_timeframe(relative.parts[1])
        years = pd.to_datetime(frame.ts, unit='s', utc=True).dt.year
        for year in sorted(years.unique()):
            part = frame.loc[years == year].reset_index(drop=True)
            target = output/'tradingview'/relative/f'{year}.parquet'
            # Time-bar history remains useful. Range legacy is NEVER an input.
            base = existing/'tradingview'/relative/f'{year}.parquet' if existing else None
            if not is_range and base and base.exists():
                old = normalize_frame(pd.read_parquet(base), drop_latest_candle=False)
                if not pd.to_datetime(old.ts, unit='s', utc=True).dt.year.eq(year).all():
                    raise ValueError('Legacy time annual has misfiled years; repair before compaction')
                part = normalize_frame(pd.concat([old, part], ignore_index=True), drop_latest_candle=False)
            _write_parquet_atomic(target, part)
            record = {'file': str(target.relative_to(output)), 'rows': len(part), 'sha256': sha256(target),
                      'is_range': is_range, 'input_weeks': [p.stem for p in paths],
                      'first_utc': str(pd.Timestamp(part.ts.iloc[0], unit='s', tz='UTC')),
                      'last_utc': str(pd.Timestamp(part.ts.iloc[-1], unit='s', tz='UTC')),
                      'segments': int(part.range_segment.nunique()) if is_range else None}
            reports.append(record)
            logger.info('Annual output=%s rows=%s segments=%s', record['file'], len(part), record['segments'])
    atomic_json(output/'annual_manifest.json', {'version': 1, 'closed_before': closed_before, 'files': reports})
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--remote', default='gdrive:market-data')
    parser.add_argument('--representation', choices=('normal','phantom'), default='normal')
    parser.add_argument('--data-root', type=Path, default=Path('data'))
    parser.add_argument('--date', default=os.getenv('RUN_DATE_UTC') or datetime.now(timezone.utc).isoformat())
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('pull')
    p.add_argument('--receipt', type=Path, default=Path('tvdatafeed_pull.json'))
    p.add_argument('--allow-empty-bootstrap', action='store_true', help='Explicit new-dataset initialization only; not used by production')
    p = sub.add_parser('push')
    p.add_argument('--pull-receipt', type=Path, default=Path('tvdatafeed_pull.json'))
    p.add_argument('--raw-receipt', type=Path, default=Path('raw_drive_receipt.json'))
    p.add_argument('--evidence-receipt', type=Path, default=Path('evidence_drive_receipt.json'))
    p.add_argument('--receipt', type=Path, default=Path('weekly_drive_receipt.json'))
    p = sub.add_parser('ship')
    p.add_argument('--kind', choices=('raw','evidence'), required=True)
    p.add_argument('--run-id', required=True)
    p.add_argument('--receipt', type=Path, required=True)
    p = sub.add_parser('rollup')
    p.add_argument('--output', type=Path, default=Path('annual-output'))
    p.add_argument('--existing', type=Path)
    p.add_argument('--include-current', action='store_true')
    args = parser.parse_args()
    if args.representation == 'phantom':
        args.remote = args.remote.rstrip('/')+'/phantom'
        args.expected_source = 'server-phantom-paired-normal-v1'
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    if args.command == 'pull':
        pull(args)
    elif args.command == 'push':
        push(args)
    elif args.command == 'ship':
        ship(args)
    else:
        rollup(args.data_root, args.output, closed_before=None if args.include_current else week_key(args.date), existing=args.existing)


if __name__ == '__main__':
    main()

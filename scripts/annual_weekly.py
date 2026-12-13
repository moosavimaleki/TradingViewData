#!/usr/bin/env python3
"""Slow Sunday-only compaction and backup-first annual publication."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from collector.pipeline.normalize import normalize_frame
from collector.pipeline.storage import _write_parquet_atomic
from collector.pipeline.weekly import week_key, week_start, unpack_bundle, sha256, atomic_json
from scripts.weekly_pipeline import rclone, remote_metadata, download, upload, rollup, market_folders


def compact(args):
    remote = args.remote.rstrip('/') + '/weekly-v1'
    key = week_key(args.date)
    marker=args.data_root/'transport/READY.json'
    download(remote+'/READY.json',marker)
    if json.loads(marker.read_text()).get('range_source') != getattr(args, 'expected_source', 'normal-raw-only'):
        raise ValueError('Annual compaction requires an activated raw-only weekly tree')
    listing = rclone('lsf', remote, '--files-only', '--max-depth', '1')
    names = sorted(name for name in listing.splitlines() if re.fullmatch(r'\d{4}-\d{2}\.zip', name)
                   and (args.include_current or week_start(name[:-4]) < week_start(key)))
    if not names:
        raise ValueError('No closed weekly bundles; refusing an empty annual rebuild')
    for index, name in enumerate(names, 1):
        path = args.data_root/'transport'/name
        download(f'{remote}/{name}', path)
        unpack_bundle(path, args.data_root, kind=f'weekly:{name[:-4]}')
        logging.info('Compaction downloaded week=%s %s/%s', name, index, len(names))
    rollup(args.data_root, args.output, closed_before=None if args.include_current else key)


def backup_range(remote):
    """Server-side copy, verified before replacement. Never overwrite a backup."""
    before = remote_metadata(remote, missing_ok=True)
    if before is None:
        return None
    backup = remote + '.backup'
    saved = remote_metadata(backup, missing_ok=True)
    receipt_name = backup+'.receipt.json'
    receipt = remote_metadata(receipt_name, missing_ok=True)
    if saved is not None:
        if receipt is None and saved['Hashes']['md5'] != before['Hashes']['md5']:
            raise ValueError('Existing backup has no verified provenance; refusing to replace the annual')
        if receipt is not None:
            import tempfile
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/'receipt.json'
                download(receipt_name, path)
                record = json.loads(path.read_text())
                if saved['Hashes']['md5'] != record['original_md5'] or saved['Size'] != record['original_bytes']:
                    raise ValueError('The immutable legacy backup has changed')
            return before
    else:
        rclone('copyto', remote, backup, '--immutable', '--checksum')
        saved = remote_metadata(backup)
    if saved['Hashes']['md5'] != before['Hashes']['md5'] or saved['Size'] != before['Size']:
        raise ValueError('Legacy backup verification failed')
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/'receipt.json'
        atomic_json(path, {'original_md5': before['Hashes']['md5'], 'original_bytes': before['Size'],
                           'original_remote': remote, 'backup_remote': backup})
        upload(path, receipt_name, immutable=True)
    return before


def preserve_misfiled_time_years(old, current_year, remote, data_root):
    """Publish misplaced time buckets to their own years BEFORE trimming source."""
    years=pd.to_datetime(old.ts,unit='s',utc=True).dt.year
    for year in sorted(set(years)-{current_year}):
        spill=old.loc[years==year].reset_index(drop=True)
        destination=remote.rsplit('/',1)[0]+f'/{year}.parquet'
        before=remote_metadata(destination,missing_ok=True)
        local=data_root/'annual-spill'/hashlib.sha256(destination.encode()).hexdigest()/f'{year}.parquet'
        if before:
            download(destination,local)
            existing=normalize_frame(pd.read_parquet(local),drop_latest_candle=False)
            if not pd.to_datetime(existing.ts,unit='s',utc=True).dt.year.eq(year).all():
                raise ValueError('The destination time year also needs repair; refusing recursive guessing')
            # Existing correctly partitioned buckets take priority on conflict.
            spill=normalize_frame(pd.concat([spill,existing],ignore_index=True),drop_latest_candle=False)
        _write_parquet_atomic(local,spill)
        receipt=upload(local,destination,expected_md5=before['Hashes']['md5'] if before else None)
        atomic_json(local.with_suffix('.receipt.json'),receipt)
        logging.info('Preserved misplaced time rows into UTC year=%s remote=%s rows=%s',year,destination,len(spill))
    return old.loc[years==current_year].reset_index(drop=True)


def publish(args):
    manifest_path = args.output/'annual_manifest.json'
    manifest = json.loads(manifest_path.read_text())
    if not manifest['files']:
        raise ValueError('Refusing to publish an empty annual manifest')
    if any(item['is_range'] for item in manifest['files']) and not args.confirm_raw_only:
        raise ValueError('Range replacement requires explicit --confirm-raw-only')
    # Validate the ENTIRE local candidate set before touching any remote file.
    for item in manifest['files']:
        path = args.output/item['file']
        if sha256(path) != item['sha256']:
            raise ValueError('Annual candidate checksum mismatch')
        frame = pd.read_parquet(path)
        year = int(path.stem)
        if len(frame) != item['rows'] or not pd.to_datetime(frame.ts, unit='s', utc=True).dt.year.eq(year).all():
            raise ValueError('Annual row count or UTC calendar year mismatch')
        if item['is_range'] and ('range_segment' not in frame or frame.range_segment.isna().any()):
            raise ValueError('Refusing a legacy/mixed range candidate without continuity metadata')
    receipts = []
    for item in manifest['files']:
        local = args.output/item['file']
        remote = args.remote.rstrip('/') + '/data/' + item['file']
        before = remote_metadata(remote, missing_ok=True)
        if item['is_range']:
            if not args.confirm_raw_only:
                raise ValueError('Range replacement requires explicit --confirm-raw-only')
            sidecar = remote+'.manifest.json'
            native = remote_metadata(sidecar, missing_ok=True)
            if native:
                path = args.data_root/'annual-base'/item['file']
                marker = path.with_suffix('.manifest.json')
                download(sidecar, marker)
                known = json.loads(marker.read_text())
                candidate_last = pd.read_parquet(local, columns=['ts']).ts.iloc[-1]
                if not before or known['md5'] != before['Hashes']['md5']:
                    from scripts.weekly_pipeline import md5
                    if not before or before['Hashes']['md5'] != md5(local) or candidate_last < known['last_ts']:
                        raise ValueError('Annual data/manifest pair is incomplete or changed')
                    logging.warning('Resuming verified annual upload whose sidecar was interrupted: %s', remote)
                if candidate_last < known['last_ts']:
                    logging.warning('Preserving newer annual tail; closed-week compaction is behind: %s', remote)
                    item['publication_decision'] = 'preserve-newer-annual'
                    receipts.append({'file': item['file'], 'decision': 'preserve-newer-annual'})
                    atomic_json(args.output/'publication_receipts.json', receipts)
                    continue
            backup_range(remote)
        elif before:
            # Time-bar bucket identity is valid; retain all existing years' data.
            base = args.data_root/'annual-base'/item['file']
            download(remote, base)
            old = normalize_frame(pd.read_parquet(base), drop_latest_candle=False)
            if not pd.to_datetime(old.ts, unit='s', utc=True).dt.year.eq(int(local.stem)).all():
                old=preserve_misfiled_time_years(old,int(local.stem),remote,args.data_root)
            merged = normalize_frame(pd.concat([old, pd.read_parquet(local)], ignore_index=True), drop_latest_candle=False)
            _write_parquet_atomic(local, merged)
            item.update(rows=len(merged), sha256=sha256(local))
            atomic_json(manifest_path, manifest)
        now = remote_metadata(remote, missing_ok=True)
        if (now or {}).get('Hashes', {}).get('md5') != (before or {}).get('Hashes', {}).get('md5'):
            raise ValueError('Annual changed during backup; refusing concurrent overwrite')
        receipt = upload(local, remote, expected_md5=before['Hashes']['md5'] if before else None)
        if item['is_range']:
            marker = args.output/(item['file']+'.manifest.json')
            data = pd.read_parquet(local, columns=['ts'])
            atomic_json(marker, {**item, 'raw_only': True, 'md5': receipt['md5'], 'last_ts': float(data.ts.iloc[-1])})
            upload(marker, remote+'.manifest.json')
        receipts.append({**item, **receipt})
        atomic_json(args.output/'publication_receipts.json', receipts)
    atomic_json(manifest_path, manifest)
    upload(manifest_path, args.remote.rstrip('/')+'/annual-manifests/'+args.run_id+'.json', immutable=True)


def quarantine(args):
    """Explicit one-time retirement of known-bad legacy ranges, even if raw is absent."""
    receipts=[]
    for market in sorted(set(market_folders(args.config))):
        if not market.parts[1].upper().endswith('R'):
            continue
        remote=args.remote.rstrip('/')+'/data/tradingview/'+market.as_posix()+f'/{args.year}.parquet'
        before=remote_metadata(remote,missing_ok=True)
        if before is None:
            continue
        if remote_metadata(remote+'.manifest.json',missing_ok=True) is not None:
            continue
        backup_range(remote)
        again=remote_metadata(remote)
        if again['Hashes']['md5'] != before['Hashes']['md5']:
            raise ValueError('Legacy range changed during quarantine')
        # A verified immutable backup exists. Removing the old name completes
        # the user-requested rename; no bytes are discarded.
        rclone('deletefile',remote)
        receipts.append({'original':remote,'backup':remote+'.backup','md5':before['Hashes']['md5']})
        atomic_json(args.output/'legacy_quarantine_receipts.json',receipts)
    atomic_json(args.output/'legacy_quarantine_complete.json', {'complete': True, 'year': args.year, 'renamed': receipts})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--remote', required=True)
    p.add_argument('--representation', choices=('normal','phantom'), default='normal')
    p.add_argument('--data-root', type=Path, default=Path('data'))
    p.add_argument('--output', type=Path, default=Path('annual-output'))
    p.add_argument('--date', default=datetime.now(timezone.utc).isoformat())
    p.add_argument('--run-id', default=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    sub=p.add_subparsers(dest='command',required=True)
    compact_parser=sub.add_parser('compact')
    compact_parser.add_argument('--include-current', action='store_true')
    publish_parser=sub.add_parser('publish')
    publish_parser.add_argument('--confirm-raw-only', action='store_true')
    quarantine_parser=sub.add_parser('quarantine-legacy')
    quarantine_parser.add_argument('--config',type=Path,required=True)
    quarantine_parser.add_argument('--year',type=int,required=True)
    args=p.parse_args()
    if args.representation == 'phantom':
        args.remote = args.remote.rstrip('/')+'/phantom'
        args.expected_source = 'server-phantom-paired-normal-v1'
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    {'compact':compact,'publish':publish,'quarantine-legacy':quarantine}[args.command](args)


if __name__=='__main__':
    main()

"""UTC ISO-week snapshots with explicit immutable-parent row lineage.

The 5000-row carry is context, not a second copy to append to the annual file.
Parent offsets refer to OUR verified parquet rows, never websocket bar indexes.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import zipfile

import pandas as pd
import numpy as np

from .normalize import normalize_frame
from .storage import _write_parquet_atomic

WEEK_RE = re.compile(r'^\d{4}-\d{2}$')
CARRY_ROWS = 5000
SEGMENT = 'range_segment'


def week_key(value=None):
    value = pd.Timestamp(value or datetime.now(timezone.utc))
    if value.tzinfo is None:
        value = value.tz_localize('UTC')
    year, week, _ = value.tz_convert('UTC').isocalendar()
    return f'{year:04d}-{week:02d}'


def week_start(key):
    if not WEEK_RE.fullmatch(key):
        raise ValueError(f'Invalid ISO week: {key}')
    year, week = map(int, key.split('-'))
    return date.fromisocalendar(year, week, 1)


def previous_week(key):
    return week_key(week_start(key) - timedelta(days=7))


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def atomic_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix='.tmp', mode='w', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(payload, stream, indent=2, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def manifest_path(path):
    return Path(path).with_suffix('.manifest.json')


def validate_frame(frame, is_range):
    if not frame.ts.is_monotonic_increasing:
        raise ValueError('Weekly timestamps are not in source order')
    if is_range and len(frame) and (SEGMENT not in frame or frame[SEGMENT].isna().any()):
        raise ValueError('Weekly range data needs explicit continuity segments')
    if not is_range and not frame.ts.is_unique:
        raise ValueError('Duplicate time buckets in weekly snapshot')
    if len(frame):
        if not np.isfinite(frame[['ts','open','high','low','close','volume']].to_numpy(dtype='float64')).all():
            raise ValueError('Invalid weekly candle values')
        # Match the source classifier's validation tolerance without rounding
        # or changing any stored value (server arithmetic can differ by one ULP).
        if (frame.high < frame[['open','close','low']].max(axis=1)-1e-9).any() or (frame.low > frame[['open','close','high']].min(axis=1)+1e-9).any():
            raise ValueError('Invalid weekly OHLC ordering')
        if is_range and not frame.faraz.eq(0).all():
            raise ValueError('Raw-only range snapshots cannot contain prepended legacy rows')


def read_week(path):
    path = Path(path)
    metadata = json.loads(manifest_path(path).read_text())
    if metadata['version'] != 1 or metadata['week'] != path.stem:
        raise ValueError('Weekly manifest identity mismatch')
    if metadata.get('market') != '/'.join(path.parent.parts[-3:]):
        raise ValueError('Weekly market identity mismatch')
    week_start(metadata['week'])
    if sha256(path) != metadata['sha256']:
        raise ValueError('Weekly parquet/manifest checksum mismatch; recover from raw, do not guess')
    frame = pd.read_parquet(path)
    validate_frame(frame, metadata['is_range'])
    if len(frame) != metadata['rows']:
        raise ValueError('Weekly row count mismatch')
    return frame, metadata


def carry_tail(frame, count=CARRY_ROWS, *, whole_seconds=False):
    start = max(0, len(frame)-count)
    # Include the complete exact-timestamp group, even if this exceeds 5000.
    clock = np.floor(frame.ts) if whole_seconds else frame.ts
    while start and clock.iloc[start] == clock.iloc[start-1]:
        start -= 1
    return frame.iloc[start:].reset_index(drop=True).copy(), start


def open_week(folder, key, *, is_range):
    folder = Path(folder)
    week_start(key)
    path = folder / f'{key}.parquet'
    if path.exists() or manifest_path(path).exists():
        frame, metadata = read_week(path)
        if metadata['is_range'] != is_range:
            raise ValueError('Weekly market type changed')
        return path, frame, metadata
    earlier = sorted(p for p in folder.glob('????-??.parquet') if week_start(p.stem) < week_start(key))
    frame = normalize_frame(None, drop_latest_candle=False, is_range=is_range)
    parent = None
    if earlier:
        prior, info = read_week(earlier[-1])
        frame, start = carry_tail(prior, whole_seconds=(is_range and
            folder.parts[-3:] == ('BLACKBULL', '100R', 'XAUUSD')))
        parent = {'week': info['week'], 'sha256': info['sha256'], 'tail_start': start,
                  'rows': len(prior), 'carry_sha256': frame_digest(frame)}
    metadata = {'version': 1, 'week': key, 'is_range': is_range, 'parent': parent,
                'market': '/'.join(folder.parts[-3:]),
                'carry_rows': len(frame), 'minimum_requested_carry': CARRY_ROWS,
                'carry_shortfall': max(0, CARRY_ROWS-len(frame)),
                'carry_shortfall_reason': ('Entire available predecessor is shorter than 5000 rows' if parent else 'New raw-only dataset; no predecessor') if len(frame) < CARRY_ROWS else None,
                'continuity': 'verified-parent' if parent else 'genesis-no-legacy-year',
                'seed_rows': len(frame)}
    return path, frame, metadata


def frame_digest(frame):
    # Stable across pandas/Python versions and host byte order. This checks our
    # carried content only; it is NOT an external/TradingView candle identity.
    digest = hashlib.sha256()
    for column in ('ts','open','high','low','close','volume','faraz'):
        digest.update(column.encode()+b'\0')
        digest.update(frame[column].to_numpy(dtype='<f8').tobytes())
    if SEGMENT in frame:
        digest.update(SEGMENT.encode()+b'\0')
        for value in frame[SEGMENT]:
            encoded = str(value).encode('utf-8')
            digest.update(len(encoded).to_bytes(4, 'little'))
            digest.update(encoded)
    return digest.hexdigest()


def same_values(left, right, columns):
    # pandas dtype inference (notably string/nullable dtypes) can differ across
    # recovery and runner versions. Values and order are the contract.
    return len(left) == len(right) and all(
        np.array_equal(left[column].to_numpy(), right[column].to_numpy()) for column in columns)


def save_week(path, frame, metadata, *, updated_utc=None):
    validate_frame(frame, metadata['is_range'])
    parent = metadata['parent']
    if parent:
        prior, info = read_week(Path(path).parent/(parent['week']+'.parquet'))
        if info['sha256'] != parent['sha256']:
            raise ValueError('Parent changed during weekly update')
        carried = prior.iloc[parent['tail_start']:].reset_index(drop=True)
        anchor = min(8, len(carried))
        columns = list(carried.columns) if metadata['is_range'] else ['ts']
        if anchor and not same_values(frame.iloc[:anchor], carried.iloc[:anchor], columns):
            raise ValueError('Weekly update would damage carried context anchor')
    _write_parquet_atomic(path, frame)
    result = {**metadata, 'rows': len(frame), 'sha256': sha256(path),
              'updated_utc': updated_utc or datetime.now(timezone.utc).isoformat()}
    atomic_json(manifest_path(path), result)
    return result


def assemble_weeks(paths):
    """Apply explicit parent-tail replacements. No timestamp dedup for ranges."""
    result = None
    previous_info = None
    previous_file = None
    previous_absolute_start = 0
    for path in sorted(map(Path, paths), key=lambda p: week_start(p.stem)):
        frame, info = read_week(path)
        parent = info['parent']
        if result is None:
            if parent is not None:
                raise ValueError('Missing genesis/parent week; annual assembly would lose history')
            result = frame.copy()
        else:
            if parent is None or parent['week'] != previous_info['week'] or parent['sha256'] != previous_info['sha256']:
                raise ValueError('Missing, changed or branched predecessor week')
            offset = int(parent['tail_start'])
            if not 0 <= offset <= len(previous_file) or parent['rows'] != len(previous_file):
                raise ValueError('Invalid weekly parent row offset')
            carried = previous_file.iloc[offset:].reset_index(drop=True)
            if len(carried) != info['carry_rows'] or frame_digest(carried) != parent['carry_sha256']:
                raise ValueError('Weekly carry lineage is not the verified predecessor tail')
            # At least the first exact context must survive a carry rewrite.
            # Full equality is expected for unchanged carry; later rows may repaint.
            anchor = min(8, len(carried))
            cols = list(carried.columns) if info['is_range'] else ['ts']
            if anchor and not same_values(frame.iloc[:anchor], carried.iloc[:anchor], cols):
                raise ValueError('Weekly rewrite damaged the beginning of carried context')
            keep = previous_absolute_start + offset
            if keep > len(result):
                raise ValueError('Weekly lineage points outside reconstructed history')
            result = pd.concat([result.iloc[:keep], frame], ignore_index=True)
            previous_absolute_start = keep
        validate_frame(result, info['is_range'])
        previous_info, previous_file = info, frame
    return result


def pack_bundle(root, files, destination, *, kind):
    root, destination = Path(root).resolve(), Path(destination)
    names = sorted({Path(path).resolve().relative_to(root).as_posix() for path in files})
    if not names:
        raise ValueError('Refuse an empty transport bundle')
    manifest = {'version': 1, 'kind': kind, 'files': {}}
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix+'.tmp')
    try:
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            for name in names:
                if name == 'bundle.json' or Path(name).is_absolute() or '..' in Path(name).parts:
                    raise ValueError('Unsafe bundle member')
                path = root / name
                if path.is_symlink() or not path.is_file():
                    raise ValueError('Bundle members must be regular files')
                manifest['files'][name] = {'sha256': sha256(path), 'bytes': path.stat().st_size}
                # Stable ZIP metadata makes immutable uploads retryable even
                # after a runner restores files with different local mtimes.
                info = zipfile.ZipInfo(name, date_time=(1980,1,1,0,0,0))
                info.external_attr = 0o600 << 16
                with path.open('rb') as source, archive.open(info, 'w', force_zip64=True) as target:
                    while chunk := source.read(1024*1024):
                        target.write(chunk)
            info = zipfile.ZipInfo('bundle.json', date_time=(1980,1,1,0,0,0))
            info.external_attr = 0o600 << 16
            archive.writestr(info, json.dumps(manifest, sort_keys=True))
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return manifest


def unpack_bundle(path, root, *, kind):
    """Validate the entire archive before replacing any local working files."""
    root = Path(root).resolve()
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or len(names) > 100000:
            raise ValueError('Duplicate or excessive archive members')
        manifest = json.loads(archive.read('bundle.json'))
        if manifest['version'] != 1 or manifest['kind'] != kind:
            raise ValueError('Unexpected bundle kind/version')
        if set(names) != set(manifest['files']) | {'bundle.json'}:
            raise ValueError('Bundle manifest does not describe all members')
        for name, info in manifest['files'].items():
            target = root / name
            if name == 'bundle.json' or '\\' in name or target.resolve().is_relative_to(root) is False:
                raise ValueError('Unsafe archive path')
            if not Path(name).parts or Path(name).as_posix() != name or Path(name).is_absolute() or '..' in Path(name).parts or target.is_symlink():
                raise ValueError('Unsafe archive path')
            member = archive.getinfo(name)
            if member.compress_type != zipfile.ZIP_STORED or member.file_size != info['bytes']:
                raise ValueError('Unexpected compressed member or size')
            digest = hashlib.sha256()
            with archive.open(name) as stream:
                while chunk := stream.read(1024*1024):
                    digest.update(chunk)
            if digest.hexdigest() != info['sha256']:
                raise ValueError('Bundle checksum mismatch')
        for name in manifest['files']:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=target.parent, suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                with archive.open(name) as source:
                    while chunk := source.read(1024*1024):
                        stream.write(chunk)
            os.replace(temporary, target)
    return manifest

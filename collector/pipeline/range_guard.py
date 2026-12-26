"""Keep M1-replayed/unknown range observations out of the primary archive.

An accepted update replaces the old suffix at the earliest unique exact
UTC/OHLCV context in the latest contiguous clean block. M1 fallback blocks are separate files
and may cover only history outside the primary archive's known time extent.
Candidate is resolution evidence, not a certificate of native ticks.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from . import gold_range_merge as gold
from .normalize import normalize_frame
from .range_source import FINE_LABELS, OHLC, classify_snapshot
from .storage import _write_parquet_atomic, _row_to_dict

logger = logging.getLogger(__name__)
MATCH_COLUMNS = ['ts', *OHLC, 'volume']


def digest(path):
    if not path.exists():
        return None
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def blocks(mask, minimum=8):
    mask = np.asarray(mask, dtype=bool)
    if not len(mask):
        return []
    cuts = np.r_[0, np.flatnonzero(mask[1:] != mask[:-1])+1, len(mask)]
    return [(int(a), int(b)) for a, b in zip(cuts, cuts[1:]) if mask[a] and b-a >= minimum]


def _unique_windows(values, width):
    if len(values) < width:
        return np.empty(0, dtype=np.uint64), np.empty(0, dtype=np.int64)
    row_hashes = pd.util.hash_pandas_object(pd.DataFrame(values), index=False).to_numpy(np.uint64)
    count = len(values)-width+1
    hashes = np.zeros(count, dtype=np.uint64)
    powers = np.power(np.uint64(1000003), np.arange(width, dtype=np.uint64))
    for offset in range(width):
        hashes += row_hashes[offset:offset+count]*powers[offset]
    bad = np.r_[0, np.cumsum(~np.isfinite(values).all(axis=1))]
    finite = bad[width:]-bad[:-width] == 0
    positions = np.flatnonzero(finite)
    keys, starts, counts = np.unique(hashes[finite], return_index=True, return_counts=True)
    unique = counts == 1
    return keys[unique], positions[starts[unique]]


def plan_update(current, annotated, *, context_bars=8):
    """Newest wins from the first exact unambiguous context; never stitch islands."""
    if context_bars < 2 or int(context_bars) != context_bars:
        raise ValueError('Range context must contain at least two whole bars')
    context_bars = int(context_bars)
    current = normalize_frame(current, drop_latest_candle=False, is_range=True)
    if not current.ts.is_monotonic_increasing or not annotated.ts.is_monotonic_increasing:
        raise ValueError('Range guard refuses an out-of-order snapshot')
    eligible = annotated.source_class.isin(FINE_LABELS).to_numpy()
    segments = blocks(eligible, minimum=1)
    details = {'anchor_rows': context_bars, 'join_policy': 'earliest-exact-ohlcv-v2',
        'cleaning': {'m1_excluded_rows': int(annotated.source_class.eq('m1_replay_match').sum()),
                     'unknown_excluded_rows': int((~eligible & ~annotated.source_class.eq('m1_replay_match').to_numpy()).sum()),
                     'clean_blocks': len(segments)}}
    def preserve(reason):
        return None, {**details, 'decision': 'preserve_primary', 'reason': reason}
    if not segments:
        return preserve('Only M1 replay or unknown observations')
    # Keep one original contiguous block, not a filtered list that erases gaps.
    # Even a short newer island prevents falling back to an older clean block.
    a, b = segments[-1]
    if a and annotated.ts.iloc[a] == annotated.ts.iloc[a-1]:
        stamp = annotated.ts.iloc[a]
        while a < b and annotated.ts.iloc[a] == stamp:
            a += 1
    if b < len(annotated) and annotated.ts.iloc[b-1] == annotated.ts.iloc[b]:
        stamp = annotated.ts.iloc[b-1]
        while b > a and annotated.ts.iloc[b-1] == stamp:
            b -= 1
    details['candidate_source_rows'] = [a, b-1] if b > a else []
    details['cleaning']['earlier_clean_rows_not_stitched'] = int(eligible[:a].sum())
    if b-a < context_bars:
        return preserve('Latest contiguous clean block is shorter than the required context')
    if current.empty:
        result = normalize_frame(annotated.iloc[a:b], drop_latest_candle=False, is_range=True)
        return result, {**details, 'decision': 'initialize_candidate', 'accepted_source_rows': [a, b-1],
                        'accepted_rows': len(result), 'replaced_rows': 0, 'replacement_start_ts': None}
    if annotated.ts.iloc[b-1] < current.ts.iloc[-1]:
        return preserve('Latest clean block ends before the existing archive tail')
    # Exact timestamp contexts cannot occur outside this extent. Pruning keeps
    # uniqueness global while avoiding a hash index of millions of older rows.
    start = int(current.ts.searchsorted(annotated.ts.iloc[a], side='left'))
    end = int(current.ts.searchsorted(annotated.ts.iloc[b-1], side='right'))
    details['searched_old_rows'] = end-start
    details['candidate_time_extent'] = [float(annotated.ts.iloc[a]), float(annotated.ts.iloc[b-1])]
    if end-start < context_bars:
        return preserve('Existing archive and latest clean block lack enough shared time coverage for a context')
    old_values = current.iloc[start:end][MATCH_COLUMNS].to_numpy(dtype='float64')
    new_values = annotated[MATCH_COLUMNS].to_numpy(dtype='float64')
    old_keys, old_starts = _unique_windows(old_values, context_bars)
    new_keys, new_starts = _unique_windows(new_values, context_bars)
    _, oi, ni = np.intersect1d(old_keys, new_keys, assume_unique=True, return_indices=True)
    pairs = []
    for old_local, new_start in zip(old_starts[oi], new_starts[ni]):
        old_local, new_start = int(old_local), int(new_start)
        if not a <= new_start <= b-context_bars:
            continue
        if 'range_segment' in current and current.range_segment.iloc[start+old_local:start+old_local+context_bars].nunique() != 1:
            continue
        # A fingerprint collision must never authorize a destructive splice.
        if np.array_equal(old_values[old_local:old_local+context_bars],
                          new_values[new_start:new_start+context_bars]):
            pairs.append((new_start, start+old_local))
    pairs.sort()
    details['matching_contexts'] = len(pairs)
    for (n1, o1), (n2, o2) in zip(pairs, pairs[1:]):
        if o2 <= o1 or (min(n2-n1, o2-o1) < context_bars and n2-n1 != o2-o1):
            return preserve('Matching contexts have contradictory sequence order')
    for new_start, old_start in pairs:
        stamp = float(current.ts.iloc[old_start])
        if old_start and current.ts.iloc[old_start-1] == stamp:
            continue
        if new_start and annotated.ts.iloc[new_start-1] == stamp:
            continue
        suffix = normalize_frame(annotated.iloc[new_start:b], drop_latest_candle=False, is_range=True)
        if 'range_segment' in current:
            suffix['range_segment'] = current.range_segment.iloc[old_start]
        result = pd.concat([current.iloc[:old_start], suffix], ignore_index=True)
        if not result.ts.is_monotonic_increasing:
            raise ValueError('Range guard produced a nonmonotonic seam')
        if result.equals(current):
            return preserve('Accepted candidate equals existing archive')
        return result, {**details, 'decision': 'replace_candidate_suffix', 'accepted_source_rows': [new_start, b-1],
                        'accepted_rows': len(suffix), 'replaced_rows': len(current)-old_start,
                        'replacement_start_ts': float(suffix.ts.iloc[0]),
                        'anchor_old_start': old_start, 'anchor_source_start': new_start}
    return preserve('No unique complete exact UTC/OHLCV context joins the latest clean block')


def plan_raw_segments(current, annotated, *, context_bars=8):
    """Retain clean islands as explicit segments, never invent a seam across a gap.

    Disjoint later observations can be archived without claiming continuity.
    Overlapping observations still need the exact sequence splice. Rejected
    islands stay in immutable evidence, not mixed into a different history.
    """
    current = normalize_frame(current, drop_latest_candle=False, is_range=True)
    if len(current) and ('range_segment' not in current or current.range_segment.isna().any()):
        raise ValueError('Raw-only recovery refuses unlabelled legacy range history')
    result = current
    decisions = []
    for a, b in blocks(annotated.source_class.isin(FINE_LABELS), minimum=1):
        if a and annotated.ts.iloc[a] == annotated.ts.iloc[a-1]:
            stamp = annotated.ts.iloc[a]
            while a < b and annotated.ts.iloc[a] == stamp:
                a += 1
        if b < len(annotated) and annotated.ts.iloc[b-1] == annotated.ts.iloc[b]:
            stamp = annotated.ts.iloc[b-1]
            while b > a and annotated.ts.iloc[b-1] == stamp:
                b -= 1
        if b-a < context_bars:
            continue
        if len(result) and annotated.ts.iloc[b-1] < result.ts.iloc[-1]:
            # This island cannot replace a suffix without truncating later
            # known observations. Avoid repeatedly copying the whole archive.
            decisions.append({'decision': 'preserve_primary', 'source_rows': [a,b-1],
                              'reason': 'Clean island ends before existing archive tail'})
            continue
        part = annotated.iloc[a:b].copy().reset_index(drop=True)
        identity = ':'.join([str(part.run_id.iloc[0]), str(part.request_id.iloc[0]), str(a)])
        part['range_segment'] = hashlib.sha256(identity.encode()).hexdigest()[:24]
        if result.empty or part.ts.iloc[0] > result.ts.iloc[-1]:
            block = normalize_frame(part, drop_latest_candle=False, is_range=True)
            result = pd.concat([result, block], ignore_index=True) if len(result) else block
            decisions.append({'decision': 'new_discontinuous_segment' if len(current) or decisions else 'initialize_raw_segment',
                              'source_rows': [a, b-1], 'accepted_rows': len(block), 'replaced_rows': 0})
            continue
        planned, decision = plan_update(result, part, context_bars=context_bars)
        decisions.append({**decision, 'source_rows': [a, b-1]})
        if planned is not None:
            result = planned
        elif part.ts.iloc[-1] > result.ts.iloc[-1]:
            # No reliable seam exists. Preserve newer observations as a NEW
            # disconnected segment instead of freezing the archive forever.
            # The entire timestamp group at the old tail remains untouched.
            later = part.loc[part.ts > result.ts.iloc[-1]]
            if len(later) >= context_bars:
                result = pd.concat([result, normalize_frame(later, drop_latest_candle=False, is_range=True)], ignore_index=True)
                decisions.append({'decision': 'unjoined_newer_segment', 'accepted_rows': len(later),
                                  'replaced_rows': 0, 'reason': 'Exact join unavailable; continuity explicitly broken'})
    details = {'decision': 'raw_segments_updated' if not result.equals(current) else 'preserve_primary',
               'join_policy': 'raw-segments-exact-context-v1', 'anchor_rows': context_bars,
               'segments': decisions, 'accepted_rows': sum(d.get('accepted_rows', 0) for d in decisions),
               'replaced_rows': sum(d.get('replaced_rows', 0) for d in decisions),
               'cleaning': {'m1_excluded_rows': int(annotated.source_class.eq('m1_replay_match').sum()),
                            'unknown_excluded_rows': int(annotated.source_class.eq('unknown').sum())},
               'reason': None if not result.equals(current) else 'No safe new clean segment or exact-context update'}
    return (result if not result.equals(current) else None), details


def guarded_save(path, current, raw, minute, *, folder, meta, context_bars=8,
                 fallback='missing-only', reference_error=None, segments=False, save_frame=None,
                 protected=0):
    """Write evidence before a protected primary update; fallback never overwrites it."""
    if fallback not in ('missing-only', 'none'):
        raise ValueError('Unsupported range fallback policy')
    path, folder = Path(path), Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    if segments and (meta['broker'], meta['symbol'], meta['timeframe']) == gold.MARKET:
        annotated, evidence = gold.classify_gold(raw, minute, phantom=False)
        planned, decision = gold.plan_gold(current, annotated, phantom=False,
            source=f"{meta['run_id']}:{meta['request_id']}", protected=protected, context_bars=context_bars)
    else:
        annotated, evidence = classify_snapshot(raw, minute, run_id=meta['run_id'],
            request_id=meta.get('request_id', 'collector'), captured_at_UTC=meta['captured_at_UTC'])
        current = normalize_frame(current, drop_latest_candle=False, is_range=True)
        planner = plan_raw_segments if segments else plan_update
        planned, decision = planner(current, annotated, context_bars=context_bars)
    logger.info('range merge policy=%s market=%s:%s tf=%s decision=%s reason=%s replaced=%s accepted=%s old_start=%s new_start=%s context=%s cleaning=%s',
        decision['join_policy'], meta['broker'], meta['symbol'], meta['timeframe'], decision['decision'],
        decision.get('reason'), decision.get('replaced_rows', 0), decision.get('accepted_rows', 0),
        decision.get('anchor_old_start'), decision.get('anchor_source_start'), context_bars, decision['cleaning'])
    annotated['broker'], annotated['symbol'], annotated['timeframe'] = meta['broker'], meta['symbol'], meta['timeframe']
    annotated.to_parquet(folder/'snapshot.parquet', index=False, compression='zstd')
    fallback_exports = []
    if fallback == 'missing-only':
        absent = np.ones(len(annotated), dtype=bool) if current.empty else (
            (annotated.ts < current.ts.iloc[0]) | (annotated.ts > current.ts.iloc[-1])).to_numpy()
        mask = annotated.source_class.eq('m1_replay_match').to_numpy() & absent
        for a, b in blocks(mask):
            target = folder/f'fallback-m1-{a:06d}-{b-1:06d}.parquet'
            annotated.iloc[a:b].to_parquet(target, index=False, compression='zstd')
            fallback_exports.append({'file': str(target), 'rows': b-a, 'sha256': digest(target),
                                     'first_ts': float(annotated.ts.iloc[a]), 'last_ts': float(annotated.ts.iloc[b-1])})
    before_sha = digest(path)
    changed = planned is not None
    reference_sha = None
    if minute is not None:
        normalized_reference = normalize_frame(minute, drop_latest_candle=False)
        reference_sha = hashlib.sha256(pd.util.hash_pandas_object(
            normalized_reference, index=False).to_numpy().tobytes()).hexdigest()
    report_policy = gold.POLICY if decision['join_policy'] == gold.POLICY else 'latest-clean-exact-context-v2'
    report = {**evidence, **meta, **decision, 'policy': report_policy,
              'reference_error': reference_error, 'fallback_policy': fallback,
              'reference_rows': len(minute) if minute is not None else 0,
              'normalized_reference_sha256': reference_sha,
              'fallback_exports': fallback_exports, 'primary_file': str(path),
              'before_sha256': before_sha, 'primary_modified': False,
              'claim': 'Subminute candidates only; no independent tick-truth certificate. M1 fallback is separate.'}
    report_path = folder/'report.json'
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    if changed:
        (save_frame or _write_parquet_atomic)(path, planned)
    else:
        planned = current
    report.update(primary_modified=changed, after_sha256=digest(path), rows_after=len(planned))
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return {'rows_before': len(current), 'rows_after': len(planned), 'deduped': 0,
            'replaced_rows': decision.get('replaced_rows', 0),
            'replacement_start_ts': decision.get('replacement_start_ts'), 'merge_mode': 'source_guard',
            'after_last_row': _row_to_dict(planned.iloc[-1]) if len(planned) else None,
            'primary_modified': changed, 'source_guard': {**decision, 'report': str(report_path),
                'counts': evidence['counts'], 'fallback_rows': sum(r['rows'] for r in fallback_exports),
                'reference_error': reference_error}}

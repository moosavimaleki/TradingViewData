"""Observed server 100R histories. Normal and phantom NEVER supply each other's rows."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from backfill.gold_phantom import minute_events, replay
from .normalize import normalize_frame

MARKET = ("BLACKBULL", "XAUUSD", "100R")
POLICY = "observed-gold-bridge-v1"
VALUES = ["ts", "open", "high", "low", "close", "volume"]
SCALE = np.array([1000, 100, 100, 100, 100, 1])


def grid(frame):
    values = frame[VALUES].to_numpy(dtype=float) * SCALE
    rounded = np.rint(values)
    if not np.isfinite(values).all() or not np.allclose(values, rounded, atol=.001, rtol=0):
        raise ValueError("Gold observation is off its millisecond/cent/volume grid")
    return rounded.astype(np.int64)


def _runs(mask):
    edges = np.diff(np.r_[False, mask, False].astype(int))
    return zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1))


@dataclass
class MinuteReference:
    """Replay closed native M1 once; the forming minute is coverage only."""
    starts: np.ndarray
    prices: set
    phantom: bool

    @classmethod
    def from_grid(cls, closed, starts, phantom):
        if np.any(np.diff(starts) <= 0) or (starts % 60000).any():
            raise ValueError("Expected distinct UTC minute starts")
        return cls(starts, set(replay(minute_events(closed.tolist(), carry_gaps=True),
                                      phantom=phantom)), phantom)


def classify_gold(raw, minute, *, phantom):
    """Only mark a contiguous, corroborated subminute candidate suffix; never fill prices."""
    if raw is not None and 'bar_index' in raw and not raw.bar_index.diff().iloc[1:].eq(1).all():
        raise ValueError("Missing or repeated gold wire index")
    frame = normalize_frame(raw, is_range=True, drop_latest_candle=True)
    if not frame.ts.is_monotonic_increasing or frame.faraz.any():
        raise ValueError("Not an ordered TradingView capture")
    v = grid(frame)
    if len(v) and ((v[:, 2] - v[:, 3] != 100).any() or
                   ((v[:, 1] < v[:, 3]) | (v[:, 1] > v[:, 2])).any() or
                   ((v[:, 4] != v[:, 3]) & (v[:, 4] != v[:, 2])).any() or
                   (v[:, 5] < 0).any()):
        raise ValueError("Invalid closed gold 100R bar")
    frame['source_row'] = np.arange(len(frame))
    frame['source_class'] = 'unknown'
    if isinstance(minute, MinuteReference):
        reference = minute
        if reference.phantom != phantom:
            raise ValueError("Wrong M1 replay mode")
    else:
        ref = normalize_frame(minute, drop_latest_candle=False)
        reference = None
        if len(ref) >= 2 and not ref.faraz.any():
            m = grid(ref)
            reference = MinuteReference.from_grid(m[:-1], m[:, 0], phantom)
    reason = "Missing or insufficient native M1 reference"
    if len(v) and reference is not None:
        exact = np.array([tuple(row) in reference.prices for row in v.tolist()])
        clocks = v[:, 0] % 60000 < 1000
        cut = 0
        for a, b in _runs(exact):
            if b - a >= 8:
                frame.loc[a:b-1, 'source_class'] = 'm1_replay_match'
                cut = b
        for a, b in _runs(clocks):
            if b-a >= 8 and len(np.unique(v[a:b, 0] // 60000)) >= 3:
                cut = max(cut, b)
        start = (v[:, 0].searchsorted((v[cut-1, 0] // 60000 + 1) * 60000)
                 if cut else v[:, 0].searchsorted(((v[0, 0]+999)//1000)*1000))
        candidate = v[start:, 0]
        seconds = np.unique(candidate // 1000)
        fine = seconds % 60 != 0
        covered = np.isin(np.unique(candidate // 60000)*60000, reference.starts).all()
        sustained = len(fine) < 32 or np.convolve(fine.astype(int), np.ones(32), 'valid').min() >= 16
        if covered and len(fine) >= 8 and fine.mean() >= .8 and sustained:
            frame.loc[start:, 'source_class'] = 'subminute_candidate'
            reason = None
        else:
            reason = "Insufficient M1 coverage or subminute evidence in the candidate suffix"
    frame['copy_candidate'] = frame.source_class.eq('subminute_candidate')
    return frame, {'counts': frame.source_class.value_counts().to_dict(), 'classification_reason': reason}


def _anchor(old, new, lower, upper, width):
    """At most one start of a given second in an ordered segment."""
    if upper-lower < width:
        return None
    clock = old[lower:upper, 0]
    for j in np.flatnonzero(np.r_[True, np.diff(new[:, 0] // 1000) != 0]):
        if j+width > len(new):
            break
        t = new[j, 0] // 1000 * 1000
        i = lower + clock.searchsorted(t)
        if i+width > upper:
            break
        if i and old[i-1, 0] // 1000 == t // 1000:
            continue
        if np.array_equal(old[i:i+width], new[j:j+width]):
            return int(i), int(j)
    return None


def plan_gold(current, annotated, *, phantom, source, protected=0, context_bars=8):
    """Replace from earliest exact context, bridging only gaps witnessed on both sides."""
    if context_bars < 2 or not source or not 0 <= protected <= len(current):
        raise ValueError("Invalid gold splice contract")
    counts = annotated.source_class.value_counts()
    info = dict(join_policy=POLICY, accepted_rows=0, replaced_rows=0, anchor_rows=context_bars,
                bridges=0, cleaning={'m1_excluded_rows': int(counts.get('m1_replay_match', 0)),
                                     'unknown_excluded_rows': int(counts.get('unknown', 0))})

    def preserve(reason):
        return None, dict(info, decision='preserve_primary', reason=reason)

    fresh = annotated.loc[annotated.copy_candidate, [*VALUES, 'faraz', 'source_row']].copy()
    if fresh.empty:
        return preserve("No clean suffix")
    if not fresh.source_row.diff().iloc[1:].eq(1).all():
        raise ValueError("Noncontiguous gold candidate")
    new = grid(fresh)
    if np.any(np.diff(new[:, 0]) < 0):
        raise ValueError("Gold candidate is not in source order")
    if phantom and len(new) > 1:
        next_open = new[:-1, 4] + np.where(new[:-1, 4] == new[:-1, 2], 1, -1)
        if not np.array_equal(next_open, new[1:, 1]):
            raise ValueError("Unwitnessed one-tick transition in server phantom candidate")
    fresh['source_capture'] = source
    fresh['range_segment'] = source
    i, j, action = len(current), 0, 'initialize'
    if len(current):
        old = grid(current)
        if new[-1, 0] < old[-1, 0]:
            return preserve("Snapshot ends before archive tail")
        labels = current.range_segment.to_numpy()
        if pd.isna(labels).any() or np.any(np.diff(old[:, 0]) < 0):
            raise ValueError("Invalid ordered segment history")
        starts = np.r_[0, np.flatnonzero(labels[1:] != labels[:-1])+1]
        k = len(starts)-1
        found = _anchor(old, new, max(starts[k], protected), len(old), context_bars)
        if found is None:
            j = int(new[:, 0].searchsorted((old[-1, 0]//1000+1)*1000))
            if j == len(new):
                return preserve("No witnessed join or newer whole second")
            action = 'new_discontinuous_segment'
        else:
            i, j = found
            while k and starts[k] > protected and old[starts[k]-1, 0] >= new[0, 0]:
                other = _anchor(old, new, max(starts[k-1], protected), starts[k], context_bars)
                if other is None or other[1]+context_bars > j:
                    break
                i, j = other
                k -= 1
                info['bridges'] += 1
            if (starts[k] >= protected and (k or not protected) and new[0, 0] < old[starts[k], 0]
                    and (not k or new[0, 0]//1000 > old[starts[k]-1, 0]//1000)):
                i, j = int(starts[k]), 0
            if not info['bridges'] and np.array_equal(old[i:], new[j:]):
                return preserve("Identical contiguous suffix")
            fresh['range_segment'] = labels[starts[k]]
            action = 'bridge_segments' if info['bridges'] else 'replace_suffix'
    prefix = current.iloc[:i].copy()
    suffix = fresh.iloc[j:]
    if len(prefix):
        if phantom and action in ('bridge_segments', 'replace_suffix') and prefix.range_segment.iloc[-1] == labels[starts[k]]:
            prev = old[i-1]
            if new[j, 1] != prev[4] + (1 if prev[4] == prev[2] else -1):
                raise ValueError("Invalid one-tick phantom splice")
        # Do not retroactively attribute legacy rows to the new raw request.
        if 'source_capture' not in prefix:
            prefix['source_capture'], prefix['source_row'] = 'legacy:unknown', -1
        result = pd.concat([prefix, suffix], ignore_index=True)
    else:
        result = suffix.reset_index(drop=True)
    return result, dict(info, decision=action, accepted_rows=len(suffix), replaced_rows=len(current)-i,
                        replacement_start_ts=float(suffix.ts.iloc[0]), source_start=int(suffix.source_row.iloc[0]))

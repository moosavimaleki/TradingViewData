"""Experimental XAUUSD 100R replay. Inputs are ordered, closed, non-phantom bars.

Quotes are in integer cents and UTC milliseconds at the boundary. The range
engine deliberately uses binary64 internally. This is not a primary writer.
"""
from collections import Counter, defaultdict
from itertools import pairwise

from backfill.tradingview_range_replay import RangeReplay


PHANTOM_VERSION = 'phantom-v2'
TICK = .01


def replay(events, *, phantom=True):
    """Events are (UTC millisecond, price in cents, incremental volume)."""
    engine = RangeReplay(width=1., tick=TICK, phantoms=phantom, anchor_bridges=True)
    last_start = last_time = -1
    volume = 0
    for i, (ts, price, weight) in enumerate(events):
        if ts < last_time or weight < 0 or int(weight) != weight or price <= 0 or int(price) != price:
            raise ValueError('Invalid event or time regression')
        last_time = ts
        volume += weight
        # Multiplication is intentional. Division by 100 changes some bridges.
        completed = engine.push(price * TICK, source_row=i, time_ms=ts)
        for bar in completed:
            last_start = max(bar.source_start_time_ms, last_start + 1)
            yield (last_start, *(round(x / TICK) for x in bar.ohlc()), volume)
            volume = 0  # Further bars from this same event are empty bridges.


def minute_events(minutes, *, reopen=None, carry_gaps=False):
    """Historical M1 mode only. Call separately for disconnected input.

    The first quote of the fine session can close the preceding active bar.
    Never add the entire first minute's volume as the reopening event.
    """
    previous = None
    for t, o, h, low, c, volume in minutes:
        if t % 60_000 or (previous is not None and t <= previous):
            raise ValueError('Expected ordered, UTC-minute-aligned input')
        if previous is not None and t - previous > 60_000 and not carry_gaps:
            raise ValueError('Unexpected gap in historical minute source')
        if not low <= min(o, c) <= max(o, c) <= h or volume < 0:
            raise ValueError('Invalid minute OHLCV')
        previous = t
        q, r = divmod(volume, 4)
        path = (o, h, low, c) if c < o else (o, low, h, c)
        for j, p in enumerate(path):
            yield t, p, q + int(j < r)
    if reopen is not None:
        t, price = reopen
        if previous is None or t <= previous:
            raise ValueError('Invalid reopening quote')
        yield t, price, 1


def _positions(bars, width):
    cumulative = 0
    last = -1
    for t, o, h, low, c, volume in bars:
        if (t < last or h - low != width or c not in (low, h) or not low <= o <= h
                or volume < 0 or int(volume) != volume):
            raise ValueError(f'Invalid normal {width}R source')
        last = t
        # Range display ordinals are local to the timeframe, not quote times.
        yield t // 1000 * 1000, o, cumulative, low if c == h else h, volume
        cumulative += volume


def _unique_opens(events):
    counts = Counter((t, o) for t, o, *_ in events)
    return {(t, o): v for t, o, v, *_ in events if counts[t, o] == 1}


def _offset(base, other):
    # A shared opening quote follows the same cumulative traded volume in
    # both streams, up to a constant for their different history starts.
    anchors = _unique_opens(other)
    votes = Counter(base[k] - pos for k, pos in anchors.items() if k in base)
    if not votes:
        raise ValueError('No common volume anchors')
    offset, count = votes.most_common(1)[0]
    if count < 8 or count < .95 * sum(votes.values()):
        raise ValueError('Inconsistent volume anchors')
    return offset, count


def fine_events(unit, ten, hundred):
    """Align three unmerged, same-session normal series. No phantom inputs.

    10R before 1R provides warmup only. Inside the 1R span, larger normal
    opens can reveal crossings hidden inside 1R bars. Remaining intrabar
    extremes are placed at the 1R start, an approximation, not known ticks.
    """
    base = list(_positions(unit, 1))
    if not base:
        raise ValueError('Empty 1R source')
    by_open = _unique_opens(base)
    slots = defaultdict(list)
    for event in base:
        slots[event[2]].append(event)
    report = {}
    for bars, width in ((ten, 10), (hundred, 100)):
        coarse = list(_positions(bars, width))
        offset, votes = _offset(by_open, coarse)
        inserted = 0
        for t, o, v, opposite, w in coarse:
            pos = v + offset
            if pos < 0 and width == 10:
                slots[pos].append((t, o, pos, opposite, w))
            if pos < 0 or pos > base[-1][2]:
                continue
            if pos in slots:
                if not any(row[:2] == (t, o) for row in slots[pos]):
                    raise ValueError('Volume-aligned quotes disagree')
                continue
            # Only the crossing is observed here. Replaying a larger bar's
            # extremes now would use future information from the entire bar.
            slots[pos].append((t, o, pos, o, 0))
            inserted += 1
        report[f'{width}R'] = dict(volume_offset=offset, votes=votes, inserted_opens=inserted)

    positions = sorted(slots)
    if positions[0] >= 0:
        raise ValueError('Missing 10R warmup before 1R')
    events = []
    prev = positions[0]
    for j, pos in enumerate(positions):
        for t, o, _, opposite, w in slots[pos]:
            events.append((t, o, pos - prev))
            prev = pos
            if o == opposite:
                continue
            # Do not place an extreme at the open when a larger series
            # actually locates it later inside this 1R bar.
            if (j + 1 < len(positions) and positions[j + 1] < pos + w
                    and slots[positions[j + 1]][0][1] == opposite):
                continue
            events.append((t, opposite, 0))
    if any(not 0 <= b[0] - a[0] <= 60_000 for a, b in pairwise(events)):
        raise ValueError('Clock regression or discontinuous fine session')
    return events, report

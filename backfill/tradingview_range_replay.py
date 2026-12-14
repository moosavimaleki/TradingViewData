"""Candidate reconstruction of TradingView range OHLC, tested against Pine logs.

Replay source OHLC paths rather than inserting bars between fixed range rows.
The source's intrabar order is a declared assumption, not recovered ticks.
Keep IEEE-754 arithmetic: exact grid rounding changes native boundary decisions.
Native per-bar volume allocation and tick-level chronology are not implemented.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math

VERSION = 'native-log-constrained-range-replay-v1'


@dataclass
class RangeBar:
    open: float
    high: float
    low: float
    close: float
    source_start_row: int
    source_end_row: int
    source_start_time_ms: float
    source_end_time_ms: float
    accepted_source_points: int = 0
    is_virtual_bridge: bool = False
    is_complete: bool = False

    def ohlc(self):
        return self.open, self.high, self.low, self.close


class RangeReplay:
    def __init__(self, *, width=1., tick=.01, phantoms=True, anchor_bridges=False):
        if not math.isfinite(width) or not math.isfinite(tick) or width <= 0 or not 0 < tick <= width:
            raise ValueError('Require finite positive width and tick <= width')
        self.width, self.tick, self.phantoms = width, tick, phantoms
        self.anchor_bridges = anchor_bridges
        self.current = None

    def _new(self, price, source_row, time_ms):
        self.current = RangeBar(price, price, price, price, source_row, source_row, time_ms, time_ms)

    def push(self, price, *, source_row=0, time_ms=0):
        if not math.isfinite(price):
            raise ValueError('Nonfinite price event')
        if self.current is None:
            self._new(price, source_row, time_ms)
        output = []
        fresh_bridge = False
        while True:
            bar = self.current
            high, low = max(bar.high, price), min(bar.low, price)
            span = high - low
            # An active bar remains open at exact width. Newly inserted, empty
            # bridge bars use >= instead: a full segment fits in the same jump.
            # This distinction is constrained by native 2026-11-09 08:04 data.
            if span < self.width or (span == self.width and not fresh_bridge):
                bar.high, bar.low, bar.close = high, low, price
                bar.source_end_row, bar.source_end_time_ms = source_row, time_ms
                bar.accepted_source_points += 1
                return output
            direction = 1 if price > bar.high else -1
            boundary = bar.low + self.width if direction > 0 else bar.high - self.width
            if direction > 0:
                bar.high = boundary
            else:
                bar.low = boundary
            bar.close = boundary
            bar.source_end_row, bar.source_end_time_ms = source_row, time_ms
            bar.is_virtual_bridge = bar.accepted_source_points == 0
            bar.is_complete = True
            output.append(bar)
            opening = boundary + direction * self.tick if self.phantoms else price
            if self.phantoms and self.anchor_bridges and fresh_bridge:
                # Anchor the whole jump once. Iterating +width then +tick
                # accumulates binary64 drift and changes exact-width decisions.
                first_open = output[0].close + direction * self.tick
                opening = first_open + direction * (len(output) - 1) * (self.width + self.tick)
            self._new(opening, source_row, time_ms)
            fresh_bridge = self.phantoms

    def snapshot(self):
        return None if self.current is None else asdict(self.current)


def ohlc_path(ohlc, mode='direction'):
    opening, high, low, close = map(float, ohlc)
    if not all(math.isfinite(v) for v in [opening, high, low, close]):
        raise ValueError('Nonfinite source OHLC')
    if high < max(opening, low, close) - 1e-8 or low > min(opening, high, close) + 1e-8:
        raise ValueError('Invalid source OHLC')
    if mode == 'direction':
        low_first = close >= opening
    elif mode in ('low_first', 'high_first'):
        low_first = mode == 'low_first'
    else:
        raise ValueError('Unknown source path assumption')
    return [opening, low, high, close] if low_first else [opening, high, low, close]


def replay_ohlc(rows, *, width=1., tick=.01, phantoms=True, path_mode='direction'):
    """Rows are (source_time_ms, open, high, low, close), in immutable order."""
    engine = RangeReplay(width=width, tick=tick, phantoms=phantoms)
    output = []
    for index, row in enumerate(rows):
        time_ms, *ohlc = row
        for price in ohlc_path(ohlc, path_mode):
            output.extend(engine.push(price, source_row=index, time_ms=time_ms))
    return output, engine.current


def historical_display_times(bars):
    """Compatibility clock for coarse, fixed-interval source bars only.

    Native historical range bars use source OPEN plus an ordinal millisecond
    for multiple chart bars created at that same source OPEN. These are chart
    labels, not real quote timestamps. Do not apply this clock to tick data.
    """
    result = []
    previous_source = None
    ordinal = 0
    for bar in bars:
        source = bar.source_start_time_ms
        if previous_source is not None and source < previous_source:
            raise ValueError('Source clock moved backward')
        ordinal = ordinal + 1 if source == previous_source else 0
        label = source + ordinal
        if result and label <= result[-1]:
            raise ValueError('Source labels overlap; cannot safely assign historical display times')
        result.append(label)
        previous_source = source
    return result

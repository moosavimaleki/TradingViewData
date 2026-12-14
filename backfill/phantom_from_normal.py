"""Experimental phantom reconstruction from already-aggregated normal bars.

Run a price-event hypothesis on each normal OHLCV bar, not on the original
market ticks. Event times and volumes within an input bar are unobserved.
"""

import numpy as np
import pandas as pd

PRICE_COLUMNS = ['open', 'high', 'low', 'close']
MODEL = 'normal-ohlcv-four-point-phantom-v1'
OPEN_OPPOSITE_MODEL = 'normal-open-opposite-extreme-phantom-v2'
INTERVAL_VOLUME = 'volume_if_whole_normal_bars'


def _whole_normal_volume(result, frame):
    # Keep the volume hypothesis nullable. If either endpoint is ambiguous or
    # the model resets, there is no justified allocation within a normal bar.
    if result.empty:
        return pd.array([], dtype='Int64')
    start = result.normal_start_row.to_numpy(dtype=np.int64)
    end = np.r_[start[1:], start[-1]]
    unique_model = ~result.ts.duplicated(keep=False)
    unique_input = ~frame.ts.duplicated(keep=False).to_numpy()[start]
    clean = unique_model.to_numpy() & unique_input
    valid = (end > start) & clean & np.r_[clean[1:], False] & result.range_segment.eq(result.range_segment.shift(-1)).to_numpy()
    prefix = np.r_[0, frame.volume.to_numpy(dtype=np.int64).cumsum()]
    volume = pd.array(prefix[end] - prefix[start], dtype='Int64')
    volume[~valid] = pd.NA
    return volume


def rebuild_from_normal(frame, *, tick_size, width_ticks, model=MODEL, source_width_ticks=None):
    if model not in (MODEL, OPEN_OPPOSITE_MODEL):
        raise ValueError(f'Unsupported normal range replay model: {model}')
    if not np.isfinite(tick_size) or tick_size <= 0 or not isinstance(width_ticks, int) or width_ticks <= 0:
        raise ValueError('Specify positive price tick and integer range width')
    if frame.empty or frame.range_segment.isna().any() or not frame.ts.is_monotonic_increasing:
        raise ValueError('Expected ordered, nonempty, segmented normal range bars')
    if not np.isfinite(frame.ts).all():
        raise ValueError('Invalid input timestamp')
    prices = frame[PRICE_COLUMNS].to_numpy(dtype=float) / tick_size
    rounded = np.rint(prices)
    volume = frame.volume.to_numpy(dtype=float)
    if (not np.isfinite(prices).all() or not np.allclose(prices, rounded, rtol=0, atol=1e-6)
            or not np.isfinite(volume).all() or (volume < 0).any() or (volume % 1 != 0).any()):
        raise ValueError('Expected on-grid OHLC and nonnegative integer volume')
    if source_width_ticks is None:
        source_width_ticks = width_ticks
    if not isinstance(source_width_ticks, int) or source_width_ticks <= 0:
        raise ValueError('Specify a positive source range width')
    if (rounded[:, 1] - rounded[:, 2] != source_width_ticks).any():
        raise ValueError('Normal input bar width differs from configured range width')
    o, h, low, c = rounded.T
    if ((np.minimum(o, c) < low) | (np.maximum(o, c) > h)).any():
        raise ValueError('Invalid normal OHLC envelope')
    if model == OPEN_OPPOSITE_MODEL and ((c != h) & (c != low)).any():
        raise ValueError('The open/opposite-extreme model requires closes at a range edge')

    segments = frame.range_segment.to_numpy()
    bounds = np.r_[0, np.flatnonzero(segments[1:] != segments[:-1]) + 1, len(frame)]
    if len(set(segments[bounds[:-1]])) != len(bounds) - 1:
        raise ValueError('Each input segment must be a contiguous run of rows')
    times = frame.ts.to_numpy()
    output = []
    unclosed_volume = 0
    for lo, hi in zip(bounds, bounds[1:]):
        active = None
        for i in range(lo, hi):
            opening, high, low, close = map(int, rounded[i])
            if model == OPEN_OPPOSITE_MODEL:
                # The closing edge may be a clipped boundary, not a traded
                # event. The next normal open supplies the observed crossing.
                path = (opening, low if close == high else high)
            else:
                path = (opening, high, low, close) if close < opening else (opening, low, high, close)
            q, r = divmod(int(volume[i]), len(path))
            for ordinal, price in enumerate(path):
                weight = q + int(ordinal < r)
                if active is None:
                    active = (i, price, price, price, 0)
                while True:
                    start, o, h, low, acc = active
                    expanded_high, expanded_low = max(price, h), min(price, low)
                    if expanded_high - expanded_low <= width_ticks:
                        active = (start, o, expanded_high, expanded_low, acc + weight)
                        break
                    up = price > h
                    close = low + width_ticks if up else h - width_ticks
                    # The triggering pseudo-point contributes volume once, even
                    # if its price is reapplied to generate multiple bridges.
                    output.append((times[start], o, close if up else h, low if up else close, close,
                                   acc + weight, segments[i], start, i))
                    next_open = close + (1 if up else -1)
                    active = (i, next_open, next_open, next_open, 0)
                    weight = 0
        unclosed_volume += active[-1]

    result = pd.DataFrame(output, columns=['ts', *PRICE_COLUMNS, 'volume', 'range_segment',
                                           'normal_start_row', 'normal_trigger_row'])
    result[PRICE_COLUMNS] = result[PRICE_COLUMNS].astype(float) * tick_size
    result.insert(0, 'model_index', np.arange(len(result)))
    result['is_reconstructed'] = True
    if model == OPEN_OPPOSITE_MODEL:
        result[INTERVAL_VOLUME] = _whole_normal_volume(result, frame)
    return result, {'model': model, 'source_segments': len(bounds) - 1, 'source_rows': len(frame),
                    'source_volume': int(volume.sum()), 'closed_model_volume': int(result.volume.sum()),
                    'unclosed_segment_tail_volume': unclosed_volume}

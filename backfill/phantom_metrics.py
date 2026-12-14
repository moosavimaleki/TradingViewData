"""Comparison helpers for gold bars on the UTC-millisecond and cent grids."""

from bisect import bisect_left, bisect_right
from collections import defaultdict

import numpy as np
import pandas as pd

from backfill.phantom_from_normal import PRICE_COLUMNS


def rows(frame):
    seconds = (frame.ts if 'ts' in frame else
               pd.to_datetime(frame.timestamp, utc=True).dt.as_unit('ns').astype('int64') / 1e9)
    values = np.column_stack((seconds * 1000, frame[PRICE_COLUMNS] * 100, frame.volume))
    return [tuple(map(int, row)) for row in np.rint(values).astype(np.int64)]


def ordered_score(server, predicted, tolerance_ms=0, *, volume=False):
    """Longest one-to-one ordered match, with a price key and timestamp bound."""
    end = None if volume else -1
    groups = defaultdict(list)
    for j, bar in enumerate(predicted):
        groups[bar[1:end]].append((bar[0], j))
    tails = []
    for bar in server:
        ts = bar[0]
        choices = groups[bar[1:end]]
        lower = bisect_left(choices, (ts - tolerance_ms, -1))
        upper = bisect_right(choices, (ts + tolerance_ms, len(predicted)))
        # Reverse candidates so one server bar cannot extend the match twice.
        for _, j in reversed(choices[lower:upper]):
            size = bisect_left(tails, j)
            if size == len(tails):
                tails.append(j)
            else:
                tails[size] = j
    return len(tails)

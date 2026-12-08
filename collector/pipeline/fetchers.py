from __future__ import annotations

import math
import os
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Dict

import pandas as pd

from .go_time_client import GoTimeClient

# Compatibility name for existing callers/tests; no tvDatafeed package is imported.
TvDatafeed = GoTimeClient

INTERVAL_MAP: Dict[str, str] = {
    "1m": "1", "3m": "3", "5m": "5", "15m": "15", "30m": "30", "45m": "45",
    "1h": "60", "2h": "120", "3h": "180", "4h": "240",
    "1d": "1D", "1w": "1W", "1M": "1M",
}

TIMEFRAME_SECONDS: Dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "45m": 2700,
    "1h": 3600,
    "2h": 7200,
    "3h": 10800,
    "4h": 14400,
    "1d": 86400,
    "1w": 604800,
    "1M": 2592000,
}


class TvDatafeedFetcher:
    def __init__(self, *, raw_archive=None) -> None:
        self.raw_archive = raw_archive
        self._tv = TvDatafeed()

    def fetch_latest(self, *, symbol: str, exchange: str, timeframe: str, n_bars: int) -> pd.DataFrame:
        capture = self.raw_archive.request(
            source="tradingview", symbol=symbol, broker=exchange,
            timeframe=timeframe, requested_bars=n_bars,
        ) if self.raw_archive else nullcontext()
        with capture as raw_request:
            frame = self._tv.get_hist(
                symbol=symbol,
                exchange=exchange,
                interval=INTERVAL_MAP[timeframe],
                n_bars=int(n_bars),
                raw_request=raw_request,
            )
            if raw_request is not None:
                raw_request.frame(frame)
        # The Go client already supplies UTC. Retain the older adapter's
        # compatibility handling for imported or injected naive frames.
        # tvDatafeed's old parser called datetime.fromtimestamp() without a
        # timezone. Reverse that conversion using the actual host timezone;
        # runners in UTC must not inherit this workstation's Tehran offset.
        if frame is not None and not frame.empty:
            index = pd.DatetimeIndex(frame.index)
            if index.tz is None:
                source_tz = os.getenv("TVDATAFEED_NAIVE_TZ")
                frame = frame.copy()
                if source_tz:
                    frame.index = index.tz_localize(source_tz).tz_convert("UTC")
                else:
                    # datetime.timestamp() interprets naive datetimes in the
                    # host's local timezone, including historical DST offsets.
                    seconds = []
                    for value in index.to_pydatetime():
                        epoch = value.timestamp()
                        if value.replace(fold=1 - value.fold).timestamp() != epoch:
                            raise ValueError(
                                "Provider returned an ambiguous naive local time at a DST boundary; "
                                "use a UTC host rather than guessing its timestamp"
                            )
                        seconds.append(epoch)
                    frame.index = pd.DatetimeIndex(pd.to_datetime(seconds, unit="s", utc=True), name=index.name)
        return frame


def compute_time_n_bars(
    *,
    existing_df: pd.DataFrame,
    timeframe: str,
    overlap_bars: int,
    initial_bars: int,
    max_bars: int,
) -> int:
    if existing_df.empty:
        return max(1, min(initial_bars, max_bars))

    tf_sec = TIMEFRAME_SECONDS.get(timeframe)
    if not tf_sec:
        return max(1, min(initial_bars, max_bars))

    last_ts_sec = float(existing_df["ts"].max())
    last_dt = datetime.fromtimestamp(last_ts_sec, tz=timezone.utc)
    now_utc = datetime.now(timezone.utc)
    delta_sec = max(0.0, (now_utc - last_dt).total_seconds())
    gap_bars = int(math.ceil(delta_sec / tf_sec))

    n_bars = gap_bars + max(1, overlap_bars)
    n_bars = max(overlap_bars * 3, n_bars)
    return max(1, min(int(n_bars), int(max_bars)))

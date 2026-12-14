#!/usr/bin/env python3
"""Archive normal gold 1R as Phantom v2 reference input; never merge it."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from collector.pipeline.config import load_jobs, resolve_symbol_exchange
from collector.pipeline.raw_archive import GOLD_1R_CAPTURE_PURPOSE, GOLD_1R_RAW_PATH, RawArchive, RawArchiveError
from collector.pipeline.weekly import atomic_json
from collector.pipeline.ws_fetcher import TradingViewWSFetcher
from scripts.gold_session import market_status

DEFAULT_BARS = 12_000
logger = logging.getLogger(__name__)


def gold_markets(config_path):
    markets = set()
    for job in load_jobs(config_path):
        if job.source not in {"tradingview", "tv"} or job.timeframe.upper() != "100R":
            continue
        if "XAUUSD" not in job.symbol.split(":"):
            continue
        symbol, broker = resolve_symbol_exchange(job)
        if symbol == "XAUUSD":
            markets.add((broker, symbol))
    return sorted(markets)


def collect_gold_1r(config_path, raw_root, *, at, closures=(), bars=DEFAULT_BARS,
                    fetcher_factory=TradingViewWSFetcher):
    if not 2 <= bars <= 30_000:
        raise ValueError("Gold 1R history request must be between 2 and 30000 bars")
    markets = gold_markets(config_path)
    session = market_status(at, closures)
    mode = {"purpose": GOLD_1R_CAPTURE_PURPOSE, "timeframe": "1R", "phantomBars": False, "raw_only": True}
    summary = {**mode, "session": session, "markets": [], "failed": []}
    if not markets or not session["is_open"]:
        summary["skip_reason"] = "no enabled TradingView XAUUSD 100R jobs" if not markets else session["reason"]
        return summary

    with RawArchive(raw_root / GOLD_1R_RAW_PATH, config_path=config_path) as archive:
        archive.record({}, "capture_mode", json.dumps(mode).encode())
        fetcher = fetcher_factory(timeout_sec=75, page_step=5_000, phantom_bars=False, raw_archive=archive)
        for broker, symbol in markets:
            market = f"{broker}:{symbol}"
            logger.info("Capturing %s normal 1R requested=%d", market, bars)
            try:
                frame = fetcher.fetch_latest_range(symbol=symbol, broker=broker, timeframe="1R", n_bars=bars)
                if len(frame) < 2:
                    raise ValueError("Need at least one potentially closed 1R bar")
                first, last = float(frame.ts.iloc[0]), float(frame.ts.iloc[-1])
                covered_seconds = last - first
                if len(frame) < bars or covered_seconds < 1800:
                    logger.warning("%s 1R short snapshot: rows=%d/%d span=%.1fs", market, len(frame), bars, covered_seconds)
                summary["markets"].append({"market": market, "requested": bars, "rows": len(frame),
                                           "first_ts": first, "last_ts": last, "span_seconds": covered_seconds})
            except RawArchiveError:
                raise
            except Exception:
                logger.exception("Could not capture %s normal 1R", market)
                summary["failed"].append(market)
    summary["archive"] = str(archive.run_dir)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--raw-root", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--bars", type=int, default=DEFAULT_BARS)
    parser.add_argument("--closures", type=Path, default=ROOT / "config/gold_market_closures.json")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    summary = collect_gold_1r(args.config, args.raw_root, at=datetime.now(timezone.utc).isoformat(),
                              closures=json.loads(args.closures.read_text())["closures"], bars=args.bars)
    atomic_json(args.summary, summary)
    print(json.dumps(summary, indent=2))
    return int(bool(summary["failed"]))


if __name__ == "__main__":
    sys.exit(main())

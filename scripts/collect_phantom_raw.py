#!/usr/bin/env python3
"""Capture server phantom snapshots separately; never read or write merged prices."""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sys

import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collector.pipeline.raw_archive import RawArchive, RawArchiveError, verify_archive
from collector.pipeline.ws_fetcher import TradingViewWSFetcher

logger = logging.getLogger(__name__)


def range_requests(run_dir):
    """Select the last attempt per range market, including failed normal requests."""
    manifest = verify_archive(run_dir)
    selected = {}
    for batch in pq.ParquetFile(run_dir / "data.parquet").iter_batches(batch_size=64):
        for row in batch.to_pylist():
            if row["kind"] == "request" and row["timeframe"].upper().endswith("R"):
                selected[(row["broker"], row["symbol"], row["timeframe"])] = row
    return manifest, list(selected.values())


def collect_phantom(raw_root, config_path, *, fetcher_factory=TradingViewWSFetcher):
    directories = sorted(raw_root.glob("tradingview/*/*/manifest.json"))
    if not directories:
        raise ValueError("No sealed normal archive; cannot pair phantom captures")
    summary = {"ok": [], "failed": [], "archives": []}
    for manifest_path in directories:
        manifest, requests = range_requests(manifest_path.parent)
        with RawArchive(raw_root / "phantom", config_path=config_path) as archive:
            archive.record({}, "capture_mode", json.dumps({
                "phantomBars": True, "normal_run_id": manifest["run_id"],
                "normal_archive_sha256": manifest["sha256"],
                "normal_directory": str(manifest_path.parent),
            }).encode())
            fetcher = fetcher_factory(timeout_sec=int(os.getenv("TV_WS_TIMEOUT_SEC", "30")),
                page_step=int(os.getenv("TV_WS_PAGE_STEP", "2000")),
                raw_archive=archive, phantom_bars=True)
            for index, request in enumerate(requests, 1):
                pair_id = manifest["run_id"] + ":" + request["request_id"]
                pair = {"pair_id": pair_id, "normal_request_id": request["request_id"],
                        "normal_request_started_at_utc": request["received_at"].isoformat(),
                        "phantom_request_id": f"r{archive.requests + 1:06d}",
                        "broker": request["broker"], "symbol": request["symbol"],
                        "timeframe": request["timeframe"], "requested_bars": request["requested_bars"]}
                archive.record({}, "paired_request", json.dumps(pair).encode())
                logger.info("phantom capture %s/%s pair=%s market=%s:%s tf=%s bars=%s",
                    index, len(requests), pair_id, request["broker"], request["symbol"],
                    request["timeframe"], request["requested_bars"])
                try:
                    frame = fetcher.fetch_latest_range(symbol=request["symbol"], broker=request["broker"],
                        timeframe=request["timeframe"], n_bars=request["requested_bars"])
                    summary["ok"].append({**pair, "rows": len(frame)})
                except RawArchiveError:
                    raise
                except Exception as exc:
                    logger.exception("Phantom capture failed pair=%s; continuing other markets", pair_id)
                    summary["failed"].append({**pair, "error": f"{type(exc).__name__}: {exc}"})
        summary["archives"].append(str(archive.run_dir))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--summary", required=True, type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    summary = collect_phantom(args.raw_root.resolve(), args.config.resolve())
    args.summary.write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    if summary["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

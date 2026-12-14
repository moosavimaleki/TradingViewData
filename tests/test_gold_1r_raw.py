import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pandas as pd
import yaml

from backfill.replay_raw_weeks import load_run, replay
from collector.pipeline.raw_archive import GOLD_1R_RAW_PATH, RawArchive, verify_archive
from collector.pipeline.weekly import unpack_bundle
from collector.pipeline.ws_fetcher import TradingViewWSFetcher, _ws_frame
from scripts import collect_gold_1r_raw as reference, weekly_pipeline

OPEN = "2026-12-14T08:30:00Z"
CONFIG = Path("config/collect_jobs_gold_100r.json")


def test_reference_archive_wire_roundtrip_and_verified_bundle(tmp_path, monkeypatch):
    bars = [[1797236400.0, 100.00, 100.01, 100.00, 100.01, 3.0],
            [1797236400.001, 100.05, 100.05, 100.04, 100.04, 2.0]]

    async def receive(self, *, symbol, interval, n_bars, raw_request):
        assert (symbol, interval, n_bars, self.phantom_bars, self.page_step) == ("BLACKBULL:XAUUSD", "1R", 12000, False, 5000)
        raw_request.archive.record(raw_request.fields, "series_definition",
                                   b'={"inputs":{"phantomBars":false,"range":1}}')
        for event in [
            {"m": "timescale_update", "p": ["cs", {"s1": {"s": [{"i": i, "v": v} for i, v in enumerate(bars)]}}]},
            {"m": "series_completed", "p": ["cs", "s1"]},
        ]:
            raw_request.message(_ws_frame(json.dumps(event)))
        return pd.DataFrame(bars, columns=["ts", "open", "high", "low", "close", "volume"])

    monkeypatch.setattr(TradingViewWSFetcher, "_fetch_bars_ws", receive)
    raw = tmp_path / "raw"
    summary = reference.collect_gold_1r(CONFIG, raw, at=OPEN)
    directory = Path(summary["archive"])
    assert directory.parents[2] == raw / GOLD_1R_RAW_PATH
    assert summary["markets"][0]["rows"] == len(bars)
    assert not summary["failed"] and not (raw / "tradingview").exists()
    metadata, items = load_run(directory)
    assert metadata["replay_reference_only"] and not metadata.get("replay_phantom")
    assert items[0]["frame"].ts.tolist() == [v[0] for v in bars]
    recovery = tmp_path / "recovery"
    replay([directory], recovery, workers=1)
    assert not (recovery / "weekly").exists()

    def upload(path, remote, *, immutable):
        assert immutable
        assert remote.endswith("/raw-bundles/2026-12-14/test-1.zip")
        restored = tmp_path / "restored"
        unpack_bundle(path, restored, kind="raw")
        assert verify_archive(restored / directory.relative_to(tmp_path))["sha256"] == metadata["sha256"]
        return {"remote": remote}

    monkeypatch.setattr(weekly_pipeline, "upload", upload)
    weekly_pipeline.ship(SimpleNamespace(data_root=tmp_path, kind="raw", run_id="test-1",
                                         date="2026-12-14", remote="test:", receipt=tmp_path / "receipt.json"))


def test_market_filters_calendar_and_request_failure(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps({"jobs": [
        {"symbol": "XAUUSD:BLACKBULL", "timeframe": "100r"},
        {"symbol": "XAUUSD", "broker": "PEPPERSTONE", "timeframe": "100R"},
        {"symbol": "XAUUSD", "broker": "OTHER", "timeframe": "100R", "enabled": False},
        {"symbol": "XAUUSD", "broker": "FOREXCOM", "timeframe": "100R", "source": "faraz"},
        {"symbol": "XAUUSD", "broker": "OANDA", "timeframe": "10R"},
    ]}))
    raw = tmp_path / "raw"
    closed = reference.collect_gold_1r(path, raw, at="2026-12-12T08:30:00Z")
    assert closed["skip_reason"] == "weekend closed" and not raw.exists()

    class Fetcher:
        def __init__(self, *, raw_archive, **options):
            self.archive = raw_archive

        def fetch_latest_range(self, **job):
            if job["broker"] == "BLACKBULL":
                raise TimeoutError("test")
            return pd.DataFrame({"ts": [1.0, 1801.0]})

    result = reference.collect_gold_1r(path, raw, at=OPEN, fetcher_factory=Fetcher)
    assert result["failed"] == ["BLACKBULL:XAUUSD"]
    assert [row["market"] for row in result["markets"]] == ["PEPPERSTONE:XAUUSD"]
    assert verify_archive(Path(result["archive"]))


def test_finalizer_covers_interrupted_reference_archive(tmp_path):
    archive = RawArchive(tmp_path / GOLD_1R_RAW_PATH, config_path=CONFIG)
    assert not (archive.run_dir / "manifest.json").exists()
    subprocess.run([sys.executable, "scripts/finalize_raw_archive.py", "--raw-root", str(tmp_path)],
                   check=True, capture_output=True)
    assert verify_archive(archive.run_dir)["run_id"] == archive.run_id


def test_workflow_backs_up_1r_before_publication_without_merging_it():
    workflow = yaml.safe_load(Path(".github/workflows/tvdatafeed-collect.yml").read_text())
    steps = workflow["jobs"]["run"]["steps"]
    index = {s["id"]: i for i, s in enumerate(steps) if "id" in s}
    assert index["collect"] < index["collect_gold_1r"] < index["seal_raw"] < index["push_raw"]
    capture = steps[index["collect_gold_1r"]]
    assert "steps.collect.outcome" in capture["if"]
    assert '--config "$EFFECTIVE_CONFIG_PATH"' in capture["run"]
    assert "gold_1r_raw_summary.json" in steps[index["upload_summary"]]["with"]["path"]
    assert reference.gold_markets(CONFIG) == [("BLACKBULL", "XAUUSD")]

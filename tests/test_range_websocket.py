from __future__ import annotations

import asyncio
import json

import pytest

from collector.pipeline import ws_fetcher


def run_snapshot(monkeypatch, *, rows=None, delta=None, completed=True, n_bars=2, raw_archive=None, phantom_bars=False, sent=None, page_step=2000):
    class Clock:
        now = 0.0

        def time(self):
            return self.now

    clock = Clock()

    class Socket:
        def __init__(self):
            self.messages = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def send(self, raw):
            request = json.loads(ws_fetcher._ws_decode(raw)[0])
            if sent is not None:
                sent.append(request)
            if request["m"] != "create_series":
                return
            session, series = request["p"][:2]
            self.messages.append({"m": "timescale_update", "p": [session, {
                series: {"s": rows if rows is not None else [
                    {"i": 0, "v": [1000, 1, 2, 0, 1.5, 10]},
                    {"i": 1, "v": [1000, 2, 3, 1, 2.5, 20]},
                ]},
            }]})
            if delta:
                self.messages.append({"m": "du", "p": [session, {series: delta}]})
            if completed:
                self.messages.append({"m": "series_completed", "p": [session, series]})

        async def recv(self):
            if self.messages:
                return json.dumps(self.messages.pop(0))
            clock.now += 1000
            raise asyncio.TimeoutError

    monkeypatch.setattr(ws_fetcher.time, "time", clock.time)
    monkeypatch.setattr(ws_fetcher.websockets, "connect", lambda *args, **kwargs: Socket())
    return ws_fetcher.TradingViewWSFetcher(timeout_sec=30, page_step=page_step, raw_archive=raw_archive, phantom_bars=phantom_bars).fetch_latest_range(
        symbol="TEST", broker="TEST", timeframe="100R", n_bars=n_bars
    )


@pytest.mark.parametrize('enabled', [False, True])
def test_phantom_mode_is_an_explicit_server_request(monkeypatch, enabled):
    sent=[]
    run_snapshot(monkeypatch, phantom_bars=enabled, sent=sent)
    resolve=next(message for message in sent if message['m']=='resolve_symbol')
    definition=json.loads(resolve['p'][2][1:])
    assert definition['inputs']['phantomBars'] is enabled


@pytest.mark.parametrize('enabled', [False, True])
def test_raw_preserves_actual_server_mode(monkeypatch, tmp_path, enabled):
    import pyarrow.parquet as pq
    from collector.pipeline.raw_archive import RawArchive, verify_archive

    config = tmp_path / 'jobs.json'
    config.write_text('{"jobs": []}')
    with RawArchive(tmp_path / 'raw', config_path=config) as archive:
        run_snapshot(monkeypatch, raw_archive=archive, phantom_bars=enabled)
    verify_archive(archive.run_dir)
    events = pq.read_table(archive.run_dir / 'data.parquet').to_pylist()
    definition = next(e for e in events if e['kind']=='series_definition')
    assert json.loads(definition['payload'].decode()[1:])['inputs']['phantomBars'] is enabled
    assert any(e['kind']=='ws_text' for e in events)
    assert any(e['kind']=='frame_arrow' for e in events)


def test_timeout_with_some_bars_is_not_a_completed_snapshot(monkeypatch):
    with pytest.raises(RuntimeError, match="complete"):
        run_snapshot(monkeypatch, completed=False)


def test_uncompleted_history_page_cannot_reuse_initial_page_completion(monkeypatch):
    with pytest.raises(RuntimeError, match="page did not complete"):
        run_snapshot(monkeypatch, n_bars=3)


def test_missing_series_indexes_are_not_silently_accepted(monkeypatch):
    with pytest.raises(RuntimeError, match="gap"):
        run_snapshot(monkeypatch, rows=[
            {"i": 0, "v": [1000, 1, 2, 0, 1.5, 10]},
            {"i": 2, "v": [1001, 2, 3, 1, 2.5, 20]},
        ])


def test_original_fractional_server_seconds_are_available_without_datetime_roundtrip(monkeypatch):
    stamp=1795168473.001
    frame=run_snapshot(monkeypatch,rows=[
        {'i':0,'v':[stamp,1,2,0,1.5,10]}, {'i':1,'v':[stamp,2,3,1,2.5,20]}])
    assert frame.ts.tolist()==[stamp,stamp]
    from collector.pipeline.normalize import normalize_frame
    assert normalize_frame(frame,drop_latest_candle=False,is_range=True).ts.tolist()==[stamp,stamp]


def test_projections_cannot_overwrite_regular_bars_or_same_second_order(monkeypatch):
    frame = run_snapshot(monkeypatch, delta={
        "ns": {"indexes": [0, 1], "d": json.dumps({"data": {"bars": [
            {"open": 1, "high": 2, "low": 0, "close": 1.75, "volume": 11},
            {"open": 2, "high": 3, "low": 1, "close": 2.75, "volume": 21},
        ]}})},
        "lbs": {"bar_close_time": 1000},
    })
    assert frame["bar_index"].tolist() == [0, 1]
    assert frame["timestamp"].nunique() == 1
    assert frame["close"].tolist() == [1.5, 2.5]
    assert frame["volume"].tolist() == [10, 20]


def test_real_nochange_delta_does_not_invalidate_a_completed_snapshot(monkeypatch):
    # Captured from TradingView on 2026-11-09, including its empty d string.
    frame = run_snapshot(monkeypatch, delta={
        "s": [], "ns": {"d": "", "indexes": "nochange"},
        "lbs": {"bar_close_time": 1000},
    })
    assert frame["close"].tolist() == [1.5, 2.5]


def test_projection_metadata_does_not_invalidate_regular_series(monkeypatch):
    frame = run_snapshot(monkeypatch, delta={
            "ns": {"indexes": [0, 1], "d": json.dumps({"data": {"bars": [
                {"open": 1, "high": 2, "low": 0, "close": 1.75, "volume": 11},
            ]}})},
            "lbs": {"bar_close_time": 1000},
        })
    assert frame['close'].tolist() == [1.5, 2.5]


def test_projection_only_response_cannot_invent_confirmed_bars(monkeypatch):
    with pytest.raises(RuntimeError, match="No bars"):
        run_snapshot(monkeypatch, rows=[], page_step=0, delta={
            "ns": {"indexes": [0, 1], "d": json.dumps({"data": {"bars": [
                {"open": 1, "high": 2, "low": 0, "close": 1.75, "volume": 11},
                {"open": 2, "high": 3, "low": 1, "close": 2.75, "volume": 21},
            ]}})},
            "lbs": {"bar_close_time": 1000},
        })


def test_real_capture_hook_preserves_messages_before_parser_failure(monkeypatch, tmp_path):
    import pyarrow.parquet as pq
    from collector.pipeline.raw_archive import RawArchive, verify_archive

    config = tmp_path / "config.json"
    config.write_text('{"jobs": []}')
    with pytest.raises(RuntimeError, match="series bars"):
        with RawArchive(tmp_path / "raw", config_path=config) as archive:
            run_snapshot(monkeypatch, raw_archive=archive, delta={
                "s": [{"i": 2, "v": [1001]}],
            })
    verify_archive(archive.run_dir)
    rows = pq.read_table(archive.run_dir / "data.parquet").to_pylist()
    messages = [json.loads(row["payload"]) for row in rows if row["kind"] == "ws_text"]
    assert [msg["m"] for msg in messages] == ["timescale_update", "du"]
    assert json.loads(rows[-1]["payload"])["status"] == "failed"


@pytest.mark.parametrize('phantom', [False, True])
def test_new_projection_indexes_without_timestamps_preserved_only_in_wire(monkeypatch, tmp_path, phantom):
    import pyarrow.parquet as pq
    from collector.pipeline.raw_archive import RawArchive, verify_archive

    config = tmp_path / 'jobs.json'
    config.write_text('{"jobs": []}')
    delta = {'ns': {'indexes': [2, 3], 'd': json.dumps({'data': {'bars': [
        {'open': 100, 'high': 101, 'low': 99, 'close': 100, 'volume': 0},
        {'open': 101, 'high': 102, 'low': 100, 'close': 101, 'volume': 0},
    ]}})}, 'lbs': {'bar_close_time': 999999}}
    with RawArchive(tmp_path / 'raw', config_path=config) as archive:
        frame = run_snapshot(monkeypatch, raw_archive=archive, phantom_bars=phantom, delta=delta)
    assert frame['bar_index'].tolist() == [0, 1]
    assert frame['close'].tolist() == [1.5, 2.5]
    verify_archive(archive.run_dir)
    events = pq.read_table(archive.run_dir / 'data.parquet').to_pylist()
    wire = [json.loads(e['payload']) for e in events if e['kind']=='ws_text']
    assert next(m['p'][1]['s1'] for m in wire if m['m']=='du') == delta


def test_regular_delta_is_applied_even_when_message_has_projection(monkeypatch):
    frame = run_snapshot(monkeypatch, delta={
        's': [{'i': 1, 'v': [1000, 3, 4, 2, 3.5, 22]}],
        'ns': {'indexes': [1], 'd': 'unparsed preview'},
    })
    assert frame['close'].tolist() == [1.5, 3.5]
    assert frame['volume'].tolist() == [10, 22]


def test_single_new_projection_cannot_borrow_lbs_time(monkeypatch):
    frame = run_snapshot(monkeypatch, delta={
        'ns': {'indexes': [2], 'd': json.dumps({'data': {'bars': [
            {'open': 100, 'high': 101, 'low': 99, 'close': 100},
        ]}})}, 'lbs': {'bar_close_time': 999999},
    })
    assert frame['bar_index'].tolist() == [0, 1]

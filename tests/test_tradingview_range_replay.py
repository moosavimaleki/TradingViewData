import importlib.util
from pathlib import Path
import sys

import pytest

spec = importlib.util.spec_from_file_location('range_replay_test_module',
    Path(__file__).resolve().parents[1] / 'backfill/tradingview_range_replay.py')
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


def test_full_range_active_bar_closes_on_escape_and_next_open_is_one_tick_away():
    engine = module.RangeReplay()
    assert not engine.push(100.)
    assert not engine.push(101.)
    assert not engine.push(100.5)
    bars = engine.push(101.5)
    assert len(bars) == 1 and bars[0].ohlc() == (100., 101., 100., 101.)
    assert engine.current.open == 101.01


def test_newly_inserted_bridge_fits_at_exact_width_with_separate_rule():
    engine = module.RangeReplay(width=100., tick=1.)
    engine.push(10000.)
    bars = engine.push(10201.)
    assert [b.ohlc() for b in bars] == [(10000., 10100., 10000., 10100.),
                                       (10101., 10201., 10101., 10201.)]
    assert [b.is_virtual_bridge for b in bars] == [False, True]
    assert engine.current.open == 10202.


def test_phantom_off_reopens_at_source_point_and_keeps_price_jump():
    engine = module.RangeReplay(phantoms=False)
    engine.push(100.)
    bars = engine.push(110.)
    assert len(bars) == 1
    assert bars[0].close == 101.
    assert engine.current.open == engine.current.close == 110.


def test_direction_path_is_declared_and_invalid_ohlc_is_rejected():
    assert module.ohlc_path([100., 102., 99., 101.]) == [100., 99., 102., 101.]
    assert module.ohlc_path([100., 101., 98., 99.]) == [100., 101., 98., 99.]
    with pytest.raises(ValueError):
        module.ohlc_path([103., 102., 100., 101.])


def test_historical_native_0804_boundary_keeps_virtual_direction_on_reversal():
    # Integer-valued scaled fixture isolates the fresh bridge >= condition.
    engine = module.RangeReplay(width=100., tick=1.)
    engine.current = module.RangeBar(409281., 409282., 409182., 409182., 0, 0, 0, 0, 1)
    bars = engine.push(409081.)
    assert len(bars) == 2
    assert bars[-1].ohlc() == (409181., 409181., 409081., 409081.)
    assert bars[-1].is_virtual_bridge
    assert engine.current.open == 409080.
    engine.push(409086.)
    bars = engine.push(409328.)
    assert bars[0].ohlc() == (409080., 409180., 409080., 409180.)


def test_source_ohlc_is_not_mutated():
    rows = [(1000., 100., 103., 99., 102.), (2000., 110., 111., 109., 110.)]
    before = rows.copy()
    bars, last = module.replay_ohlc(rows)
    assert rows == before and bars and last
    assert all(abs(b.high - b.low - 1.) < 1e-8 for b in bars)


def test_historical_display_clock_offsets_are_labels_not_quote_times():
    bars, last = module.replay_ohlc([(1_700_000_000_000., 100., 105., 99., 101.),
                                   (1_700_000_060_000., 110., 111., 109., 111.)])
    result = module.historical_display_times(bars + [last])
    assert result[0] == 1_700_000_000_000.
    assert result[1] == result[0] + 1
    assert all(b > a for a, b in zip(result, result[1:]))
    assert any(b.source_start_time_ms < t for b, t in zip(bars + [last], result))


@pytest.mark.parametrize('width,tick', [(0., .01), (1., 0.), (1., 2.), (float('nan'), .01)])
def test_invalid_width_or_tick_rejected(width, tick):
    with pytest.raises(ValueError):
        module.RangeReplay(width=width, tick=tick)

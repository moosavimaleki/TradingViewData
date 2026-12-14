import pytest

from backfill.gold_phantom import fine_events, minute_events, replay
from scripts.check_gold_phantom import compare


def test_anchored_descending_jump_closes_the_exact_width_bridge():
    # 2026-12-10 02:21 UTC: repeated subtraction yields 3759.4999999999995
    # instead of 3759.5 for the final bridge open, changing the entire path.
    result = list(replay([(0, 376253, 7), (1000, 375850, 11)]))
    assert result == [
        (0, 376253, 376253, 376153, 376153, 18),
        (1000, 376152, 376152, 376052, 376052, 0),
        (1001, 376051, 376051, 375951, 375951, 0),
        (1002, 375950, 375950, 375850, 375850, 0),
    ]


def test_active_width_waits_for_escape_and_ordinary_range_does_not_bridge():
    events = [(1000, 10000, 4), (2000, 10100, 6), (3000, 10500, 7)]
    assert list(replay(events[:2])) == []
    assert list(replay(events, phantom=False)) == [(1000, 10000, 10100, 10000, 10100, 17)]
    assert [b[-1] for b in replay(events)] == [17, 0, 0, 0]


def test_minute_volume_path_and_reopen_do_not_import_future_volume():
    minutes = [(0, 10020, 10070, 10000, 10005, 11)]
    events = list(minute_events(minutes, reopen=(300000, 10120)))
    assert events == [(0, 10020, 3), (0, 10070, 3), (0, 10000, 3), (0, 10005, 2), (300000, 10120, 1)]
    assert list(replay(events)) == [(0, 10020, 10100, 10000, 10100, 12)]
    with pytest.raises(ValueError, match='gap'):
        list(minute_events(minutes + [(120000, 10000, 10001, 10000, 10000, 1)]))


def test_fine_volume_alignment_preserves_zero_rows_and_times_later_crossing():
    def bars(width):
        return [(i * 1000, 10000 + i * 120, 10000 + i * 120 + width,
                 10000 + i * 120, 10000 + i * 120 + width, 10) for i in range(1, 13)]

    unit, ten, hundred = bars(1), bars(10), bars(100)
    ten.insert(0, (0, 9900, 9910, 9900, 9910, 10))
    unit[0] = (1000, 10120, 10121, 10120, 10120, 10)
    unit.insert(1, (1999, 10238, 10239, 10238, 10239, 0))
    hundred[0] = (*hundred[0][:-1], 4)
    hundred.insert(1, (1500, 10121, 10221, 10121, 10221, 6))
    events, offsets = fine_events(unit, ten, hundred)
    assert offsets['100R']['inserted_opens'] == 1
    assert events[1:5] == [(1000, 10120, 10), (1000, 10121, 4), (1000, 10238, 6), (2000, 10240, 0)]
    with pytest.raises(ValueError, match='volume anchors'):
        fine_events(unit, ten, hundred[:4])


def test_score_detects_extra_rows_and_wrong_same_time_order():
    a = (1000, 10000, 10100, 10000, 10100, 2)
    b = (1000, 10101, 10101, 10001, 10001, 0)
    assert compare([a, b], [a, b], 0, 2000)['identical_sequence']
    assert compare([a, b], [a, b, b], 0, 2000)['unmatched_model'] == 1
    assert compare([a, b], [b, a], 0, 2000)['exact_ordered_utc_ohlcv'] == 1

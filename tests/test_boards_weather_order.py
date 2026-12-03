"""Show now with a weather block: forecast order, the 25 s wait, one gap bypass."""

from __future__ import annotations

from datetime import timedelta

import pytest

from blocksamples import forecast
from test_app_boards import (
    NOON,
    Rig,
    a_board,
    control,
    hold_view,
    window,
)

WX = a_board("wx", blocks=("weather", "time", None, None, None, None))
PLAIN = a_board("desk", blocks=("time", "temp", "garage", None, None, None))


def at(seconds):
    return NOON + timedelta(seconds=seconds)


def show_now(rig, board="wx", seq=7, boards=None):
    rig.sources.control = control(boards=boards or [WX, PLAIN], schedule=[])
    rig.sources.art_view_hold = hold_view(seq=seq, board=board)


def forecast_arrives(rig, when):
    rig.sources.forecast_obj = forecast()
    rig.sources.forecast_at = when


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_a_fresh_show_board_counts_for_the_forecast_in_the_same_cycle(rig):
    show_now(rig)
    rig.run(at(0))
    assert rig.sources.forecast_pinned_weather is True


def test_the_first_show_board_waits_for_the_forecast_then_pushes(rig):
    show_now(rig)
    assert not rig.run(at(0))
    assert not rig.run(at(10))
    assert not rig.run(at(20))
    assert rig.pushes() == 0
    forecast_arrives(rig, at(22))
    assert rig.run(at(30))
    assert rig.frame()["applied_seq"] == 7
    assert rig.frame()["screen"] == "board"


def test_the_forecast_in_the_first_cycle_pushes_at_once(rig):
    show_now(rig)
    forecast_arrives(rig, NOON)
    assert rig.run(at(0))
    assert rig.frame()["applied_seq"] == 7


def test_without_a_forecast_it_pushes_at_25_seconds_with_what_it_has(rig):
    show_now(rig)
    for second in (0, 10, 20, 24):
        assert not rig.run(at(second))
    assert rig.run(at(25))
    assert rig.frame()["applied_seq"] == 7


def test_a_board_without_weather_pushes_at_once(rig):
    show_now(rig, board="desk")
    assert rig.run(at(0))
    assert rig.frame()["applied_seq"] == 7


@pytest.mark.parametrize("kind", ["scheduled", "pinned"])
def test_scheduled_and_pinned_boards_do_not_wait(rig, kind):
    if kind == "scheduled":
        rig.sources.control = control(boards=[WX], schedule=[window(board="wx")])
    else:
        from nightstand.sources.framecontrol import Pin

        pin = Pin(what="board", piece=None, until=None, seq=2, set_at=None, board="wx")
        rig.sources.control = control(boards=[WX], schedule=[], pin=pin)
    assert rig.run(at(0))
    assert rig.frame()["screen"] == "board"


def test_the_wait_is_per_hold_and_a_later_hold_waits_again(rig):
    show_now(rig, seq=7)
    assert not rig.run(at(0))
    assert rig.run(at(25))
    show_now(rig, seq=8)
    assert not rig.run(at(60))  # first sight of hold 8
    assert rig.run(at(85))


def test_a_clock_that_steps_back_does_not_wait_forever(rig):
    show_now(rig)
    assert not rig.run(at(0))
    assert rig.run(at(-3600))


def test_the_forecast_arriving_under_a_hold_bypasses_the_gap_once(rig):
    show_now(rig)
    assert not rig.run(at(0))
    assert rig.run(at(25))  # pushed with a stale weather tile
    assert rig.pushes() == 1
    forecast_arrives(rig, at(30))
    assert rig.run(at(40))  # inside the 5 minute gap, still pushed
    assert rig.pushes() == 2
    # The forecast changes later in the same hold: an ordinary change, held.
    rig.sources.forecast_obj = forecast(now_temp=44)
    assert not rig.run(at(60))
    assert rig.run(at(40 + 300))


def test_a_second_stale_to_live_flip_in_one_hold_does_not_bypass_again(rig):
    show_now(rig)
    assert not rig.run(at(0))
    assert rig.run(at(25))
    forecast_arrives(rig, at(30))
    assert rig.run(at(40))
    rig.sources.forecast_obj = None
    rig.sources.forecast_at = None
    assert not rig.run(at(60))  # going stale again waits for the gap
    forecast_arrives(rig, at(70))
    assert not rig.run(at(80))  # no second bypass for this hold


def test_a_scheduled_board_gets_no_bypass_for_the_forecast(rig):
    rig.sources.control = control(boards=[WX], schedule=[window(board="wx")])
    assert rig.run(at(0))
    forecast_arrives(rig, at(30))
    assert not rig.run(at(40))
    assert rig.run(at(300))


def test_a_failing_forecast_never_raises_and_never_blanks(rig):
    show_now(rig)
    rig.sources.forecast_obj = None  # the source swallowed its failure
    for second in (0, 10, 20):
        assert rig.run(at(second)) is False
    assert rig.run(at(30))
    assert rig.display.shown or rig.display.regions


def test_the_hold_applied_seq_is_written_once_the_board_is_on_the_panel(rig):
    show_now(rig)
    assert not rig.run(at(0))
    assert "applied_seq" not in rig.frame()  # pending only, nothing confirmed
    assert rig.frame()["pending"]["state"] == "changing"
    forecast_arrives(rig, at(5))
    assert rig.run(at(10))
    assert rig.frame()["applied_seq"] == 7

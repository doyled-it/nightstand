"""Schedule windows, alternation, hold, pin and precedence for boards."""

from __future__ import annotations

from datetime import timedelta

import pytest

from nightstand import rules
from nightstand.rules import BoardHold, Context
from nightstand.sources.framecontrol import Board, Pin, ScheduleEntry
from test_rules import (
    a_forecast,
    a_track,
    an_art_piece,
    final_game,
    la,
    live_game,
    make_config,
)

# 2026-11-30 is a Monday.
MON = (2026, 11, 30)
TUE = (2026, 12, 1)
SUN = (2026, 11, 29)


def board(board_id="desk"):
    return Board(id=board_id, name=board_id.title(), layout="six", slots=(None,) * 6)


def entry(
    start="09:00",
    end="17:00",
    days=(0, 1, 2, 3, 4),
    alt=None,
    board="desk",
    entry_id="s1",
):
    return ScheduleEntry(
        id=entry_id,
        board=board,
        days=days,
        start=start,
        end=end,
        alternate_art_minutes=alt,
    )


def ctx(schedule=(), boards=None, hold=None, art=True, **kw):
    return Context(
        boards=tuple(boards) if boards is not None else (board(),),
        schedule=tuple(schedule),
        board_hold=hold,
        art=an_art_piece() if art else None,
        **kw,
    )


CFG = make_config()


def screen(now, c, pin=None, cfg=CFG):
    return rules.decide(now, cfg, c, pin).screen


# --- windows ------------------------------------------------------------------


@pytest.mark.parametrize(
    "when, expected",
    [
        (la(*MON, 8, 59), "art"),
        (la(*MON, 9, 0), "board"),  # start inclusive
        (la(*MON, 16, 59), "board"),
        (la(*MON, 17, 0), "art"),  # end exclusive
        (la(*SUN, 12, 0), "art"),  # not a listed day
    ],
)
def test_window_edges_and_days(when, expected):
    assert screen(when, ctx([entry()])) == expected


@pytest.mark.parametrize(
    "when, expected",
    [
        (la(*MON, 21, 59), "art"),
        (la(*MON, 22, 0), "board"),
        (la(*MON, 23, 59), "board"),
        (la(*TUE, 0, 0), "board"),  # spills into Tuesday
        (la(*TUE, 5, 59), "board"),
        (la(*TUE, 6, 0), "art"),
    ],
)
def test_window_wrapping_midnight_belongs_to_its_start_day(when, expected):
    monday_night = entry(start="22:00", end="06:00", days=(0,))
    assert screen(when, ctx([monday_night])) == expected


def test_a_wrapped_window_does_not_start_on_an_unlisted_day():
    monday_night = entry(start="22:00", end="06:00", days=(0,))
    # Tuesday 23:00 is Tuesday's own start, and Tuesday is not listed.
    assert screen(la(*TUE, 23, 0), ctx([monday_night])) == "art"


def test_sunday_night_spills_into_monday():
    sunday_night = entry(start="22:00", end="06:00", days=(6,))
    assert screen(la(*MON, 1, 0), ctx([sunday_night])) == "board"


def test_no_schedule_changes_nothing():
    assert screen(la(*MON, 10, 0), ctx([])) == "art"


def test_a_window_for_a_deleted_board_falls_back_to_art():
    assert screen(la(*MON, 10, 0), ctx([entry(board="gone")])) == "art"


def test_the_first_live_entry_wins_when_an_earlier_one_has_no_board():
    entries = [entry(board="gone", entry_id="s1"), entry(entry_id="s2")]
    assert screen(la(*MON, 10, 0), ctx(entries)) == "board"


def test_decision_names_the_board_and_epoch():
    d = rules.decide(la(*MON, 10, 0), CFG, ctx([entry()]))
    assert d.board == "desk"
    assert d.redraw_key[0] == "board" and d.redraw_key[1] == "desk"
    later = rules.decide(la(*MON, 12, 0), CFG, ctx([entry()]))
    assert later.redraw_key == d.redraw_key  # same window instance
    next_day = rules.decide(la(*TUE, 10, 0), CFG, ctx([entry()]))
    assert next_day.redraw_key != d.redraw_key  # a new window instance


# --- alternation --------------------------------------------------------------


@pytest.mark.parametrize(
    "minute, expected",
    [
        (0, "board"),  # board first, anchored at the window start
        (19, "board"),
        (20, "art"),
        (39, "art"),
        (40, "board"),
        (59, "board"),
        (60, "art"),
    ],
)
def test_alternation_phases_anchor_at_window_start(minute, expected):
    c = ctx([entry(alt=20)])
    now = la(*MON, 9, 0) + timedelta(minutes=minute)
    assert screen(now, c) == expected


def test_alternation_with_no_art_stays_on_the_board():
    c = ctx([entry(alt=20)], art=False)
    assert screen(la(*MON, 9, 25), c) == "board"


def test_alternation_anchor_is_the_start_for_a_wrapped_window():
    c = ctx([entry(start="22:00", end="06:00", days=(0,), alt=30)])
    assert screen(la(*TUE, 0, 15), c) == "board"  # 135 min in, phase 4
    assert screen(la(*TUE, 0, 45), c) == "art"  # 165 min in, phase 5


# --- precedence ---------------------------------------------------------------


def test_the_board_outranks_morning_weather_and_now_playing():
    c = ctx(
        [entry(start="06:00", end="09:00")],
        forecast=a_forecast(),
        now_playing=a_track(),
    )
    assert screen(la(*MON, 7, 0), c) == "board"
    outside = ctx([], forecast=a_forecast(), now_playing=a_track())
    assert screen(la(*MON, 7, 0), outside) == "split"


def test_a_live_game_still_wins_over_the_board():
    c = ctx([entry()], game=live_game())
    assert screen(la(*MON, 10, 0), c) == "game"


def test_a_recent_final_game_wins_but_an_old_one_does_not():
    now = la(*MON, 10, 0)
    recent = ctx([entry()], game=final_game(now - timedelta(minutes=10)))
    old = ctx([entry()], game=final_game(now - timedelta(hours=3)))
    assert screen(now, recent) == "game"
    assert screen(now, old) == "board"


def test_a_game_wins_during_the_art_phase_too():
    c = ctx([entry(alt=20)], game=live_game())
    assert screen(la(*MON, 9, 25), c) == "game"


# --- hold (show_board) --------------------------------------------------------


def test_a_hold_shows_the_board_outside_any_window_until_it_ends():
    until = la(*MON, 20, 10)
    c = ctx([], hold=BoardHold("desk", until, 5))
    assert screen(la(*MON, 20, 9), c) == "board"
    assert screen(until, c) == "art"  # the hold is over, the schedule resumes


def test_after_a_hold_the_schedule_resumes():
    until = la(*MON, 9, 10)
    c = ctx([entry(alt=20)], hold=BoardHold("desk", until, 5))
    assert screen(la(*MON, 9, 5), c) == "board"
    assert screen(la(*MON, 9, 25), c) == "art"  # alternation, not the hold


def test_a_hold_for_a_deleted_board_is_ignored():
    c = ctx([], hold=BoardHold("gone", la(*MON, 20, 10), 5))
    assert screen(la(*MON, 20, 0), c) == "art"


def test_a_game_wins_over_a_hold():
    c = ctx([], hold=BoardHold("desk", la(*MON, 20, 10), 5), game=live_game())
    assert screen(la(*MON, 20, 0), c) == "game"


def test_a_hold_shows_in_quiet_hours_because_the_decision_is_not_held_by_rules():
    c = ctx([], hold=BoardHold("desk", la(*MON, 23, 10), 5))
    d = rules.decide(la(*MON, 23, 0), CFG, c)
    assert d.screen == "board" and d.board == "desk"


# --- pin ----------------------------------------------------------------------


def board_pin(board_id="desk", until=None, seq=3):
    return Pin(
        what="board", piece=None, until=until, seq=seq, set_at=None, board=board_id
    )


def test_a_board_pin_bypasses_the_schedule():
    assert screen(la(*MON, 20, 0), ctx([]), board_pin()) == "board"
    assert screen(la(*MON, 12, 0), ctx([entry(alt=20)]), board_pin()) == "board"


def test_a_board_pin_shows_its_own_board_not_the_scheduled_one():
    boards = [board("desk"), board("other")]
    d = rules.decide(
        la(*MON, 10, 0), CFG, ctx([entry()], boards=boards), board_pin("other")
    )
    assert d.board == "other"


def test_a_board_pin_for_a_deleted_board_falls_back_to_the_schedule():
    assert screen(la(*MON, 20, 0), ctx([]), board_pin("gone")) == "art"
    assert screen(la(*MON, 10, 0), ctx([entry()]), board_pin("gone")) == "board"


def test_a_game_wins_over_a_board_pin():
    assert screen(la(*MON, 20, 0), ctx([], game=live_game()), board_pin()) == "game"


def test_another_pin_wins_over_a_scheduled_board():
    weather_pin = Pin(what="weather", piece=None, until=None, seq=1, set_at=None)
    c = ctx([entry()], forecast=a_forecast())
    assert screen(la(*MON, 10, 0), c, weather_pin) == "weather"


def test_a_pin_epoch_changes_with_its_seq():
    a = rules.decide(la(*MON, 20, 0), CFG, ctx([]), board_pin(seq=3))
    b = rules.decide(la(*MON, 20, 0), CFG, ctx([]), board_pin(seq=4))
    assert a.redraw_key != b.redraw_key


# --- looking ahead ------------------------------------------------------------


def test_board_wanted_inside_and_two_minutes_before_a_window():
    c = ctx([entry()])
    assert rules.board_wanted(la(*MON, 10, 0), CFG, c)
    assert rules.board_wanted(la(*MON, 8, 58), CFG, c)
    assert not rules.board_wanted(la(*MON, 8, 57), CFG, c)
    assert not rules.board_wanted(la(*MON, 18, 0), CFG, c)

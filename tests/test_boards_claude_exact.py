"""The Claude tile shows the exact percent; redraws stay sane by a minimum interval."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from blocksamples import LA, NOW, doc_for, view
from nightstand.boards import layouts
from nightstand.boards.redraw import (
    BOARD_FULL_REFRESH_S,
    CLAUDE_MIN_MINUTES,
    BoardDrawn,
    plan_board_redraw,
)
from nightstand.boards.shown import shown_value
from nightstand.sources.boarddata import BlockDoc

T0 = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
KEY = ("board", "desk", ("window", "s1", "2026-11-30T09:00:00"))
RESET = "2026-11-30T20:10Z"


def limits(five, week, reset=RESET):
    return {
        "limits": [
            {
                "id": "five_hour",
                "percent": five,
                "resets_at": "2026-11-30T20:10:00+00:00",
            },
            {"id": "weekly", "percent": week, "resets_at": "2026-12-04T09:00:00+00:00"},
        ]
    }


def reduce(five, week):
    d = BlockDoc(
        as_of=NOW - timedelta(seconds=30), stale_after_s=600, data=limits(five, week)
    )
    return shown_value("claude", {}, d, NOW, tz=LA, rect_size=(308, 105))


def test_reducer_keeps_the_exact_percent():
    assert reduce(9, 10)[1][0] == 9
    assert reduce(4, 10)[1][0] == 4
    assert reduce(9, 10) != reduce(8, 10)
    assert reduce(9.4, 10) == reduce(9, 10)  # a float rounds, so noise does not redraw


def test_tile_draws_the_exact_percent(monkeypatch):
    texts = []
    from PIL import ImageDraw

    orig = ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **k):
        texts.append(text)
        return orig(self, xy, text, *a, **k)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)
    from blocksamples import board_of
    from nightstand.screens.board import render_board

    data = doc_for("claude", NOW)
    data["limits"][0]["percent"] = 9
    data["limits"][1]["percent"] = 4
    board = board_of(
        "one-big-four", ["calendar", "time", "weather", "printer", "claude"]
    )
    layout = layouts.SLOTS["one-big-four"]
    views = [
        view(b, s, data=data if b == "claude" else None)
        for b, s in zip(
            ["calendar", "time", "weather", "printer", "claude"], layout, strict=True
        )
    ]
    render_board(board, "one-big-four", views, NOW, tz=LA)
    assert "9%" in texts and "4%" in texts


# --- the redraw interval ----------------------------------------------------


def vals(claude):
    return {0: ("calendar", "a"), 1: ("time", 9, 0), 6: claude}


def plan(
    now,
    new_claude,
    old_claude,
    *,
    gap=5,
    last=T0,
    other=None,
    last_full=None,
    **flags,
):
    new = vals(new_claude)
    if other:
        new[0] = other
    drawn = BoardDrawn(
        key=KEY,
        layout="dense",
        values=vals(old_claude),
        last_push=last,
        last_full=last_full or last,
    )
    return plan_board_redraw(
        key=KEY,
        layout="dense",
        values=new,
        drawn=drawn,
        now=now,
        gap_minutes=gap,
        last_push=last,
        **flags,
    )


def at(n):
    return T0 + timedelta(minutes=n)


def c(five, week=(10, RESET), reset=RESET):
    return ("claude", (five, reset), week)


def test_a_one_percent_move_waits_for_the_interval():
    assert CLAUDE_MIN_MINUTES == 15
    assert plan(at(6), c(10), c(9)) == ("none",)
    assert plan(at(14), c(10), c(9)) == ("none",)


def test_the_move_goes_out_once_the_interval_has_passed():
    assert plan(at(15), c(10), c(9))[0] == "region"


def test_crossing_a_color_threshold_is_not_held():
    assert plan(at(6), c(70), c(69))[0] == "region"
    assert plan(at(6), c(90), c(89))[0] == "region"
    assert plan(at(6), c(60), c(61))[0] == "none"


def test_a_new_reset_time_or_no_data_is_not_held():
    assert plan(at(6), c(9, reset="2026-11-30T21:10Z"), c(9))[0] == "region"
    assert plan(at(6), ("claude", None, (10, RESET)), c(9))[0] == "region"


def test_a_held_change_rides_along_with_another_tile():
    out = plan(at(6), c(10), c(9), other=("calendar", "b"))
    assert out[0] in ("region", "full")
    if out[0] == "region":
        box = out[1]
        claude_box = layouts.SLOTS["dense"][6].box
        assert box[0] <= claude_box[0] and box[1] <= claude_box[1]
        assert box[2] >= claude_box[2] and box[3] >= claude_box[3]


def test_the_frames_gap_still_holds_a_change_past_the_interval():
    # The ordinary gap check (not the interval) is what keeps a 30 minute gap.
    assert plan(at(20), c(10), c(9), gap=30) == ("none",)


def test_an_urgent_event_is_not_held():
    assert plan(at(6), c(10), c(9), urgent=True)[0] == "region"


def test_a_show_now_bypass_is_not_held():
    assert plan(at(6), c(10), c(9), bypass_gap=True)[0] == "region"


def test_a_full_refresh_due_is_not_held():
    old = T0 - timedelta(seconds=BOARD_FULL_REFRESH_S + 60)
    assert plan(at(6), c(10), c(9), last_full=old) == ("full",)


def test_a_last_push_in_the_future_is_not_held():
    assert plan(at(6), c(10), c(9), last=at(10)) == ("full",)


def test_a_gauge_with_no_data_both_times_does_not_stop_the_hold():
    assert plan(at(6), ("claude", (10, RESET), None), ("claude", (9, RESET), None)) == (
        "none",
    )

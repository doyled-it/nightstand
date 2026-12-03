"""The redraw planner: gap, urgent bypass, merging, thresholds, restart."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from nightstand.boards import layouts, redraw
from nightstand.boards.redraw import BoardDrawn, BoardDrawnStore, plan_board_redraw

T0 = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
KEY = ("board", "desk", ("window", "s1", "2026-11-30T09:00:00"))
LAYOUT = "dense"


def vals(**over):
    base = {
        0: ("calendar", "a"),
        1: ("time", 9, 0),
        2: ("garage", "closed"),
        3: ("litter", "ready"),
        4: ("temp", 70),
        5: ("printer", "idle"),
        6: ("claude", "x"),
    }
    base.update({int(k[1:]): v for k, v in over.items()})
    return base


def drawn(at=T0, **kw):
    fields = dict(key=KEY, layout=LAYOUT, values=vals(), last_push=at, last_full=at)
    fields.update(kw)
    return BoardDrawn(**fields)


def plan(
    now,
    new=None,
    prev="default",
    *,
    gap=5,
    urgent=False,
    bypass=False,
    quiet=False,
    key=KEY,
    layout=LAYOUT,
    last_push="default",
):
    prev = drawn() if prev == "default" else prev
    return plan_board_redraw(
        key=key,
        layout=layout,
        values=vals() if new is None else new,
        drawn=prev,
        now=now,
        gap_minutes=gap,
        urgent=urgent,
        bypass_gap=bypass,
        quiet_hold=quiet,
        last_push=(prev.last_push if prev else None)
        if last_push == "default"
        else last_push,
    )


def minutes(n):
    return T0 + timedelta(minutes=n)


# --- the basics ---------------------------------------------------------------


def test_nothing_changed_is_none():
    assert plan(minutes(30)) == ("none",)


def test_a_first_draw_is_full():
    assert plan(T0, prev=None) == ("full",)


def test_a_changed_slot_is_a_region_over_just_that_tile():
    plan_ = plan(minutes(10), vals(v4=("temp", 71)))
    slot = layouts.SLOTS[LAYOUT][4]
    assert plan_[0] == "region"
    left, top, right, bottom = plan_[1]
    sl, st, sr, sb = slot.box
    assert left <= sl and top == st and right >= sr and bottom == sb
    assert left % 4 == 0 and right % 4 == 0  # aligned by plan_redraw


def test_two_changes_merge_into_one_bounding_region():
    plan_ = plan(minutes(10), vals(v1=("time", 9, 15), v2=("garage", "open")))
    assert plan_[0] == "region"
    a, b = layouts.SLOTS[LAYOUT][1].box, layouts.SLOTS[LAYOUT][2].box
    box = plan_[1]
    assert box[1] <= min(a[1], b[1]) and box[3] >= max(a[3], b[3])


def test_a_change_over_half_the_panel_goes_full():
    assert plan(minutes(10), vals(v0=("calendar", "b"), v2=("garage", "open"))) == (
        "full",
    )
    # The large slot alone is 352x456, under half the panel.
    assert plan(minutes(10), vals(v0=("calendar", "b")))[0] == "region"


# --- the gap ------------------------------------------------------------------


def test_nothing_redraws_inside_the_gap():
    changed = vals(v4=("temp", 71))
    assert plan(minutes(4), changed, gap=5) == ("none",)
    assert plan(minutes(5), changed, gap=5)[0] == "region"


def test_the_gap_is_measured_from_the_last_push_of_any_screen():
    changed = vals(v4=("temp", 71))
    assert plan(minutes(9), changed, gap=5, last_push=minutes(6)) == ("none",)
    assert plan(minutes(11), changed, gap=5, last_push=minutes(6))[0] == "region"


def test_a_longer_gap_holds_longer():
    changed = vals(v4=("temp", 71))
    assert plan(minutes(20), changed, gap=30) == ("none",)
    assert plan(minutes(30), changed, gap=30)[0] == "region"


def test_changes_wait_for_the_gap_then_go_in_one_push():
    first = vals(v4=("temp", 71))
    both = vals(v4=("temp", 71), v3=("litter", "cleaning"))
    assert plan(minutes(2), first) == ("none",)
    assert plan(minutes(4), both) == ("none",)
    plan_ = plan(minutes(5), both)
    assert plan_[0] == "region"
    a, b = layouts.SLOTS[LAYOUT][3].box, layouts.SLOTS[LAYOUT][4].box
    assert plan_[1][1] <= min(a[1], b[1]) and plan_[1][3] >= max(a[3], b[3])


def test_a_change_that_reverts_inside_the_gap_pushes_nothing():
    assert plan(minutes(3), vals(v4=("temp", 71))) == ("none",)
    assert plan(minutes(6), vals()) == ("none",)


def test_urgent_bypasses_the_gap():
    changed = vals(v2=("garage", "opening"))
    assert plan(minutes(1), changed) == ("none",)
    assert plan(minutes(1), changed, urgent=True)[0] == "region"


def test_a_bypass_ignores_the_gap_for_a_show_now():
    other = ("board", "other", ("hold", 7))
    assert plan(minutes(1), key=other) == ("none",)
    assert plan(minutes(1), key=other, bypass=True) == ("full",)


# --- window start, board change, full refresh ---------------------------------


def test_a_new_board_or_window_is_full_once_the_gap_allows():
    other = ("board", "other", ("window", "s2", "2026-11-30T17:00:00"))
    assert plan(minutes(2), key=other) == ("none",)
    assert plan(minutes(5), key=other) == ("full",)


def test_the_same_board_in_a_new_window_instance_is_full():
    tomorrow = ("board", "desk", ("window", "s1", "2026-12-01T09:00:00"))
    assert plan(minutes(5), key=tomorrow) == ("full",)


def test_a_layout_change_is_full():
    assert plan(minutes(5), layout="six") == ("full",)


def test_a_full_redraw_at_least_every_three_hours():
    assert redraw.BOARD_FULL_REFRESH_S == 3 * 3600
    d = drawn(last_push=minutes(170), last_full=T0)
    assert plan(minutes(179), prev=d, last_push=minutes(170)) == ("none",)
    assert plan(minutes(180), prev=d, last_push=minutes(170)) == ("full",)


def test_the_full_refresh_still_obeys_the_gap():
    d = drawn(last_push=minutes(178), last_full=T0)
    assert plan(minutes(180), prev=d, last_push=minutes(178)) == ("none",)
    assert plan(minutes(183), prev=d, last_push=minutes(178)) == ("full",)


def test_a_region_push_does_not_reset_the_full_clock():
    d = redraw.after_push(
        drawn(), KEY, LAYOUT, vals(v4=("temp", 71)), minutes(60), "region"
    )
    assert d.last_full == T0 and d.last_push == minutes(60)
    f = redraw.after_push(d, KEY, LAYOUT, vals(), minutes(70), "full")
    assert f.last_full == minutes(70)


# --- quiet hours --------------------------------------------------------------


def test_quiet_hours_hold_everything_even_urgent():
    changed = vals(v2=("garage", "opening"))
    assert plan(minutes(30), changed, quiet=True, urgent=True) == ("none",)
    assert plan(minutes(30), key=("board", "o", ()), quiet=True) == ("none",)


def test_held_changes_go_out_when_quiet_hours_end():
    changed = vals(v4=("temp", 71))
    assert plan(minutes(30), changed, quiet=True) == ("none",)
    assert plan(minutes(31), changed, quiet=False)[0] == "region"


# --- staleness ----------------------------------------------------------------


def test_a_block_going_stale_redraws_its_tile_and_returning_redraws_again():
    stale = vals(v2=("stale", "2026-11-30T08:55Z"))
    assert plan(minutes(10), stale)[0] == "region"
    after = redraw.after_push(drawn(), KEY, LAYOUT, stale, minutes(10), "region")
    assert plan(minutes(20), stale, prev=after) == ("none",)
    assert plan(minutes(20), vals(), prev=after, last_push=minutes(10))[0] == "region"


def test_going_stale_with_a_kept_value_is_one_push_then_value_changes_redraw():
    live = vals(v2=("garage", "closed"))
    kept = vals(v2=("stale", "2026-11-30T08:55Z", ("garage", "closed")))
    # live to stale-with-data: one region push
    assert plan(minutes(10), kept, prev=drawn(values=live))[0] == "region"
    after = redraw.after_push(
        drawn(values=live), KEY, LAYOUT, kept, minutes(10), "region"
    )
    # steady while stale
    assert plan(minutes(30), kept, prev=after, last_push=minutes(10)) == ("none",)
    # the kept value changing while stale redraws, and so does a new as_of minute
    moved = vals(v2=("stale", "2026-11-30T08:55Z", ("garage", "open")))
    assert plan(minutes(30), moved, prev=after, last_push=minutes(10))[0] == "region"
    later = vals(v2=("stale", "2026-11-30T08:56Z", ("garage", "closed")))
    assert plan(minutes(30), later, prev=after, last_push=minutes(10))[0] == "region"
    # back to live redraws
    assert plan(minutes(30), live, prev=after, last_push=minutes(10))[0] == "region"


def test_the_gap_holds_a_stale_value_change():
    kept = vals(v2=("stale", "2026-11-30T08:55Z", ("garage", "closed")))
    moved = vals(v2=("stale", "2026-11-30T08:55Z", ("garage", "open")))
    after = redraw.after_push(
        drawn(values=vals()), KEY, LAYOUT, kept, minutes(10), "region"
    )
    # inside the 5 minute gap the change waits, then goes out in one push
    assert plan(minutes(12), moved, prev=after, last_push=minutes(10)) == ("none",)
    assert plan(minutes(15), moved, prev=after, last_push=minutes(10))[0] == "region"


# --- urgent slots -------------------------------------------------------------


# --- persistence and restart --------------------------------------------------


def test_the_record_round_trips_through_its_file(tmp_path):
    store = BoardDrawnStore(tmp_path / "board-drawn.json")
    values = vals(
        v0=("calendar", (("2026-11-30T19:00Z", "ab12cd34", "cal-1", "soon"),), ()),
        v4=("temp", 71),
    )
    record = drawn(values=values, last_push=minutes(5), last_full=T0)
    store.save(record)
    again = BoardDrawnStore(tmp_path / "board-drawn.json").load()
    assert again == record
    assert again.values[0] == values[0]  # tuples, not lists


def test_a_restart_with_the_same_state_pushes_nothing(tmp_path):
    store = BoardDrawnStore(tmp_path / "d.json")
    store.save(drawn())
    reloaded = BoardDrawnStore(tmp_path / "d.json").load()
    assert plan(minutes(30), prev=reloaded) == ("none",)


def test_a_restart_keeps_the_gap(tmp_path):
    store = BoardDrawnStore(tmp_path / "d.json")
    store.save(drawn(last_push=minutes(10)))
    reloaded = BoardDrawnStore(tmp_path / "d.json").load()
    changed = vals(v4=("temp", 71))
    assert plan(minutes(12), changed, prev=reloaded) == ("none",)
    assert plan(minutes(15), changed, prev=reloaded)[0] == "region"


@pytest.mark.parametrize(
    "content",
    [
        None,
        "",
        "{",
        "[]",
        '{"key": 1}',
        '{"key": ["board"], "layout": "dense", "values": 3,'
        ' "last_push": "x", "last_full": "y"}',
    ],
)
def test_a_missing_or_bad_file_means_a_full_redraw(tmp_path, content):
    path = tmp_path / "d.json"
    if content is not None:
        path.write_text(content)
    loaded = BoardDrawnStore(path).load()
    assert loaded is None
    assert plan(T0, prev=loaded) == ("full",)


def test_clear_removes_the_file(tmp_path):
    path = tmp_path / "d.json"
    store = BoardDrawnStore(path)
    store.save(drawn())
    store.clear()
    assert not path.exists()
    assert store.load() is None


def test_a_write_failure_never_raises(tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("x")
    BoardDrawnStore(blocked / "d.json").save(drawn())  # parent is a file

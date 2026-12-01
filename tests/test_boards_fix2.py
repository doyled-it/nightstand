"""Fix round 2: show_board on first sight after a boot."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from nightstand import rules
from test_app_boards import _live, _show_board

NOON = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
UNTIL = NOON + timedelta(minutes=10)


def test_boot_under_an_art_pin_honours_a_live_show_board(tmp_path):
    sources, doc = _live(tmp_path, _show_board(6, UNTIL))
    view = sources.art(NOON, "a.png")
    assert view.board_hold == rules.BoardHold("desk", UNTIL, 6)


def test_boot_under_a_pin_with_a_next_baseline_then_show_board(tmp_path):
    sources, doc = _live(
        tmp_path, {"seq": 5, "action": "next", "piece": None, "frame": None}
    )
    assert sources.art(NOON, "a.png").board_hold is None
    doc["command"] = _show_board(6, UNTIL)
    assert sources.art(NOON, "a.png").board_hold is not None


def test_boot_under_a_pin_with_no_command_then_show_board(tmp_path):
    sources, doc = _live(tmp_path, None)
    sources.art(NOON, "a.png")
    doc["command"] = _show_board(6, UNTIL)
    assert sources.art(NOON, "a.png").board_hold == rules.BoardHold("desk", UNTIL, 6)


def test_boot_unpinned_honours_a_live_show_board(tmp_path):
    sources, _ = _live(tmp_path, _show_board(6, UNTIL))
    assert sources.art(NOON).board_hold == rules.BoardHold("desk", UNTIL, 6)


def test_boot_with_an_expired_show_board_ignores_it(tmp_path):
    sources, _ = _live(tmp_path, _show_board(6, NOON - timedelta(minutes=1)))
    view = sources.art(NOON, "a.png")
    assert view.board_hold is None and view.board_expired is None


def test_boot_after_having_applied_it_does_not_replay(tmp_path):
    first, _ = _live(tmp_path, _show_board(6, UNTIL))
    assert first.art(NOON).board_hold is not None
    second, _ = _live(tmp_path, _show_board(6, UNTIL))  # a restart, same state dir
    assert second.art(NOON).board_hold is None
    pinned, _ = _live(tmp_path, _show_board(6, UNTIL))
    assert pinned.art(NOON, "a.png").board_hold is None


def test_an_older_seq_than_the_last_applied_stays_ignored(tmp_path):
    first, _ = _live(tmp_path, _show_board(9, UNTIL))
    first.art(NOON)
    second, _ = _live(tmp_path, _show_board(7, UNTIL))
    assert second.art(NOON).board_hold is None

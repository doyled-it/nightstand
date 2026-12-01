"""The ``show_board`` command in the art-control file."""

from __future__ import annotations

from datetime import datetime

import httpx

from nightstand.sources.artcontrol import fetch_control


def _fetch(command, frame="office"):
    doc = {
        "settings": {"rotate_minutes": 60, "folders_enabled": []},
        "command": command,
    }
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=doc))
    with httpx.Client(transport=transport) as client:
        return fetch_control(client, "house.local", frame)


def _cmd(**over):
    command = {
        "seq": 7,
        "action": "show_board",
        "piece": None,
        "frame": "office",
        "board": "desk",
        "hold_until": "2026-11-30T09:10:00-08:00",
        "issued_at": "2026-11-30T09:00:00-08:00",
    }
    command.update(over)
    return command


def test_show_board_carries_board_and_hold():
    control = _fetch(_cmd())
    assert control.action == "show_board"
    assert control.board == "desk"
    assert control.hold_until == datetime.fromisoformat("2026-11-30T09:10:00-08:00")
    assert control.seq == 7


def test_other_actions_have_no_board_or_hold():
    control = _fetch(_cmd(action="next", board=None, hold_until=None))
    assert control.action == "next"
    assert control.board is None and control.hold_until is None


def test_show_board_without_a_usable_board_is_no_action_but_keeps_seq():
    for bad in (None, 5, ""):
        control = _fetch(_cmd(board=bad))
        assert control.action is None
        assert control.seq == 7


def test_show_board_without_an_aware_hold_is_no_action():
    for bad in (None, "soon", "2026-11-30T09:10:00"):
        control = _fetch(_cmd(hold_until=bad))
        assert control.action is None and control.seq == 7


def test_show_board_for_another_frame_reads_as_no_command():
    control = _fetch(_cmd(frame="nightstand"))
    assert control.seq is None and control.action is None


def test_unknown_actions_still_read_as_no_action():
    control = _fetch(_cmd(action="teleport"))
    assert control.action is None and control.seq == 7

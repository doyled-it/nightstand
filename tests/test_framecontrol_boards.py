"""Boards, schedule, gap and the board pin in the frame-control file."""

from __future__ import annotations

import httpx
import pytest

from nightstand.sources.framecontrol import fetch_control

HOST = "house.local"
FRAME = "office"


def _board(**over):
    board = {
        "id": "desk",
        "name": "Desk",
        "layout": "focus",
        "slots": [
            {"block": "calendar", "options": {"calendars": None}},
            {"block": "time", "options": {}},
            None,
            None,
            {"block": "printer", "options": {"printer": None}},
        ],
    }
    board.update(over)
    return board


def _entry(**over):
    entry = {
        "id": "s1",
        "board": "desk",
        "days": ["mon", "tue", "wed", "thu", "fri"],
        "start": "09:00",
        "end": "17:00",
        "alternate_art_minutes": None,
    }
    entry.update(over)
    return entry


def _doc(boards=None, schedule=None, gap=5, pin=None, frame=FRAME):
    doc = {
        "settings": {"now_playing_kinds": ["music"]},
        "frames": {
            frame: {
                "quiet_hours": None,
                "pin": pin,
                "schedule": [_entry()] if schedule is None else schedule,
                "gap_minutes": gap,
            }
        },
    }
    if boards is not None:
        doc["boards"] = boards
    return doc


def _fetch(doc, frame=FRAME):
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=doc))
    with httpx.Client(transport=transport) as client:
        return fetch_control(client, HOST, frame)


def test_old_document_has_no_boards_schedule_and_default_gap():
    control = _fetch({"settings": {}, "pin": None}, "nightstand")
    assert control.boards == ()
    assert control.schedule == ()
    assert control.gap_minutes == 5


def test_parses_boards_schedule_and_gap():
    control = _fetch(_doc([_board()], gap=10))
    board = control.boards[0]
    assert (board.id, board.name, board.layout) == ("desk", "Desk", "focus")
    assert [s.block if s else None for s in board.slots] == [
        "calendar",
        "time",
        None,
        None,
        "printer",
    ]
    assert board.slots[0].options == {"calendars": None}
    entry = control.schedule[0]
    assert entry.board == "desk"
    assert entry.days == (0, 1, 2, 3, 4)
    assert (entry.start, entry.end) == ("09:00", "17:00")
    assert entry.alternate_art_minutes is None
    assert control.gap_minutes == 10


@pytest.mark.parametrize(
    "bad",
    [
        _board(id="Bad Id"),
        _board(name=""),
        _board(name="x" * 41),
        _board(layout="nope"),
        _board(slots=[None]),
        _board(slots="x"),
        "not a board",
    ],
)
def test_a_bad_board_is_dropped_alone(bad):
    control = _fetch(_doc([bad, _board(id="good")]))
    assert [b.id for b in control.boards] == ["good"]


def test_a_misfit_or_unknown_slot_block_becomes_an_empty_slot():
    slots = [
        {"block": "calendar", "options": {}},
        {"block": "calendar", "options": {}},  # small slot: calendar does not fit
        {"block": "bogus", "options": {}},
        "junk",
        None,
    ]
    board = _fetch(_doc([_board(slots=slots)])).boards[0]
    assert [s.block if s else None for s in board.slots] == [
        "calendar",
        None,
        None,
        None,
        None,
    ]


def test_missing_options_take_the_default():
    slots = [
        {"block": "calendar"},
        {"block": "time", "options": None},
        None,
        None,
        {"block": "printer"},
    ]
    board = _fetch(_doc([_board(slots=slots)])).boards[0]
    assert board.slots[0].options == {"calendars": None}
    assert board.slots[1].options == {}
    assert board.slots[4].options == {"printer": None}


def test_boards_not_a_list_reads_as_none():
    assert _fetch(_doc("nope")).boards == ()


def test_at_most_twelve_boards_are_kept():
    boards = [_board(id=f"b{i}") for i in range(15)]
    assert len(_fetch(_doc(boards)).boards) == 12


@pytest.mark.parametrize(
    "bad",
    [
        _entry(days=[]),
        _entry(days=["mon", "mon"]),
        _entry(days=["funday"]),
        _entry(days="mon"),
        _entry(start="25:00"),
        _entry(end="9am"),
        _entry(start="09:00", end="09:00"),
        _entry(alternate_art_minutes=7),
        _entry(alternate_art_minutes=250),
        _entry(alternate_art_minutes=True),
        _entry(board=5),
        _entry(id=None),
        "x",
    ],
)
def test_a_bad_schedule_entry_is_dropped_alone(bad):
    control = _fetch(_doc([_board()], schedule=[bad, _entry(id="ok")]))
    assert [e.id for e in control.schedule] == ["ok"]


def test_alternate_art_minutes_is_kept_when_valid():
    control = _fetch(_doc([_board()], schedule=[_entry(alternate_art_minutes=20)]))
    assert control.schedule[0].alternate_art_minutes == 20


@pytest.mark.parametrize("gap", [0, 3, 65, "5", True, None, 12.5])
def test_a_bad_gap_falls_back_to_five(gap):
    assert _fetch(_doc([_board()], gap=gap)).gap_minutes == 5


def test_gap_in_range_is_kept():
    assert _fetch(_doc([_board()], gap=60)).gap_minutes == 60


def test_a_board_pin_carries_its_board():
    pin = {
        "what": "board",
        "board": "desk",
        "piece": None,
        "until": None,
        "seq": 4,
        "set_at": "2026-11-30T09:00:00-08:00",
    }
    control = _fetch(_doc([_board()], pin=pin))
    assert control.pin.what == "board"
    assert control.pin.board == "desk"


@pytest.mark.parametrize("board", [None, 5, ""])
def test_a_board_pin_without_a_board_is_dropped(board):
    pin = {"what": "board", "board": board, "seq": 4}
    assert _fetch(_doc([_board()], pin=pin)).pin is None


def test_other_pins_have_no_board():
    pin = {"what": "weather", "board": None, "seq": 2}
    assert _fetch(_doc([_board()], pin=pin)).pin.board is None


def test_another_frames_schedule_never_applies():
    doc = _doc([_board()])
    assert _fetch(doc, "other").schedule == ()

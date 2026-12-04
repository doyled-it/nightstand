"""The board screen in the loop: pushes, gap, quiet hours, show-now, state."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image

from nightstand import rules
from nightstand.app import AppState, run_once
from nightstand.config import Paths
from nightstand.display import RegionPusher
from nightstand.models import ArtPiece, NowPlaying
from nightstand.sources.boarddata import parse_board_data
from nightstand.sources.framecontrol import (
    Board,
    BoardSlot,
    Pin,
    ScheduleEntry,
)
from nightstand.sources.mlb import GameState, Team
from test_app import (
    FakeSources,
    RecordingDisplay,
    _frame_control,
    _loop_config,
)

# A Friday, in a 09:00 to 17:00 window every weekday.
NOON = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
FRI = (4,)


def a_board(board_id="desk", blocks=("time", "temp", "garage", None, None, None)):
    slots = tuple(BoardSlot(b, {}) if b else None for b in blocks)
    return Board(id=board_id, name=board_id.title(), layout="six", slots=slots)


def window(start="09:00", end="17:00", board="desk", alt=None):
    return ScheduleEntry("s1", board, (0, 1, 2, 3, 4), start, end, alt)


def control(boards=None, schedule=None, gap=5, pin=None, quiet=None):
    base = _frame_control(pin=pin, quiet=quiet)
    return replace(
        base,
        boards=tuple(boards if boards is not None else [a_board()]),
        schedule=tuple(schedule if schedule is not None else [window()]),
        gap_minutes=gap,
    )


def board_doc(garage="closed", temp=70.0, at=NOON):
    stamp = at.isoformat()
    return parse_board_data(
        {
            "version": 1,
            "blocks": {
                "indoor": {
                    "as_of": stamp,
                    "stale_after_s": 600,
                    "data": {"temp_f": temp},
                },
                "garage": {
                    "as_of": stamp,
                    "stale_after_s": 600,
                    "data": {"state": garage},
                },
            },
        }
    )


class RegionDisplay(RecordingDisplay):
    def __init__(self):
        super().__init__()
        self.regions: list[tuple] = []
        self.region_images: list = []

    def push_region(self, img, box, *, speed=None):
        self.regions.append(box)
        self.region_images.append(img)


class Rig:
    """A loop with temp directories, a region pusher and a hand-set source."""

    def __init__(self, tmp_path, **cfg_kw):
        base = _loop_config(**cfg_kw)
        self.cfg = replace(
            base,
            paths=Paths(
                cache=tmp_path / "cache",
                state=tmp_path / "state",
                public=tmp_path / "public",
            ),
        )
        self.sources = FakeSources()
        self.sources.control = control()
        self.sources.board_doc = board_doc()
        self.sources.art_piece = ArtPiece(
            path=tmp_path / "a.png", title="A", id="a.png"
        )
        Image.new("RGB", (400, 300), (255, 0, 0)).save(tmp_path / "a.png")
        self.display = RegionDisplay()
        self.clock_now = NOON
        self.state = AppState()
        self.pusher = RegionPusher(
            self.cfg.paths.state / "region-state.json",
            clock=lambda: self.clock_now.timestamp(),
        )
        self.public = self.cfg.paths.public

    def run(self, now=None, state=None):
        self.clock_now = now or self.clock_now
        return run_once(
            state or self.state,
            self.cfg,
            self.sources,
            self.display,
            self.clock_now,
            pusher=self.pusher,
        )

    def frame(self):
        return json.loads((self.public / "frame.json").read_text())

    def pushes(self):
        return len(self.display.shown) + len(self.display.regions)


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def minutes(n):
    return NOON + timedelta(minutes=n)


# --- the board takes the frame -------------------------------------------------


def test_a_board_window_draws_the_board_full_and_mirrors_it(rig):
    assert rig.run()
    assert len(rig.display.shown) == 1 and not rig.display.regions
    assert rig.frame()["screen"] == "board"
    assert (rig.public / "frame.png").exists()
    assert (rig.cfg.paths.state / "board-drawn.json").exists()


def test_nothing_changing_draws_nothing_again(rig):
    assert rig.run()
    assert not rig.run(minutes(1))
    assert not rig.run(minutes(4))
    assert rig.pushes() == 1


def test_outside_a_window_the_art_screen_is_unchanged(rig):
    rig.sources.control = control(schedule=[window(start="14:00", end="15:00")])
    assert rig.run()
    assert rig.frame()["screen"] == "art"
    assert not (rig.cfg.paths.state / "board-drawn.json").exists()


def test_old_documents_without_boards_behave_as_before(rig):
    rig.sources.control = _frame_control()
    assert rig.run()
    assert rig.frame()["screen"] == "art"


def test_music_does_not_take_the_frame_from_a_board_or_delay_it(rig):
    rig.sources.np = NowPlaying(
        title="Song", artist="Band", album="Album", rooms=("Office",)
    )
    assert rig.run()
    assert rig.frame()["screen"] == "board"


def test_a_live_game_wins_over_a_board(rig):
    rig.sources.game_state = GameState(
        game_pk=1,
        status="live",
        away=Team(id=133, abbrev="ATH", runs=1),
        home=Team(id=135, abbrev="SD", runs=2),
        inning=3,
        inning_state="Top",
        summary="",
        ended_at=None,
    )
    assert rig.run()
    assert rig.frame()["screen"] == "game"


def test_the_board_gives_way_to_art_when_the_window_ends_and_then_returns(rig):
    assert rig.run()
    assert rig.run(NOON.replace(hour=17, minute=1))  # art takes over
    assert rig.frame()["screen"] == "art"
    assert not (rig.cfg.paths.state / "board-drawn.json").exists()
    # The next day's window draws the board again (a full draw, nothing recorded).
    assert rig.run(NOON.replace(day=9, hour=10))
    assert rig.frame()["screen"] == "board"


def test_the_art_screen_redraws_after_a_board_even_when_its_piece_is_unchanged(rig):
    rig.sources.control = control(schedule=[window(alt=20)])
    rig.run(NOON.replace(hour=9, minute=0))
    rig.run(NOON.replace(hour=9, minute=21))  # art phase
    assert rig.frame()["screen"] == "art"
    rig.run(NOON.replace(hour=9, minute=41))  # board again
    assert rig.frame()["screen"] == "board"
    rig.run(NOON.replace(hour=10, minute=1))  # art again, same piece as before
    assert rig.frame()["screen"] == "art"


# --- the gap and tile pushes ---------------------------------------------------


def test_a_changed_value_waits_for_the_gap_then_goes_as_one_region_push(rig):
    rig.run()
    rig.sources.board_doc = board_doc(temp=75.0, at=minutes(1))
    assert not rig.run(minutes(1))  # inside the 5 minute gap
    assert rig.run(minutes(5))
    assert len(rig.display.regions) == 1 and len(rig.display.shown) == 1
    assert rig.frame()["screen"] == "board"


def test_two_changes_inside_the_gap_merge_into_one_push(rig):
    rig.sources.control = control(gap=20)
    rig.run()
    rig.sources.board_doc = board_doc(temp=75.0, at=minutes(3))
    assert not rig.run(minutes(3))  # the temperature changed, the gap holds it
    rig.sources.board_doc = board_doc(temp=75.0, at=minutes(15))
    assert not rig.run(minutes(15))  # the time block flipped too, still held
    rig.sources.board_doc = board_doc(temp=75.0, at=minutes(20))
    assert rig.run(minutes(20))
    assert rig.pushes() == 2  # the first draw and ONE push for both changes
    assert len(rig.display.regions) == 1


def test_a_garage_opening_breaks_the_gap(rig):
    rig.run()
    rig.sources.board_doc = board_doc(garage="opening", at=minutes(1))
    assert rig.run(minutes(1))
    assert len(rig.display.regions) == 1


def test_the_gap_comes_from_the_hub_setting(rig):
    rig.sources.control = control(gap=30)
    rig.run()
    rig.sources.board_doc = board_doc(temp=75.0, at=minutes(10))
    assert not rig.run(minutes(10))
    assert rig.run(minutes(30))


def test_the_time_block_updates_through_the_planner_at_fifteen_minutes(rig):
    rig.sources.board_doc = board_doc(at=minutes(20))
    rig.run(minutes(1))
    assert not rig.run(minutes(14))
    rig.sources.board_doc = board_doc(at=minutes(20))
    assert rig.run(minutes(15))
    assert len(rig.display.regions) == 1


def test_a_stale_block_redraws_once_and_its_return_redraws_again(rig):
    rig.run()
    stale_at = NOON + timedelta(seconds=700)
    rig.sources.board_doc = board_doc(at=NOON)  # garage as_of NOON, 600 s limit
    assert rig.run(stale_at)  # garage and temp both went stale
    assert not rig.run(stale_at + timedelta(minutes=1))
    rig.sources.board_doc = board_doc(at=stale_at + timedelta(minutes=2))
    assert rig.run(stale_at + timedelta(minutes=6))


def test_a_full_redraw_at_least_every_three_hours(rig):
    rig.sources.control = control(schedule=[window(start="09:00", end="23:00")])
    rig.run()
    for step in range(15, 181, 15):
        rig.sources.board_doc = board_doc(at=minutes(step))
        rig.run(minutes(step))
    # The first draw and the 3 hour refresh were full; the rest were tiles.
    assert len(rig.display.shown) == 2
    assert len(rig.display.regions) == 11


# --- quiet hours ---------------------------------------------------------------


def test_quiet_hours_hold_board_redraws(tmp_path):
    rig = Rig(tmp_path, quiet_start="11:00", quiet_end="13:00")
    assert not rig.run()  # window start inside quiet hours: held
    assert rig.pushes() == 0
    assert rig.run(NOON.replace(hour=13, minute=1))  # quiet hours end: it draws


def test_a_game_still_updates_in_quiet_hours(tmp_path):
    rig = Rig(tmp_path, quiet_start="11:00", quiet_end="13:00")
    rig.sources.game_state = GameState(
        game_pk=1,
        status="live",
        away=Team(id=133, abbrev="ATH", runs=1),
        home=Team(id=135, abbrev="SD", runs=2),
        inning=3,
        inning_state="Top",
        summary="",
        ended_at=None,
    )
    assert rig.run()


def test_a_board_pin_change_redraws_in_quiet_hours(tmp_path):
    rig = Rig(tmp_path, quiet_start="11:00", quiet_end="13:00")
    rig.sources.control = control(
        schedule=[],
        pin=Pin(what="board", piece=None, until=None, seq=3, set_at=None, board="desk"),
    )
    rig.run(NOON - timedelta(minutes=1))  # first control seen: baseline, held
    assert rig.pushes() == 0
    rig.sources.control = control(
        schedule=[],
        pin=Pin(what="board", piece=None, until=None, seq=4, set_at=None, board="desk"),
    )
    assert rig.run()


# --- pins ----------------------------------------------------------------------


def test_a_board_pin_shows_its_board_outside_any_window(rig):
    pin = Pin(what="board", piece=None, until=None, seq=1, set_at=None, board="desk")
    rig.sources.control = control(schedule=[], pin=pin)
    assert rig.run()
    assert rig.frame()["screen"] == "board"


def test_a_board_pin_still_obeys_the_gap(rig):
    rig.run()  # art or board is pushed at NOON
    pin = Pin(what="board", piece=None, until=None, seq=2, set_at=None, board="desk")
    rig.sources.control = control(
        schedule=[window(start="14:00", end="15:00")], pin=pin
    )
    rig.sources.control = replace(rig.sources.control)
    # The window board was drawn at NOON; a pin of another board must wait the gap.
    other = a_board("other", blocks=("time", None, None, None, None, None))
    rig.sources.control = control(
        boards=[a_board(), other], schedule=[], pin=replace(pin, board="other")
    )
    assert not rig.run(minutes(2))
    assert rig.run(minutes(5))


# --- show now ------------------------------------------------------------------


def hold_view(seq=7, until=None, board="desk"):
    return rules.BoardHold(board, until or NOON + timedelta(minutes=10), seq)


def test_show_board_draws_now_and_confirms_with_applied_seq(rig):
    rig.sources.control = control(schedule=[])
    rig.run()  # art
    pushes = rig.pushes()
    rig.sources.art_view_hold = hold_view()
    assert rig.run(minutes(1))
    assert rig.pushes() == pushes + 1  # bypassed the gap
    frame = rig.frame()
    assert frame["screen"] == "board"
    assert frame["applied_seq"] == 7


def test_show_board_bypasses_quiet_hours(tmp_path):
    rig = Rig(tmp_path, quiet_start="11:00", quiet_end="13:00")
    rig.sources.control = control(schedule=[])
    rig.sources.art_view_hold = hold_view()
    assert rig.run()
    assert rig.frame()["applied_seq"] == 7


def test_the_hold_ends_and_the_schedule_resumes(rig):
    rig.sources.control = control(schedule=[])
    rig.sources.art_view_hold = hold_view(until=minutes(10))
    rig.run()
    rig.sources.art_view_hold = None
    assert not rig.run(minutes(9))
    assert rig.run(minutes(11))  # hold over, no window: art again
    assert rig.frame()["screen"] == "art"


def test_show_board_while_a_game_holds_the_frame_waits_with_reason_game(rig):
    rig.sources.game_state = GameState(
        game_pk=1,
        status="live",
        away=Team(id=133, abbrev="ATH", runs=1),
        home=Team(id=135, abbrev="SD", runs=2),
        inning=3,
        inning_state="Top",
        summary="",
        ended_at=None,
    )
    rig.sources.control = control(schedule=[])
    rig.sources.art_view_hold = hold_view()
    rig.run()
    pending = rig.frame()["pending"]
    assert (pending["seq"], pending["id"]) == (7, "desk")
    assert (pending["state"], pending["reason"]) == ("waiting", "game")
    assert "applied_seq" not in rig.frame()


def test_a_show_board_for_a_deleted_board_is_ignored(rig):
    rig.sources.control = control(schedule=[])
    rig.sources.art_view_hold = hold_view(board="gone")
    rig.run()
    assert rig.frame()["screen"] == "art"


# --- data and weather gating ---------------------------------------------------


def test_board_data_is_wanted_inside_and_just_before_a_window(rig):
    rig.run(NOON.replace(hour=8, minute=57))
    rig.run(NOON.replace(hour=8, minute=58))
    rig.run(NOON.replace(hour=17, minute=30))
    assert [w for _, w in rig.sources.board_data_calls] == [False, True, False]


def test_weather_is_fetched_only_for_a_window_up_or_about_to_open(rig):
    rig.run()
    assert rig.sources.forecast_pinned_weather is False  # no weather block
    weather = a_board("wx", blocks=("weather", "time", None, None, None, None))
    only_wx = [window(board="wx", start="18:00", end="19:00")]
    rig.sources.control = control(boards=[a_board(), weather], schedule=only_wx)
    rig.run(minutes(1))
    assert rig.sources.forecast_pinned_weather is False  # hours before the window
    soon = [window(board="wx", start="12:20", end="13:00")]
    rig.sources.control = control(boards=[a_board(), weather], schedule=soon)
    rig.run(minutes(2))
    assert rig.sources.forecast_pinned_weather is True  # opens within 30 minutes
    rig.run(minutes(70))
    assert rig.sources.forecast_pinned_weather is False  # window over


# --- control blips, restart, privacy ------------------------------------------


def test_a_missed_control_read_does_not_flip_the_board_to_art(rig):
    rig.run()
    rig.sources.control = None
    assert not rig.run(minutes(2))
    assert rig.frame()["screen"] == "board"
    # Past the grace the boards are gone and art takes over.
    assert rig.run(minutes(20))
    assert rig.frame()["screen"] == "art"


def test_a_restart_with_the_same_state_pushes_nothing(rig, tmp_path):
    rig.run()
    fresh = AppState()
    assert not rig.run(minutes(2), state=fresh)
    assert rig.pushes() == 1


def test_a_missing_record_means_a_full_redraw(rig):
    rig.run()
    (rig.cfg.paths.state / "board-drawn.json").unlink()
    assert rig.run(minutes(10), state=AppState())
    assert len(rig.display.shown) == 2


def test_event_titles_never_reach_the_logs(rig, caplog):
    cal = a_board("cal", blocks=("calendar", "time", None, None, None, None))
    cal = replace(
        cal,
        layout="two-wide-four",
        slots=(
            BoardSlot("calendar", {"calendars": None}),
            BoardSlot("time", {}),
            None,
            None,
            None,
            None,
        ),
    )
    rig.sources.control = control(boards=[cal], schedule=[window(board="cal")])
    start = NOON + timedelta(hours=1)
    rig.sources.board_doc = parse_board_data(
        {
            "blocks": {
                "calendar": {
                    "as_of": NOON.isoformat(),
                    "stale_after_s": 1800,
                    "data": {
                        "calendars": [],
                        "events": [
                            {
                                "calendar": "cal-1",
                                "start": start.isoformat(),
                                "end": (start + timedelta(hours=1)).isoformat(),
                                "title": "Planning sync with Pat",
                                "all_day": False,
                            }
                        ],
                    },
                }
            }
        }
    )
    with caplog.at_level(logging.DEBUG):
        rig.run()
        rig.run(minutes(20))
    assert "Planning" not in caplog.text and "Pat" not in caplog.text


# --- the live sources ---------------------------------------------------------


def _live(tmp_path, command, board_requests=None):
    import httpx

    from nightstand.app import LiveSources
    from nightstand.config import Art, Config, Location

    art_dir = tmp_path / "art"
    art_dir.mkdir(exist_ok=True)
    Image.new("RGB", (300, 200), (0, 255, 0)).save(art_dir / "a.png")
    doc = {
        "settings": {"rotate_minutes": 60, "folders_enabled": ["Collection"]},
        "command": command,
    }

    def handler(request):
        if request.url.path == "/art-control.json":
            return httpx.Response(200, json=doc)
        if request.url.path == "/board-data.json":
            if board_requests is not None:
                board_requests.append(1)
            return httpx.Response(200, json={"blocks": {}})
        raise AssertionError(request.url)

    cfg = Config(art=Art(dir=art_dir), location=Location(timezone="UTC"))
    client = httpx.Client(transport=httpx.MockTransport(handler))
    sources = LiveSources(
        cfg,
        client,
        cache_dir=tmp_path,
        state_dir=tmp_path / "state",
        clock=lambda: NOON,
    )
    return sources, doc


def _show_board(seq, hold_until):
    return {
        "seq": seq,
        "action": "show_board",
        "piece": None,
        "frame": None,
        "board": "desk",
        "hold_until": hold_until.isoformat(),
    }


def test_live_art_reports_a_new_show_board_but_not_the_startup_baseline(tmp_path):
    until = NOON + timedelta(minutes=10)
    old = {"seq": 5, "action": "next", "piece": None, "frame": None}
    sources, doc = _live(tmp_path, old)
    assert sources.art(NOON).board_hold is None  # adopted at startup, not replayed
    doc["command"] = _show_board(6, until)
    hold = sources.art(NOON).board_hold
    assert hold == rules.BoardHold("desk", until, 6)
    assert sources.art(NOON).board_hold is None  # the same seq never replays


def test_live_art_ignores_a_show_board_whose_hold_is_already_over(tmp_path):
    sources, doc = _live(tmp_path, None)
    sources.art(NOON)
    doc["command"] = _show_board(6, NOON - timedelta(minutes=1))
    assert sources.art(NOON).board_hold is None


def test_live_board_data_is_fetched_only_when_wanted(tmp_path):
    requests: list = []
    sources, _ = _live(tmp_path, None, requests)
    assert sources.board_data(NOON, False) is None and requests == []
    assert sources.board_data(NOON, True) is not None and len(requests) == 1
    sources.board_data(NOON + timedelta(seconds=10), True)
    assert len(requests) == 1


# --- fix round 1: the reviewer's simulation cases -------------------------------


def pboard():
    return a_board("p", blocks=("time", "temp", "garage", "printer", None, None))


def pdoc(at, state="failed", urgent=None, as_of="at", data="data", failed_at="F1"):
    stamp = at.isoformat() if as_of == "at" else as_of
    body = {
        "state": state,
        "percent": 40,
        "minutes_left": 30,
        "urgent": urgent,
        "failed_at": failed_at,
    }
    return parse_board_data(
        {
            "version": 1,
            "blocks": {
                "indoor": {
                    "as_of": at.isoformat(),
                    "stale_after_s": 100000,
                    "data": {"temp_f": 70},
                },
                "garage": {
                    "as_of": at.isoformat(),
                    "stale_after_s": 100000,
                    "data": {"state": "closed"},
                },
                "printer": {
                    "as_of": stamp,
                    "stale_after_s": 120,
                    "data": body if data == "data" else None,
                },
            },
        }
    )


@pytest.fixture
def prig(tmp_path):
    r = Rig(tmp_path)
    r.sources.control = control(boards=[pboard()], schedule=[window(board="p")])
    return r


def under_gap_pairs(rig_, times):
    return sum(
        1
        for a, b in zip(times, times[1:], strict=False)
        if b - a < timedelta(minutes=5)
    )


def test_a_flapping_failed_printer_never_pushes_under_the_gap(prig):
    pushes = []
    prig.sources.board_doc = pdoc(NOON, state="printing")
    prig.run(NOON)
    for step in range(1, 240):
        t = NOON + timedelta(seconds=35 * step)
        fresh = step % 2 == 0
        # Alternately fresh and stale reads of a printer that failed (urgent once).
        urgent = "print_failed" if step >= 2 else None
        prig.sources.board_doc = pdoc(
            t if fresh else t - timedelta(seconds=500),
            state="failed",
            urgent=urgent,
            as_of="at",
        )
        before = prig.pushes()
        prig.run(t)
        if prig.pushes() > before:
            pushes.append(t)
    assert under_gap_pairs(prig, [NOON] + pushes) <= 1  # the urgent one only


def test_a_restart_with_a_failed_printer_and_no_as_of_does_not_fire_urgent(prig):
    prig.sources.board_doc = pdoc(NOON, state="failed", urgent="print_failed")
    prig.run(NOON)
    start = prig.pushes()
    # Hub restarted: failed restored with as_of null, then fresh failed again.
    prig.sources.board_doc = pdoc(
        NOON, state="failed", as_of=None, urgent="print_failed"
    )
    fresh = AppState()
    prig.run(minutes(1), state=fresh)
    prig.sources.board_doc = pdoc(minutes(2), state="failed", urgent="print_failed")
    prig.run(minutes(2), state=fresh)
    assert prig.pushes() - start <= 1  # at most the stale flip once the gap allows
    assert not any(
        b - a < timedelta(minutes=5)
        for a, b in [(NOON, minutes(1)), (NOON, minutes(2))]
        if prig.pushes() - start > 1
    )


def test_an_urgent_print_failure_breaks_the_gap_exactly_once(prig):
    prig.sources.board_doc = pdoc(NOON, state="printing")
    prig.run(NOON)
    prig.sources.board_doc = pdoc(minutes(1), state="failed", urgent="print_failed")
    assert prig.run(minutes(1))  # inside the gap, urgent
    prig.sources.board_doc = pdoc(minutes(2), state="failed", urgent="print_failed")
    assert not prig.run(minutes(2))
    consumed = json.loads((prig.cfg.paths.state / "board-drawn.json").read_text())
    assert consumed["consumed"] == ["printer:F1"]


def test_a_cancelled_print_does_not_break_the_gap(prig):
    prig.sources.board_doc = pdoc(NOON, state="printing")
    prig.run(NOON)
    prig.sources.board_doc = pdoc(minutes(1), state="failed", urgent=None)
    assert not prig.run(minutes(1))


def test_null_printer_data_with_a_moving_as_of_never_redraws(prig):
    prig.sources.board_doc = pdoc(NOON, data=None)
    prig.run(NOON)
    start = prig.pushes()
    for minute in range(1, 40):
        t = NOON + timedelta(minutes=minute)
        board_doc_ = pdoc(t, data=None)
        prig.sources.board_doc = board_doc_
        prig.run(t)
    # Only the time block's 15 minute flips and the temp/garage going stale count.
    assert prig.pushes() - start <= 4


def test_nan_and_infinity_in_board_data_never_stop_the_loop(prig):
    nan, inf = float("nan"), float("inf")
    prig.sources.board_doc = parse_board_data(
        {
            "blocks": {
                "indoor": {
                    "as_of": NOON.isoformat(),
                    "stale_after_s": 600,
                    "data": {"temp_f": nan, "target_f": inf},
                },
                "garage": {
                    "as_of": NOON.isoformat(),
                    "stale_after_s": 600,
                    "data": {"state": "open", "position": inf},
                },
                "printer": {
                    "as_of": NOON.isoformat(),
                    "stale_after_s": 600,
                    "data": {"state": "printing", "percent": nan, "minutes_left": inf},
                },
            }
        }
    )
    assert prig.run(NOON)


def test_a_clock_step_back_does_not_freeze_the_board(rig):
    rig.run(NOON.replace(hour=14))
    rig.sources.board_doc = board_doc(temp=75.0, at=NOON)
    # The clock stepped back two hours (NTP): the board still redraws.
    assert rig.run(NOON)


def test_a_far_future_record_does_not_block_the_board(rig):
    from nightstand.boards.redraw import BoardDrawn, BoardDrawnStore

    rig.run()
    store = BoardDrawnStore(rig.cfg.paths.state / "board-drawn.json")
    rec = store.load()
    future = datetime(2099, 1, 1, tzinfo=UTC)
    store.save(BoardDrawn(rec.key, rec.layout, rec.values, future, future))
    rig.sources.board_doc = board_doc(temp=80.0, at=minutes(1))
    assert rig.run(minutes(1), state=AppState())


def test_a_health_marker_change_redraws_its_corner_and_the_mirror_matches(rig):
    from nightstand.models import Health

    rig.run()
    full = rig.display.shown[-1]
    rig.sources.health_obj = Health(problems=("hub",))
    assert not rig.run(minutes(2))  # inside the gap: it waits like any change
    assert rig.run(minutes(6))
    left, top, right, bottom = rig.display.regions[-1]
    assert left <= 778 and right >= 792 and top <= 8 and bottom >= 22
    # The panel is the first full image with the pushed region pasted on; the
    # mirror (frame.png) must show that same composed state.
    pushed = rig.display.region_images[-1]
    panel = full.copy()
    panel.paste(pushed.crop((left, top, right, bottom)), (left, top))
    from nightstand.palette import simulate_panel

    mirror = Image.open(rig.public / "frame.png").convert("RGB")
    assert mirror.tobytes() == simulate_panel(panel).tobytes()


def test_show_board_under_a_game_writes_pending_on_the_board_screen(rig):
    rig.sources.game_state = GameState(
        game_pk=1,
        status="live",
        away=Team(id=133, abbrev="ATH", runs=1),
        home=Team(id=135, abbrev="SD", runs=2),
        inning=3,
        inning_state="Top",
        summary="",
        ended_at=None,
    )
    rig.sources.control = control(schedule=[])
    rig.sources.art_view_hold = hold_view()
    rig.run()
    assert rig.frame()["pending"]["reason"] == "game"


def test_an_expired_show_now_tells_the_page_it_failed(rig):
    rig.sources.control = control(schedule=[])
    rig.sources.art_view_expired = hold_view(until=NOON - timedelta(minutes=1))
    rig.run()
    pending = rig.frame()["pending"]
    assert (pending["seq"], pending["state"]) == (7, "failed")


def test_show_board_under_an_art_pin_still_forms_the_hold(tmp_path):
    until = NOON + timedelta(minutes=10)
    old = {"seq": 5, "action": "next", "piece": None, "frame": None}
    sources, doc = _live(tmp_path, old)
    sources.art(NOON, "a.png")  # pinned art; the startup command is the baseline
    doc["command"] = _show_board(6, until)
    view = sources.art(NOON, "a.png")
    assert view.board_hold == rules.BoardHold("desk", until, 6)
    assert sources.art(NOON, "a.png").board_hold is None  # not applied twice


def test_a_hold_is_capped_to_ten_minutes_from_first_sight(tmp_path):
    sources, doc = _live(tmp_path, None)
    sources.art(NOON)
    doc["command"] = _show_board(6, NOON + timedelta(hours=3))
    assert sources.art(NOON).board_hold.until == NOON + timedelta(minutes=10)


def test_a_hold_already_over_on_first_sight_is_reported_expired(tmp_path):
    sources, doc = _live(tmp_path, None)
    sources.art(NOON)
    doc["command"] = _show_board(6, NOON - timedelta(minutes=1))
    view = sources.art(NOON)
    assert view.board_hold is None and view.board_expired.seq == 6


# --- Claude pacing ---------------------------------------------------------------


def claude_doc(percent, at):
    stamp = at.isoformat()
    base = board_doc(at=at)
    blocks = {
        "claude": {
            "as_of": stamp,
            "stale_after_s": 600,
            "data": {
                "limits": [
                    {
                        "id": "five_hour",
                        "percent": percent,
                        "resets_at": "2026-11-06T20:10:00+00:00",
                    }
                ]
            },
        }
    }
    return parse_board_data({"version": 1, "blocks": blocks}) if base else None


def test_a_claude_percent_inside_a_band_waits_and_logs_claude_pacing(rig, caplog):
    rig.sources.control = control(
        boards=[a_board(blocks=("time", "claude") + (None,) * 4)]
    )
    rig.sources.board_doc = claude_doc(9, NOON)
    rig.run()
    pushes = rig.pushes()
    rig.sources.board_doc = claude_doc(10, minutes(6))
    with caplog.at_level(logging.INFO):
        assert not rig.run(minutes(6))  # past the 5 minute gap, inside the pacing
    assert rig.pushes() == pushes
    assert "claude pacing" in caplog.text and "redraw gap" not in caplog.text
    assert rig.run(minutes(16))
    assert rig.pushes() == pushes + 1


def test_the_gap_hold_still_logs_redraw_gap(rig, caplog):
    rig.run()
    rig.sources.board_doc = board_doc(temp=75.0, at=minutes(1))
    with caplog.at_level(logging.INFO):
        assert not rig.run(minutes(1))
    assert "redraw gap" in caplog.text and "claude pacing" not in caplog.text

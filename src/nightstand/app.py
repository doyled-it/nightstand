"""The core loop: gather the sources, decide a screen, redraw when it changed.

``LiveSources`` is the one place that talks to the network. Every source call
is wrapped so a failure logs once when the outage starts, returns ``None``, and
retries until it answers again; the loop never crashes on a blip.

``run_once`` evaluates the rules for a single moment: it reads each source,
asks ``rules.decide`` what to show, folds the health-marker state into the
redraw key, and pushes to the display only when ``rules.should_push`` allows.
``run_forever`` repeats that every ``check_seconds``. The marker never forces a
redraw: it rides along with whatever redraw the rules already permit.
"""

from __future__ import annotations

import io
import json
import logging
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

import httpx
from PIL import Image

from nightstand import rules
from nightstand.art import ArtLibrary, load_piece_image
from nightstand.boards import shown
from nightstand.boards.layouts import SLOTS
from nightstand.boards.redraw import (
    DRAWN_FILE as BOARD_DRAWN_FILE,
)
from nightstand.boards.redraw import (
    BoardDrawn,
    BoardDrawnStore,
    after_push,
    plan_board_redraw,
)
from nightstand.boards.spec import LIMITS
from nightstand.config import Config, Location
from nightstand.crops import CROPS_FILE, DRAWN_FILE, load_drawn, save_drawn
from nightstand.display import Display, InkyDisplay, RegionPusher
from nightstand.history import ArtHistory
from nightstand.models import ArtPiece, Health, NowPlaying
from nightstand.palette import simulate_panel
from nightstand.rotation import Rotation
from nightstand.screens import art as art_screen
from nightstand.screens import board as board_screen
from nightstand.screens import game as game_screen
from nightstand.screens import marker, placeholder, split, weather
from nightstand.screens import now_playing as now_playing_screen
from nightstand.sources import artcontrol, boarddata, framecontrol, hubnowplaying, mlb
from nightstand.sources import health as health_source
from nightstand.sources import weather as weather_source
from nightstand.sources.boarddata import BoardData, BoardDataPoller
from nightstand.sources.coverart import CoverArt
from nightstand.sources.framecontrol import FrameControl, WeatherLocation
from nightstand.sources.mlb import GameState, LogoCache
from nightstand.sources.weather import Forecast

logger = logging.getLogger(__name__)

# The live loop falls through to the placeholder only when no screen has
# anything to show, which in practice means the art folder is empty.
_PLACEHOLDER_MESSAGE = "Add art to the share"

# External-source polling policy. The hub's now-playing.json is a small LAN file
# read every cycle, but the MLB and Open-Meteo calls go out to the internet, so
# they are throttled: the forecast only around the morning window, the MLB
# schedule a few times an hour, and the live feed only while a game is in
# progress.
_FORECAST_TTL = timedelta(minutes=30)
_FORECAST_LEAD = timedelta(minutes=30)
_SCHEDULE_TTL = timedelta(minutes=15)


#: The longest a show-now holds a board, from the frame's first sight of it.
SHOW_NOW_HOLD = timedelta(minutes=LIMITS["show_now_hold_minutes"])


def _aware_now() -> datetime:
    return datetime.now().astimezone()


def _hub_authority(cfg: Config) -> str:
    """The hub's HTTP authority, omitting the port when it is the default 80."""
    host = cfg.hub.host
    port = cfg.hub.http_port
    return host if port == 80 else f"{host}:{port}"


def _local(now: datetime, cfg: Config) -> datetime:
    """``now`` in the configured timezone, or the system zone when unset."""
    tz = cfg.location.timezone
    if tz is not None:
        return now.astimezone(ZoneInfo(tz))
    return now.astimezone()


def _minutes(hhmm: str) -> int:
    hours, mins = hhmm.split(":")
    return int(hours) * 60 + int(mins)


def _morning_window(now: datetime, cfg: Config) -> tuple[int, int]:
    """The morning window for ``now``'s local day, as minutes past midnight."""
    local = _local(now, cfg)
    if local.weekday() < 5:
        start, end = cfg.schedule.morning_weekday
    else:
        start, end = cfg.schedule.morning_weekend
    return _minutes(start), _minutes(end)


def forecast_due(now: datetime, cfg: Config, last_at: datetime | None) -> bool:
    """Whether to fetch the forecast at ``now``.

    Only inside the morning window or the 30 minutes before it starts, and then
    at most once every 30 minutes (measured from the last successful fetch).
    Outside that span the caller uses its cached value and makes no request.
    """
    start, end = _morning_window(now, cfg)
    local = _local(now, cfg)
    current = local.hour * 60 + local.minute
    lead = int(_FORECAST_LEAD.total_seconds() // 60)
    if not (start - lead <= current < end):
        return False
    return last_at is None or now - last_at >= _FORECAST_TTL


def schedule_due(
    now: datetime,
    day: date,
    last_at: datetime | None,
    last_day: date | None,
) -> bool:
    """Whether to call ``find_game`` at ``now``.

    At most once every 15 minutes, but always once when the local day rolls
    over so a finished game does not linger on screen into the next day.
    """
    if last_at is None or last_day != day:
        return True
    return now - last_at >= _SCHEDULE_TTL


def feed_due(state: GameState | None) -> bool:
    """Whether to fetch the live feed, given the last known game state.

    Fetch when there is no state yet (a game was just found) and every cycle
    while it is live. Once it is final, stop: the cached final state is held.
    """
    if state is None:
        return True
    return state.status == "live"


@dataclass(frozen=True)
class ArtView:
    """The art piece to show now, and whether a command just forced the change.

    ``forced`` is ``True`` only on the cycle a command (next, previous, show)
    changed the piece, so the loop can redraw immediately even in quiet hours.
    """

    piece: ArtPiece | None
    forced: bool = False
    seq: int | None = None
    #: A ``show_board`` command that ran this cycle (never on a replay or the
    #: startup baseline), as the hold it starts.
    board_hold: rules.BoardHold | None = None
    #: A ``show_board`` that ran for the first time but was already over (the
    #: frame clock is ahead of the hub's): the page is told it failed.
    board_expired: rules.BoardHold | None = None


class Sources(Protocol):
    """What the loop needs from the outside world, each call degrading to None."""

    def frame_control(self) -> FrameControl | None: ...
    def now_playing(self) -> NowPlaying | None: ...
    def cover(self, np: NowPlaying) -> Image.Image | None: ...
    def game(self) -> GameState | None: ...
    def logo(self, team_id: int) -> Image.Image | None: ...
    def forecast(
        self,
        now: datetime | None = None,
        cfg: Config | None = None,
        *,
        weather_location: WeatherLocation | None = None,
        pinned_weather: bool = False,
    ) -> Forecast | None: ...
    def forecast_fetched_at(self) -> datetime | None: ...
    def board_data(self, now: datetime, wanted: bool) -> BoardData | None: ...
    def art(self, now: datetime, pinned_piece: str | None = None) -> ArtView: ...
    def commit_art(self, now: datetime) -> None: ...
    def health(self) -> Health: ...


class LiveSources:
    """The real sources, each wrapped to degrade to ``None`` on failure.

    An exception in a source call logs one warning when the outage begins (not
    on every failing cycle) and is retried until it answers again. A source
    outage degrades that source to ``None``; it does not draw the corner marker,
    which reflects machine-health problems only.
    """

    def __init__(
        self,
        cfg: Config,
        client: httpx.Client,
        *,
        cache_dir: Path | None = None,
        state_dir: Path | None = None,
        clock: Callable[[], datetime] = _aware_now,
    ) -> None:
        self._cfg = cfg
        self._client = client
        self._clock = clock
        cache = Path(cache_dir) if cache_dir is not None else cfg.paths.cache
        state = Path(state_dir) if state_dir is not None else cfg.paths.state
        self._hub_authority = _hub_authority(cfg)
        self._covers = CoverArt(
            client, cache / "covers", f"http://{self._hub_authority}"
        )
        self._logos = LogoCache(client, cache / "logos")
        self._art = ArtLibrary(cfg.art.dir, state / CROPS_FILE)
        self._rotation = Rotation(state / "rotation.json", self._clock)
        # When each currently-failing source first failed, and when each health
        # URL was first unreachable (for the 15-minute grace).
        self._outages: dict[str, datetime] = {}
        self._unreachable: dict[str, datetime] = {}
        # Throttled external polling: the last good forecast and when it was
        # fetched; the cached schedule result (gamePk, possibly None) with the
        # day and time it was polled; and the last parsed game state.
        self._forecast_cache: Forecast | None = None
        self._forecast_at: datetime | None = None
        # The (latitude, longitude, timezone) the cached forecast was fetched
        # for, so a change of weather city (or back to the local location) drops
        # the stale cache instead of showing the old city until the TTL passes.
        self._forecast_key: tuple[float, float, str | None] | None = None
        # Whether the "weather on but no location" warning has already been
        # logged for the current state, so it fires once per state change.
        self._no_location_warned = False
        self._boards = BoardDataPoller(client, self._hub_authority)
        self._game_pk: int | None = None
        self._schedule_at: datetime | None = None
        self._schedule_day: date | None = None
        self._game_state: GameState | None = None

    def frame_control(self) -> FrameControl | None:
        # fetch_control already swallows its own HTTP errors and returns None for
        # a missing or bad file, so the guard here only catches the unexpected and
        # keeps a surprise from stopping the loop.
        return self._guard(
            "frame_control",
            lambda: framecontrol.fetch_control(
                self._client, self._hub_authority, self._cfg.frame.id
            ),
        )

    def now_playing(self) -> NowPlaying | None:
        return self._guard("now_playing", self._fetch_now_playing)

    def cover(self, np: NowPlaying) -> Image.Image | None:
        return self._guard("cover", lambda: self._covers.for_track(np))

    def game(self) -> GameState | None:
        now = self._clock()
        day = _local(now, self._cfg).date()

        if schedule_due(now, day, self._schedule_at, self._schedule_day):
            pk = self._guard(
                "game",
                lambda: mlb.find_game(self._client, self._cfg.game.team_id, day),
            )
            if "game" not in self._outages:
                # A successful poll (``pk`` may legitimately be None for no game
                # today). On failure we keep the old pk and retry next cycle.
                if pk != self._game_pk:
                    self._game_state = None
                self._game_pk = pk
                self._schedule_at = now
                self._schedule_day = day

        if self._game_pk is None:
            self._clear_outage("game")
            return None

        if feed_due(self._game_state):
            state = self._guard(
                "game",
                lambda: mlb.parse_game(mlb.fetch_feed(self._client, self._game_pk)),
            )
            if state is not None:
                self._game_state = state
        else:
            # Final (or held): no feed call, so no outage to carry.
            self._clear_outage("game")
        return self._game_state

    def logo(self, team_id: int) -> Image.Image | None:
        # cover and logo already swallow their own network errors and return
        # None, so the guard here never fires: a missing cover or logo is a
        # clean "nothing to draw" and deliberately does not feed the marker.
        return self._guard("logo", lambda: self._logos.for_team(team_id))

    def forecast(
        self,
        now: datetime | None = None,
        cfg: Config | None = None,
        *,
        weather_location: WeatherLocation | None = None,
        pinned_weather: bool = False,
    ) -> Forecast | None:
        cfg = cfg if cfg is not None else self._cfg
        # The hub's weather city, when set, supplies the forecast location and
        # timezone directly, never through cfg.location (whose timezone is the
        # frame's own schedule clock). Without one this is the local [location].
        location = self._forecast_location(cfg, weather_location)
        if location is None:
            # No location from the hub or the local config. If morning weather is
            # on, warn once per state change; the weather simply stays skipped,
            # a clean "nothing to show" rather than an outage.
            self._warn_no_location(cfg)
            self._clear_outage("forecast")
            return None
        # A location is available again: the next time it goes missing warns anew.
        self._no_location_warned = False

        key = (location.latitude, location.longitude, location.timezone)
        if key != self._forecast_key:
            # The city changed (a new hub city, or back to the local location):
            # drop the stale cache so the next due fetch shows the new place
            # rather than the old one until the TTL expires.
            self._forecast_cache = None
            self._forecast_at = None
            self._forecast_key = key

        now = now if now is not None else self._clock()
        if pinned_weather:
            # While the weather is pinned the forecast must stay current all day,
            # not only around the morning window, so refresh it every 30 minutes
            # regardless of the clock.
            due = self._forecast_at is None or now - self._forecast_at >= _FORECAST_TTL
        else:
            due = forecast_due(now, cfg, self._forecast_at)
        if not due:
            # Outside the span, or refreshed recently: serve the cache, no call.
            self._clear_outage("forecast")
            return self._forecast_cache

        value = self._guard("forecast", lambda: self._fetch_forecast(location))
        if value is not None:
            # Advance the timer only on success, so a failed fetch retries next
            # cycle rather than waiting out the TTL.
            self._forecast_cache = value
            self._forecast_at = now
        return self._forecast_cache

    def forecast_fetched_at(self) -> datetime | None:
        """When the cached forecast was last fetched successfully."""
        return self._forecast_at

    def board_data(self, now: datetime, wanted: bool) -> BoardData | None:
        """The hub's board data: fetched every 30 s only while ``wanted``."""
        return self._guard("board_data", lambda: self._boards.poll(now, wanted))

    def _forecast_location(
        self, cfg: Config, weather_location: WeatherLocation | None
    ) -> Location | None:
        """The location to fetch the forecast for, or ``None`` when none is set.

        The hub's weather city wins when present, carrying its own coordinates
        and timezone. Otherwise the local ``[location]`` is used, which is
        disabled (``None``) until it supplies coordinates.
        """
        if weather_location is not None:
            return Location(
                latitude=weather_location.latitude,
                longitude=weather_location.longitude,
                timezone=weather_location.timezone,
            )
        local = cfg.location
        if local.latitude is None or local.longitude is None:
            return None
        return local

    def art(self, now: datetime, pinned_piece: str | None = None) -> ArtView:
        view = self._guard("art", lambda: self._compute_art(now, pinned_piece))
        return view if isinstance(view, ArtView) else ArtView(piece=None)

    def _compute_art(self, now: datetime, pinned_piece: str | None) -> ArtView:
        """Follow the hub: read the control file, apply a command, pick a piece.

        The hub's settings override the local rotation interval; a missing or bad
        control file falls back to the local config. Only enabled folders are on
        the device (the sync mirrors just those), so the eligible set is the local
        library filtered by the landscape rule.

        While the art is pinned (``pinned_piece`` set) the frame holds that piece
        and the rotation does not advance; a pinned piece that has been deleted
        from the library falls back to the normal schedule (Review Focus 4).
        """
        control = artcontrol.fetch_control(
            self._client, self._hub_authority, self._cfg.frame.id
        )
        # The hub's cutoff is the one source of truth for every frame; the local
        # config is only the fallback when the hub does not set one.
        min_aspect = self._cfg.art.min_aspect
        if control is not None and control.min_aspect is not None:
            min_aspect = control.min_aspect
        eligible = self._art.eligible(min_aspect)

        if pinned_piece is not None:
            pinned = {piece.id: piece for piece in eligible}.get(pinned_piece)
            if pinned is not None:
                # Hold the pinned piece: the rotation does not advance and an art
                # command is not applied while the art is pinned. A show-now is a
                # board command, not a rotation one: it still runs (with nothing
                # to move), so the hold forms and the page gets its confirmation.
                hold = expired = None
                if control is not None and control.action == "show_board":
                    self._rotation.apply(control, [], now)
                    hold, expired = self._board_hold(control, now)
                return ArtView(
                    piece=pinned, forced=False, board_hold=hold, board_expired=expired
                )
            # The pinned piece is gone; fall through to the normal schedule.

        interval = (
            control.rotate_minutes
            if control is not None
            else self._cfg.art.rotate_minutes
        )
        forced = False
        seq = None
        if control is not None:
            forced = self._rotation.apply(control, eligible, now)
            if forced:
                # Only a command that ran and moved the piece carries its seq, so
                # the mirror's ``pending`` and ``applied_seq`` follow real changes.
                seq = self._rotation.last_applied_seq
        board_hold = board_expired = None
        if control is not None:
            board_hold, board_expired = self._board_hold(control, now)
        piece = self._rotation.current(eligible, now, interval)
        return ArtView(
            piece=piece,
            forced=forced,
            seq=seq,
            board_hold=board_hold,
            board_expired=board_expired,
        )

    def _board_hold(self, control, now: datetime):
        """``(hold, expired)`` for a ``show_board`` that ran for the first time.

        Only a command that ran now carries a hold: the startup baseline and a
        replay leave ``last_applied_seq`` unset. The hold is capped to ten minutes
        from first sight, so a frame clock behind the hub's cannot stretch it; one
        already over (a clock ahead) comes back as ``expired`` so the page hears
        the change failed.
        """
        if (
            control.action != "show_board"
            or control.seq is None
            or self._rotation.last_applied_seq != control.seq
            or control.board is None
            or control.hold_until is None
        ):
            return None, None
        until = min(control.hold_until, now + SHOW_NOW_HOLD)
        hold = rules.BoardHold(control.board, until, control.seq)
        return (hold, None) if until > now else (None, hold)

    def commit_art(self, now: datetime) -> None:
        # Confirm a scheduled advance only when the art screen actually reached
        # the panel, so "previous" walks what was shown (final review
        # Important-1). A command already advanced in ``apply``; this is then a
        # no-op. Never let a failure here stop the loop.
        self._guard("commit_art", lambda: self._rotation.commit(now))

    def health(self) -> Health:
        # Guarded like the other sources so a health-poll failure degrades to
        # "no known problems" and can never stop the loop.
        problems = self._guard(
            "health",
            lambda: health_source.fetch_health(
                self._client, self._cfg.health.urls, self._clock(), self._unreachable
            ),
        )
        return Health(problems=problems or ())

    def _fetch_now_playing(self) -> NowPlaying | None:
        doc = hubnowplaying.fetch_now_playing(self._client, self._hub_authority)
        return hubnowplaying.parse_now_playing(doc)

    def _fetch_forecast(self, location: Location) -> Forecast | None:
        data = weather_source.fetch_forecast(
            self._client, location.latitude, location.longitude, location.timezone
        )
        # Parse against ``now`` in the location's timezone, so the forecast's
        # naive local times read in the place being shown, not the machine's
        # zone. A location with no timezone keeps the system zone.
        return weather_source.parse_forecast(data, self._forecast_now(location))

    def _forecast_now(self, location: Location) -> datetime:
        now = self._clock()
        if location.timezone is not None:
            return now.astimezone(ZoneInfo(location.timezone))
        return now

    def _warn_no_location(self, cfg: Config) -> None:
        """Warn once when morning weather is on but no location is set.

        "Weather is on" means the effective config still carries the ``morning``
        screen in its priority (the hub has not disabled morning weather, or
        there is no hub control and the local default keeps it). When weather is
        off there is nothing to nag about, so the warning state resets.
        """
        weather_on = "morning" in cfg.schedule.priority
        if not weather_on:
            self._no_location_warned = False
            return
        if not self._no_location_warned:
            self._no_location_warned = True
            logger.warning(
                "weather is on but no location is set; "
                "set a weather city in the room picker Settings"
            )

    def _guard(self, name: str, call: Callable[[], object]):
        try:
            value = call()
        except Exception as error:  # a source failure must never crash the loop
            if name not in self._outages:
                self._outages[name] = self._clock()
                logger.warning("source %s failed: %s", name, error)
            return None
        if self._outages.pop(name, None) is not None:
            logger.info("source %s recovered", name)
        return value

    def _clear_outage(self, name: str) -> None:
        # A source we deliberately did not poll this cycle (cache hit, out of
        # window, no game) is not failing, so it leaves no lingering outage.
        self._outages.pop(name, None)


# The now-playing identity the settle holds on: title, artist, album. A track
# with a title but no artist carries an empty-string artist; album is None when
# absent. ``None`` (not this tuple) means nothing is playing.
TrackKey = tuple[str, str, str | None]


@dataclass
class AppState:
    """What the loop remembers between cycles: the last pushed redraw key.

    The key already folds in the marker state, so a change in health alone is
    enough to make the next permitted redraw repaint. (Outage tracking lives in
    ``LiveSources``, which is where the failing source calls are caught.)

    ``history_write_failing`` remembers whether the last art-history write
    failed, and ``mirror_write_failing`` the same for the frame mirror, so a
    persistent write outage is logged once (on the state change) rather than on
    every cycle.

    ``shown_identity`` is the now-playing identity currently on the panel (or
    ``None`` for nothing playing); ``pending`` is the identity the settle is
    waiting on and when it was first seen, or ``None`` when nothing is pending.
    Together they hold a changed identity off the panel until it has been stable
    for ``settle_seconds``.

    ``last_held`` remembers the last held redraw already logged (its reason and
    the changed decision), so a hold is logged once when it starts rather than on
    every 10 s cycle; a push clears it so the next hold logs afresh.

    ``pin_seq`` is the sequence number of the last pin the loop acted on, and
    ``pin_seen`` records that the loop has seen at least one control: the first
    control is adopted as a baseline without forcing a redraw (the startup grace),
    so a frame that boots with a pin already set does not wake the panel at night.
    A later pin with a higher ``seq`` forces one redraw even in quiet hours.
    """

    last_key: tuple | None = None
    history_write_failing: bool = False
    mirror_write_failing: bool = False
    shown_identity: TrackKey | None = None
    pending: tuple[TrackKey | None, datetime] | None = None
    last_held: tuple | None = None
    pin_seq: int | None = None
    pin_seen: bool = False
    pin_eval_failing: bool = False
    #: The latest command this frame applied (its seq and the piece id it moved
    #: to), and the highest seq whose piece has reached the panel. Both feed the
    #: mirror's ``applied_seq`` and ``pending`` (see ``_write_pending``).
    cmd_seq: int | None = None
    cmd_id: str | None = None
    applied_seq: int | None = None
    #: The art piece and effective crop box last drawn, mirrored in the state
    #: dir (``art-drawn.json``) so a restart still knows. ``drawn_loaded`` is
    #: whether the file has been read this process; ``drawn_write_failing`` logs
    #: a write outage once.
    drawn: tuple[str, tuple | None] | None = None
    drawn_loaded: bool = False
    drawn_write_failing: bool = False
    #: Boards. ``board_hold`` is the ``show_board`` command in force;
    #: ``hold_pushed`` the seq of the hold whose board has reached the panel (so
    #: a hold bypasses the gap until it is drawn). ``board_drawn`` is what the
    #: panel shows of the board, mirrored in ``board-drawn.json``; ``last_push_at``
    #: is the last push of any screen, which the gap is measured from.
    #: ``force_key`` remembers a forced board redraw the gap held back.
    board_hold: rules.BoardHold | None = None
    hold_pushed: int | None = None
    #: The seq of the latest show_board and when this frame first saw it, so a
    #: board with a weather block can wait up to ``HOLD_WEATHER_WAIT`` for the
    #: forecast before its first push.
    hold_seen: tuple[int, datetime] | None = None
    board_drawn: BoardDrawn | None = None
    board_drawn_loaded: bool = False
    last_push_at: datetime | None = None
    force_key: tuple | None = None
    #: The last good control and when it was read, so a missed read does not drop
    #: the boards (and flip the panel to art and back).
    last_control: FrameControl | None = None
    last_control_at: datetime | None = None
    pusher: RegionPusher | None = None
    board_push_failing: bool = False
    expired_notice: rules.BoardHold | None = None


#: How long the last good control's boards and schedule stand in for a missed read.
CONTROL_GRACE = timedelta(minutes=15)


def _settled(
    state: AppState, identity: TrackKey | None, now: datetime, cfg: Config
) -> bool:
    """Whether the now-playing identity has held long enough to redraw.

    An identity equal to what is already shown is settled at once, so bucket and
    room changes within the same track never wait. A changed identity starts (or
    continues) a settle timer and is held until it has been seen continuously for
    ``settle_seconds``; a different identity arriving mid-wait restarts the timer.
    """
    if identity == state.shown_identity:
        state.pending = None
        return True
    if state.pending is None or state.pending[0] != identity:
        state.pending = (identity, now)
        return False
    elapsed = (now - state.pending[1]).total_seconds()
    return elapsed >= cfg.schedule.settle_seconds


def _push_detail(
    screen: str, np: NowPlaying | None, art_piece: ArtPiece | None
) -> str:
    """A short identifier for the pushed screen: a piece id or a track title.

    Returns a leading-space suffix for the push log (``" Photos/beach.jpg"``) or
    an empty string when the screen has no obvious single identifier. Only data
    the screens already show reaches the log.
    """
    if screen == "art" and art_piece is not None:
        return f" {art_piece.id or art_piece.title}"
    if screen in ("now_playing", "split") and np is not None:
        return f" {np.title}"
    return ""


def _hold_signature(
    screen: str,
    np: NowPlaying | None,
    art_piece: ArtPiece | None,
    identity: TrackKey | None,
) -> object:
    """The stable identity of a held decision, for deduping the held log.

    The art piece id or the now-playing identity, deliberately without the
    progress bucket or health-marker bit that also ride in the redraw key. A
    hold on the same piece or track is then logged once even as its bucket
    advances or the marker flips through the night.
    """
    if screen == "art" and art_piece is not None:
        return art_piece.id or art_piece.title
    if screen in ("now_playing", "split"):
        return identity
    return None


def _log_held(
    state: AppState, reason: str, screen: str, signature: object
) -> None:
    """Log a held redraw once, when its reason, screen, or decision changes.

    ``signature`` identifies the held decision (see ``_hold_signature``). While
    it, ``reason``, and ``screen`` all stay the same the hold is not re-logged,
    so a steady hold does not spam the log every cycle.
    """
    held = (reason, screen, signature)
    if state.last_held == held:
        return
    state.last_held = held
    logger.info("redraw held: %s (%s)", reason, screen)


def _safe_active_pin(state: AppState, control: FrameControl | None, now: datetime):
    """The active pin, degrading to no pin if evaluating it raises.

    The parser rejects a naive ``until`` already, but this is a second line of
    defense for Review Focus 1: a frame-control problem must never stop the loop.
    Any exception here (a naive stamp that slipped through, say, which would raise
    on the aware/naive comparison) degrades to no pin, logged once per outage like
    the other sources.
    """
    try:
        pin = rules.active_pin(control, now)
    except Exception as error:
        if not state.pin_eval_failing:
            state.pin_eval_failing = True
            logger.warning("pin evaluation failed, ignoring pin: %s", error)
        return None
    if state.pin_eval_failing:
        state.pin_eval_failing = False
        logger.info("pin evaluation recovered")
    return pin


def run_once(
    state: AppState,
    cfg: Config,
    sources: Sources,
    display: Display,
    now: datetime,
    history: ArtHistory | None = None,
    pusher: RegionPusher | None = None,
) -> bool:
    """Evaluate the rules once; push and return ``True`` only if it redrew."""
    try:
        return _run_once(state, cfg, sources, display, now, history, pusher)
    finally:
        notice, state.expired_notice = state.expired_notice, None
        if notice is not None:
            # A show-now that was over before it could run: written last, so a
            # push in this cycle (which rewrites the mirror) cannot drop it.
            _write_pending(
                state, cfg.paths.public, notice.seq, notice.board,
                "failed", None, now, screen="board",
            )


def _run_once(
    state: AppState,
    cfg: Config,
    sources: Sources,
    display: Display,
    now: datetime,
    history: ArtHistory | None,
    pusher: RegionPusher | None,
) -> bool:
    if pusher is None:
        if state.pusher is None:
            state.pusher = RegionPusher()
        pusher = state.pusher
    control = sources.frame_control()
    boards_from = _boards_source(state, control, now)
    settings = control.settings if control is not None else None
    pin = _safe_active_pin(state, control, now)
    if control is not None and not state.pin_seen:
        # Startup grace: the first control the loop actually sees is a baseline,
        # not a change, so a reboot into an existing pin does not wake the panel
        # at night. A cycle with no control (the hub briefly unreachable) does not
        # spend the grace. A later pin with a higher seq forces one redraw (below).
        state.pin_seen = True
        if pin is not None:
            state.pin_seq = pin.seq
    # The hub's quiet hours and morning window override the local config while a
    # control is present; without one the frame keeps its local config.
    cfg = rules.effective_config(cfg, settings)
    kinds = (
        settings.now_playing_kinds
        if settings is not None
        else framecontrol.DEFAULT_KINDS
    )

    np_raw = sources.now_playing()
    np = rules.now_playing_for_frame(np_raw, kinds, pin)
    game_state = sources.game()
    weather_location = settings.weather_location if settings is not None else None
    # The art control is read before the forecast decision, so a show_board seen
    # for the first time counts as a hold in ``_boards_need_weather`` this cycle.
    pinned_piece = pin.piece if pin is not None and pin.what == "art" else None
    art_view = sources.art(now, pinned_piece)
    art_piece = art_view.piece
    if art_view.board_hold is not None:
        state.board_hold = art_view.board_hold
        if state.hold_seen is None or state.hold_seen[0] != art_view.board_hold.seq:
            state.hold_seen = (art_view.board_hold.seq, now)
    if state.board_hold is not None and now >= state.board_hold.until:
        state.board_hold = None
    forecast = sources.forecast(
        now,
        cfg,
        weather_location=weather_location,
        pinned_weather=(pin is not None and pin.what == "weather")
        or _boards_need_weather(boards_from, pin, state.board_hold, now, cfg),
    )
    ctx = rules.Context(
        now_playing=np,
        game=game_state,
        forecast=forecast,
        art=art_piece,
        boards=boards_from.boards if boards_from is not None else (),
        schedule=boards_from.schedule if boards_from is not None else (),
        board_hold=state.board_hold,
    )
    decision = rules.decide(now, cfg, ctx, pin)
    # The hub's board data is read only while a board is up or due within two
    # minutes; otherwise the poller returns what it last had and makes no call.
    board_data = sources.board_data(now, rules.board_wanted(now, cfg, ctx, pin))
    if decision.screen == "board" and decision.redraw_key[2][0] == "hold":
        if decision.redraw_key[2][1] != state.hold_pushed:
            # A show-now that has not reached the panel yet: it redraws even in
            # quiet hours and bypasses the gap until it does.
            decision = replace(decision, forced=True)
    if art_view.forced and decision.screen == "art":
        # A command (next, previous, show) just changed the piece: redraw now,
        # even in quiet hours.
        decision = replace(decision, forced=True)
    elif (
        decision.screen == "art"
        and art_piece is not None
        and _box_changed(state, cfg, art_piece)
    ):
        # The owner saved, edited or removed the crop of the piece on the panel:
        # redraw it with the new box on the same fast path commands use (quiet
        # hours and a pin do not hold it). It is not a command, so ``pending``
        # and ``applied_seq`` are untouched.
        decision = replace(decision, forced=True)

    identity = (np.title, np.artist, np.album) if np is not None else None
    # A command that moved the piece this cycle: remember it so the mirror can
    # announce the target (``pending``) and later confirm it (``applied_seq``).
    command = art_view.seq is not None and art_piece is not None
    if command:
        state.cmd_seq = art_view.seq
        state.cmd_id = art_piece.id or art_piece.title
    board_command = art_view.board_hold is not None
    if art_view.board_expired is not None:
        state.expired_notice = art_view.board_expired
    pend_screen = "board" if board_command else "art"
    if board_command:
        state.cmd_seq = art_view.board_hold.seq
        state.cmd_id = art_view.board_hold.board
    wait_reason = None
    if command and decision.screen != "art":
        wait_reason = _wait_reason(decision.screen, pin)
    if board_command and decision.screen != "board":
        wait_reason = _wait_reason(decision.screen, pin)
    # A board owns the frame: a changing track must not hold it on the settle.
    if decision.screen != "board" and not _settled(state, identity, now, cfg):
        # A changed identity is waiting out the settle, not yet on the panel.
        _log_held(state, "settling", decision.screen, identity)
        if command or board_command:
            _write_pending(
                state, cfg.paths.public, state.cmd_seq, state.cmd_id,
                "waiting", "settling", now, screen=pend_screen,
            )
        return False

    if pin is not None and (state.pin_seq is None or pin.seq > state.pin_seq):
        # A new pin (a higher seq than the last one acted on) forces one redraw,
        # even in quiet hours. This is past the settle gate, so a held cycle never
        # consumes the pin's one forced redraw. An unchanged pin, an expired pin,
        # and an unpin do not force: they return to the schedule at the next
        # permitted redraw.
        state.pin_seq = pin.seq
        decision = replace(decision, forced=True)

    health = sources.health()
    if decision.screen == "board":
        return _run_board(
            state, cfg, sources, display, pusher, now, decision, boards_from,
            board_data, forecast, health, board_command, wait_reason,
        )
    marker_state = bool(health.problems)
    key = decision.redraw_key + (marker_state,)

    keyed = replace(decision, redraw_key=key)
    if not rules.should_push(keyed, state.last_key, now, cfg):
        # should_push returns False either because nothing changed (key matches
        # what is shown, nothing to log) or because a changed, unforced decision
        # is held by quiet hours: that is the only other reason it declines here.
        if key != state.last_key:
            signature = _hold_signature(decision.screen, np, art_piece, identity)
            _log_held(state, "quiet hours", decision.screen, signature)
        else:
            # Nothing is held this cycle, so forget any earlier hold: a later
            # recurrence of it is a fresh hold and logs again.
            state.last_held = None
        if wait_reason is not None:
            _write_pending(
                state, cfg.paths.public, state.cmd_seq, state.cmd_id,
                "waiting", wait_reason, now, screen=pend_screen,
            )
        return False

    image = _render(
        decision.screen, cfg, sources, now, np, game_state, forecast, art_piece
    )
    image = marker.apply(image, health)
    if command and decision.screen == "art":
        _write_pending(
            state, cfg.paths.public, state.cmd_seq, state.cmd_id,
            "changing", None, now,
        )
    try:
        display.show(image)
    except Exception:
        if command and decision.screen == "art":
            _write_pending(
                state, cfg.paths.public, state.cmd_seq, state.cmd_id,
                "failed", None, now,
            )
        raise
    logger.info(
        "pushed %s%s (%s)",
        decision.screen,
        _push_detail(decision.screen, np, art_piece),
        "forced" if decision.forced else "scheduled",
    )
    if (
        decision.screen == "art"
        and art_piece is not None
        and state.cmd_id is not None
        and (art_piece.id or art_piece.title) == state.cmd_id
    ):
        # The commanded piece is on the panel: this and every later mirror write
        # carries its seq, which is how the page knows the change is done.
        state.applied_seq = state.cmd_seq
    _write_mirror(state, cfg.paths.public, image, decision.screen, now)
    if wait_reason is not None:
        # The panel took another screen; the piece is next but not drawn. The
        # mirror write above cleared ``pending``, so announce it again.
        _write_pending(
            state, cfg.paths.public, state.cmd_seq, state.cmd_id,
            "waiting", wait_reason, now, screen=pend_screen,
        )
    state.last_key = key
    state.last_held = None
    state.shown_identity = identity
    state.pending = None
    state.last_push_at = now
    _forget_board(state, cfg)
    if decision.screen == "art" and art_piece is not None:
        # The art screen is what reached the panel (its image already decoded),
        # so confirm any scheduled advance now: the rotation and its back stack
        # track what was shown, not the clock (final review Important-1). A
        # command already advanced in ``apply``, so this is then a no-op.
        sources.commit_art(now)
        _record_drawn(state, cfg, art_piece)
        if history is not None:
            # The history itself drops a piece that is already current, so a
            # redraw under the same slot (a marker flip, say) adds no duplicate.
            _record_history(state, history, art_piece, now)
    return True


#: How long a first show_board whose board has a weather block waits for the
#: forecast before it pushes with what it has (the stale look is the fallback).
HOLD_WEATHER_WAIT = timedelta(seconds=25)


def _awaiting_forecast(
    state: AppState,
    board: framecontrol.Board,
    values: dict[int, tuple],
    epoch: tuple,
    now: datetime,
) -> bool:
    """Whether a show-now that is not on the panel yet should wait for weather.

    It waits only while a weather slot reads stale and under 25 seconds have
    passed since the frame first saw the command. It is a decision retried each
    cycle, never a sleep. A clock that stepped back ends the wait.
    """
    if epoch[0] != "hold" or epoch[1] == state.hold_pushed:
        return False
    if state.hold_seen is None or state.hold_seen[0] != epoch[1]:
        return False
    waiting = any(
        slot is not None
        and slot.block == "weather"
        and isinstance(values.get(index), tuple)
        and values[index][:1] == ("stale",)
        for index, slot in enumerate(board.slots)
    )
    elapsed = now - state.hold_seen[1]
    return waiting and timedelta(0) <= elapsed < HOLD_WEATHER_WAIT


def _boards_source(
    state: AppState, control: FrameControl | None, now: datetime
) -> FrameControl | None:
    """The control whose boards, schedule and gap apply this cycle.

    A fresh read replaces the remembered one. A missed read keeps using the last
    good one for ``CONTROL_GRACE``, so a hub blip never flips a board to art and
    back (two 30 second repaints) for nothing.
    """
    if control is not None:
        state.last_control, state.last_control_at = control, now
        return control
    if (
        state.last_control is not None
        and state.last_control_at is not None
        and now - state.last_control_at <= CONTROL_GRACE
    ):
        return state.last_control
    return None


def _boards_need_weather(
    control: FrameControl | None,
    pin: framecontrol.Pin | None,
    hold: rules.BoardHold | None,
    now: datetime,
    cfg: Config,
) -> bool:
    """Whether a board that is up, or about to be, has a weather block.

    That is the board of a schedule window active now or starting within the
    forecast lead (30 minutes, so the forecast is there when the window opens),
    the pinned board, and a board held by show-now. Outside those, no extra
    forecast fetches are made.
    """
    if control is None:
        return False
    ids: set[str] = set()
    ctx = rules.Context(boards=control.boards, schedule=control.schedule)
    for at in (now, now + _FORECAST_LEAD):
        window = rules.scheduled_window(at, cfg, ctx)
        if window is not None:
            ids.add(window.entry.board)
    if pin is not None and pin.what == "board" and pin.board is not None:
        ids.add(pin.board)
    if hold is not None and now < hold.until:
        ids.add(hold.board)
    return any(
        slot is not None and slot.block == "weather"
        for board in control.boards
        if board.id in ids
        for slot in board.slots
    )


def _board_store(cfg: Config) -> BoardDrawnStore:
    return BoardDrawnStore(cfg.paths.state / BOARD_DRAWN_FILE)


def _load_board_drawn(state: AppState, cfg: Config) -> BoardDrawn | None:
    if not state.board_drawn_loaded:
        state.board_drawn_loaded = True
        state.board_drawn = _board_store(cfg).load()
    return state.board_drawn


def _forget_board(state: AppState, cfg: Config) -> None:
    """Another screen reached the panel: the board record no longer holds."""
    if state.board_drawn is None and state.board_drawn_loaded:
        return
    _board_store(cfg).clear()
    state.board_drawn = None
    state.board_drawn_loaded = True


def _board_views(
    board: framecontrol.Board,
    now: datetime,
    tz,
    board_data: BoardData | None,
    forecast: Forecast | None,
    forecast_at: datetime | None,
    health: Health,
    previous: dict[int, tuple] | None,
) -> tuple[dict[int, tuple], list[board_screen.BlockView | None], set[str]]:
    """The shown value and render view of every filled slot, the marker's value,
    and the urgent events between ``previous`` (what is drawn) and now."""
    values: dict[int, tuple] = {shown.MARKER_SLOT: ("marker", bool(health.problems))}
    views: list[board_screen.BlockView | None] = []
    events: set[str] = set()
    for index, slot in enumerate(SLOTS[board.layout]):
        filled = board.slots[index]
        if filled is None:
            views.append(None)
            continue
        doc = boarddata.block_for(board_data, filled.block)
        value = shown.shown_value(
            filled.block,
            filled.options,
            doc,
            now,
            tz=tz,
            rect_size=(slot.w, slot.h),
            forecast=forecast,
            forecast_at=forecast_at,
        )
        values[index] = value
        if previous is not None and doc is not None:
            event = shown.urgent_event(
                filled.block, previous.get(index), value, doc.data, doc.as_of
            )
            if event is not None:
                events.add(event)
        if previous is not None and filled.block == "weather":
            if shown.weather_event(previous.get(index), value):
                events.add("weather")
        views.append(
            board_screen.BlockView(
                filled.block,
                filled.options,
                doc,
                value,
                value[0] == "stale",
                forecast if filled.block == "weather" else None,
            )
        )
    return values, views, events


def _run_board(
    state: AppState,
    cfg: Config,
    sources: Sources,
    display: Display,
    pusher: RegionPusher,
    now: datetime,
    decision: rules.Decision,
    control: FrameControl | None,
    board_data: BoardData | None,
    forecast: Forecast | None,
    health: Health,
    board_command: bool,
    wait_reason: str | None,
) -> bool:
    """Draw the board the rules chose, as one full or one region push, or hold.

    Quiet hours hold every redraw but a forced one (a show-now, a pin change).
    The gap holds every redraw but an urgent event or a show-now. Only slot
    names, block types and counts are logged, never a value.
    """
    if control is None:
        return False
    board = next((b for b in control.boards if b.id == decision.board), None)
    if board is None:
        return False
    tz = _local(now, cfg).tzinfo
    drawn = _load_board_drawn(state, cfg)
    key = decision.redraw_key
    same = drawn is not None and drawn.key == key
    values, views, events = _board_views(
        board, now, tz, board_data, forecast, sources.forecast_fetched_at(), health,
        drawn.values if same else None,
    )
    epoch = key[2]
    # A forecast arriving under a held board is urgent once per hold (it reuses
    # the planner's ``urgent`` flag); on any other board it waits for the gap.
    events.discard("weather")
    if epoch[0] == "hold" and _weather_arrived(board, drawn if same else None, values):
        events.add(f"weather:{epoch[1]}")
    fresh_events = events - set(drawn.consumed if drawn else ())
    if _awaiting_forecast(state, board, values, epoch, now):
        _log_held(state, "weather wait", "board", board.id)
        if board_command:
            _write_pending(
                state, cfg.paths.public, state.cmd_seq, state.cmd_id,
                "changing", None, now, screen="board",
            )
        return False
    urgent = bool(fresh_events)
    forced = decision.forced or state.force_key == key
    quiet_hold = rules.in_quiet_hours(now, cfg) and not forced
    bypass_gap = epoch[0] == "hold" and epoch[1] != state.hold_pushed
    pushes = [t for t in (state.last_push_at, drawn.last_push if drawn else None) if t]
    last_push = max(pushes, default=None)
    common = dict(
        key=key, layout=board.layout, values=values, drawn=drawn, now=now,
        gap_minutes=control.gap_minutes, last_push=last_push,
    )
    plan = plan_board_redraw(
        **common, urgent=urgent, bypass_gap=bypass_gap, quiet_hold=quiet_hold
    )
    if plan[0] == "none":
        work = plan_board_redraw(**common, bypass_gap=True)[0] != "none"
        if work:
            if quiet_hold:
                reason = "quiet hours"
            elif plan_board_redraw(**{**common, "gap_minutes": 0})[0] == "none":
                reason = "claude pacing"
            else:
                reason = "redraw gap"
            _log_held(state, reason, "board", board.id)
            if forced:
                state.force_key = key
        else:
            state.last_held = None
            state.force_key = None
        if wait_reason is not None:
            _write_pending(
                state, cfg.paths.public, state.cmd_seq, state.cmd_id,
                "waiting", wait_reason, now, screen="board",
            )
        return False

    image = marker.apply(
        board_screen.render_board(board, board.layout, views, now, tz=tz), health
    )
    if board_command:
        _write_pending(
            state, cfg.paths.public, state.cmd_seq, state.cmd_id,
            "changing", None, now, screen="board",
        )
    hold = state.board_hold
    confirm = hold.seq if hold is not None and epoch == ("hold", hold.seq) else None
    try:
        outcome = push_planned(
            display, pusher, state, cfg.paths.public, image, "board", plan, now,
            applied_seq=confirm,
        )
    except Exception:
        if board_command:
            _write_pending(
                state, cfg.paths.public, state.cmd_seq, state.cmd_id,
                "failed", None, now, screen="board",
            )
        raise
    logger.info("pushed board %s (%s, %s)", board.id, outcome, plan[0])
    record = after_push(
        drawn, key, board.layout, values, now, outcome, fired=sorted(fresh_events)
    )
    state.board_drawn, state.board_drawn_loaded = record, True
    _board_store(cfg).save(record)
    if epoch[0] == "hold":
        state.hold_pushed = epoch[1]
    state.last_key = key
    state.last_held = None
    state.force_key = None
    state.shown_identity = None
    state.pending = None
    state.last_push_at = now
    return True


def _weather_arrived(
    board: framecontrol.Board, drawn: BoardDrawn | None, values: dict[int, tuple]
) -> bool:
    """Whether a weather slot went from stale (drawn) to live (now)."""
    if drawn is None:
        return False
    return any(
        slot is not None
        and slot.block == "weather"
        and shown.weather_event(drawn.values.get(index), values.get(index))
        for index, slot in enumerate(board.slots)
    )


def _box_changed(state: AppState, cfg: Config, piece: ArtPiece) -> bool:
    """Whether ``piece`` is what the panel last drew but with a different box.

    A piece never recorded (the first run after an upgrade, or a different piece
    than the last drawn) is not a change: boxes newly appearing for every piece
    must not cause a redraw storm, and a new piece redraws on its own schedule.
    """
    if not state.drawn_loaded:
        state.drawn_loaded = True
        state.drawn = load_drawn(cfg.paths.state / DRAWN_FILE)
    drawn = state.drawn
    return drawn is not None and drawn[0] == piece.id and drawn[1] != piece.box


def _record_drawn(state: AppState, cfg: Config, piece: ArtPiece) -> None:
    """Remember the piece and box just drawn, surviving any write failure."""
    state.drawn_loaded = True
    state.drawn = (piece.id, piece.box)
    try:
        save_drawn(cfg.paths.state / DRAWN_FILE, piece.id, piece.box)
    except OSError as error:
        if not state.drawn_write_failing:
            state.drawn_write_failing = True
            logger.warning("art drawn-box record write failed: %s", error)
        return
    if state.drawn_write_failing:
        state.drawn_write_failing = False
        logger.info("art drawn-box record write recovered")


def _wait_reason(screen: str, pin) -> str:
    """Why a commanded piece is not drawn now, in the contract's words.

    ``screen`` is the generic reason for any other scheduled screen (the morning
    weather, say), so the page says "Up next" instead of timing out.
    """
    if pin is not None:
        return "pin"
    if screen in ("now_playing", "split"):
        return "music"
    if screen == "game":
        return "game"
    return "screen"


def _record_history(
    state: AppState, history: ArtHistory, piece: ArtPiece, now: datetime
) -> None:
    """Record ``piece`` in the art history, surviving any write failure.

    The display is already pushed by the time this runs. A write to the public
    directory can still fail (it may not be writable yet on a fresh boot), and
    that failure must never stop the loop or systemd will restart it into an
    endless e-ink repaint. Swallow the error and log it once per outage.
    """
    try:
        history.record(piece, now)
    except OSError as error:
        if not state.history_write_failing:
            state.history_write_failing = True
            logger.warning("art history write failed: %s", error)
        return
    if state.history_write_failing:
        state.history_write_failing = False
        logger.info("art history write recovered")


#: The mode the published mirror files carry, so nginx can serve them.
_PUBLIC_FILE_MODE = 0o644


def _write_mirror(
    state: AppState, public: Path, image: Image.Image, screen: str, now: datetime
) -> None:
    """Publish the pushed image as the frame mirror, surviving any write failure.

    After a successful push the frame writes ``frame.png`` (the pushed image
    through ``simulate_panel``, so it reads like the reflective panel) and
    ``frame.json`` (``{"updated_at", "screen"}``) into the public directory the
    hub mirrors onto the room-picker page. The write can fail (the directory may
    not be writable yet on a fresh boot); as with the art history that must never
    stop the loop, so the error is swallowed and logged once per outage.
    """
    try:
        _write_mirror_files(public, image, screen, now, state.applied_seq)
    except OSError as error:
        if not state.mirror_write_failing:
            state.mirror_write_failing = True
            logger.warning("frame mirror write failed: %s", error)
        return
    if state.mirror_write_failing:
        state.mirror_write_failing = False
        logger.info("frame mirror write recovered")


write_mirror = _write_mirror
"""Public name for the mirror write, for callers outside this module."""


def push_planned(
    display: Display,
    pusher: RegionPusher,
    state: AppState,
    public: Path,
    image: Image.Image,
    screen: str,
    plan: tuple,
    now: datetime,
    applied_seq: int | None = None,
) -> str:
    """Draw ``image`` as ``plan`` says, then write the full-frame mirror.

    A region push still mirrors the whole new image (``frame.png`` through
    ``simulate_panel`` and ``frame.json``). It leaves ``pending`` alone. The
    ``applied_seq`` it is given (a show-now whose board is now on the panel) is
    recorded only after the push succeeded, so the mirror confirms real work. A
    ``("none",)`` plan pushes and writes nothing.
    """
    outcome = pusher.push(display, image, plan)
    if outcome != "none":
        if applied_seq is not None:
            state.applied_seq = applied_seq
        write_mirror(state, public, image, screen, now)
    return outcome


def _write_mirror_files(
    public: Path,
    image: Image.Image,
    screen: str,
    now: datetime,
    applied_seq: int | None = None,
) -> None:
    """Atomically write ``frame.png`` and ``frame.json`` into ``public``.

    ``applied_seq`` (the latest command whose piece is on the panel) rides along
    once there is one. ``pending`` is never written here: a push clears it.
    """
    public.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    simulate_panel(image).save(buffer, format="PNG")
    _atomic_write(public / "frame.png", buffer.getvalue())
    document: dict = {"updated_at": now.isoformat(), "screen": screen}
    if applied_seq is not None:
        document["applied_seq"] = applied_seq
    _atomic_write(
        public / "frame.json", (json.dumps(document, indent=2) + "\n").encode("utf-8")
    )


#: ``since`` is capped to this many characters, the hub validator's limit.
_PENDING_SINCE_MAX = 40


def _write_pending(
    state: AppState,
    public: Path,
    seq: int,
    piece_id: str,
    pending_state: str,
    reason: str | None,
    now: datetime,
    screen: str = "art",
) -> None:
    """Announce a command's target in ``frame.json`` without a push.

    Only ``frame.json`` is rewritten, keeping the last ``updated_at`` and
    ``screen`` (so the hub does not refetch an unchanged ``frame.png``) and the
    current ``applied_seq``. A failed write is swallowed and logged once per
    outage, like the mirror itself: feedback must never stop the loop.
    """
    pending = {
        "seq": seq,
        "id": piece_id,
        "since": now.isoformat()[:_PENDING_SINCE_MAX],
        "state": pending_state,
        "reason": reason,
    }
    try:
        path = public / "frame.json"
        document: dict = {"updated_at": now.isoformat(), "screen": screen}
        try:
            existing = json.loads(path.read_text())
            if isinstance(existing, dict):
                for key in ("updated_at", "screen"):
                    if isinstance(existing.get(key), str) and existing[key]:
                        document[key] = existing[key]
        except (OSError, ValueError):
            pass
        if state.applied_seq is not None:
            document["applied_seq"] = state.applied_seq
        document["pending"] = pending
        public.mkdir(parents=True, exist_ok=True)
        _atomic_write(path, (json.dumps(document, indent=2) + "\n").encode("utf-8"))
    except OSError as error:
        if not state.mirror_write_failing:
            state.mirror_write_failing = True
            logger.warning("frame mirror write failed: %s", error)
        return
    if state.mirror_write_failing:
        state.mirror_write_failing = False
        logger.info("frame mirror write recovered")


def _atomic_write(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` via a temp file and rename, chmod 0644."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp, _PUBLIC_FILE_MODE)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def run_forever(
    cfg: Config,
    *,
    sources: Sources | None = None,
    display: Display | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], datetime] = _aware_now,
) -> None:
    """Run the loop forever, sleeping ``check_seconds`` between evaluations."""
    if display is None:
        display = InkyDisplay()
    owned_client: httpx.Client | None = None
    if sources is None:
        owned_client = httpx.Client()
        sources = LiveSources(
            cfg, owned_client, cache_dir=cfg.paths.cache, state_dir=cfg.paths.state
        )

    state = AppState()
    history = ArtHistory(cfg.paths.public / "art-history.json")
    pusher = RegionPusher(cfg.paths.state / "region-state.json")
    try:
        while True:
            run_once(state, cfg, sources, display, clock(), history, pusher)
            sleep(cfg.schedule.check_seconds)
    finally:
        if owned_client is not None:
            owned_client.close()


def _render(
    screen: str,
    cfg: Config,
    sources: Sources,
    now: datetime,
    np: NowPlaying | None,
    game_state: GameState | None,
    forecast: Forecast | None,
    art_piece: ArtPiece | None,
) -> Image.Image:
    if screen == "now_playing":
        return now_playing_screen.render(np, sources.cover(np), now)
    if screen == "split":
        return split.render(forecast, np, sources.cover(np), now)
    if screen == "weather":
        return weather.render(forecast, now)
    if screen == "game":
        away = sources.logo(game_state.away.id)
        home = sources.logo(game_state.home.id)
        return game_screen.render(game_state, away, home)
    if screen == "art":
        image = load_piece_image(art_piece)
        if image is not None:
            return art_screen.render(art_piece, image)
    return placeholder.render(_PLACEHOLDER_MESSAGE)

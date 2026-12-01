"""Command-line entry point.

With no subcommand it resolves the config so an install can confirm the app is
wired up. ``preview`` renders a screen to an 800x480 PNG on the Mac, with no Pi
or panel attached. Each screen is its own ``preview`` subparser, so later tasks
add ``preview music``, ``preview game`` and the rest the same way ``preview
art`` is added here.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import httpx
from PIL import Image

from nightstand import __version__
from nightstand.app import AppState, LiveSources, run_forever, run_once
from nightstand.art import ArtLibrary, load_piece_image
from nightstand.config import Config, load_config
from nightstand.crops import CROPS_FILE
from nightstand.display import FileDisplay, InkyDisplay, normalize_region
from nightstand.models import ArtPiece, Health
from nightstand.screens import (
    art,
    game,
    marker,
    now_playing,
    placeholder,
    split,
    weather,
)
from nightstand.sources import artcontrol, hubnowplaying, mlb
from nightstand.sources import weather as weather_source
from nightstand.sources.artsync import sync_index
from nightstand.sources.museums import fetch_museum

logger = logging.getLogger(__name__)

_EMPTY_ART_MESSAGE = "Add art to the share"
_NOTHING_PLAYING_MESSAGE = "Nothing playing"
_NO_GAME_MESSAGE = "No game today"
_NO_WEATHER_MESSAGE = "Weather unavailable"
_SELFTEST_MESSAGE = "Nightstand"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nightstand",
        description="Bedside e-ink picture frame.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    # The hidden ``display`` command is left out of the usage line too.
    subparsers = parser.add_subparsers(
        dest="command", metavar="{preview,show,run,selftest,art}"
    )
    _add_preview(subparsers)
    _add_show(subparsers)
    _add_run(subparsers)
    _add_selftest(subparsers)
    _add_art(subparsers)
    _add_display(subparsers)

    args = parser.parse_args(argv)

    if args.command == "preview":
        return _run_preview(args)
    if args.command == "show":
        return _show(args)
    if args.command == "run":
        return _run(args)
    if args.command == "selftest":
        return _selftest(args)
    if args.command == "art":
        return _run_art(args)
    if args.command == "display":
        return _region_test(args)

    config = load_config()
    print(f"nightstand {__version__}: hub {config.hub.host}")
    return 0


def _add_show(subparsers: argparse._SubParsersAction) -> None:
    show = subparsers.add_parser(
        "show", help="push a PNG to the panel (on the Pi, with the inky extra)"
    )
    show.add_argument("path", type=Path, help="the PNG to display")
    show.add_argument(
        "--saturation",
        type=float,
        default=None,
        help="how vivid the six inks render, 0.0 to 1.0 (default: the driver's)",
    )


def _add_display(subparsers: argparse._SubParsersAction) -> None:
    # Hidden developer command: it is left out of --help on purpose.
    display = subparsers.add_parser("display", help=argparse.SUPPRESS)
    actions = display.add_subparsers(dest="action", required=True)
    test = actions.add_parser(
        "region-test",
        help="hardware check: draw a base image, then a pattern in one box",
    )
    for name in ("x0", "y0", "x1", "y1"):
        test.add_argument(name, type=int, help="panel pixels: left top right bottom")


_REGION_TEST_GATE = "NIGHTSTAND_ALLOW_REGION_TEST"


def _region_test(args: argparse.Namespace) -> int:
    """Draw a base image, then a visible pattern in a box by partial refresh.

    Each push takes about 30 seconds and flashes the panel, so it only runs when
    ``NIGHTSTAND_ALLOW_REGION_TEST=1``.
    """
    from PIL import ImageDraw

    from nightstand.palette import PURE
    from nightstand.screens.common import HEIGHT, WIDTH

    if os.environ.get(_REGION_TEST_GATE) != "1":
        print(
            f"region-test flashes the panel for about a minute; "
            f"set {_REGION_TEST_GATE}=1 to run it",
            file=sys.stderr,
        )
        return 2
    try:
        box = normalize_region((args.x0, args.y0, args.x1, args.y1), (WIDTH, HEIGHT))
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    base = Image.new("RGB", (WIDTH, HEIGHT), PURE["white"])
    draw = ImageDraw.Draw(base)
    for x in range(0, WIDTH, 100):
        draw.line([(x, 0), (x, HEIGHT)], fill=PURE["black"])
    for y in range(0, HEIGHT, 100):
        draw.line([(0, y), (WIDTH, y)], fill=PURE["black"])

    new = base.copy()
    draw = ImageDraw.Draw(new)
    left, top, right, bottom = box
    inks = [PURE[name] for name in ("red", "yellow", "green", "blue", "black")]
    stripe = max(1, (right - left) // len(inks))
    for index, ink in enumerate(inks):
        stripe_right = right if index == len(inks) - 1 else left + (index + 1) * stripe
        draw.rectangle(
            [left + index * stripe, top, stripe_right - 1, bottom - 1], fill=ink
        )
    draw.rectangle([left, top, right - 1, bottom - 1], outline=PURE["black"], width=2)

    display = InkyDisplay()
    display.show(base)
    display.push_region(new, box)
    return 0


def _add_run(subparsers: argparse._SubParsersAction) -> None:
    run = subparsers.add_parser("run", help="run the display loop")
    run.add_argument(
        "--display",
        choices=("inky", "file"),
        default="inky",
        help="where to push: the panel (default) or a PNG for development",
    )
    run.add_argument(
        "--out", type=Path, help="PNG path, required when --display file"
    )
    run.add_argument(
        "--once",
        action="store_true",
        help="render a single cycle and exit, instead of looping",
    )


def _add_selftest(subparsers: argparse._SubParsersAction) -> None:
    subparsers.add_parser(
        "selftest",
        help="render every screen from the bundled fixtures; non-zero on failure",
    )


def _add_art(subparsers: argparse._SubParsersAction) -> None:
    art_cmd = subparsers.add_parser("art", help="manage the local art collection")
    actions = art_cmd.add_subparsers(dest="action", required=True)

    actions.add_parser("sync", help="mirror the hub's art share to the local cache")

    fetch = actions.add_parser(
        "fetch",
        help="download public-domain works from a museum or Wikimedia Commons",
    )
    fetch.add_argument(
        "source",
        choices=("met", "aic", "commons"),
        help="which source (commons searches paintings by the --query artist)",
    )
    fetch.add_argument(
        "--query",
        required=True,
        help="search text, or the artist name for the commons source",
    )
    fetch.add_argument(
        "--limit", type=int, default=20, help="most works to fetch (default 20)"
    )
    fetch.add_argument(
        "--min-aspect",
        type=float,
        default=1.1,
        help="discard works narrower than this width/height (default 1.1)",
    )
    fetch.add_argument(
        "--min-colorfulness",
        type=float,
        default=25.0,
        help="discard works drabber than this colorfulness (default 25, 0 off)",
    )
    fetch.add_argument(
        "--dest",
        type=Path,
        required=True,
        help="destination directory (e.g. the mounted art share); never the repo",
    )


def _add_preview(subparsers: argparse._SubParsersAction) -> None:
    preview = subparsers.add_parser("preview", help="render a screen to a PNG")
    screens = preview.add_subparsers(dest="screen", required=True)

    art_screen = screens.add_parser("art", help="the art screen")
    art_screen.add_argument("--art-dir", type=Path, required=True)
    art_screen.add_argument("--at", help="ISO timestamp to render for (default now)")
    art_screen.add_argument(
        "--panel",
        action="store_true",
        help="simulate the muted panel look",
    )
    art_screen.add_argument("-o", "--out", type=Path, required=True)

    now_playing_screen = screens.add_parser(
        "now-playing", help="the now-playing screen"
    )
    now_playing_screen.add_argument(
        "--fixture",
        type=Path,
        required=True,
        help="a recorded now-playing.json document from the hub",
    )
    now_playing_screen.add_argument(
        "--cover", type=Path, help="a local image to use as the cover art"
    )
    now_playing_screen.add_argument(
        "--at", help="ISO timestamp to render for (default now)"
    )
    now_playing_screen.add_argument(
        "--panel",
        action="store_true",
        help="simulate the muted panel look",
    )
    now_playing_screen.add_argument("-o", "--out", type=Path, required=True)

    game_screen = screens.add_parser("game", help="the Padres game screen")
    game_screen.add_argument(
        "--fixture",
        type=Path,
        required=True,
        help="a recorded MLB feed/live response",
    )
    game_screen.add_argument(
        "--panel",
        action="store_true",
        help="simulate the muted panel look",
    )
    game_screen.add_argument("-o", "--out", type=Path, required=True)

    weather_screen = screens.add_parser("weather", help="the weather screen")
    weather_screen.add_argument(
        "--fixture",
        type=Path,
        required=True,
        help="a recorded Open-Meteo forecast response",
    )
    weather_screen.add_argument(
        "--at", help="ISO timestamp to render for (default now)"
    )
    weather_screen.add_argument(
        "--panel",
        action="store_true",
        help="simulate the muted panel look",
    )
    weather_screen.add_argument("-o", "--out", type=Path, required=True)

    split_screen = screens.add_parser("split", help="the weather and now-playing split")
    split_screen.add_argument(
        "--fixture",
        type=Path,
        required=True,
        help="a recorded Open-Meteo forecast response",
    )
    split_screen.add_argument(
        "--now-playing",
        type=Path,
        required=True,
        dest="now_playing",
        help="a recorded now-playing.json document from the hub",
    )
    split_screen.add_argument(
        "--cover", type=Path, help="a local image to use as the cover art"
    )
    split_screen.add_argument("--at", help="ISO timestamp to render for (default now)")
    split_screen.add_argument(
        "--panel",
        action="store_true",
        help="simulate the muted panel look",
    )
    split_screen.add_argument("-o", "--out", type=Path, required=True)


def _run_preview(args: argparse.Namespace) -> int:
    if args.screen == "art":
        return _preview_art(args)
    if args.screen == "now-playing":
        return _preview_now_playing(args)
    if args.screen == "game":
        return _preview_game(args)
    if args.screen == "weather":
        return _preview_weather(args)
    if args.screen == "split":
        return _preview_split(args)
    return 1


def _preview_art(args: argparse.Namespace) -> int:
    config = load_config()
    at = datetime.fromisoformat(args.at) if args.at else datetime.now()

    library = ArtLibrary(args.art_dir)
    piece = library.pick(at, config.art.rotate_minutes, config.art.min_aspect)

    image = load_piece_image(piece) if piece is not None else None
    if piece is None or image is None:
        rendered = placeholder.render(_EMPTY_ART_MESSAGE)
    else:
        rendered = art.render(piece, image)

    FileDisplay(args.out, panel=args.panel).show(rendered)
    return 0


def _preview_now_playing(args: argparse.Namespace) -> int:
    doc = json.loads(args.fixture.read_text())
    np = hubnowplaying.parse_now_playing(doc)
    at = _preview_time(args.at)

    if np is None:
        rendered = placeholder.render(_NOTHING_PLAYING_MESSAGE)
    else:
        cover = Image.open(args.cover) if args.cover else None
        rendered = now_playing.render(np, cover, at)

    FileDisplay(args.out, panel=args.panel).show(rendered)
    return 0


def _preview_time(at: str | None) -> datetime:
    """An aware ``now`` for a preview: the parsed ``--at`` or the current time.

    The now-playing screen extrapolates the position against an aware
    ``position_at``, so the time it renders for must be aware too; a bare
    timestamp is read in the local zone.
    """
    if at:
        return datetime.fromisoformat(at).astimezone()
    return datetime.now().astimezone()


def _preview_game(args: argparse.Namespace) -> int:
    config = load_config()
    feed = json.loads(args.fixture.read_text())
    state = mlb.parse_game(feed)

    if state is None:
        rendered = placeholder.render(_NO_GAME_MESSAGE)
    else:
        # Fetch real logos for a realistic preview; a logo that cannot be
        # fetched (offline, say) falls back to the team abbreviation.
        logos_dir = _resolve_cache_dir(config) / "logos"
        with httpx.Client() as client:
            cache = mlb.LogoCache(client, logos_dir)
            away_logo = cache.for_team(state.away.id)
            home_logo = cache.for_team(state.home.id)
        rendered = game.render(state, away_logo, home_logo)

    FileDisplay(args.out, panel=args.panel).show(rendered)
    return 0


def _preview_weather(args: argparse.Namespace) -> int:
    data = json.loads(args.fixture.read_text())
    at = datetime.fromisoformat(args.at) if args.at else datetime.now()
    forecast = weather_source.parse_forecast(data, at)

    if forecast is None:
        rendered = placeholder.render(_NO_WEATHER_MESSAGE)
    else:
        rendered = weather.render(forecast, at)
    FileDisplay(args.out, panel=args.panel).show(rendered)
    return 0


def _preview_split(args: argparse.Namespace) -> int:
    data = json.loads(args.fixture.read_text())
    at = datetime.fromisoformat(args.at) if args.at else datetime.now()
    forecast = weather_source.parse_forecast(data, at)

    doc = json.loads(args.now_playing.read_text())
    np = hubnowplaying.parse_now_playing(doc)

    if forecast is None:
        rendered = placeholder.render(_NO_WEATHER_MESSAGE)
    elif np is None:
        # With nothing playing there is no strip to draw; the plain weather
        # screen is the right fallback for a split preview.
        rendered = weather.render(forecast, at)
    else:
        cover = Image.open(args.cover) if args.cover else None
        rendered = split.render(forecast, np, cover, at)

    FileDisplay(args.out, panel=args.panel).show(rendered)
    return 0


def _show(args: argparse.Namespace) -> int:
    """Load a PNG and push it to the panel through the Inky driver.

    The image is sent as given; a screen rendered by nightstand is already
    reduced to the six pure panel colors.
    """
    img = Image.open(args.path)
    InkyDisplay(saturation=args.saturation).show(img)
    return 0


def _configure_logging(stream: object | None = None) -> None:
    """Make the nightstand service's INFO logs visible in the journal.

    systemd captures the process's stderr into the journal, so a single stream
    handler there is all the redraw and held-redraw INFO lines need to show up.
    The ``nightstand`` package logs at INFO; third-party libraries (httpx and the
    rest) stay at the root WARNING level so the journal stays quiet.
    """
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    root.addHandler(handler)
    logging.getLogger("nightstand").setLevel(logging.INFO)


def _run(args: argparse.Namespace) -> int:
    _configure_logging()
    config = load_config()
    display = _build_display(args)
    if display is None:
        return 2

    client = httpx.Client()
    try:
        sources = LiveSources(
            config,
            client,
            cache_dir=_resolve_cache_dir(config),
            state_dir=config.paths.state,
        )
        if args.once:
            run_once(
                AppState(), config, sources, display, datetime.now().astimezone()
            )
            return 0
        run_forever(config, sources=sources, display=display)
    finally:
        client.close()
    return 0


def _run_art(args: argparse.Namespace) -> int:
    if args.action == "sync":
        return _art_sync(args)
    if args.action == "fetch":
        return _art_fetch(args)
    return 1


def _art_sync(args: argparse.Namespace) -> int:
    config = load_config()
    authority = _hub_authority(config)
    index_url = f"http://{authority}/art-index.json"
    base_url = f"http://{authority}"
    dest = config.art.dir
    with httpx.Client() as client:
        control = artcontrol.fetch_control(client, authority, config.frame.id)
        enabled = set(control.folders_enabled) if control is not None else None
        result = sync_index(
            client,
            index_url,
            base_url,
            dest,
            enabled,
            crops_path=config.paths.state / CROPS_FILE,
        )
    print(
        f"art sync: +{result.added} added, {result.updated} updated, "
        f"{result.removed} removed"
    )
    return 0


def _art_fetch(args: argparse.Namespace) -> int:
    with httpx.Client() as client:
        result = fetch_museum(
            client,
            args.source,
            args.query,
            args.dest,
            args.limit,
            args.min_aspect,
            args.min_colorfulness,
        )
    failed = (
        result.kept
        - result.written
        - result.skipped
        - result.skipped_shape
        - result.skipped_faint
        - result.skipped_drab
    )
    summary = (
        f"art fetch ({args.source} {args.query!r}): "
        f"{result.found} found, {result.kept} public-domain, "
        f"{result.written} written, {result.skipped} already present"
    )
    if result.skipped_shape > 0:
        summary += f", {result.skipped_shape} skipped (shape)"
    if result.skipped_faint > 0:
        summary += f", {result.skipped_faint} skipped (faint)"
    if result.skipped_drab > 0:
        summary += f", {result.skipped_drab} skipped (drab)"
    if failed > 0:
        summary += f", {failed} failed to download"
    print(summary)
    return 0


def _hub_authority(config: Config) -> str:
    """The hub's HTTP authority, omitting the port when it is the default 80."""
    host = config.hub.host
    port = config.hub.http_port
    return host if port == 80 else f"{host}:{port}"


def _build_display(args: argparse.Namespace):
    if args.display == "file":
        if args.out is None:
            print("run --display file requires --out", file=sys.stderr)
            return None
        return FileDisplay(args.out)
    return InkyDisplay()


def _selftest(args: argparse.Namespace) -> int:
    """Render every screen from the bundled fixtures; exit non-zero on failure.

    This is the on-device check ``deploy/update.sh`` runs after an update.
    ``update.sh`` reads the exit status directly, so nothing is written to disk.
    """
    try:
        _render_all_screens()
    except Exception as error:  # any failure to render is a failed selftest
        logger.exception("selftest failed")
        print(f"selftest failed: {error}", file=sys.stderr)
        return 1
    print("selftest passed")
    return 0


def _render_all_screens() -> None:
    """Render each screen once from fixtures, raising on any failure."""
    fixtures = _fixtures_dir()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)

        _save(placeholder.render(_SELFTEST_MESSAGE), out / "placeholder.png")

        # Art is device-synced and not present here, so a solid image stands in
        # to exercise the contain-fit and dither path.
        piece = ArtPiece(path=out / "art-src.png", title="Sample", artist="Artist")
        sample = Image.new("RGB", (400, 300), (0, 0, 255))
        _save(art.render(piece, sample), out / "art.png")

        np_doc = json.loads(
            (fixtures / "nowplaying" / "spec_example.json").read_text()
        )
        np = hubnowplaying.parse_now_playing(np_doc)
        selftest_now = datetime.fromisoformat("2026-11-08T21:14:03-08:00")
        _save(now_playing.render(np, None, selftest_now), out / "now_playing.png")

        feed = json.loads((fixtures / "mlb" / "feed_final.json").read_text())
        state = mlb.parse_game(feed)
        # Logos need the network, which a selftest must not touch: None falls
        # back to the team abbreviation.
        _save(game.render(state, None, None), out / "game.png")

        data = json.loads((fixtures / "openmeteo" / "forecast.json").read_text())
        at = datetime.fromisoformat(data["daily"]["sunrise"][0])
        forecast = weather_source.parse_forecast(data, at)
        _save(weather.render(forecast, at), out / "weather.png")
        _save(split.render(forecast, np, None, at), out / "split.png")

        marked = marker.apply(
            weather.render(forecast, at),
            Health(problems=("selftest",)),
        )
        _save(marked, out / "marker.png")


def _save(image: Image.Image, path: Path) -> None:
    image.save(path)


def _fixtures_dir() -> Path:
    """The recorded fixtures under the repo checkout the app runs from."""
    return Path(__file__).resolve().parents[2] / "tests" / "fixtures"


def _resolve_cache_dir(config: Config) -> Path:
    """The cache dir: the configured one if writable, else a per-user dir.

    The service runs as a user that owns ``paths.cache`` (``/var/lib/nightstand``
    by default). A dev machine has neither that directory nor root, so when the
    configured cache cannot be written it falls back to a per-user cache instead
    of failing when a cache (logos, covers) tries to create it.
    """
    configured = config.paths.cache
    if _is_writable_dir(configured):
        return configured
    return _user_cache_dir()


def _is_writable_dir(path: Path) -> bool:
    """Whether ``path`` exists-or-can-be-created and a file can be written in it."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.touch()
        probe.unlink()
        return True
    except OSError:
        return False


def _user_cache_dir() -> Path:
    """A per-user cache dir that needs no root, for previews on a dev machine."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "nightstand"
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "nightstand"

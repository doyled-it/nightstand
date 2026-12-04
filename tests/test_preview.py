"""``nightstand.preview``: the pure board preview entry the hub pins.

It must draw exactly what the frame draws for the same inputs, touch no disk
(outside the package) and no network, and stay stable against the contract
fixture the hub keeps a byte copy of.
"""

from __future__ import annotations

import builtins
import io
import json
import shutil
import socket
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from PIL import Image, ImageChops

import nightstand
from blocksamples import LA, NOW, doc_for
from nightstand import preview
from nightstand.boards.spec import BLOCKS, LAYOUTS, block_fits
from nightstand.boards.views import build_views
from nightstand.palette import simulate_panel
from nightstand.screens.board import render_board
from nightstand.sources import boarddata, framecontrol, weather

FIXTURE = Path(__file__).parent / "fixtures" / "preview-contract"
FILE_KEYS = {"temp": "indoor"}
DATA_BLOCKS = ("calendar", "temp", "garage", "litter", "printer", "claude")


def raw_board_data(now: datetime = NOW, stale: tuple[str, ...] = ()) -> dict:
    blocks = {}
    for name in DATA_BLOCKS:
        age = timedelta(hours=3) if name in stale else timedelta(minutes=1)
        blocks[FILE_KEYS.get(name, name)] = {
            "as_of": (now - age).isoformat(),
            "stale_after_s": 600,
            "data": doc_for(name, now),
        }
    return {"blocks": blocks}


def raw_forecast() -> dict:
    return json.loads(
        (Path(__file__).parent / "fixtures" / "openmeteo" / "forecast.json").read_text()
    )


def draft_for(layout: str, skip: int | None = None) -> dict:
    names = list(BLOCKS)
    slots: list[dict | None] = []
    for i, size in enumerate(LAYOUTS[layout]):
        if i == skip:
            slots.append(None)
            continue
        fitting = [b for b in names if block_fits(b, size)]
        slots.append({"block": fitting[i % len(fitting)], "options": {}})
    return {"layout": layout, "slots": slots}


def frame_path(draft: dict, data: dict | None, fc: dict | None, now, tz):
    """What the frame loop does with the same inputs, built independently."""
    board = framecontrol.parse_board({"id": "preview", "name": "Preview", **draft})
    parsed_data = boarddata.parse_board_data(data)
    forecast = weather.parse_forecast(fc, now) if fc else None
    _, views = build_views(
        board, now, tz, parsed_data, forecast, now if forecast else None
    )
    return simulate_panel(render_board(board, board.layout, views, now, tz=tz))


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_preview_equals_frame_render(layout):
    draft = draft_for(layout, skip=1)
    data, fc = raw_board_data(), raw_forecast()
    result = preview.render_preview(draft, data, fc, NOW, LA)
    expected = frame_path(draft, data, fc, NOW, LA)
    assert result.image.size == (800, 480)
    diff = ImageChops.difference(result.image.convert("RGB"), expected)
    assert diff.getbbox() is None


def test_slot_states():
    draft = {
        "layout": "six",
        "slots": [
            {"block": "time", "options": {}},
            {"block": "garage", "options": {}},
            {"block": "litter", "options": {}},
            None,
            None,
            None,
        ],
    }
    data = raw_board_data(stale=("litter",))
    result = preview.render_preview(draft, data, None, NOW, LA)
    assert result.slots == ("live", "live", "stale", "none", "none", "none")


def test_weather_slot_is_live_with_a_forecast_and_stale_without():
    slots = [{"block": "weather", "options": {}}] + [None] * 5
    draft = {"layout": "six", "slots": slots}
    live = preview.render_preview(draft, None, raw_forecast(), NOW, LA)
    gone = preview.render_preview(draft, None, None, NOW, LA)
    assert live.slots[0] == "live"
    assert gone.slots[0] == "stale"


def test_no_data_draws_stale_tiles():
    draft = draft_for("six")
    result = preview.render_preview(draft, None, None, NOW, LA)
    assert result.image.size == (800, 480)
    for block, state in zip(draft["slots"], result.slots, strict=True):
        assert state == ("live" if block["block"] == "time" else "stale")


def test_board_data_that_is_not_an_object_reads_as_no_data():
    draft = draft_for("six")
    for junk in ([], "x", 3, {"blocks": []}):
        result = preview.render_preview(draft, junk, None, NOW, LA)
        assert result.slots.count("stale") >= 1


def test_empty_draft_renders_a_white_board():
    draft = {"layout": "six", "slots": [None] * 6}
    result = preview.render_preview(draft, None, None, NOW, LA)
    assert result.slots == ("none",) * 6
    colors = result.image.convert("RGB").getcolors(maxcolors=4)
    white = simulate_panel(Image.new("RGB", (1, 1), (255, 255, 255))).getpixel((0, 0))
    assert [color for _, color in colors] == [white]


def test_render_preview_touches_no_disk_or_network(monkeypatch):
    pkg = Path(nightstand.__file__).parent.resolve()
    real_open = builtins.open

    def guarded_open(file, *args, **kwargs):
        if isinstance(file, int):
            return real_open(file, *args, **kwargs)
        path = Path(file).resolve()
        if pkg in path.parents or "zoneinfo" in str(path) or "tzdata" in str(path):
            return real_open(file, *args, **kwargs)
        raise AssertionError(f"disk read outside the package: {path}")

    def no_network(*a, **k):
        raise AssertionError("network used")

    draft, data, fc = draft_for("six"), raw_board_data(), raw_forecast()
    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_open)
    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(httpx.Client, "__init__", no_network)
    monkeypatch.setattr(httpx.Client, "send", no_network)
    result = preview.render_preview(draft, data, fc, NOW, LA)
    assert result.image.size == (800, 480)


@pytest.mark.parametrize(
    "draft",
    [
        {"layout": "six", "slots": [None] * 5},
        {"layout": "six", "slots": [{"block": "nope", "options": {}}] + [None] * 5},
        {"layout": "nope", "slots": []},
        {"slots": []},
        {"layout": "six"},
        [],
    ],
)
def test_bad_draft_raises(draft):
    with pytest.raises(preview.PreviewError):
        preview.render_preview(draft, None, None, NOW, LA)


def test_block_that_does_not_fit_its_slot_raises():
    size = LAYOUTS["six"][0]
    misfit = next(b for b in BLOCKS if not block_fits(b, size))
    draft = {"layout": "six", "slots": [{"block": misfit, "options": {}}] + [None] * 5}
    with pytest.raises(preview.PreviewError):
        preview.render_preview(draft, None, None, NOW, LA)


def test_forecast_url_matches_fetch_params():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = request.url
        return httpx.Response(200, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    weather.fetch_forecast(client, 12.5, -34.25, "America/Los_Angeles")
    url = httpx.URL(preview.forecast_url(12.5, -34.25, "America/Los_Angeles"))
    assert url.scheme == "https"
    assert url.host == "api.open-meteo.com"
    assert url.path == "/v1/forecast"
    assert dict(url.params) == dict(captured["url"].params)
    auto = httpx.URL(preview.forecast_url(12.5, -34.25, None))
    assert auto.params["timezone"] == "auto"


def test_render_revision_is_a_stable_hex_digest():
    first = preview.render_revision()
    assert first == preview.render_revision()
    assert len(first) == 64 and int(first, 16) >= 0


def test_revision_paths_name_existing_package_paths():
    pkg = Path(nightstand.__file__).parent
    assert preview.REVISION_PATHS
    for rel in preview.REVISION_PATHS:
        assert (pkg / rel).exists(), rel


def test_render_revision_changes_with_a_font_byte(tmp_path, monkeypatch):
    pkg = Path(nightstand.__file__).parent
    copy = tmp_path / "nightstand"
    shutil.copytree(pkg, copy, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(preview, "_ROOT", copy)
    before = preview.render_revision()
    font = sorted((copy / "fonts").glob("*.ttf"))[0]
    blob = bytearray(font.read_bytes())
    blob[-1] ^= 0x01
    font.write_bytes(bytes(blob))
    assert preview.render_revision() != before


def test_render_revision_ignores_files_outside_the_render_paths(tmp_path, monkeypatch):
    pkg = Path(nightstand.__file__).parent
    copy = tmp_path / "nightstand"
    shutil.copytree(pkg, copy, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(preview, "_ROOT", copy)
    before = preview.render_revision()
    (copy / "cli.py").write_text((copy / "cli.py").read_text() + "\n# x\n")
    assert preview.render_revision() == before


def load_fixture():
    meta = json.loads((FIXTURE / "meta.json").read_text())
    now = datetime.fromisoformat(meta["now"])
    tz = ZoneInfo(meta["tz"])
    return (
        json.loads((FIXTURE / "draft.json").read_text()),
        json.loads((FIXTURE / "board-data.json").read_text()),
        json.loads((FIXTURE / "forecast.json").read_text()),
        now.astimezone(tz),
        tz,
    )


def test_contract_fixture_renders_within_tolerance():
    draft, data, fc, now, tz = load_fixture()
    result = preview.render_preview(draft, data, fc, now, tz)
    expected = Image.open(FIXTURE / "expected.png").convert("RGB")
    actual = result.image.convert("RGB")
    assert actual.size == expected.size
    diff = ImageChops.difference(actual, expected)
    total = actual.width * actual.height
    differing = sum(c for c, color in diff.getcolors(total) if color != (0, 0, 0))
    assert differing / total <= 0.03, f"{differing / total:.2%} of pixels differ"


def test_contract_fixture_is_small_and_invented():
    assert (FIXTURE / "expected.png").stat().st_size < 60_000
    text = "".join(
        p.read_text() for p in FIXTURE.glob("*.json")
    )
    assert "\u2014" not in text and "\u2013" not in text


def test_parse_board_is_public_and_rejects_a_bad_board():
    good = {"id": "b", "name": "B", "layout": "six", "slots": [None] * 6}
    assert framecontrol.parse_board(good) is not None
    assert framecontrol.parse_board({**good, "layout": "nope"}) is None
    assert framecontrol.parse_board("x") is None


def test_a_non_finite_forecast_number_reads_as_no_forecast():
    draft, data, fc, now, tz = load_fixture()
    fc["current"]["temperature_2m"] = json.loads("1e400")
    result = preview.render_preview(draft, data, fc, now, tz)
    kinds = {b["block"] for b in draft["slots"] if b}
    assert "weather" in kinds
    weather_slot = [b and b["block"] for b in draft["slots"]].index("weather")
    assert result.slots[weather_slot] == "stale"


#: Loaded by importing the preview entry but with no effect on board pixels.
IGNORED_MODULES = {
    "nightstand/__init__.py": "package marker",
    "nightstand/sources/__init__.py": "package marker",
    "nightstand/models.py": "plain dataclasses, no drawing or parsing rules",
}


def covered(rel: str) -> bool:
    return any(rel == p or rel.startswith(p + "/") for p in preview.REVISION_PATHS)


def test_every_module_the_preview_loads_is_in_the_revision():
    code = (
        "import sys, nightstand.preview\n"
        "print('\\n'.join(sorted(m.__file__ for n, m in sys.modules.items()\n"
        "    if n.split('.')[0] == 'nightstand' and getattr(m, '__file__', None))))"
    )
    out = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    ).stdout.split()
    pkg = Path(nightstand.__file__).parent
    rels = {"nightstand/" + Path(f).relative_to(pkg).as_posix() for f in out}
    assert "nightstand/preview.py" in rels and "nightstand/sources/weather.py" in rels
    missing = sorted(
        r
        for r in rels
        if r not in IGNORED_MODULES and not covered(r.removeprefix("nightstand/"))
    )
    assert not missing, f"loaded by the preview but not in REVISION_PATHS: {missing}"

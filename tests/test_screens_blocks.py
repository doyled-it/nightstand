"""Block renderers: goldens per slot size, six colors, stale looks, never raise.

Goldens use the board screen's glyph-heavy tolerance (3 percent): FreeType
anti-aliases glyph edges differently on arm64 and x86_64. The guards that do not
depend on it are exact: strings drawn (a text spy), flat-color probes, and the
pixel equality of tiles whose shown values are equal.
"""

from __future__ import annotations

import logging
import os
import random
import re
from datetime import timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw

from blocksamples import (
    LA,
    NOW,
    SLOT_CASES,
    calendar_data,
    doc_for,
    forecast,
    iso,
    sizes_for,
    view,
)
from nightstand.boards.spec import BLOCKS
from nightstand.palette import PURE
from nightstand.screens.board import BlockView, render_slot

TOLERANCE = 0.03
#: Small tiles (under 35,000 px) get 6 percent. Linux CI (FreeType differs from
#: the arm64 Mac that made the goldens) measured 3.1 to 4.9 percent on twelve small
#: tiles (litter stale 4.88, printer 200x144 stale 4.51, weather stale 4.39, temp
#: stale 4.22, printer 185x132 4.13, ...): their glyphs flip neighbouring cells of
#: the dithered header, and a few glyph pixels are a larger share of a small tile.
#: The real protection is not this percentage but the exact text spy tests, the
#: pixel-equality tests, the six-color check and ``assert_structure`` below.
SMALL_TILE_AREA = 35_000
SMALL_TOLERANCE = 0.06
GOLDEN_DIR = Path(__file__).parent / "golden"


def golden_tolerance(img: Image.Image) -> float:
    return SMALL_TOLERANCE if img.width * img.height < SMALL_TILE_AREA else TOLERANCE


def _frame_pixels(w: int, h: int):
    """The 3 px outline without the rounded corners, and the band's top rows.

    The top rows (y 3 and 4) sit above every glyph of the header label, so they
    are pure band fill (flat or dithered by absolute pixel): exact on any platform.
    """
    for x in range(16, w - 16):
        for y in (0, 1, 2, h - 3, h - 2, h - 1, 3, 4):
            yield x, y
    for y in range(16, h - 16):
        for x in (0, 1, 2, w - 3, w - 2, w - 1):
            yield x, y


def assert_structure(img: Image.Image, name: str) -> None:
    """The non-glyph structure matches the golden exactly: no layout regression
    can hide inside the small-tile tolerance.

    Exact: the outline, the header band fill rows above the label. Near exact:
    the count of each solid state color (bars, rings, mercury, door) within 5
    percent, since a bar's fill extent moves thousands of pixels and a glyph edge
    only dozens.
    """
    if os.environ.get("UPDATE_GOLDENS") == "1":
        return
    golden = Image.open(GOLDEN_DIR / name).convert("RGB")
    actual = img.convert("RGB")
    assert actual.size == golden.size
    w, h = actual.size
    bad = [
        xy for xy in _frame_pixels(w, h) if actual.getpixel(xy) != golden.getpixel(xy)
    ]
    assert not bad, f"{name}: outline or header band differs at {bad[:3]}"
    for ink in ("red", "yellow", "green", "blue"):
        a = _count(actual, PURE[ink])
        g = _count(golden, PURE[ink])
        assert abs(a - g) <= 0.05 * g + 60, f"{name}: {ink} {a} vs golden {g}"


def _count(img: Image.Image, color) -> int:
    return dict((c, n) for n, c in img.getcolors(maxcolors=1 << 20)).get(color, 0)


def check_golden(assert_golden, img: Image.Image, name: str) -> None:
    assert_golden(img, name, golden_tolerance(img))
    assert_structure(img, name)


SIX = set(PURE.values())
BLOCK_NAMES = [b for b in BLOCKS if b != "time"]


def tile(block, size, **kw) -> Image.Image:
    slot = SLOT_CASES[size]
    v = kw.pop("v", None) or view(block, slot, **kw)
    return render_slot(slot, block, {}, v, NOW, tz=LA).crop(slot.box)


def colors(img: Image.Image) -> set:
    return {c for _, c in img.convert("RGB").getcolors(maxcolors=1 << 20)}


def spy(monkeypatch) -> list[str]:
    drawn: list[str] = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        drawn.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    return drawn


CASES = [(b, s) for b in BLOCK_NAMES for s in sizes_for(b)]


@pytest.mark.parametrize(("block", "size"), CASES)
def test_block_golden_at_every_slot_size(block, size, assert_golden):
    check_golden(assert_golden, tile(block, size), f"block_{block}_{size}.png")


@pytest.mark.parametrize(("block", "size"), CASES)
def test_every_block_renders_only_the_six_colors(block, size):
    assert colors(tile(block, size)) <= SIX


def _null_view(block):
    return BlockView(block, {}, None, ("stale", None), True)


def _strip_bottom(slot) -> int:
    """First row below the header strip and the rule under it."""
    return (28 if slot.h >= 140 else 24) + 4


@pytest.mark.parametrize(("block", "size"), CASES)
def test_a_stale_block_keeps_its_value_under_the_yellow_strip(
    block, size, monkeypatch, assert_golden
):
    drawn = spy(monkeypatch)
    slot = SLOT_CASES[size]
    old = NOW - timedelta(hours=3)
    img = tile(block, size, as_of=old)
    # the strip carries the title and the 12 hour time with AM or PM of the last data
    from nightstand.screens.board import _strip_labels

    labels = _strip_labels(_title(block), "6:43 AM")
    assert any(t in drawn for t in labels)
    if slot.w >= 300:
        assert labels[0] in drawn
    assert "No data" not in drawn
    band = img.crop((slot.w - 40, 3, slot.w - 20, 5))  # above the label
    assert colors(band) == {PURE["yellow"]}
    assert colors(img) <= SIX
    # one source of truth: the body is the live tile's body, pixel for pixel
    # the live tile at the time of the last data: the kept value is a snapshot
    live = render_slot(slot, block, {}, view(block, slot, now=old), old, tz=LA).crop(
        slot.box
    )
    below = (0, _strip_bottom(slot), slot.w, slot.h)
    assert ImageChops.difference(
        img.crop(below).convert("RGB"), live.crop(below).convert("RGB")
    ).getbbox() is None
    # and it is not the null-data look
    nothing = render_slot(slot, block, {}, _null_view(block), NOW, tz=LA).crop(slot.box)
    assert ImageChops.difference(img.convert("RGB"), nothing.convert("RGB")).getbbox()
    if size in ("large-456", "small-200x144"):
        check_golden(assert_golden, img, f"block_{block}_{size}_stale.png")


@pytest.mark.parametrize("block", BLOCK_NAMES)
def test_a_stale_block_with_null_data_still_says_no_data(block, monkeypatch):
    drawn = spy(monkeypatch)
    slot = SLOT_CASES[sizes_for(block)[0]]
    img = render_slot(slot, block, {}, _null_view(block), NOW, tz=LA).crop(slot.box)
    assert "No data" in drawn and f"{_title(block)}: stale" in drawn
    assert colors(img.crop((slot.w - 40, 3, slot.w - 20, 5))) == {PURE["yellow"]}


@pytest.mark.parametrize("block", BLOCK_NAMES)
def test_equal_stale_values_draw_equal_pixels(block):
    size = sizes_for(block)[0]
    slot = SLOT_CASES[size]
    old = NOW - timedelta(hours=3)
    a = tile(block, size, as_of=old)
    # same minute of last data: pixels equal
    b = tile(block, size, as_of=old + timedelta(seconds=5))
    assert ImageChops.difference(a.convert("RGB"), b.convert("RGB")).getbbox() is None
    # a different minute changes the strip only
    c = tile(block, size, as_of=old - timedelta(minutes=7))
    diff = ImageChops.difference(a.convert("RGB"), c.convert("RGB")).getbbox()
    assert diff is not None and diff[3] <= _strip_bottom(slot)


def test_a_changed_wrapped_value_changes_the_stale_tile_only_in_the_body():
    slot = SLOT_CASES[sizes_for("garage")[0]]
    old = NOW - timedelta(hours=3)
    closed = tile("garage", sizes_for("garage")[0], as_of=old)
    opened = tile(
        "garage",
        sizes_for("garage")[0],
        as_of=old,
        data=doc_for("garage", NOW, state="open"),
    )
    diff = ImageChops.difference(closed.convert("RGB"), opened.convert("RGB"))
    assert diff.getbbox() is not None
    assert diff.crop((0, 0, slot.w, 28)).getbbox() is None


@pytest.mark.parametrize("block", BLOCK_NAMES)
def test_a_wrapped_value_of_another_shape_falls_back_to_no_data(block, monkeypatch):
    slot = SLOT_CASES[sizes_for(block)[0]]
    for junk in (None, "x", 5, (), ("other",)):
        drawn = spy(monkeypatch)
        v = BlockView(block, {}, None, ("stale", "2026-11-30T14:40Z", junk), True)
        img = render_slot(slot, block, {}, v, NOW, tz=LA).crop(slot.box)
        assert "No data" in drawn, junk
        assert colors(img) <= SIX and PURE["yellow"] in colors(img)


@pytest.mark.parametrize("block", BLOCK_NAMES)
def test_a_wrapped_value_with_the_right_prefix_never_raises(block):
    slot = SLOT_CASES[sizes_for(block)[0]]
    rng = random.Random(f"wrapped-{block}")
    for junk in ((block,), (block, _junk(rng)), (block,) + (_junk(rng),) * 6):
        v = BlockView(block, {}, None, ("stale", "2026-11-30T14:40Z", junk), True)
        img = render_slot(slot, block, {}, v, NOW, tz=LA).crop(slot.box)
        assert colors(img) <= SIX and PURE["yellow"] in colors(img)


def _label_widths(monkeypatch, slot, block, v):
    """Widths of every text drawn in the strip row, by the font that drew it."""
    seen = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        font = kwargs.get("font")
        if font is not None and slot.y <= xy[1] <= slot.y + 34:
            seen.append((text, self.textlength(text, font=font)))
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record)
    render_slot(slot, block, {}, v, NOW, tz=LA)
    return seen


@pytest.mark.parametrize("block", BLOCK_NAMES)
def test_the_strip_label_fits_the_tile_at_every_slot_width(block, monkeypatch):
    old = NOW - timedelta(hours=3)
    for size in sizes_for(block):
        slot = SLOT_CASES[size]
        for v in (view(block, slot, as_of=old), _null_view(block)):
            texts = _label_widths(monkeypatch, slot, block, v)
            title = _title(block)
            labels = [(t, w) for t, w in texts if t.startswith(title)]
            assert labels, (block, size)
            for text, width in labels:
                assert width <= slot.w - 24, (block, size, text, width)


def test_the_strip_falls_back_in_order(monkeypatch):
    old = NOW - timedelta(hours=3)
    slot = SLOT_CASES["small-185x144"]
    v = view("claude", slot, as_of=old)
    texts = [
        t
        for t, _ in _label_widths(monkeypatch, slot, "claude", v)
        if t.startswith("Claude")
    ]
    # the full label (198 px) cannot fit 161 px; the next shorter one is chosen
    assert texts[0] != "Claude Code: no data since 6:43 AM"
    assert texts[0] in ("Claude Code: no data 6:43 AM", "Claude Code: stale")


@pytest.mark.parametrize("layout", ["dense", "six", "two-wide-four"])
def test_a_stale_board_draws_nothing_outside_its_tiles(layout):
    from blocksamples import full_board
    from nightstand.boards.layouts import SLOTS
    from nightstand.boards.spec import block_fits
    from nightstand.screens.board import render_board

    kinds = ["calendar", "weather", "temp", "garage", "litter", "printer", "claude"]
    blocks: list[str] = []
    for slot in SLOTS[layout]:
        blocks.append(
            next(b for b in kinds if block_fits(b, slot.size) and b not in blocks)
        )
    board, views = full_board(layout, blocks, as_of=NOW - timedelta(hours=3))
    image = render_board(board, layout, views, NOW, tz=LA).convert("RGB")
    inside = Image.new("L", image.size, 0)
    for slot in SLOTS[layout]:
        inside.paste(255, slot.box)
    outside = Image.composite(
        Image.new("RGB", image.size, (255, 255, 255)),
        image,
        inside,
    )
    white = Image.new("RGB", image.size, (255, 255, 255))
    stray = ImageChops.difference(outside, white)
    assert stray.getbbox() is None, stray.getbbox()


def test_a_stale_offline_printer_shows_its_last_state_under_the_strip(monkeypatch):
    slot = SLOT_CASES["large-456"]
    old = NOW - timedelta(hours=3)
    data = doc_for("printer", NOW, online=False)
    drawn = spy(monkeypatch)
    v = view("printer", slot, as_of=old, data=data)
    render_slot(slot, "printer", {}, v, NOW, tz=LA)
    assert "Printing" in drawn and "34%" in drawn or "30%" in drawn
    assert "Offline" not in drawn and "No link" not in drawn
    assert "3D printer: no data since 6:43 AM" in drawn


def test_a_stale_tile_does_not_change_as_the_clock_runs():
    """Snapshot rule: a stale printer age and calendar Now chip stay as they were."""
    old = NOW - timedelta(hours=3)
    ended = iso(old - timedelta(minutes=20))
    printer = doc_for("printer", NOW, state="finished", finished_at=ended)
    start = old - timedelta(minutes=5)
    cal = {
        "calendars": [{"id": "cal-1", "color": "#3b7dd8", "stale": False}],
        "events": [
            {
                "calendar": "cal-1",
                "start": iso(start),
                "end": iso(start + timedelta(hours=6)),
                "title": "Long meeting",
                "all_day": False,
            }
        ],
    }
    for block, data, size in (
        ("printer", printer, "small-200x144"),
        ("calendar", cal, "large-456"),
    ):
        slot = SLOT_CASES[size]
        images = []
        for later in (NOW, NOW + timedelta(hours=2), NOW + timedelta(hours=60)):
            v = view(block, slot, now=later, as_of=old, data=data)
            images.append(render_slot(slot, block, {}, v, later, tz=LA))
        for other in images[1:]:
            assert ImageChops.difference(images[0], other).getbbox() is None, block
    # and the calendar still draws Now, computed at the last good time
    texts: list[str] = []
    slot = SLOT_CASES["large-456"]
    v = view("calendar", slot, now=NOW + timedelta(hours=2), as_of=old, data=cal)
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        texts.append(text)
        return original(self, xy, text, *args, **kwargs)

    import unittest.mock as mock

    with mock.patch.object(ImageDraw.ImageDraw, "text", record):
        render_slot(slot, "calendar", {}, v, NOW + timedelta(hours=2), tz=LA)
    assert "Now" in texts


def _title(block):
    from nightstand.screens.board import TITLES

    return TITLES[block]


# --- states -------------------------------------------------------------------


def _ago(minutes):
    return iso(NOW - timedelta(minutes=minutes))


STATES = {
    ("garage", "open"): dict(state="open"),
    ("garage", "obstructed"): dict(obstruction=True),
    ("garage", "opening"): dict(state="opening"),
    ("litter", "full"): dict(drawer_percent=95, drawer_full=True),
    ("litter", "low"): dict(litter_percent=10),
    ("litter", "offline"): dict(online=False),
    ("printer", "idle"): dict(state="idle", percent=None, minutes_left=None),
    ("printer", "paused"): dict(state="paused", percent=40, minutes_left=90),
    ("printer", "finished"): dict(
        state="finished", finished_at=_ago(20), percent=None, minutes_left=None
    ),
    ("printer", "failed"): dict(
        state="failed", failed_at=_ago(4), percent=None, minutes_left=None
    ),
    ("printer", "offline"): dict(online=False),
    ("claude", "hot"): dict(
        limits=[
            {"id": "five_hour", "percent": 92, "resets_at": iso(NOW)},
            {"id": "weekly", "percent": 75, "resets_at": iso(NOW)},
        ]
    ),
    ("claude", "nodata"): dict(limits=[]),
    ("temp", "cool"): dict(mode="cool", temp_f=80.0, target_f=72.0),
    ("calendar", "empty"): dict(events=[]),
}
STATE_SIZES = {"calendar": "large-352"}


@pytest.mark.parametrize(("block", "name"), sorted(STATES))
@pytest.mark.parametrize("size", ["small-200x144", "large-456"])
def test_state_goldens(block, name, size, assert_golden):
    size = STATE_SIZES.get(block, size)
    if size not in sizes_for(block):
        pytest.skip("block does not fit")
    data = doc_for(block)
    data.update(STATES[(block, name)])
    img = tile(block, size, data=data)
    assert colors(img) <= SIX
    check_golden(assert_golden, img, f"block_{block}_{name}_{size}.png")


def test_the_garage_tile_body_follows_the_state():
    def body(**over):
        data = doc_for("garage")
        data.update(over)
        img = tile("garage", "large-456", data=data)
        return img.getpixel((img.width - 40, img.height - 40))

    assert body() == PURE["white"]
    assert body(state="open") == PURE["yellow"]
    assert body(obstruction=True) == PURE["red"]


def test_a_failed_print_is_a_red_tile_and_a_finished_one_is_not():
    failed = doc_for("printer", state="failed", failed_at=_ago(4))
    img = tile("printer", "large-456", data=failed)
    assert img.getpixel((img.width - 40, img.height - 40)) == PURE["red"]
    ok = tile("printer", "large-456")
    assert ok.getpixel((ok.width - 40, ok.height - 40)) == PURE["white"]


def test_bar_colors_litter_turns_yellow_under_twenty_percent():
    def body_colors(**over):
        data = doc_for("litter")
        data.update(over)
        img = tile("litter", "large-456", data=data)
        return colors(img.crop((0, 200, img.width, img.height)))

    assert PURE["yellow"] not in body_colors()
    assert PURE["yellow"] in body_colors(litter_percent=10)
    assert PURE["yellow"] in body_colors(drawer_full=True)
    assert PURE["yellow"] in body_colors(drawer_percent=90)


def test_the_claude_gauges_ramp_green_yellow_red():
    def lit(percent):
        data = {
            "limits": [
                {"id": "five_hour", "percent": percent, "resets_at": iso(NOW)},
                {"id": "weekly", "percent": percent, "resets_at": iso(NOW)},
            ]
        }
        img = tile("claude", "large-456", data=data)
        return colors(img.crop((20, 50, img.width - 20, img.height - 20)))

    assert PURE["green"] in lit(30) and PURE["yellow"] not in lit(30)
    assert PURE["yellow"] in lit(75) and PURE["red"] not in lit(75)
    assert PURE["red"] in lit(95)


# --- text guards (exact, platform immune) -------------------------------------


def test_the_calendar_marks_a_running_and_a_soon_event(monkeypatch):
    drawn = spy(monkeypatch)
    tile("calendar", "large-456")
    assert drawn.count("Now") == 1  # Planning sync started 9:30
    assert drawn.count("Soon") == 1  # Standup at 9:50
    assert "Planning sync" in drawn and "Trash day" not in drawn  # all day line
    assert "All day: Trash day" in drawn


def test_a_calendar_title_is_cut_with_an_ellipsis(monkeypatch):
    drawn = spy(monkeypatch)
    data = calendar_data()
    data["events"][1]["title"] = "Quarterly planning review " * 8
    tile("calendar", "large-352", data=data)
    assert any(t.endswith("…") and t.startswith("Quarterly") for t in drawn)


def test_the_calendar_lists_as_many_events_as_the_slot_allows(monkeypatch):
    def titles(size):
        drawn = spy(monkeypatch)
        tile("calendar", size)
        monkeypatch.undo()
        return [
            t for t in drawn if t in {e["title"] for e in calendar_data()["events"]}
        ]

    assert len(titles("wide")) == 3
    assert len(titles("large-456")) == 6
    assert len(titles("large-776")) == 6


def test_an_empty_calendar_says_so(monkeypatch):
    drawn = spy(monkeypatch)
    linked = [{"id": "cal-1", "color": "#3b7dd8", "stale": False}]
    tile("calendar", "wide", data={"calendars": linked, "events": []})
    assert "No events" in drawn


def test_the_job_name_is_drawn_on_a_large_slot_only(monkeypatch):
    for size, expected in (
        ("large-456", True),
        ("large-776", True),
        ("wide", False),
        ("small-200x144", False),
        ("small-250x222", False),
        ("small-308x105", False),
    ):
        drawn = spy(monkeypatch)
        tile("printer", size)
        monkeypatch.undo()
        assert ("Phone stand v2" in drawn) is expected, size


def test_the_printer_words(monkeypatch):
    for over, words in (
        (dict(state="printing"), {"Printing", "2 h 45 min left", "30%"}),
        (
            dict(state="paused", percent=40, minutes_left=90),
            {"Paused", "1 h 30 min left"},
        ),
        (dict(state="finished", finished_at=_ago(20)), {"Finished", "15 min ago"}),
        (dict(state="failed", failed_at=_ago(130)), {"Failed", "2 h ago"}),
        (dict(state="idle"), {"Idle", "Ready"}),
        (dict(online=False), {"Offline"}),
    ):
        drawn = spy(monkeypatch)
        data = doc_for("printer")
        data.update(over)
        tile("printer", "large-456", data=data)
        monkeypatch.undo()
        assert words <= set(drawn), (over, words - set(drawn))


def test_the_claude_percent_and_reset_times_use_the_frames_zone(monkeypatch):
    drawn = spy(monkeypatch)
    tile("claude", "large-456")
    assert {"62%", "35%", "12:10 PM", "5 hours", "Week"} <= set(drawn)
    drawn = spy(monkeypatch)
    tile("claude", "large-456", data={"limits": []})
    assert drawn.count("No data") == 2 and "--" in drawn


def test_the_temperature_reads_whole_degrees(monkeypatch):
    drawn = spy(monkeypatch)
    tile("temp", "large-456")
    assert "68°" in drawn and "Heating to" in drawn and "74°" in drawn


def test_the_weather_words(monkeypatch):
    drawn = spy(monkeypatch)
    tile("weather", "large-456", fc=forecast("Thunderstorms", 63, 70, 55))
    assert {"63°", "Thunderstorms", "High 70°", "Low 55°"} <= set(drawn)


# --- one palette --------------------------------------------------------------


def test_no_second_palette_the_hex_colors_live_in_tints_only():
    root = Path(__file__).parent.parent / "src" / "nightstand" / "screens"
    hexes = re.compile(r"#[0-9a-fA-F]{6}\b")
    offenders = [
        p.name
        for p in root.rglob("*.py")
        if p.name != "tints.py" and hexes.search(p.read_text())
    ]
    assert offenders == []


# --- pixel equality of tiles with equal shown values --------------------------


def _same(block, size, a, b, **kw):
    slot = SLOT_CASES[size]
    va = view(block, slot, data=a, **kw)
    vb = view(block, slot, data=b, **kw)
    assert va.value == vb.value, "the pair must reduce to one shown value"
    ia, ib = tile(block, size, v=va), tile(block, size, v=vb)
    assert ia.tobytes() == ib.tobytes()


def _differ(block, size, a, b):
    slot = SLOT_CASES[size]
    va, vb = view(block, slot, data=a), view(block, slot, data=b)
    assert va.value != vb.value
    assert tile(block, size, v=va).tobytes() != tile(block, size, v=vb).tobytes()


def _with(block, **over):
    data = doc_for(block)
    data.update(over)
    return data


@pytest.mark.parametrize("size", sizes_for("temp"))
def test_temp_equal_values_equal_pixels(size):
    _same("temp", size, _with("temp"), _with("temp", temp_f=67.6, junk=1))
    _differ("temp", size, _with("temp"), _with("temp", temp_f=71.0))
    _differ("temp", size, _with("temp"), _with("temp", mode="cool"))


@pytest.mark.parametrize("size", sizes_for("garage"))
def test_garage_equal_values_equal_pixels(size):
    _same(
        "garage",
        size,
        _with("garage"),
        _with("garage", since="2026-01-01T00:00:00Z", position=77, last_seen="x"),
    )
    _differ("garage", size, _with("garage"), _with("garage", state="open"))
    _differ("garage", size, _with("garage"), _with("garage", lockout=True))


@pytest.mark.parametrize("size", sizes_for("litter"))
def test_litter_equal_values_equal_pixels(size):
    _same(
        "litter",
        size,
        _with("litter"),
        _with("litter", drawer_percent=47, litter_percent=85, last_visit="x"),
    )
    _differ("litter", size, _with("litter"), _with("litter", drawer_percent=70))
    _differ("litter", size, _with("litter"), _with("litter", online=False))


@pytest.mark.parametrize("size", sizes_for("printer"))
def test_printer_equal_values_equal_pixels(size):
    _same(
        "printer",
        size,
        _with("printer"),
        _with(
            "printer", percent=31, minutes_left=165, finished_at="2020-01-01T00:00:00Z"
        ),
    )
    _differ("printer", size, _with("printer"), _with("printer", percent=60))
    _differ("printer", size, _with("printer"), _with("printer", state="paused"))


@pytest.mark.parametrize("size", sizes_for("claude"))
def test_claude_equal_values_equal_pixels(size):
    def limits(five, week, second=0):
        stamp = iso(NOW.replace(hour=12, minute=10, second=second))
        return {
            "limits": [
                {"id": "five_hour", "percent": five, "resets_at": stamp},
                {"id": "weekly", "percent": week, "resets_at": stamp},
            ]
        }

    _same("claude", size, limits(62, 35), limits(62.4, 35.3, second=30))
    _differ("claude", size, limits(62, 35), limits(63, 35))
    _differ("claude", size, limits(62, 35), limits(70, 35))
    _differ("claude", size, limits(62, 35), limits(62, 35, 0) | {"limits": []})


@pytest.mark.parametrize("size", sizes_for("calendar"))
def test_calendar_equal_values_equal_pixels(size):
    base = calendar_data()
    other = calendar_data()
    other["events"][2]["end"] = iso(NOW.replace(hour=10, minute=45))  # end not shown
    other["events"][3]["start"] = other["events"][3]["start"].replace(":00-", ":00.4-")
    other["calendars"][0]["kind"] = "google"
    _same("calendar", size, base, other)
    renamed = calendar_data()
    renamed["events"][2]["title"] = "Stand up"
    _differ("calendar", size, base, renamed)
    recolored = calendar_data()
    recolored["calendars"][0]["color"] = "#aa3311"
    _differ("calendar", size, base, recolored)


def test_the_calendar_marker_flips_pixels():
    slot = SLOT_CASES["large-456"]
    early = NOW.replace(minute=30)
    late = NOW.replace(minute=45)  # Standup (9:50) is now within 10 minutes
    data = calendar_data()
    a = view("calendar", slot, now=early, data=data)
    b = view("calendar", slot, now=late, data=data)
    assert a.value != b.value
    ia = render_slot(slot, "calendar", {}, a, early, tz=LA).crop(slot.box)
    ib = render_slot(slot, "calendar", {}, b, late, tz=LA).crop(slot.box)
    assert ia.tobytes() != ib.tobytes()


@pytest.mark.parametrize("size", sizes_for("weather"))
def test_weather_equal_values_equal_pixels(size):
    slot = SLOT_CASES[size]
    a = view("weather", slot, fc=forecast())
    other = forecast()
    object.__setattr__(other, "uv_peak", 9)  # not in the shown value
    b = view("weather", slot, fc=other)
    assert a.value == b.value
    assert tile("weather", size, v=a).tobytes() == tile("weather", size, v=b).tobytes()
    c = view("weather", slot, fc=forecast("Snow"))
    assert tile("weather", size, v=c).tobytes() != tile("weather", size, v=a).tobytes()
    d = view("weather", slot, fc=forecast(now_temp=42))
    assert tile("weather", size, v=d).tobytes() != tile("weather", size, v=a).tobytes()


@pytest.mark.parametrize("size", ["large-456", "wide", "small-200x144"])
def test_time_equal_values_equal_pixels(size):
    slot = SLOT_CASES[size]

    def at(minute, second):
        when = NOW.replace(minute=minute, second=second)
        v = view("time", slot, now=when)
        return v, render_slot(slot, "time", {}, v, when, tz=LA).crop(slot.box)

    (va, ia), (vb, ib) = at(31, 0), at(44, 59)
    assert va.value == vb.value and ia.tobytes() == ib.tobytes()
    vc, ic = at(45, 0)
    assert vc.value != va.value and ic.tobytes() != ia.tobytes()


# --- hostile data -------------------------------------------------------------

HUGE = "W" * 1_000_000


def _junk(rng: random.Random, depth=0):
    choices = [
        None, True, False, 0, -1, -(10**12), 10**30, 1.5, -2.5, float("nan"),
        float("inf"), float("-inf"), "", "x", HUGE, "é" * 500, "‮\x00",
        "Dentist \U0001f9b7 \U0001f9ff" * 40,
        "2026-11-30T09:00:00-08:00", "2026-11-30T09:00:00", "#zzzzzz", "#00ff00",
        [], {},
    ]  # fmt: skip
    if depth < 2:
        choices += [
            [_junk(rng, depth + 1) for _ in range(rng.randint(0, 4))],
            {
                rng.choice("abcxyz"): _junk(rng, depth + 1)
                for _ in range(rng.randint(0, 3))
            },
        ]
    return rng.choice(choices)


def _hostile(block: str, rng: random.Random) -> dict:
    data = doc_for(block)
    keys = list(data)
    for _ in range(rng.randint(1, 4)):
        key = rng.choice(keys + ["events", "calendars", "limits", "name"])
        data[key] = _junk(rng)
    if rng.random() < 0.2:
        data.pop(rng.choice(keys), None)
    if block == "calendar" and rng.random() < 0.5:
        events = data.get("events")
        events = events if isinstance(events, list) else []
        events += [_junk_event(rng) for _ in range(rng.randint(1, 6))]
        data["events"] = events
    return data


def _hostile_forecast(rng):
    return forecast(
        rng.choice(["", HUGE, "Thunder snow fog", "\x00", "Clear"]),
        rng.choice([0, -400, 10**8, 41]),
        rng.choice([0, -400, 10**8, 46]),
        rng.choice([0, -400, 10**8, 38]),
    )


def _junk_event(rng):
    return {
        "calendar": rng.choice(["cal-1", "cal-9", None, 5, HUGE]),
        "start": rng.choice([iso(NOW), "bad", None, iso(NOW + timedelta(minutes=5))]),
        "end": rng.choice([iso(NOW + timedelta(hours=1)), "bad", None, 4]),
        "title": rng.choice(
            ["Dentist", "\U0001f9b7" * 30, HUGE, "", None, 7, "a b " * 400, "\x00\n"]
        ),
        "all_day": rng.choice([True, False, None, "yes"]),
    }


@pytest.mark.parametrize("block", BLOCK_NAMES)
def test_hostile_data_never_raises_and_stays_six_colors(block, caplog):
    rng = random.Random(f"hostile-{block}")
    caplog.set_level(logging.WARNING)
    for _ in range(15):
        data = _hostile(block, rng) if block != "weather" else None
        fc = _hostile_forecast(rng) if block == "weather" else None
        for size in rng.sample(sizes_for(block), 3):
            slot = SLOT_CASES[size]
            v = view(block, slot, data=data, fc=fc)
            img = render_slot(slot, block, {}, v, NOW, tz=LA).crop(slot.box)
            assert colors(img) <= SIX
    # The renderers themselves cope: none fell back through the failure path.
    assert "failed to render" not in caplog.text


@pytest.mark.parametrize("block", BLOCK_NAMES)
def test_hostile_shown_values_never_raise(block):
    """Even a value the reducers would not produce draws something."""
    rng = random.Random(f"values-{block}")
    for _ in range(10):
        value = tuple([block] + [_junk(rng) for _ in range(rng.randint(0, 7))])
        for size in sizes_for(block):
            slot = SLOT_CASES[size]
            doc = view(block, slot).doc
            v = BlockView(block, {}, doc, value, False)
            img = render_slot(slot, block, {}, v, NOW, tz=LA).crop(slot.box)
            assert colors(img) <= SIX


@pytest.mark.parametrize("block", BLOCK_NAMES)
def test_null_and_missing_data_draw_the_stale_look(block):
    slot = SLOT_CASES[sizes_for(block)[0]]
    for v in (
        None,
        BlockView(block, {}, None, ("stale", None), True),
        BlockView(block, {}, None, ("anything",), False),
        BlockView(block, {}, None, "junk", False),
    ):
        img = render_slot(slot, block, {}, v, NOW, tz=LA).crop(slot.box)
        assert PURE["yellow"] in colors(img)


def test_ten_thousand_events_render_in_bounded_time(caplog):
    import time

    data = calendar_data()
    data["events"] = [
        {
            "calendar": f"cal-{i % 4 + 1}",
            "start": iso(NOW + timedelta(minutes=i)),
            "end": iso(NOW + timedelta(minutes=i + 30)),
            "title": f"Event {i}",
            "all_day": i % 50 == 0,
        }
        for i in range(10_000)
    ]
    start = time.perf_counter()
    for size in ("large-456", "large-776", "wide"):
        tile("calendar", size, data=data)
    assert time.perf_counter() - start < 20
    assert "failed to render" not in caplog.text


# --- privacy ------------------------------------------------------------------


def test_event_titles_and_job_names_never_reach_the_logs(caplog):
    caplog.set_level(logging.DEBUG)
    tile("calendar", "large-456")
    tile("printer", "large-456")
    for block in BLOCK_NAMES:
        tile(block, sizes_for(block)[0], as_of=NOW - timedelta(hours=3))
    assert "Planning sync" not in caplog.text
    assert "Phone stand" not in caplog.text
    assert "Dentist" not in caplog.text


def test_the_structure_guard_catches_a_layout_regression_the_tolerance_hides():
    """A bar filled to 80 percent against a 40 percent golden is under 6 percent
    of a tile's pixels in a small slot, yet the guard rejects it."""
    base = tile("litter", "small-200x144")
    other_data = doc_for("litter", drawer_percent=80)
    other = tile("litter", "small-200x144", data=other_data)
    name = "block_litter_small-200x144.png"
    diff = ImageChops.difference(base, other).convert("L")
    differing = diff.point(lambda v: 255 if v else 0).histogram()[255]
    assert differing / (base.width * base.height) < SMALL_TOLERANCE
    assert_structure(base, name)
    with pytest.raises(AssertionError):
        assert_structure(other, name)


def test_the_outline_guard_catches_a_moved_tile_edge():
    img = tile("garage", "small-200x144").copy()
    img.putpixel((img.width // 2, img.height - 2), PURE["white"])
    with pytest.raises(AssertionError):
        assert_structure(img, "block_garage_small-200x144.png")

"""The board tables equal the hub's fixture, and the geometry matches the mockup."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nightstand.boards import layouts, spec

FIXTURE = Path(__file__).parent / "fixtures" / "boardspec-table.json"


def _table() -> dict:
    return json.loads(FIXTURE.read_text())


def test_layouts_equal_the_hub_fixture():
    assert {k: list(v) for k, v in spec.LAYOUTS.items()} == _table()["layouts"]


def test_blocks_equal_the_hub_fixture():
    assert {k: list(v) for k, v in spec.BLOCKS.items()} == _table()["blocks"]


def test_limits_equal_the_hub_fixture():
    assert spec.LIMITS == _table()["limits"]


def test_block_fit():
    assert spec.block_fits("calendar", "large")
    assert spec.block_fits("calendar", "wide")
    assert not spec.block_fits("calendar", "small")
    assert not spec.block_fits("nope", "small")


# Every rectangle copied from the mockup's layouts.js: (size, x, y, w, h).
MOCKUP = {
    "focus": [
        ("large", 12, 12, 776, 300),
        ("small", 12, 324, 185, 144),
        ("small", 209, 324, 185, 144),
        ("small", 406, 324, 185, 144),
        ("small", 603, 324, 185, 144),
    ],
    "one-big-four": [
        ("large", 12, 12, 456, 456),
        ("small", 480, 12, 308, 105),
        ("small", 480, 129, 308, 105),
        ("small", 480, 246, 308, 105),
        ("small", 480, 363, 308, 105),
    ],
    "six": [
        ("small", 12, 12, 250, 222),
        ("small", 274, 12, 250, 222),
        ("small", 536, 12, 250, 222),
        ("small", 12, 246, 250, 222),
        ("small", 274, 246, 250, 222),
        ("small", 536, 246, 250, 222),
    ],
    "two-wide-four": [
        ("wide", 12, 12, 776, 150),
        ("wide", 12, 174, 776, 150),
        ("small", 12, 336, 185, 132),
        ("small", 209, 336, 185, 132),
        ("small", 406, 336, 185, 132),
        ("small", 603, 336, 185, 132),
    ],
    "dense": [
        ("large", 12, 12, 352, 456),
        ("small", 376, 12, 200, 144),
        ("small", 588, 12, 200, 144),
        ("small", 376, 168, 200, 144),
        ("small", 588, 168, 200, 144),
        ("small", 376, 324, 200, 144),
        ("small", 588, 324, 200, 144),
    ],
}


@pytest.mark.parametrize("name", sorted(MOCKUP))
def test_rectangles_match_the_mockup(name):
    assert [tuple(s) for s in layouts.SLOTS[name]] == MOCKUP[name]


def test_every_layout_is_covered_and_sizes_follow_the_spec():
    assert set(layouts.SLOTS) == set(spec.LAYOUTS)
    for name, slots in layouts.SLOTS.items():
        assert [s.size for s in slots] == list(spec.LAYOUTS[name])


@pytest.mark.parametrize("name", sorted(MOCKUP))
def test_slots_stay_on_the_panel_and_never_overlap(name):
    boxes = [s.box for s in layouts.SLOTS[name]]
    width, height = layouts.PANEL_SIZE
    for left, top, right, bottom in boxes:
        assert 0 <= left < right <= width and 0 <= top < bottom <= height
    for i, a in enumerate(boxes):
        for b in boxes[i + 1 :]:
            apart = a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
            assert apart, (a, b)

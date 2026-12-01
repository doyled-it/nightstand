"""The one target palette and the Bayer 8x8 ordered dither."""

from __future__ import annotations

import os

import pytest
from PIL import Image

from nightstand.palette import PURE
from nightstand.screens.blocks import tints

SIX = set(PURE.values())


def test_no_target_is_a_pure_ink_and_no_two_share_a_color():
    assert not set(tints.TARGET_RGB.values()) & SIX
    assert len(set(tints.TARGET_RGB.values())) == len(tints.TARGET_RGB)


def test_every_target_has_a_mix_that_sums_to_the_full_pattern():
    assert set(tints.MIXES) == set(tints.TARGETS)
    for name, mix in tints.MIXES.items():
        assert sum(count for _, count in mix) == 64, name
        assert {ink for ink, _ in mix} <= set(PURE), name


def test_the_table_equals_the_search_for_sample_targets():
    for name in ("claude", "sky_clear", "wall", "cal_Work_light", "track"):
        assert tints.compute_mix(tints.TARGETS[name]) == tints.MIXES[name], name


@pytest.mark.skipif(not os.environ.get("FULL_TINT_CHECK"), reason="slow search")
def test_the_whole_table_equals_the_search():
    for name, hex_ in tints.TARGETS.items():
        assert tints.compute_mix(hex_) == tints.MIXES[name], name


def test_apply_tints_leaves_only_pure_inks_and_other_pixels_alone():
    img = Image.new("RGB", (64, 32), (255, 255, 255))
    img.paste(tints.T("claude"), (8, 8, 40, 24))
    img.putpixel((0, 0), (255, 0, 0))
    out = tints.apply_tints(img, tints.Tints())
    assert {c for _, c in out.getcolors()} <= SIX
    assert out.getpixel((0, 0)) == PURE["red"]
    assert out.getpixel((63, 31)) == PURE["white"]
    assert tints.T("claude") not in {c for _, c in out.getcolors()}


def test_the_phase_is_the_absolute_pixel_so_a_crop_matches_a_larger_fill():
    big = Image.new("RGB", (80, 48), tints.T("sky_clear"))
    sub = Image.new("RGB", (80, 48), (255, 255, 255))
    sub.paste(tints.T("sky_clear"), (13, 9, 40, 30))
    a = tints.apply_tints(big, tints.Tints())
    b = tints.apply_tints(sub, tints.Tints())
    box = (13, 9, 40, 30)
    assert a.crop(box).tobytes() == b.crop(box).tobytes()


def test_a_neutral_target_mixes_only_black_and_white():
    inks = {ink for ink, _ in tints.MIXES["track"]}
    assert inks <= {"black", "white"}


def test_runtime_colors_are_validated_and_dithered():
    t = tints.Tints()
    rgb = t.color("#336699")
    assert rgb == (0x33, 0x66, 0x99)
    assert t.color("not a color") == tints.T("track")
    assert t.color("#ff0000") == PURE["red"]  # a pure ink stays solid
    light = t.light("#336699")
    assert light != rgb
    img = Image.new("RGB", (32, 32), rgb)
    img.paste(light, (0, 0, 16, 16))
    out = tints.apply_tints(img, t)
    assert {c for _, c in out.getcolors()} <= SIX


def test_the_runtime_search_is_fast_enough_for_a_pi():
    import time

    start = time.perf_counter()
    tints.Tints().color("#7a3fbf")
    assert time.perf_counter() - start < 1.0

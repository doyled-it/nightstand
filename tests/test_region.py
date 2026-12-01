from __future__ import annotations

import logging
import sys
import types
from datetime import datetime

import pytest
from PIL import Image

from nightstand.display import (
    FileDisplay,
    InkyDisplay,
    RegionPusher,
    Speed,
    normalize_region,
    plan_redraw,
)

SIZE = (800, 480)


@pytest.mark.parametrize(
    ("box", "expected"),
    [
        ((0, 0, 800, 480), (0, 0, 800, 480)),
        ((10, 10, 20, 20), (8, 10, 20, 20)),
        ((9, 5, 21, 6), (8, 5, 24, 6)),
        ((8, 0, 16, 1), (8, 0, 16, 1)),
        ((-50, -5, 3, 3), (0, 0, 4, 3)),
        ((790, 470, 900, 600), (788, 470, 800, 480)),
        ((799, 0, 800, 1), (796, 0, 800, 1)),
    ],
)
def test_normalize_region_clamps_and_rounds_x_outward_to_four(box, expected):
    assert normalize_region(box, SIZE) == expected


@pytest.mark.parametrize(
    "box",
    [(5, 5, 5, 9), (5, 5, 9, 5), (9, 9, 5, 5), (900, 0, 950, 10), (-9, 0, -1, 10)],
)
def test_normalize_region_refuses_empty_boxes(box):
    with pytest.raises(ValueError):
        normalize_region(box, SIZE)


def test_plan_redraw_none_for_no_boxes():
    assert plan_redraw([], SIZE) == ("none",)


def test_plan_redraw_one_box_is_aligned_region():
    assert plan_redraw([(10, 10, 110, 60)], SIZE) == ("region", (8, 10, 112, 60))


def test_plan_redraw_two_boxes_under_threshold_use_bounding_box():
    plan = plan_redraw([(0, 0, 100, 100), (300, 100, 400, 200)], SIZE)
    assert plan == ("region", (0, 0, 400, 200))


def test_plan_redraw_two_boxes_over_threshold_go_full():
    # Bounding box 800x300 is 62.5 percent of the panel.
    assert plan_redraw([(0, 0, 10, 10), (790, 290, 800, 300)], SIZE) == ("full",)


def test_plan_redraw_exactly_at_threshold_is_region():
    assert plan_redraw([(0, 0, 800, 240)], SIZE) == ("region", (0, 0, 800, 240))


def test_plan_redraw_whole_panel_is_full():
    assert plan_redraw([(0, 0, 800, 480)], SIZE) == ("full",)


def test_plan_redraw_boxes_touching_edges_clamp():
    plan = plan_redraw([(-10, -10, 50, 50), (700, 400, 900, 500)], SIZE)
    assert plan == ("full",)
    assert plan_redraw([(-10, -10, 50, 50)], SIZE) == ("region", (0, 0, 52, 50))


def test_plan_redraw_ignores_empty_boxes():
    assert plan_redraw([(5, 5, 5, 5)], SIZE) == ("none",)


class FakeDevice:
    NORMAL = 0x08
    MEDIUM = 0x04
    FAST = 0x07

    def __init__(self, fail_region: bool = False):
        self.calls: list[tuple] = []
        self.speed = self.NORMAL
        self.fail_region = fail_region

    def set_image(self, img, **kw):
        self.calls.append(("set_image", img))

    def set_region(self, x, y, w, h):
        self.calls.append(("set_region", x, y, w, h))

    def reset_region(self):
        self.calls.append(("reset_region",))

    def show(self):
        self.calls.append(("show", self.speed, self._region_set()))
        if self.fail_region and self._region_set():
            raise OSError("spi")

    def _region_set(self):
        sets = [c for c in self.calls if c[0] in ("set_region", "reset_region")]
        return bool(sets) and sets[-1][0] == "set_region"


@pytest.fixture
def device(monkeypatch):
    dev = FakeDevice()
    inky_pkg = types.ModuleType("inky")
    auto_mod = types.ModuleType("inky.auto")
    auto_mod.auto = lambda: dev
    monkeypatch.setitem(sys.modules, "inky", inky_pkg)
    monkeypatch.setitem(sys.modules, "inky.auto", auto_mod)
    return dev


IMG = Image.new("RGB", SIZE, (255, 255, 255))


def test_push_region_sets_region_shows_then_resets(device):
    InkyDisplay().push_region(IMG, (10, 10, 20, 20))
    names = [c[0] for c in device.calls]
    assert names == ["set_image", "set_region", "show", "reset_region"]
    assert device.calls[1] == ("set_region", 8, 10, 12, 10)
    assert device.calls[2][1] == FakeDevice.NORMAL


def test_push_region_resets_even_when_show_raises(device):
    device.fail_region = True
    with pytest.raises(OSError):
        InkyDisplay().push_region(IMG, (0, 0, 8, 8))
    assert device.calls[-1] == ("reset_region",)


def test_push_region_applies_speed_then_restores_it(device):
    InkyDisplay().push_region(IMG, (0, 0, 8, 8), speed=Speed.FAST)
    assert device.calls[2][1] == FakeDevice.FAST
    assert device.speed == FakeDevice.NORMAL


def test_push_region_rejects_a_raw_speed(device):
    for bad in ("FAST", "SLOW", 7, None):
        with pytest.raises(ValueError):
            InkyDisplay().push_region(IMG, (0, 0, 8, 8), speed=bad)
    assert device.calls == []


def test_full_show_is_unchanged_and_sets_no_region(device):
    InkyDisplay().show(IMG)
    assert [c[0] for c in device.calls] == ["set_image", "show"]


class Recorder:
    def __init__(self, fail_region=False, fail_full=False):
        self.calls: list[str] = []
        self.fail_region = fail_region
        self.fail_full = fail_full

    def show(self, img):
        self.calls.append("show")
        if self.fail_full:
            raise OSError("full")

    def push_region(self, img, box, *, speed=Speed.NORMAL):
        self.calls.append("region")
        if self.fail_region:
            raise OSError("region")


def test_pusher_region_success_pushes_once():
    d = Recorder()
    assert RegionPusher().push(d, IMG, ("region", (0, 0, 8, 8))) == "region"
    assert d.calls == ["region"]


def test_pusher_full_plan_does_a_full_push():
    d = Recorder()
    assert RegionPusher().push(d, IMG, ("full",)) == "full"
    assert d.calls == ["show"]


def test_pusher_none_plan_pushes_nothing():
    d = Recorder()
    assert RegionPusher().push(d, IMG, ("none",)) == "none"
    assert d.calls == []


def test_pusher_falls_back_to_one_full_push_and_logs_once(caplog):
    d = Recorder(fail_region=True)
    pusher = RegionPusher()
    with caplog.at_level(logging.WARNING, logger="nightstand.display"):
        assert pusher.push(d, IMG, ("region", (0, 0, 8, 8))) == "full"
        assert pusher.push(d, IMG, ("region", (0, 0, 8, 8))) == "full"
    assert d.calls == ["region", "show", "region", "show"]
    assert len([r for r in caplog.records if "region push failed" in r.message]) == 1


def test_pusher_logs_again_after_a_recovered_region_push(caplog):
    d = Recorder(fail_region=True)
    pusher = RegionPusher()
    with caplog.at_level(logging.WARNING, logger="nightstand.display"):
        pusher.push(d, IMG, ("region", (0, 0, 8, 8)))
        d.fail_region = False
        pusher.push(d, IMG, ("region", (0, 0, 8, 8)))
        d.fail_region = True
        pusher.push(d, IMG, ("region", (0, 0, 8, 8)))
    assert len([r for r in caplog.records if "region push failed" in r.message]) == 2


def test_pusher_does_not_loop_when_the_fallback_also_fails():
    d = Recorder(fail_region=True, fail_full=True)
    with pytest.raises(OSError):
        RegionPusher().push(d, IMG, ("region", (0, 0, 8, 8)))
    assert d.calls == ["region", "show"]


def test_display_without_push_region_gets_a_full_push():
    d = FileDisplay.__new__(FileDisplay)
    shown = []
    d.show = shown.append  # type: ignore[method-assign]
    assert RegionPusher().push(d, IMG, ("region", (0, 0, 8, 8))) == "full"
    assert shown == [IMG]


def test_mirror_is_written_after_a_region_push(tmp_path):
    from nightstand.app import AppState, push_planned

    d = Recorder()
    state = AppState()
    now = datetime(2026, 11, 30, 8, 0)
    outcome = push_planned(
        d, RegionPusher(), state, tmp_path, IMG, "board", ("region", (0, 0, 8, 8)), now
    )
    assert outcome == "region"
    assert d.calls == ["region"]
    assert Image.open(tmp_path / "frame.png").size == SIZE
    assert '"screen": "board"' in (tmp_path / "frame.json").read_text()


def test_mirror_is_written_after_the_fallback_full_push(tmp_path):
    from nightstand.app import AppState, push_planned

    d = Recorder(fail_region=True)
    push_planned(
        d, RegionPusher(), AppState(), tmp_path, IMG, "board",
        ("region", (0, 0, 8, 8)), datetime(2026, 11, 30, 8, 0),
    )
    assert (tmp_path / "frame.png").exists()
    assert (tmp_path / "frame.json").exists()


def test_push_planned_none_writes_nothing(tmp_path):
    from nightstand.app import AppState, push_planned

    push_planned(
        Recorder(), RegionPusher(), AppState(), tmp_path, IMG, "board",
        ("none",), datetime(2026, 11, 30, 8, 0),
    )
    assert not (tmp_path / "frame.png").exists()


def test_region_test_refuses_without_the_env_gate(monkeypatch, capsys):
    from nightstand.cli import main

    monkeypatch.delenv("NIGHTSTAND_ALLOW_REGION_TEST", raising=False)
    built = []
    monkeypatch.setattr("nightstand.cli.InkyDisplay", lambda *a, **k: built.append(1))
    assert main(["display", "region-test", "0", "0", "200", "100"]) != 0
    assert built == []
    assert "NIGHTSTAND_ALLOW_REGION_TEST" in capsys.readouterr().err


def test_region_test_refuses_any_value_but_one(monkeypatch):
    from nightstand.cli import main

    monkeypatch.setenv("NIGHTSTAND_ALLOW_REGION_TEST", "yes")
    built = []
    monkeypatch.setattr("nightstand.cli.InkyDisplay", lambda *a, **k: built.append(1))
    assert main(["display", "region-test", "0", "0", "200", "100"]) != 0
    assert built == []


def test_region_test_draws_base_then_pattern_in_the_box(monkeypatch):
    from nightstand.cli import main
    from nightstand.palette import PURE

    monkeypatch.setenv("NIGHTSTAND_ALLOW_REGION_TEST", "1")
    pushed = []

    class Fake:
        def show(self, img):
            pushed.append(("show", img.copy()))

        def push_region(self, img, box, *, speed=Speed.NORMAL):
            pushed.append(("region", img.copy(), box))

    monkeypatch.setattr("nightstand.cli.InkyDisplay", lambda *a, **k: Fake())
    assert main(["display", "region-test", "10", "20", "210", "120"]) == 0
    assert [p[0] for p in pushed] == ["show", "region"]
    base, new = pushed[0][1], pushed[1][1]
    assert pushed[1][2] == (8, 20, 212, 120)
    assert base.size == new.size == SIZE
    colors = {c for _, c in new.getcolors(maxcolors=10_000)}
    assert colors <= set(PURE.values())
    # Outside the box the new image equals the base; inside it differs.
    outside, inside = (300, 200, 800, 480), (8, 20, 212, 120)
    assert base.crop(outside).tobytes() == new.crop(outside).tobytes()
    assert base.crop(inside).tobytes() != new.crop(inside).tobytes()


def test_region_test_rejects_an_empty_box(monkeypatch):
    from nightstand.cli import main

    monkeypatch.setenv("NIGHTSTAND_ALLOW_REGION_TEST", "1")
    monkeypatch.setattr("nightstand.cli.InkyDisplay", lambda *a, **k: None)
    assert main(["display", "region-test", "5", "5", "5", "50"]) != 0


def _pusher(tmp_path, clock, *, seeded=True):
    path = tmp_path / "region-state.json"
    pusher = RegionPusher(path, clock=clock)
    if seeded:
        pusher.push(Recorder(), IMG, ("full",))
    return pusher, path


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


REGION = ("region", (0, 0, 8, 8))


def test_pusher_forces_a_full_push_after_max_consecutive_regions(tmp_path):
    from nightstand.display import MAX_CONSECUTIVE_REGIONS

    assert MAX_CONSECUTIVE_REGIONS == 12
    pusher, _ = _pusher(tmp_path, Clock())
    d = Recorder()
    outcomes = [pusher.push(d, IMG, REGION) for _ in range(14)]
    assert outcomes == ["region"] * 12 + ["full", "region"]


def test_pusher_forces_a_full_push_after_the_max_age(tmp_path):
    from nightstand.display import FULL_REFRESH_MAX_AGE_S

    assert FULL_REFRESH_MAX_AGE_S == 4 * 3600
    clock = Clock()
    pusher, _ = _pusher(tmp_path, clock)
    clock.now += FULL_REFRESH_MAX_AGE_S
    assert pusher.push(Recorder(), IMG, REGION) == "region"
    clock.now += 1
    assert pusher.push(Recorder(), IMG, REGION) == "full"
    assert pusher.push(Recorder(), IMG, REGION) == "region"


def test_pusher_state_survives_a_restart(tmp_path):
    clock = Clock()
    pusher, path = _pusher(tmp_path, clock)
    for _ in range(11):
        pusher.push(Recorder(), IMG, REGION)
    again = RegionPusher(path, clock=clock)
    assert again.push(Recorder(), IMG, REGION) == "region"
    assert again.push(Recorder(), IMG, REGION) == "full"


def test_pusher_with_a_missing_or_bad_state_file_needs_a_full_push(tmp_path):
    pusher, path = _pusher(tmp_path, Clock(), seeded=False)
    assert pusher.push(Recorder(), IMG, REGION) == "full"
    path.write_text("not json")
    assert RegionPusher(path, clock=Clock()).push(Recorder(), IMG, REGION) == "full"
    path.write_text('{"regions_since_full": "x", "last_full_at": 1}')
    assert RegionPusher(path, clock=Clock()).push(Recorder(), IMG, REGION) == "full"


def test_pusher_unwritable_state_file_never_raises(tmp_path):
    pusher = RegionPusher(tmp_path / "no" / "such" / "dir" / "s.json", clock=Clock())
    assert pusher.push(Recorder(), IMG, ("full",)) == "full"


def test_fallback_full_push_resets_the_counters(tmp_path):
    pusher, _ = _pusher(tmp_path, Clock())
    for _ in range(11):
        pusher.push(Recorder(), IMG, REGION)
    assert pusher.push(Recorder(fail_region=True), IMG, REGION) == "full"
    assert [pusher.push(Recorder(), IMG, REGION) for _ in range(12)] == ["region"] * 12


def test_speed_is_restored_when_set_region_raises(device):
    def boom(*a):
        raise TypeError("bad box")

    device.set_region = boom
    with pytest.raises(TypeError):
        InkyDisplay().push_region(IMG, (0, 0, 8, 8), speed=Speed.FAST)
    assert device.speed == FakeDevice.NORMAL


@pytest.mark.parametrize(
    "box", [(1.5, 0, 9.2, 4), (0, 0, 8.0, 8), (True, 0, 8, 8), (0, 0, "8", 8)]
)
def test_normalize_region_rejects_non_int_input(box):
    with pytest.raises(TypeError, match="integer"):
        normalize_region(box, SIZE)


def test_help_does_not_list_the_hidden_display_command(capsys):
    from nightstand.cli import main

    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    assert "region-test" not in out
    assert "art}" in out and "display}" not in out and ",display" not in out
    assert "\n  display " not in out

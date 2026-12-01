"""Where a rendered screen goes: a file on the Mac, or the panel on the Pi.

``FileDisplay`` writes the image to a PNG, the main way previews are built and
tuned without hardware. With ``panel=True`` it first maps the pure colors to
their muted panel look, so the preview reads like the reflective e-ink will.
``InkyDisplay`` drives the real panel through Pimoroni's ``inky`` library; it
imports ``inky`` lazily so that importing nightstand on a Mac, where the
library is never installed, never fails.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from enum import Enum
from pathlib import Path
from typing import Protocol

from PIL import Image

from nightstand.palette import simulate_panel

logger = logging.getLogger(__name__)

Box = tuple[int, int, int, int]

#: The Spectra 6 7.3 inch driver snaps a partial window's columns to 4 (it
#: widens ``c0`` down and ``c1`` up to a multiple of 4), and two pixels share a
#: byte. Rows have no alignment. See "Partial refresh" in AGENTS.md.
REGION_X_ALIGN = 4


class Speed(Enum):
    """Refresh speeds. The value is the name of the driver's constant."""

    NORMAL = "NORMAL"
    MEDIUM = "MEDIUM"
    FAST = "FAST"


def normalize_region(box: Box, size: tuple[int, int]) -> Box:
    """Clamp ``box`` to the panel and round x outward to ``REGION_X_ALIGN``.

    ``box`` is ``(left, top, right, bottom)`` in panel pixels, right and bottom
    exclusive. Raises ``ValueError`` when nothing of it lies on the panel.
    """
    width, height = size
    left, top, right, bottom = box
    left, top = max(left, 0), max(top, 0)
    right, bottom = min(right, width), min(bottom, height)
    if right <= left or bottom <= top:
        raise ValueError(f"empty region {box} on a {width}x{height} panel")
    left -= left % REGION_X_ALIGN
    right = min(-(-right // REGION_X_ALIGN) * REGION_X_ALIGN, width)
    return (left, top, right, bottom)


def plan_redraw(
    changed_boxes: Iterable[Box],
    size: tuple[int, int],
    full_threshold: float = 0.5,
) -> tuple:
    """Decide how to draw a change: ``("none",)``, ``("region", box)`` or ``("full",)``.

    One partial window covers every changed box (their bounding box, aligned).
    When that window is more than ``full_threshold`` of the panel, or is the
    whole panel, a full redraw is cheaper to reason about and clears ghosting.
    Boxes with no area on the panel are ignored.
    """
    aligned = []
    for box in changed_boxes:
        try:
            aligned.append(normalize_region(box, size))
        except ValueError:
            continue
    if not aligned:
        return ("none",)
    bounds = normalize_region(
        (
            min(b[0] for b in aligned),
            min(b[1] for b in aligned),
            max(b[2] for b in aligned),
            max(b[3] for b in aligned),
        ),
        size,
    )
    area = (bounds[2] - bounds[0]) * (bounds[3] - bounds[1])
    if bounds == (0, 0, *size) or area > full_threshold * size[0] * size[1]:
        return ("full",)
    return ("region", bounds)


class Display(Protocol):
    def show(self, img: Image.Image) -> None: ...


class FileDisplay:
    """Save the image to ``path`` as a PNG."""

    def __init__(self, path: Path, panel: bool = False) -> None:
        self.path = Path(path)
        self.panel = panel

    def show(self, img: Image.Image) -> None:
        out = simulate_panel(img) if self.panel else img
        out.save(self.path)


class InkyDisplay:
    """Push to the Inky Impression panel on the Pi.

    The image is already reduced to the six pure panel colors, so the library
    does no extra mapping: ``set_image`` then ``show`` paints it as given.

    ``saturation`` controls how vivid the six Spectra 6 inks render. Left unset,
    the library's own default stands; a value (0.0 to 1.0) is passed through for
    tuning against the real panel.
    """

    def __init__(self, saturation: float | None = None) -> None:
        # Imported here, not at module load, so a Mac without the Pi-only
        # ``inky`` extra can still import nightstand for previews and tests.
        from inky.auto import auto

        self._inky = auto()
        self._saturation = saturation

    def show(self, img: Image.Image) -> None:
        if self._saturation is None:
            self._inky.set_image(img)
        else:
            self._inky.set_image(img, saturation=self._saturation)
        self._inky.show()

    def push_region(
        self, img: Image.Image, box: Box, *, speed: Speed = Speed.NORMAL
    ) -> None:
        """Redraw only ``box`` of the panel; ``img`` is the full new screen.

        The driver sends just the window's pixels, but a partial update takes as
        long as a full one. The window is reset afterwards even when the update
        raises, and the driver's speed is put back.
        """
        if not isinstance(speed, Speed):
            raise ValueError(f"speed must be a Speed, not {speed!r}")
        left, top, right, bottom = normalize_region(box, img.size)
        previous = self._inky.speed
        if self._saturation is None:
            self._inky.set_image(img)
        else:
            self._inky.set_image(img, saturation=self._saturation)
        self._inky.speed = getattr(self._inky, speed.value)
        self._inky.set_region(left, top, right - left, bottom - top)
        try:
            self._inky.show()
        finally:
            self._inky.reset_region()
            self._inky.speed = previous


class RegionPusher:
    """Apply a ``plan_redraw`` plan to a display, falling back to a full push.

    A region push that raises is replaced by one full push of the same image
    (never retried, never looped). The failure is logged once per outage and the
    log re-arms after a region push succeeds. A failing full push propagates,
    as it does today.
    """

    def __init__(self) -> None:
        self.failing = False

    def push(
        self,
        display: Display,
        img: Image.Image,
        plan: tuple,
        *,
        speed: Speed = Speed.NORMAL,
    ) -> str:
        kind = plan[0]
        if kind == "none":
            return "none"
        if kind == "region":
            push_region = getattr(display, "push_region", None)
            if push_region is not None:
                try:
                    push_region(img, plan[1], speed=speed)
                except Exception as error:
                    if not self.failing:
                        self.failing = True
                        logger.warning(
                            "region push failed, falling back to a full push: %s", error
                        )
                else:
                    self.failing = False
                    return "region"
        display.show(img)
        return "full"

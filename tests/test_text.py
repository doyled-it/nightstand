from datetime import datetime

from PIL import Image, ImageDraw

from nightstand.text import clock_time, font, wrap


def _draw():
    return ImageDraw.Draw(Image.new("RGB", (800, 480)))


def test_font_loads_each_weight():
    for weight in ("regular", "bold", "black"):
        f = font(weight, 48)
        assert f.size == 48


def test_wrap_truncates_with_ellipsis():
    lines = wrap(_draw(), "word " * 200, font("bold", 64), 300, 3)
    assert len(lines) == 3 and lines[-1].endswith("…")


def test_wrap_keeps_short_text_on_one_line():
    lines = wrap(_draw(), "hi there", font("regular", 32), 800, 3)
    assert lines == ["hi there"]


def test_wrap_fits_within_max_width():
    draw = _draw()
    f = font("regular", 40)
    lines = wrap(draw, "the quick brown fox jumps over", f, 300, 5)
    assert all(draw.textlength(line, font=f) <= 300 for line in lines)


def test_wrap_ellipsizes_overlong_single_word():
    draw = _draw()
    f = font("bold", 64)
    lines = wrap(draw, "x" * 200, f, 300, 3)
    assert all(draw.textlength(line, font=f) <= 300 for line in lines)


def test_clock_time_is_twelve_hour_without_suffix():
    assert clock_time(datetime(2026, 11, 8, 21, 46)) == "9:46"
    assert clock_time(datetime(2026, 11, 8, 9, 14)) == "9:14"


def test_clock_time_zero_pads_minutes_only():
    assert clock_time(datetime(2026, 11, 8, 13, 5)) == "1:05"


def test_clock_time_shows_twelve_at_noon_and_midnight():
    assert clock_time(datetime(2026, 11, 8, 12, 0)) == "12:00"
    assert clock_time(datetime(2026, 11, 8, 0, 30)) == "12:30"


def test_clock12_table():
    from datetime import datetime

    from nightstand.text import clock12, clock12_parts

    cases = {
        (0, 0): "12:00 AM",
        (0, 5): "12:05 AM",
        (1, 0): "1:00 AM",
        (9, 12): "9:12 AM",
        (11, 59): "11:59 AM",
        (12, 0): "12:00 PM",
        (12, 30): "12:30 PM",
        (13, 0): "1:00 PM",
        (18, 45): "6:45 PM",
        (23, 59): "11:59 PM",
    }
    for (h, m), want in cases.items():
        when = datetime(2026, 12, 2, h, m)
        assert clock12(when) == want
        digits, suffix = clock12_parts(when)
        assert f"{digits} {suffix}" == want


def test_clock12_follows_the_zone_on_dst_days():
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from nightstand.text import clock12

    la = ZoneInfo("America/Los_Angeles")
    # Spring forward 2026-03-08: 09:30 UTC is 1:30 AM PST, 10:30 UTC is 3:30 AM PDT.
    assert clock12(datetime(2026, 3, 8, 9, 30, tzinfo=UTC).astimezone(la)) == "1:30 AM"
    assert clock12(datetime(2026, 3, 8, 10, 30, tzinfo=UTC).astimezone(la)) == "3:30 AM"
    # Fall back 2026-11-01: both 1:30 hours read 1:30 AM.
    assert clock12(datetime(2026, 11, 1, 8, 30, tzinfo=UTC).astimezone(la)) == "1:30 AM"
    assert clock12(datetime(2026, 11, 1, 9, 30, tzinfo=UTC).astimezone(la)) == "1:30 AM"

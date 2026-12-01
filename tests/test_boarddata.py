"""The hub's board-data file: parse, poll cadence, staleness."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from nightstand.sources.boarddata import (
    BoardDataPoller,
    block_for,
    fetch_board_data,
    num,
    parse_board_data,
    text,
)

NOW = datetime(2026, 11, 30, 14, 0, tzinfo=UTC)


def _doc(**blocks):
    base = {
        "calendar": {
            "as_of": "2026-11-30T13:58:00Z",
            "stale_after_s": 1800,
            "data": {"calendars": [], "events": []},
        },
        "indoor": {
            "as_of": "2026-11-30T13:59:30Z",
            "stale_after_s": 600,
            "data": {"temp_f": 74.3, "target_f": 72.0, "mode": "cool"},
        },
        "garage": {"as_of": None, "stale_after_s": 300, "data": None},
    }
    base.update(blocks)
    return {"version": 1, "generated_at": "2026-11-30T14:00:00Z", "blocks": base}


def test_parses_each_block():
    data = parse_board_data(_doc())
    cal = data.blocks["calendar"]
    assert cal.as_of == datetime(2026, 11, 30, 13, 58, tzinfo=UTC)
    assert cal.stale_after_s == 1800
    assert cal.data == {"calendars": [], "events": []}
    assert data.blocks["garage"].data is None and data.blocks["garage"].as_of is None


def test_not_a_document_is_none():
    for bad in (None, [], "x", {}, {"blocks": []}):
        assert parse_board_data(bad) is None


def test_a_bad_block_reads_as_empty_and_leaves_the_others():
    data = parse_board_data(
        _doc(garage="junk", litter={"as_of": 5, "stale_after_s": "x", "data": [1]})
    )
    assert data.blocks["garage"].data is None
    assert data.blocks["litter"].data is None
    assert data.blocks["litter"].as_of is None
    assert data.blocks["litter"].stale_after_s == 300
    assert data.blocks["indoor"].data["temp_f"] == 74.3


def test_a_naive_as_of_is_not_a_timestamp():
    data = parse_board_data(
        _doc(
            garage={
                "as_of": "2026-11-30T13:59:00",
                "stale_after_s": 300,
                "data": {"state": "open"},
            }
        )
    )
    assert data.blocks["garage"].as_of is None


def test_stale_by_age_null_data_or_missing_as_of():
    data = parse_board_data(
        _doc(
            garage={
                "as_of": "2026-11-30T13:59:00Z",
                "stale_after_s": 60,
                "data": {"state": "closed"},
            },
            litter={"as_of": None, "stale_after_s": 60, "data": {"state": "ready"}},
        )
    )
    assert not data.blocks["indoor"].is_stale(NOW)
    assert not data.blocks["garage"].is_stale(NOW)  # exactly 60 s old, not over
    assert data.blocks["garage"].is_stale(NOW + timedelta(seconds=1))
    assert data.blocks["litter"].is_stale(NOW)  # as_of null with data present
    assert parse_board_data(_doc()).blocks["garage"].is_stale(NOW)  # null data


def test_block_for_maps_temp_to_indoor_and_missing_to_stale_empty():
    data = parse_board_data(_doc())
    assert block_for(data, "temp").data["temp_f"] == 74.3
    assert block_for(data, "calendar") is data.blocks["calendar"]
    assert block_for(None, "garage").is_stale(NOW)
    assert block_for(data, "printer").is_stale(NOW)
    assert block_for(data, "time") is None
    assert block_for(data, "weather") is None


def test_strict_accessors_refuse_the_wrong_type():
    d = {"a": 1.5, "b": True, "c": "x", "d": None}
    assert num(d, "a") == 1.5
    assert num(d, "b") is None
    assert num(d, "c") is None
    assert text(d, "c") == "x"
    assert text(d, "a") is None
    assert num(d, "missing") is None
    assert num(None, "a") is None


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_gets_the_hub_path_and_swallows_failures():
    seen = []

    def ok(request):
        seen.append(str(request.url))
        return httpx.Response(200, json=_doc())

    with _client(ok) as client:
        assert fetch_board_data(client, "house.local") is not None
    assert seen == ["http://house.local/board-data.json"]
    for handler in (
        lambda r: httpx.Response(403),
        lambda r: httpx.Response(200, text="not json"),
        lambda r: (_ for _ in ()).throw(httpx.ConnectError("down")),
    ):
        with _client(handler) as client:
            assert fetch_board_data(client, "house.local") is None


def test_poller_fetches_every_thirty_seconds_only_while_wanted():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json=_doc())

    with _client(handler) as client:
        poller = BoardDataPoller(client, "house.local")
        assert poller.poll(NOW, wanted=False) is None
        assert calls == []
        first = poller.poll(NOW, wanted=True)
        assert first is not None and len(calls) == 1
        poller.poll(NOW + timedelta(seconds=29), wanted=True)
        assert len(calls) == 1
        poller.poll(NOW + timedelta(seconds=30), wanted=True)
        assert len(calls) == 2
        # Not wanted: no fetch, the last document is still returned.
        assert poller.poll(NOW + timedelta(seconds=90), wanted=False) is not None
        assert len(calls) == 2


def test_poller_keeps_the_last_document_on_failure_and_retries_on_cadence():
    state = {"up": True, "calls": 0}

    def handler(request):
        state["calls"] += 1
        if state["up"]:
            return httpx.Response(200, json=_doc())
        return httpx.Response(500)

    with _client(handler) as client:
        poller = BoardDataPoller(client, "house.local")
        good = poller.poll(NOW, wanted=True)
        state["up"] = False
        kept = poller.poll(NOW + timedelta(seconds=30), wanted=True)
        assert kept is good
        assert state["calls"] == 2
        poller.poll(NOW + timedelta(seconds=40), wanted=True)
        assert state["calls"] == 2  # the failed attempt also waits 30 s

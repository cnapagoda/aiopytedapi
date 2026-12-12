"""History reads from Tesla's cloud: request parameters, the site's time zone,
validation, the answer's shape, caching and site recovery."""

from __future__ import annotations

import asyncio
import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from aiopytedapi.cloud import (
    HISTORY_KINDS,
    HISTORY_PERIODS,
    CloudBusyError,
    CloudError,
    CloudResponseError,
    CloudTokenRejectedError,
    EnergySiteClient,
    SiteHistory,
)
from aiopytedapi.cloud import site as site_module

from .helpers import BATTERY, OTHER_BATTERY, OTHER_SITE_ID, PRODUCTS, MockTesla, make_api, products, site_url

CAL = site_url("calendar_history")
TEL = site_url("telemetry_history")
ZONE = "Australia/Adelaide"
ADELAIDE = timezone(timedelta(hours=10, minutes=30))
START = datetime(2026, 12, 1, 0, 0, 0, tzinfo=ADELAIDE)
END = datetime(2026, 12, 1, 23, 59, 59, 999999, tzinfo=ADELAIDE)
SERIES = [{"timestamp": "2026-12-01T00:00:00+10:30", "solar_energy_exported": 1.5, "grid": 2}]


def connected(mock_http: MockTesla, zone: str | None = ZONE, **kwargs: Any) -> EnergySiteClient:
    mock_http.get(PRODUCTS, payload=products(BATTERY))
    info = {"installation_time_zone": zone} if zone is not None else {}
    mock_http.get(site_url("site_info"), payload={"response": info}, repeat=True)
    return EnergySiteClient(make_api(mock_http), **kwargs)


def answer(mock_http: MockTesla, series: Any = None, url: str = CAL, key: str = "time_series", **kw: Any) -> None:
    mock_http.get(url, payload={"response": {key: SERIES if series is None else series, "period": "day"}}, **kw)


async def test_get_history_request(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    answer(mock_http)
    history = await client.get_history("energy", "week", start=START, end=END)
    assert mock_http.sent("GET", CAL)["params"] == {
        "kind": "energy",
        "period": "week",
        "time_zone": ZONE,
        "start_date": "2026-11-30T13:30:00.000Z",
        "end_date": "2026-12-01T13:29:59.999Z",
    }
    assert history.kind == "energy"
    assert history.period == "week"
    assert history.time_zone == ZONE
    assert history.series == tuple(SERIES)
    assert history.raw == {"time_series": SERIES, "period": "day"}


async def test_get_history_defaults_and_one_date(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    answer(mock_http)
    await client.get_history("power")
    assert mock_http.sent("GET", CAL)["params"] == {"kind": "power", "period": "day", "time_zone": ZONE}
    answer(mock_http)
    await client.get_history("power", "month", end=END)
    assert mock_http.sent("GET", CAL, 1)["params"]["end_date"] == "2026-12-01T13:29:59.999Z"
    assert "start_date" not in mock_http.sent("GET", CAL, 1)["params"]


async def test_explicit_zone_beats_the_site_zone(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    answer(mock_http)
    history = await client.get_history("power", time_zone="Europe/Brussels")
    assert mock_http.sent("GET", CAL)["params"]["time_zone"] == "Europe/Brussels"
    assert history.time_zone == "Europe/Brussels"
    assert mock_http.requests.get(("GET", site_url("site_info"))) is None


@pytest.mark.parametrize("zone", [None, "", 5])
async def test_site_without_a_zone(mock_http: MockTesla, zone: Any) -> None:
    client = EnergySiteClient(make_api(mock_http))
    mock_http.get(PRODUCTS, payload=products(BATTERY))
    mock_http.get(site_url("site_info"), payload={"response": {"installation_time_zone": zone}})
    with pytest.raises(CloudResponseError, match="time zone"):
        await client.get_history("energy")
    assert ("GET", CAL) not in mock_http.requests


@pytest.mark.parametrize("zone", ["", 5])
async def test_bad_explicit_zone(mock_http: MockTesla, zone: Any) -> None:
    client = connected(mock_http)
    with pytest.raises(ValueError, match="time_zone"):
        await client.get_history("energy", time_zone=zone)


async def test_validation_before_any_request(mock_http: MockTesla) -> None:
    client = EnergySiteClient(make_api(mock_http))  # any request would fail: nothing queued
    naive = datetime(2026, 12, 1)
    with pytest.raises(ValueError, match="kind"):
        await client.get_history("savings")
    with pytest.raises(ValueError, match="period"):
        await client.get_history("energy", "hour")
    with pytest.raises(ValueError, match="start"):
        await client.get_history("energy", start=naive)
    with pytest.raises(ValueError, match="end"):
        await client.get_history("energy", end=naive)
    with pytest.raises(ValueError, match="after"):
        await client.get_history("energy", start=END, end=START)
    with pytest.raises(ValueError, match="start"):
        await client.get_charge_sessions(naive, END)
    with pytest.raises(ValueError, match="after"):
        await client.get_charge_sessions(END, START)
    with pytest.raises(ValueError, match="required"):
        await client.get_charge_sessions(START, None)  # type: ignore[arg-type]
    assert not mock_http.requests


def test_constants() -> None:
    assert "energy" in HISTORY_KINDS
    assert "backup" in HISTORY_KINDS
    assert "savings" not in HISTORY_KINDS
    assert HISTORY_PERIODS == ("day", "week", "month", "year", "lifetime")


async def test_date_formatting_utc_and_negative_offset(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    answer(mock_http)
    local = datetime(2026, 7, 1, 20, 0, 0, 123456, tzinfo=timezone(timedelta(hours=-7)))
    await client.get_history("energy", start=local, end=datetime(2026, 7, 3, tzinfo=timezone.utc))
    params = mock_http.sent("GET", CAL)["params"]
    assert params["start_date"] == "2026-07-02T03:00:00.123Z"
    assert params["end_date"] == "2026-07-03T00:00:00.000Z"


async def test_charge_sessions(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    sessions = [{"start": 1, "energy_added": 3.5}, {"start": 2, "energy_added": 1.0}]
    answer(mock_http, sessions, TEL, "charge_history")
    history = await client.get_charge_sessions(START, END)
    assert mock_http.sent("GET", TEL)["params"] == {
        "kind": "charge",
        "time_zone": ZONE,
        "start_date": "2026-11-30T13:30:00.000Z",
        "end_date": "2026-12-01T13:29:59.999Z",
    }
    assert (history.kind, history.period, history.time_zone) == ("charge", "", ZONE)
    assert history.series == tuple(sessions)
    assert history.total("energy_added") == 4.5


async def test_charge_sessions_explicit_zone(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    answer(mock_http, [], TEL, "charge_history")
    history = await client.get_charge_sessions(START, END, time_zone="UTC")
    assert mock_http.sent("GET", TEL)["params"]["time_zone"] == "UTC"
    assert history.series == ()


def history(series: Any) -> SiteHistory:
    return SiteHistory("energy", "day", ZONE, tuple(series), {"time_series": series})


def test_total() -> None:
    h = history(
        [
            {"v": 1},
            {"v": 2.5},
            {"v": "3"},
            {"v": True},
            {"v": math.nan},
            {"v": math.inf},
            {"v": None},
            {"other": 100},
            "not a mapping",
        ]
    )
    assert h.total("v") == 3.5
    assert h.total("missing") == 0.0
    assert history([]).total("v") == 0.0


def test_to_dict() -> None:
    h = history([{"v": 1}])
    data = h.to_dict()
    assert data == {
        "kind": "energy",
        "period": "day",
        "time_zone": ZONE,
        "series": [{"v": 1}],
        "raw": {"time_series": [{"v": 1}]},
    }
    json.dumps(data)
    data["series"][0]["v"] = 99
    assert h.series[0]["v"] == 1
    assert history(["x"]).to_dict()["series"] == ["x"]


@pytest.mark.parametrize(
    "payload",
    [
        {"response": {"period": "day"}},
        {"response": {"time_series": {"a": 1}}},
        {"response": {"events": []}},  # the backup kind's list, not this kind's
        {"response": [1]},
        {"response": "not json"},
    ],
)
async def test_bad_answers(mock_http: MockTesla, payload: dict[str, Any]) -> None:
    client = connected(mock_http)
    mock_http.get(CAL, payload=payload)
    with pytest.raises(CloudResponseError):
        await client.get_history("energy")


async def test_charge_answer_needs_charge_history(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.get(TEL, payload={"response": {"time_series": []}})
    with pytest.raises(CloudResponseError, match="charge_history"):
        await client.get_charge_sessions(START, END)


async def test_backup_history_reads_the_events_list(mock_http: MockTesla) -> None:
    # The shape Tesla's Owner API gave on 2026-12-12.
    events = [{"timestamp": "2026-12-01T03:00:00+10:30", "duration": 61000}]
    client = connected(mock_http)
    mock_http.get(
        CAL,
        payload={"response": {"events": events, "events_count": 1, "total_events": 13, "next_start_date": "x"}},
    )
    result = await client.get_history("backup", "month")
    assert result.series == tuple(events)
    assert result.raw["total_events"] == 13
    assert result.total("duration") == 61000


async def test_backup_history_needs_the_events_list(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    answer(mock_http)  # a time_series answer
    with pytest.raises(CloudResponseError, match="events"):
        await client.get_history("backup")


@pytest.mark.parametrize("payload", [{"response": ""}, {"response": None}])
async def test_an_empty_answer_is_an_empty_history(mock_http: MockTesla, payload: dict[str, Any]) -> None:
    # Tesla's answer to time_of_use_energy on a site without a time-of-use plan.
    client = connected(mock_http)
    mock_http.get(CAL, payload=payload)
    result = await client.get_history("time_of_use_energy")
    assert result.series == () and result.raw == {}
    assert result.kind == "time_of_use_energy" and result.time_zone == ZONE


async def test_a_null_list_is_an_empty_history(mock_http: MockTesla) -> None:
    # Tesla's answer for a site without charge sessions: {"charge_history": null}.
    client = connected(mock_http)
    mock_http.get(TEL, payload={"response": {"charge_history": None}})
    result = await client.get_charge_sessions(START, END)
    assert result.series == () and dict(result.raw) == {"charge_history": None}
    mock_http.get(CAL, payload={"response": {"time_series": None}})
    assert (await client.get_history("energy")).series == ()


async def test_empty_series_is_valid(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    answer(mock_http, [])
    result = await client.get_history("energy")
    assert result.series == ()
    assert result.total("x") == 0.0


async def test_unwrapped_answer_without_envelope(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.get(CAL, payload={"time_series": SERIES})
    assert (await client.get_history("energy")).series == tuple(SERIES)


async def test_cache(mock_http: MockTesla, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(site_module.time, "monotonic", lambda: clock[0])
    client = connected(mock_http)
    answer(mock_http)
    first = await client.get_history("energy")
    assert await client.get_history("energy") == first
    assert len(mock_http.requests[("GET", CAL)]) == 1
    # force asks again
    answer(mock_http)
    await client.get_history("energy", force=True)
    assert len(mock_http.requests[("GET", CAL)]) == 2
    # different parameters are different entries
    for call in (
        {"kind": "power"},
        {"kind": "energy", "period": "month"},
        {"kind": "energy", "start": START},
        {"kind": "energy", "end": END},
        {"kind": "energy", "time_zone": "UTC"},
    ):
        answer(mock_http)
        await client.get_history(**call)
    assert len(mock_http.requests[("GET", CAL)]) == 7
    # a history call never touches the settings cache and expires after 300 s
    clock[0] += 299
    await client.get_history("energy")
    assert len(mock_http.requests[("GET", CAL)]) == 7
    clock[0] += 2
    answer(mock_http)
    await client.get_history("energy")
    assert len(mock_http.requests[("GET", CAL)]) == 8
    # the charge endpoint is a separate entry
    answer(mock_http, [], TEL, "charge_history")
    await client.get_charge_sessions(START, END)
    await client.get_charge_sessions(START, END)
    assert len(mock_http.requests[("GET", TEL)]) == 1


async def test_concurrent_identical_calls_share_one_request(mock_http: MockTesla) -> None:
    from .helpers import Answer

    client = connected(mock_http)

    async def slow() -> Answer:
        await asyncio.sleep(0.01)
        return Answer(body=json.dumps({"response": {"time_series": SERIES}}).encode())

    mock_http.get(CAL, callback=slow)
    results = await asyncio.gather(*(client.get_history("energy") for _ in range(3)))
    assert results[0] == results[1] == results[2]
    assert len(mock_http.requests[("GET", CAL)]) == 1


async def test_cache_is_bounded(mock_http: MockTesla, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(site_module.time, "monotonic", lambda: clock[0])
    client = connected(mock_http)
    mock_http.get(CAL, payload={"response": {"time_series": []}}, repeat=True)
    zones = [f"Zone/{i}" for i in range(33)]
    for zone in zones:
        clock[0] += 1
        await client.get_history("energy", time_zone=zone)
    names = [n for n in client._cache if n.startswith("history:")]
    assert len(names) == site_module.HISTORY_CACHE_ENTRIES == 32
    assert all(zone in "".join(names) for zone in zones[1:])
    assert not any(n.endswith("time_zone=Zone/0") for n in names)
    assert len([n for n in client._locks if n.startswith("history:")]) == 32
    # the newest is still cached, the oldest was dropped
    before = len(mock_http.requests[("GET", CAL)])
    await client.get_history("energy", time_zone="Zone/32")
    assert len(mock_http.requests[("GET", CAL)]) == before
    clock[0] += 1
    await client.get_history("energy", time_zone="Zone/0")
    assert len(mock_http.requests[("GET", CAL)]) == before + 1


async def test_site_recovery_for_history(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.get(CAL, status=404)
    moved = {**BATTERY, "energy_site_id": OTHER_SITE_ID}
    mock_http.get(PRODUCTS, payload=products(OTHER_BATTERY, moved))
    mock_http.get(site_url("calendar_history", OTHER_SITE_ID), payload={"response": {"time_series": SERIES}})
    result = await client.get_history("energy")
    assert result.series == tuple(SERIES)
    assert client.site_id == OTHER_SITE_ID
    assert mock_http.sent("GET", site_url("calendar_history", OTHER_SITE_ID))["params"]["kind"] == "energy"


@pytest.mark.parametrize(
    ("status", "error"),
    [(429, CloudBusyError), (503, CloudBusyError), (403, CloudTokenRejectedError), (500, CloudError)],
)
async def test_error_statuses(mock_http: MockTesla, status: int, error: type[CloudError]) -> None:
    client = connected(mock_http)
    mock_http.get(TEL, status=status)
    with pytest.raises(error) as info:
        await client.get_charge_sessions(START, END)
    assert info.value.status == status
    # a failed read is not cached
    answer(mock_http, [], TEL, "charge_history")
    assert (await client.get_charge_sessions(START, END)).series == ()

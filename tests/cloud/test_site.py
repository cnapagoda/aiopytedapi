"""The energy-site client: site selection, cached reads, settings writes and
recovery from a site Tesla no longer lists."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest

from aiopytedapi.cloud import (
    CloudCommandError,
    CloudError,
    CloudResponseError,
    CloudSiteNotFoundError,
    EnergySite,
    EnergySiteClient,
)
from aiopytedapi.cloud import site as site_module

from .helpers import (
    BATTERY,
    DIN,
    OTHER_BATTERY,
    OTHER_SITE_ID,
    PRODUCTS,
    SITE_ID,
    SOLAR,
    VEHICLE,
    Answer,
    MockTesla,
    command_ok,
    make_api,
    products,
    site_url,
)

SITE_INFO = site_url("site_info")
LIVE = site_url("live_status")
TARIFF = site_url("tariff_rate")

INFO: dict[str, Any] = {
    "id": DIN,
    "default_real_mode": "self_consumption",
    "backup_reserve_percent": 20,
    "components": {
        "disallow_charge_from_grid_with_solar_installed": True,
        "customer_preferred_export_rule": "pv_only",
    },
    "user_settings": {"storm_mode_enabled": False},
}


def connected(mock_http: MockTesla, *entries: dict[str, Any], **kwargs: Any) -> EnergySiteClient:
    """A client whose first request will list these products (BATTERY by default)."""
    mock_http.get(PRODUCTS, payload=products(*(entries or (BATTERY,))))
    return EnergySiteClient(make_api(mock_http), **kwargs)


def site_info(mock_http: MockTesla, info: dict[str, Any] | None = None, site_id: int = SITE_ID) -> None:
    mock_http.get(site_url("site_info", site_id), payload={"response": INFO if info is None else info})


# ── Site selection ──────────────────────────────────────────────────


async def test_connect_picks_first_battery(mock_http: MockTesla) -> None:
    client = connected(mock_http, VEHICLE, SOLAR, BATTERY, OTHER_BATTERY)
    assert client.site is None
    assert client.site_id is None
    site = await client.connect()
    assert site.site_id == SITE_ID
    assert client.site == site
    assert client.site_id == SITE_ID
    assert client.api is not None


async def test_connect_solar_only(mock_http: MockTesla) -> None:
    site = await connected(mock_http, VEHICLE, SOLAR).connect()
    assert site.site_id == 555


async def test_connect_pinned(mock_http: MockTesla) -> None:
    client = connected(mock_http, BATTERY, OTHER_BATTERY, site_id=OTHER_SITE_ID)
    assert client.site_id == OTHER_SITE_ID
    assert (await client.connect()).din == OTHER_BATTERY["gateway_id"]


async def test_connect_pinned_missing(mock_http: MockTesla) -> None:
    with pytest.raises(CloudSiteNotFoundError) as info:
        await connected(mock_http, BATTERY, site_id=999).connect()
    assert "999" not in str(info.value)


async def test_connect_no_site(mock_http: MockTesla) -> None:
    with pytest.raises(CloudSiteNotFoundError):
        await connected(mock_http, VEHICLE, {"resource_type": "battery"}).connect()


async def test_change_site(mock_http: MockTesla) -> None:
    client = connected(mock_http, BATTERY, OTHER_BATTERY)
    site_info(mock_http)
    await client.get_site_info()
    mock_http.get(PRODUCTS, payload=products(BATTERY, OTHER_BATTERY))
    assert (await client.change_site(OTHER_SITE_ID)).site_id == OTHER_SITE_ID
    site_info(mock_http, site_id=OTHER_SITE_ID)
    await client.get_site_info()  # not the other site's cached answer
    assert len(mock_http.requests[("GET", site_url("site_info", OTHER_SITE_ID))]) == 1
    mock_http.get(PRODUCTS, payload=products(BATTERY))
    with pytest.raises(CloudSiteNotFoundError):
        await client.change_site(42)


# ── Reads ───────────────────────────────────────────────────────────


async def test_site_info_is_cached(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    site_info(mock_http)
    assert await client.get_site_info() == INFO  # connects on first use
    assert await client.get_site_info() == INFO
    assert mock_http.sent("GET", SITE_INFO)["params"] == {"language": "en"}
    assert len(mock_http.requests[("GET", SITE_INFO)]) == 1
    site_info(mock_http, {"default_real_mode": "backup"})
    assert await client.get_mode(force=True) == "backup"
    assert len(mock_http.requests[("GET", SITE_INFO)]) == 2


async def test_cache_expires(mock_http: MockTesla, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(site_module.time, "monotonic", lambda: clock[0])
    client = connected(mock_http)
    site_info(mock_http)
    await client.get_site_info()
    clock[0] += 58
    await client.get_site_info()
    clock[0] += 2
    site_info(mock_http)
    await client.get_site_info()
    assert len(mock_http.requests[("GET", SITE_INFO)]) == 2


async def test_concurrent_reads_share_one_request(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    await client.connect()

    async def slow() -> Answer:
        await asyncio.sleep(0.01)
        return Answer(body=json.dumps({"response": INFO}).encode())

    mock_http.get(SITE_INFO, callback=slow)
    first, second = await asyncio.gather(client.get_site_info(), client.get_site_info())
    assert first == second == INFO
    assert len(mock_http.requests[("GET", SITE_INFO)]) == 1


async def test_site_info_without_response(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.get(SITE_INFO, payload={"response": None})
    with pytest.raises(CloudResponseError):
        await client.get_site_info()


async def test_live_status_counter(mock_http: MockTesla) -> None:
    client = connected(mock_http, cache_seconds=0)
    live = {"solar_power": 1000, "percentage_charged": 80.5}
    mock_http.get(LIVE, payload={"response": live}, repeat=True)
    assert await client.get_live_status() == live
    assert mock_http.sent("GET", LIVE, 0)["params"] == {"counter": "1", "language": "en"}
    await client.get_live_status()
    assert mock_http.sent("GET", LIVE, 1)["params"]["counter"] == "2"
    client._counter = 63
    await client.get_live_status()
    assert mock_http.sent("GET", LIVE, 2)["params"]["counter"] == "64"
    await client.get_live_status()
    assert mock_http.sent("GET", LIVE, 3)["params"]["counter"] == "1"


async def test_live_status_without_response(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.get(LIVE, payload=[1])
    with pytest.raises(CloudResponseError):
        await client.get_live_status()


async def test_tariff(mock_http: MockTesla) -> None:
    client = connected(mock_http, cache_seconds=0)
    mock_http.get(TARIFF, payload={"response": {"code": "TOU", "seasons": {}}})
    assert await client.get_tariff() == {"code": "TOU", "seasons": {}}
    mock_http.get(TARIFF, payload={"response": '{"code": "EMBEDDED"}'})
    assert await client.get_tariff() == {"code": "EMBEDDED"}
    mock_http.get(TARIFF, payload={"code": "BARE"})
    assert await client.get_tariff(force=True) == {"code": "BARE"}
    mock_http.get(TARIFF, payload={"response": " not json "})
    with pytest.raises(CloudResponseError):
        await client.get_tariff()


async def test_settings_reads(mock_http: MockTesla) -> None:
    client = connected(mock_http, site_info_seconds=0)
    site_info(mock_http)
    assert await client.get_mode() == "self_consumption"
    site_info(mock_http)
    assert await client.get_reserve() == 20.0
    site_info(mock_http)
    assert await client.get_grid_charging() is False
    site_info(mock_http)
    assert await client.get_grid_export() == "pv_only"


async def test_settings_reads_defaults(mock_http: MockTesla) -> None:
    client = connected(mock_http, site_info_seconds=0)
    bare = {"backup_reserve_percent": True, "components": "junk", "default_real_mode": ""}
    for _ in range(4):
        site_info(mock_http, bare)
    assert await client.get_mode() is None
    assert await client.get_reserve() is None
    assert await client.get_grid_charging() is True
    assert await client.get_grid_export() == "battery_ok"
    site_info(mock_http, {"components": {"non_export_configured": True, "customer_preferred_export_rule": "pv_only"}})
    assert await client.get_grid_export() == "never"
    site_info(mock_http, {"backup_reserve_percent": float("nan")})
    assert await client.get_reserve() is None


# ── Writes ──────────────────────────────────────────────────────────


async def test_set_reserve(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    site_info(mock_http)
    await client.get_site_info()
    mock_http.post(site_url("backup"), payload=command_ok())
    assert await client.set_reserve(35.7) == {"code": 201, "message": "Updated"}
    assert mock_http.sent("POST", site_url("backup"))["json"] == {"backup_reserve_percent": 35}
    site_info(mock_http)
    await client.get_site_info()  # the write dropped the cached read
    assert len(mock_http.requests[("GET", SITE_INFO)]) == 2


@pytest.mark.parametrize("value", [-1, 101, True, float("nan"), "20"])
async def test_set_reserve_invalid(mock_http: MockTesla, value: Any) -> None:
    client = EnergySiteClient(make_api(mock_http))
    with pytest.raises(ValueError, match="between 0 and 100"):
        await client.set_reserve(value)
    with pytest.raises(ValueError, match="between 0 and 100"):
        await client.set_operation(reserve=value)


@pytest.mark.parametrize(
    "answer",
    [
        {"response": {"code": 400, "message": "nope"}},
        {"response": {"message": "no code"}},
        {"response": None},
        {"error": "site is offline"},
    ],
)
async def test_command_not_accepted(mock_http: MockTesla, answer: dict[str, Any]) -> None:
    client = connected(mock_http)
    mock_http.post(site_url("operation"), payload=answer)
    with pytest.raises(CloudCommandError) as info:
        await client.set_mode("backup")
    assert info.value.response is not None


async def test_set_mode(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.post(site_url("operation"), payload={"response": {"Code": 200, "Message": "Updated"}})
    assert await client.set_mode("autonomous") == {"Code": 200, "Message": "Updated"}
    assert mock_http.sent("POST", site_url("operation"))["json"] == {"default_real_mode": "autonomous"}
    with pytest.raises(ValueError, match="non-empty"):
        await client.set_mode("")


async def test_set_operation(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    order: list[str] = []

    def answer(name: str) -> Any:
        async def respond() -> Answer:
            order.append(name)
            return Answer(body=b'{"response": {"code": 201, "message": "Updated"}}')

        return respond

    mock_http.post(site_url("backup"), callback=answer("backup"))
    mock_http.post(site_url("operation"), callback=answer("operation"))
    result = await client.set_operation(mode="backup", reserve=100)
    assert order == ["backup", "operation"]
    assert set(result) == {"backup", "operation"}
    mock_http.post(site_url("operation"), payload=command_ok())
    assert set(await client.set_operation(mode="self_consumption")) == {"operation"}
    mock_http.post(site_url("backup"), payload=command_ok())
    assert set(await client.set_operation(reserve=0)) == {"backup"}
    with pytest.raises(ValueError, match="mode and/or"):
        await client.set_operation()


@pytest.mark.parametrize(("enabled", "disallow"), [(True, False), (False, True), ("on", False), ("no", True)])
async def test_set_grid_charging(mock_http: MockTesla, enabled: Any, disallow: bool) -> None:
    client = connected(mock_http)
    mock_http.post(site_url("grid_import_export"), body=b"")
    assert await client.set_grid_charging(enabled) == {}
    assert mock_http.sent("POST", site_url("grid_import_export"))["json"] == {
        "disallow_charge_from_grid_with_solar_installed": disallow
    }


async def test_set_grid_charging_invalid(mock_http: MockTesla) -> None:
    with pytest.raises(ValueError, match="True or False"):
        await EnergySiteClient(make_api(mock_http)).set_grid_charging(1)  # type: ignore[arg-type]


async def test_set_grid_export(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.post(site_url("grid_import_export"), payload={"response": {}})
    assert await client.set_grid_export("never") == {}
    assert mock_http.sent("POST", site_url("grid_import_export"))["json"] == {"customer_preferred_export_rule": "never"}
    with pytest.raises(ValueError, match="battery_ok, pv_only, never"):
        await client.set_grid_export("always")


async def test_set_storm_watch(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.post(site_url("storm_mode"), payload=command_ok())
    assert await client.set_storm_watch(1)  # type: ignore[arg-type]
    assert mock_http.sent("POST", site_url("storm_mode"))["json"] == {"enabled": True}
    mock_http.post(site_url("storm_mode"), payload={"response": True})
    assert await client.set_storm_watch(False) == {"result": True}
    mock_http.post(site_url("storm_mode"), payload={"response": {"code": 500, "message": "failed"}})
    with pytest.raises(CloudCommandError, match="code 500"):
        await client.set_storm_watch(True)
    mock_http.post(site_url("storm_mode"), payload={"error": "bad", "response": None})
    with pytest.raises(CloudCommandError):
        await client.set_storm_watch(True)


async def test_set_off_grid_reserve(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    url = site_url("off_grid_vehicle_charging_reserve")
    mock_http.post(url, payload=command_ok())
    await client.set_off_grid_reserve(65.4)  # type: ignore[arg-type]
    assert mock_http.sent("POST", url)["json"] == {"off_grid_vehicle_charging_reserve_percent": 65}
    with pytest.raises(ValueError, match="number"):
        await client.set_off_grid_reserve("x")  # type: ignore[arg-type]


async def test_set_tariff(mock_http: MockTesla) -> None:
    client = connected(mock_http, cache_seconds=60)
    mock_http.get(TARIFF, payload={"response": {"code": "OLD"}})
    await client.get_tariff()
    settings = {"tariff_content_v2": {"name": "New"}}
    mock_http.post(site_url("time_of_use_settings"), payload={"response": '{"Message": "Updated", "Code": 201}'})
    assert await client.set_tariff(settings) == {"Message": "Updated", "Code": 201}
    assert mock_http.sent("POST", site_url("time_of_use_settings"))["json"] == {"tou_settings": settings}
    mock_http.get(TARIFF, payload={"response": {"code": "NEW"}})
    assert await client.get_tariff() == {"code": "NEW"}
    mock_http.post(site_url("time_of_use_settings"), payload={"response": "Updated"})
    assert await client.set_tariff(settings) == {"result": "Updated"}
    with pytest.raises(TypeError):
        await client.set_tariff([("a", 1)])  # type: ignore[arg-type]


async def test_failed_write_still_drops_cache(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    site_info(mock_http)
    await client.get_site_info()
    mock_http.post(site_url("storm_mode"), status=500)
    with pytest.raises(CloudError):
        await client.set_storm_watch(True)
    site_info(mock_http)
    await client.get_site_info()
    assert len(mock_http.requests[("GET", SITE_INFO)]) == 2


async def test_invalidate_cache(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    site_info(mock_http)
    mock_http.get(LIVE, payload={"response": {}})
    await client.get_site_info()
    await client.get_live_status()
    client.invalidate_cache("live_status", "unknown")
    assert set(client._cache) == {"site_info"}
    client.invalidate_cache()
    assert not client._cache


# ── A site Tesla no longer lists ────────────────────────────────────

MOVED = {**BATTERY, "energy_site_id": OTHER_SITE_ID}


async def test_recovers_to_same_gateway(mock_http: MockTesla) -> None:
    changed: list[EnergySite] = []
    client = connected(mock_http, on_site_change=changed.append)
    mock_http.get(SITE_INFO, status=404)
    mock_http.get(PRODUCTS, payload=products(OTHER_BATTERY, MOVED))
    site_info(mock_http, site_id=OTHER_SITE_ID)
    assert await client.get_site_info() == INFO
    assert client.site_id == OTHER_SITE_ID
    assert [site.site_id for site in changed] == [OTHER_SITE_ID]


async def test_recovers_by_unique_name(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    renamed = {**BATTERY, "energy_site_id": OTHER_SITE_ID, "gateway_id": "NEW"}
    mock_http.get(SITE_INFO, status=404)
    mock_http.get(PRODUCTS, payload=products(OTHER_BATTERY, renamed))
    site_info(mock_http, site_id=OTHER_SITE_ID)
    await client.get_site_info()
    assert client.site is not None and client.site.din == "NEW"


async def test_recovers_to_only_site(mock_http: MockTesla) -> None:
    client = connected(mock_http, {**BATTERY, "gateway_id": None, "site_name": None})
    mock_http.post(site_url("storm_mode"), status=404)
    mock_http.get(PRODUCTS, payload=products(OTHER_BATTERY))
    mock_http.post(site_url("storm_mode", OTHER_SITE_ID), payload=command_ok())
    await client.set_storm_watch(True)
    assert client.site_id == OTHER_SITE_ID


@pytest.mark.parametrize(
    "listing",
    [
        {"payload": products(BATTERY)},  # still listed: the 404 was about the endpoint
        {"payload": products()},
        {"status": 500},
        {"payload": products({**OTHER_BATTERY, "site_name": "Home"}, {**SOLAR, "site_name": "Home"})},
    ],
)
async def test_no_recovery(mock_http: MockTesla, listing: dict[str, Any]) -> None:
    client = connected(mock_http)
    mock_http.get(SITE_INFO, status=404)
    mock_http.get(PRODUCTS, **listing)
    with pytest.raises(CloudError) as info:
        await client.get_site_info()
    assert info.value.status == 404
    assert client.site_id == SITE_ID


async def test_recovery_cooldown(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.get(SITE_INFO, status=404)
    mock_http.get(PRODUCTS, payload=products(BATTERY))
    with pytest.raises(CloudError):
        await client.get_site_info()
    mock_http.get(SITE_INFO, status=404)  # within the cooldown: no new site list
    with pytest.raises(CloudError):
        await client.get_site_info()
    assert len(mock_http.requests[("GET", PRODUCTS)]) == 2


async def test_recovery_already_running(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    await client.connect()
    mock_http.get(SITE_INFO, status=404)
    async with client._recovery_lock:
        with pytest.raises(CloudError):
            await client.get_site_info()


async def test_site_changed_meanwhile(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    await client.connect()
    client._recovery_at = time.monotonic()  # no recovery of its own

    async def moved() -> Answer:
        client._select(EnergySite(OTHER_SITE_ID, "X", None, "battery"))
        return Answer(status=404)

    mock_http.get(SITE_INFO, callback=moved)
    site_info(mock_http, site_id=OTHER_SITE_ID)
    assert await client.get_site_info() == INFO


async def test_other_errors_are_not_recovered(mock_http: MockTesla) -> None:
    client = connected(mock_http)
    mock_http.get(SITE_INFO, status=500)
    with pytest.raises(CloudError):
        await client.get_site_info()
    assert len(mock_http.requests[("GET", PRODUCTS)]) == 1

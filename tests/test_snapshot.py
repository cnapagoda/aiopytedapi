"""SiteSnapshot, Capabilities and Powerwall.snapshot() / capabilities() /
diagnostics() (aiopytedapi.snapshot, aiopytedapi.diagnostics)."""

from __future__ import annotations

import copy
import json
from typing import Any

from aiopytedapi import (
    Capabilities,
    EnergyCounters,
    Feature,
    GatewayConnectionError,
    GridState,
    Powerwall,
    RsaKey,
    SiteSnapshot,
)
from aiopytedapi.diagnostics import REDACTED, is_sensitive_key, redact
from aiopytedapi.snapshot import SIGNED_FEATURES

from .fakes import FakeSession
from .test_powerwall import CONFIG, EXPECTED, STATUS, StubClient, StubNative, make, pw3_client
from .vitals_sites import pw3_config

COUNTERS = {
    "site": {"energy_imported": 11.0, "energy_exported": 12.0},
    "solar": {"energy_imported": 0, "energy_exported": 13.0},
    "battery": {"energy_imported": 14.0, "energy_exported": 15.0},
    "load": {"energy_imported": 16.0, "energy_exported": 0},
}

# ── SiteSnapshot ─────────────────────────────────────────────────────


async def test_snapshot_matches_the_pypowerwall_answers(mock_http: FakeSession, key: RsaKey) -> None:
    pw = make(mock_http, key, StubClient(CONFIG, STATUS))
    snapshot = await pw.snapshot()
    aggregates = EXPECTED["/api/meters/aggregates"]
    assert snapshot.grid_power == aggregates["site"]["instant_power"]
    assert snapshot.solar_power == aggregates["solar"]["instant_power"]
    assert snapshot.battery_power == aggregates["battery"]["instant_power"]
    assert snapshot.home_power == aggregates["load"]["instant_power"]
    assert snapshot.battery_level == EXPECTED["/api/system_status/soe"]["percentage"]
    assert snapshot.battery_level_app == await pw.level(scale=True)
    assert (snapshot.energy_remaining, snapshot.energy_capacity) == (24094.0, 52971.0)
    assert snapshot.hours_remaining == await pw.get_time_remaining()
    assert (snapshot.grid_state, snapshot.grid_status) == (GridState.ON_GRID, "SystemGridConnected")
    assert snapshot.reserve == await pw.get_reserve() == 20.0
    assert (snapshot.mode, snapshot.grid_charging, snapshot.grid_export) == ("self_consumption", True, "pv_only")
    assert snapshot.alerts == tuple(await pw.alerts())
    assert snapshot.alerts and "SystemConnectedToGrid" in snapshot.alerts
    assert snapshot.firmware == "26.34.0 7d702867"
    assert snapshot.energy is None


async def test_snapshot_without_alerts_skips_the_vitals(mock_http: FakeSession, key: RsaKey) -> None:
    client = StubClient(CONFIG, STATUS)
    pw = make(mock_http, key, client)
    snapshot = await pw.snapshot(alerts=False)
    assert snapshot.alerts is None
    assert client.calls["device_controller"] == 0
    assert (await pw.snapshot()).alerts is not None
    assert client.calls["device_controller"] == 1


async def test_snapshot_energy_counters(mock_http: FakeSession, key: RsaKey) -> None:
    pw = make(mock_http, key, StubClient(CONFIG, STATUS), native=StubNative({"/api/meters/aggregates": COUNTERS}))
    energy = (await pw.snapshot(alerts=False)).energy
    assert energy == EnergyCounters(
        grid_imported=11.0,
        grid_exported=12.0,
        solar_generated=13.0,
        battery_charged=14.0,
        battery_discharged=15.0,
        home_consumed=16.0,
    )


def test_snapshot_of_nothing_is_none_not_zero() -> None:
    snapshot = SiteSnapshot.from_payloads(None, None, None)
    assert snapshot.grid_state is GridState.UNKNOWN
    assert snapshot.alerts is None
    values = snapshot.to_dict()
    assert values.pop("grid_state") == "unknown"
    assert set(values.values()) == {None}


def test_snapshot_grid_states_and_missing_power() -> None:
    def status(alerts: Any, connection: Any) -> Any:
        data = copy.deepcopy(STATUS)
        data["control"]["alerts"]["active"] = alerts
        data["esCan"]["bus"]["ISLANDER"]["ISLAND_GridConnection"]["ISLAND_GridConnected"] = connection
        return data

    def grid(alerts: Any, connection: Any) -> Any:
        snapshot = SiteSnapshot.from_payloads(status(alerts, connection), CONFIG, None)
        return snapshot.grid_state, snapshot.grid_status

    assert grid(["SystemConnectedToGrid"], None) == (GridState.ON_GRID, "SystemGridConnected")
    assert grid([], "ISLAND_GridConnected_Connected") == (GridState.ON_GRID, "SystemGridConnected")
    assert grid([], "ISLAND_GridConnected_Disconnected") == (GridState.OFF_GRID, "SystemIslandedActive")
    assert grid([], None) == (GridState.UNKNOWN, None)
    partial = {"site": {"instant_power": "?"}, "solar": {}, "load": {"instant_power": 5}}
    snapshot = SiteSnapshot.from_payloads(STATUS, CONFIG, partial)
    assert (snapshot.grid_power, snapshot.solar_power, snapshot.battery_power, snapshot.home_power) == (
        None,
        None,
        None,
        5.0,
    )


def test_snapshot_to_dict_is_json_ready() -> None:
    snapshot = SiteSnapshot.from_payloads(
        STATUS, CONFIG, EXPECTED["/api/meters/aggregates"], alerts=["B", "A", {"x": "y"}], native_aggregates=COUNTERS
    )
    data = json.loads(json.dumps(snapshot.to_dict()))
    assert data["alerts"] == ["A", "B"]
    assert data["grid_state"] == "on_grid"
    assert data["energy"]["solar_generated"] == 13.0
    assert data["grid_power"] == snapshot.grid_power


# ── Capabilities ─────────────────────────────────────────────────────


async def test_capabilities_signed_powerwall2(mock_http: FakeSession, key: RsaKey) -> None:
    pw = make(mock_http, key, StubClient(CONFIG, STATUS))
    caps = await pw.capabilities()
    assert (caps.connection, caps.can_control, caps.powerwall3, caps.battery_count) == ("signed", True, False, 4)
    assert caps.features == SIGNED_FEATURES
    assert caps.supports(Feature.BATTERY_DISPATCH)
    assert not caps.supports(Feature.NETWORK_STATUS)  # a Powerwall 2 answers it over the Wi-Fi only
    assert not caps.supports(Feature.LIFETIME_COUNTERS)


async def test_capabilities_gateway_wifi_is_read_only(mock_http: FakeSession) -> None:
    pw = Powerwall(mock_http, gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
    pw.client = StubClient(CONFIG, STATUS)  # type: ignore[assignment]
    pw._native = StubNative({"/api/meters/aggregates": COUNTERS})  # type: ignore[assignment]
    caps = await pw.capabilities()
    assert (caps.connection, caps.can_control) == ("gateway_wifi", False)
    assert caps.features == {Feature.NETWORK_STATUS, Feature.LIFETIME_COUNTERS}
    assert caps.to_dict() == {
        "connection": "gateway_wifi",
        "can_control": False,
        "powerwall3": False,
        "battery_count": 4,
        "features": ["lifetime_counters", "network_status"],
    }


async def test_capabilities_powerwall3_followers_and_failover(mock_http: FakeSession, key: RsaKey) -> None:
    alone = await make(mock_http, key, pw3_client()).capabilities()
    assert alone.powerwall3 and alone.supports(Feature.NETWORK_STATUS)
    assert not alone.supports(Feature.FOLLOWER_READINGS)  # no Gateway Wi-Fi to read them over
    assert not alone.supports(Feature.WIFI_FAILOVER)
    pw = Powerwall(
        mock_http,  # type: ignore[arg-type]
        "192.0.2.10",
        key=key,
        gw_pwd="ABCDEFGHIJ",
        wifi_host="192.168.91.1",
        wifi_v1r_fallback=True,
    )
    transport = pw.client.transport
    pw.client = pw3_client()  # type: ignore[assignment]
    pw.client.transport = transport
    pw._native = StubNative({})  # type: ignore[assignment]
    caps = await pw.capabilities()
    assert caps.supports(Feature.FOLLOWER_READINGS) and caps.supports(Feature.WIFI_FAILOVER)


def test_capabilities_build_from_odd_configs() -> None:
    assert Capabilities.build(None, signed=False).battery_count == 0
    single = {"battery_blocks": [{"type": "Powerwall3"}, "junk"]}
    caps = Capabilities.build(single, signed=True, follower_readings=True)
    assert caps.battery_count == 1 and not caps.supports(Feature.FOLLOWER_READINGS)
    assert Capabilities.build(pw3_config(), signed=False, follower_readings=True).supports(Feature.FOLLOWER_READINGS)
    assert not Capabilities.build(CONFIG, signed=False, wifi_failover=True).supports(Feature.WIFI_FAILOVER)


# ── redact ───────────────────────────────────────────────────────────


def test_sensitive_keys() -> None:
    for name in (
        "vin",
        "din",
        "serialNumber",
        "device_serial",
        "packageSerialNumber",
        "gw_pwd",
        "site_name",
        "customer_id",
    ):
        assert is_sensitive_key(name), name
    for name in ("sessionId", "longFormDeviceID", "wifi_ssid", "MACAddress", "ip_address", "access_token"):
        assert is_sensitive_key(name), name
    for name in ("company", "installerCompany", "phone", "phone_number"):  # an installer's details
        assert is_sensitive_key(name), name
    for name in ("readings", "grounding", "nominalEnergyRemainingWh", "instant_power", "version", 5, None):
        assert not is_sensitive_key(name), name


def test_redact_keeps_devices_apart_and_the_input_unchanged() -> None:
    data: Any = {
        "vin": "1118431-00-L--GATEWAY1",
        "blocks": [{"din": "1092170-05-J#PACKAGE1"}, {"din": "1092170-05-J#PACKAGE2"}],
        "TEPOD--1092170-05-J--PACKAGE1": {"alerts": ["x"], "note": "seen PACKAGE1 and GATEWAY1"},
        "NEURIO--METER_A": {"power": 5},
        "TESLA--None": {},
        ("tuple", "key"): ("PACKAGE2", 1),
        7: "seven",
    }
    before = copy.deepcopy(data)
    masked = redact(data)
    assert data == before
    text = repr(masked)
    for secret in ("GATEWAY1", "PACKAGE1", "PACKAGE2", "METER_A"):
        assert secret not in text
    one, two = masked["blocks"][0]["din"], masked["blocks"][1]["din"]
    assert one != two and one.startswith("**REDACTED-")
    pod = next(key for key in masked if isinstance(key, str) and key.startswith("TEPOD--"))
    assert pod.startswith("TEPOD--1092170-05-J--**REDACTED-")
    assert "TESLA--None" in masked and masked[7] == "seven"
    assert masked[("tuple", "key")][1] == 1


def test_redact_values_under_sensitive_keys() -> None:
    masked = redact(
        {
            "serial": 12345,
            "password": "pw",
            "token": {"access": "abcdefgh", "expires": 60, "ok": True, "none": None},
            "mac": ["aa:bb:cc:dd:ee:ff", ""],
            "site_name": "",
            "email": None,
            "note": "pw is short, so it is not searched for; abcdefgh is",
        },
        secrets=["Extra-Secret", 5],  # type: ignore[list-item]
    )
    assert masked["serial"] == REDACTED
    assert masked["password"].startswith("**REDACTED-")
    assert masked["token"] == {"access": masked["token"]["access"], "expires": REDACTED, "ok": True, "none": None}
    assert masked["mac"][0].startswith("**REDACTED-") and masked["mac"][1] == ""
    assert (masked["site_name"], masked["email"]) == ("", None)
    assert masked["note"].startswith("pw is short") and "abcdefgh" not in masked["note"]
    assert redact("has Extra-Secret inside", secrets=["Extra-Secret"]) == "has **REDACTED-1** inside"


# ── Powerwall.diagnostics() ──────────────────────────────────────────


async def test_diagnostics_masks_the_site(mock_http: FakeSession, key: RsaKey) -> None:
    pw = make(mock_http, key, StubClient(CONFIG, STATUS))
    await pw.connect()
    report = await pw.diagnostics()
    assert set(report) == {
        "library",
        "connection",
        "lan_failed",
        "capabilities",
        "snapshot",
        "firmware",
        "config",
        "status",
        "errors",
    }
    assert report["errors"] == {}
    assert report["connection"] == "v1r"
    assert report["snapshot"]["grid_state"] == "on_grid"
    assert report["config"]["site_info"]["backup_reserve_percent"] == 24
    text = json.dumps(report)
    for secret in ("GATEWAY_SERIAL", "PACKAGE_SERIAL", "NEURIO_SERIAL", "Test Site", "ENERGY_SITE_ID"):
        assert secret not in text


async def test_diagnostics_lists_what_could_not_be_read(mock_http: FakeSession, key: RsaKey) -> None:
    client = StubClient(CONFIG, STATUS)
    client.errors["status"] = GatewayConnectionError("no answer")
    report = await make(mock_http, key, client).diagnostics()
    assert report["errors"] == {
        "snapshot": "GatewayConnectionError: no answer",
        "status": "GatewayConnectionError: no answer",
    }
    assert "config" in report and "capabilities" in report and "snapshot" not in report

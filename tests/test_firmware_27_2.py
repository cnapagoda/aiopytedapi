"""Firmware 27.2.0 answers with ``esCan.bus: null``: the Powerwall 2 packages,
the gateway's sync board and the grid connection then come from the MSA
components (pypowerwall #493)."""

from __future__ import annotations

import copy
from typing import Any, Dict

import pytest

from aiopytedapi.keys import RsaKey
from aiopytedapi.local_api import extract_grid_status
from aiopytedapi.powerwall import Powerwall
from aiopytedapi.readings import alerts, grid_status
from aiopytedapi.snapshot import SiteSnapshot
from aiopytedapi.vitals import build_vitals, escan_bus_missing, msa_grid_connected, sync_uptime_ms

from .fakes import FakeSession
from .test_powerwall import CONFIG, STATUS, StubClient, make
from .vitals_sites import GATEWAY_VIN, PW2_DEVICE_CONTROLLER, PW2_PART, sig

CONNECTED = "ISLAND_GridConnected_Connected"
ISLAND = "ISLAND_GridConnected_Island"


def without_bus(payload: Dict[str, Any], grid: str | None = CONNECTED) -> Dict[str, Any]:
    """``payload`` as 27.2.0 sends it: no ``esCan.bus``; ``grid`` is put on
    the gateway's MSA component as ``ISLAND_GridConnected``."""
    data = copy.deepcopy(payload)
    data["esCan"]["bus"] = None
    if grid is not None:
        gateway = next(
            c for c in data["components"]["msa"] if c["serialNumber"] == "GATEWAY_SERIAL" and c.get("signals")
        )
        gateway["signals"].append(sig("ISLAND_GridConnected", text=grid))
    return data


def with_boolean_grid(payload: Dict[str, Any], connected: bool) -> Dict[str, Any]:
    """``payload`` without the bus, the grid connection as 27.2.0 sends it: a boolean."""
    data = without_bus(payload, grid=None)
    gateway = next(c for c in data["components"]["msa"] if c["serialNumber"] == "GATEWAY_SERIAL" and c.get("signals"))
    gateway["signals"].append(sig("ISLAND_GridConnected", boolean=connected))
    return data


def off_grid_status(payload: Dict[str, Any]) -> Dict[str, Any]:
    data = without_bus(payload, grid=None)
    data["control"]["alerts"]["active"] = [
        a for a in data["control"]["alerts"]["active"] if a != "SystemConnectedToGrid"
    ]
    return data


def vitals_of(device_controller: Any) -> Dict[str, Any]:
    result = build_vitals(device_controller, {"vin": GATEWAY_VIN})
    assert result is not None
    return result


@pytest.mark.parametrize(
    ("payload", "missing"),
    [
        ({"esCan": {"bus": None}}, True),
        ({"esCan": {}}, True),
        ({"esCan": {"bus": {}}}, False),
        ({"esCan": None}, False),
        ({}, False),
        (None, False),
        ("junk", False),
    ],
)
def test_escan_bus_missing(payload: Any, missing: bool) -> None:
    assert escan_bus_missing(payload) is missing


def test_pw2_vitals_without_the_bus() -> None:
    normal = vitals_of(PW2_DEVICE_CONTROLLER)
    vitals = vitals_of(without_bus(PW2_DEVICE_CONTROLLER))
    for family in ("TETHC--", "TEPOD--", "TEPINV--", "TESYNC--"):
        assert [k for k in vitals if k.startswith(family)] == [k for k in normal if k.startswith(family)], family
    for n in range(1, 5):
        tethc = f"TETHC--{PW2_PART[n]}--PACKAGE_SERIAL_{n}"
        assert vitals[tethc]["THC_AmbientTemp"] == normal[tethc]["THC_AmbientTemp"] is not None
        assert vitals[tethc]["THC_State"] == normal[tethc]["THC_State"]
        tepinv = f"TEPINV--{PW2_PART[n]}--PACKAGE_SERIAL_{n}"
        for key in ("PINV_EnergyCharged", "PINV_LifetimeEnergyDischarged", "PINV_HeatsinkTemp"):
            assert vitals[tepinv][key] == normal[tepinv][key], (n, key)
        # Only the bus carries these
        assert vitals[tepinv]["PINV_Pout"] is None
        assert vitals[f"TEPOD--{PW2_PART[n]}--PACKAGE_SERIAL_{n}"]["POD_nom_energy_remaining"] is None
    sync = vitals["TESYNC--1118431-00-L--GATEWAY_SERIAL"]
    assert sync["SYNC_ExternallyPowered"] is False
    assert sync["ISLAND_GridConnected"] == CONNECTED
    assert sync["METER_X_CTA_I"] is None


def test_sync_uptime_without_the_bus() -> None:
    data = without_bus(PW2_DEVICE_CONTROLLER)
    data["components"]["msa"][1]["signals"].append({"name": "SYNC_Uptime", "value": 42})
    assert sync_uptime_ms(data) == 42


def test_bus_sync_board_as_one_object() -> None:
    data = {
        "esCan": {"bus": {"SYNC": {"packagePartNumber": "P", "packageSerialNumber": "S"}}},
        "components": {"msa": [{"serialNumber": "S", "signals": [{"name": "SYNC_Uptime", "value": 7}]}]},
    }
    assert sync_uptime_ms(data) == 7


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([CONNECTED], CONNECTED),
        ([ISLAND, ISLAND], ISLAND),
        ([CONNECTED, ISLAND], None),  # the components disagree
        ([None], None),
        (["ISLAND_GridConnected_Unknown"], None),
        ([], None),
        # Firmware 27.2.0 sends true / false (pypowerwall #496).
        ([True], CONNECTED),
        ([False, False], ISLAND),
        ([True, False], None),
        ([True, CONNECTED], CONNECTED),
    ],
)
def test_msa_grid_connected(values: list[Any], expected: Any) -> None:
    msa = [
        {
            "serialNumber": f"S{i}",
            "signals": [
                sig("ISLAND_GridConnected", boolean=v) if isinstance(v, bool) else sig("ISLAND_GridConnected", text=v)
            ],
        }
        for i, v in enumerate(values)
    ]
    msa.append({"serialNumber": "X", "signals": [sig("SYNC_Uptime", 1)]})
    assert msa_grid_connected({"components": {"msa": msa}}) == expected


def test_grid_status_without_the_bus() -> None:
    status = off_grid_status(STATUS)
    assert extract_grid_status(status) is None  # needs the device controller
    assert extract_grid_status(status, without_bus(STATUS, ISLAND)) == "SystemIslandedActive"
    # As 27.2.0 sends it: false while off-grid, true when connected.
    assert extract_grid_status(status, with_boolean_grid(STATUS, False)) == "SystemIslandedActive"
    assert extract_grid_status(status, with_boolean_grid(STATUS, True)) == "SystemGridConnected"
    assert extract_grid_status(status, without_bus(STATUS, CONNECTED)) == "SystemGridConnected"
    assert grid_status(status, device_controller=without_bus(STATUS, ISLAND)) == "DOWN"
    assert "SystemIslandedActive" in alerts({}, status, device_controller=without_bus(STATUS, ISLAND))
    # The alert still wins, as with the bus
    assert extract_grid_status(without_bus(STATUS, grid=None)) == "SystemGridConnected"


def test_snapshot_grid_without_the_bus() -> None:
    status = off_grid_status(STATUS)
    snapshot = SiteSnapshot.from_payloads(status, CONFIG, {}, device_controller=without_bus(STATUS, ISLAND))
    assert snapshot.grid_status == "SystemIslandedActive"
    assert snapshot.grid_state.value == "off_grid"


async def test_powerwall_reads_the_controller_only_without_the_bus(mock_http: FakeSession, key: RsaKey) -> None:
    stub = StubClient(CONFIG, off_grid_status(STATUS), device_controller=without_bus(STATUS, ISLAND))
    pw: Powerwall = make(mock_http, key, stub)
    assert await pw.grid_status() == "DOWN"
    assert await pw.poll("/api/system_status/grid_status") == {
        "grid_status": "SystemIslandedActive",
        "grid_services_active": None,
    }
    assert "SystemIslandedActive" in await pw.alerts()
    assert (await pw.snapshot(alerts=False)).grid_status == "SystemIslandedActive"
    assert stub.calls["device_controller"] >= 1

    normal = StubClient(CONFIG, STATUS)
    pw = make(mock_http, key, normal)
    assert await pw.grid_status() == "UP"
    assert await pw.poll("/api/system_status/grid_status") is not None
    assert normal.calls["device_controller"] == 0

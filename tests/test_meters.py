"""Meter config, Neurio and Tesla Remote Meter readings, and the power /
battery helpers of the status answer. Ported in part from pypowerwall's
tedapi tests (MIT, Jason A. Cox); DINs and serials are fabricated."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from aiopytedapi.meters import (
    NEURIO_METER_TYPES,
    REMOTE_METER_TYPES,
    aggregate_neurio_data,
    aggregate_remote_meter_data,
    backup_time_remaining,
    battery_level,
    current_power,
    derive_meter_config,
    has_remote_meter,
    remote_meter_readings,
)

GATEWAY_DIN = "1707000-21-M--TESTGW00000001"
METER_DIN = "1234567-00-E--TESTMETER0001"
METER_DIN_2 = "1234567-00-E--TESTMETER0002"
NEURIO = "NEURIO_SERIAL_1"


def meter(
    location: str = "solar",
    cts: Any = None,
    factor: Any = 1,
    serial: str = METER_DIN,
    meter_type: str = "trm_mb",
) -> dict[str, Any]:
    return {
        "location": location,
        "type": meter_type,
        "cts": [True, False, False, False] if cts is None else cts,
        "inverted": [False, False, False, False],
        "connection": {"device_serial": serial},
        "real_power_scale_factor": factor,
    }


def config(*meters: dict[str, Any]) -> dict[str, Any]:
    return {"vin": GATEWAY_DIN, "meters": list(meters)}


def ct(voltage: Any = 0, power: Any = 0, reactive: Any = 0, current: Any = 0, exported: Any = 0, imported: Any = 0):
    return {
        "voltageV": voltage,
        "realPowerW": power,
        "reactivePowerVAR": reactive,
        "currentA": current,
        "energyExportedWs": exported,
        "energyImportedWs": imported,
    }


def remote_status(power: Any = 1000.0, current: Any = 8.3, din: str = METER_DIN) -> dict[str, Any]:
    return {
        "teslaRemoteMeter": {
            "meters": [
                {
                    "din": din,
                    "reading": {
                        "timestamp": "2025-01-01T00:00:00-08:00",
                        "firmwareVersion": "deadbeef0001",
                        "ctReadings": [ct(121.0, power, 5.0, current, 1000, 2000), ct(), ct(), ct()],
                    },
                }
            ]
        }
    }


def neurio_status(*readings: dict[str, Any]) -> dict[str, Any]:
    return {"neurio": {"readings": list(readings)}}


def neurio_reading(serial: Any = NEURIO, cts: Any = None) -> dict[str, Any]:
    reading: dict[str, Any] = {"firmwareVersion": "1.7.2-Tesla", "timestamp": "2026-10-11T06:32:06-07:00"}
    if serial is not None:
        reading["serial"] = serial
    reading["dataRead"] = [ct(122.2, 644.1, -818.7, 9.7), ct(122.4, 739.3, -809.0, 9.3)] if cts is None else cts
    return reading


# ── derive_meter_config ──────────────────────────────────────────────


def test_default_type_is_neurio_only() -> None:
    cfg = config(meter("site", serial=NEURIO, meter_type="neurio_w2_tcp"), meter())
    assert NEURIO_METER_TYPES == ("neurio_w2_tcp",)
    assert list(derive_meter_config(cfg)) == [NEURIO]
    assert list(derive_meter_config(cfg, types=REMOTE_METER_TYPES)) == [METER_DIN]
    assert derive_meter_config(cfg)[NEURIO] == {
        "type": "neurio_w2_tcp",
        "location": ["site"] * 4,
        "cts": [True, False, False, False],
        "inverted": [False, False, False, False],
        "connection": {"device_serial": NEURIO},
        "real_power_scale_factor": 1,
    }


def test_trm_wifi_is_a_remote_meter() -> None:
    assert REMOTE_METER_TYPES == ("trm_mb", "trm_wifi")
    cfg = config(meter(meter_type="trm_wifi"))
    assert derive_meter_config(cfg, types=REMOTE_METER_TYPES)[METER_DIN]["type"] == "trm_wifi"
    assert derive_meter_config(cfg) == {}
    assert has_remote_meter(cfg) and not has_remote_meter(config(meter(meter_type="neurio_w2_tcp")))


def test_locations_of_one_meter_merge_by_ct() -> None:
    cfg = config(
        meter("site", cts=[True, False, False, False], factor=2),
        meter("solar", cts=[False, True, False, False, True]),
        meter("load", cts="junk"),
    )
    before = copy.deepcopy(cfg)
    merged = derive_meter_config(cfg, types=REMOTE_METER_TYPES)[METER_DIN]
    assert merged["cts"] == [True, True, False, False, True]
    assert merged["location"] == ["site", "solar", "site", "site", "solar"]
    assert merged["real_power_scale_factor"] == 2
    assert cfg == before  # the config's own lists aren't modified


def test_first_entry_without_cts() -> None:
    cfg = config({"type": "trm_mb", "connection": {"device_serial": METER_DIN}, "cts": None}, meter(cts=[True]))
    merged = derive_meter_config(cfg, types=REMOTE_METER_TYPES)[METER_DIN]
    assert merged["cts"] == [True, False, False, False]
    assert merged["location"] == ["solar", "", "", ""]
    assert merged["real_power_scale_factor"] == 1


@pytest.mark.parametrize(
    "cfg",
    [
        None,
        "junk",
        {"vin": GATEWAY_DIN},
        {"meters": None},
        {"meters": [None, "x", {"type": "trm_mb"}, {"type": "trm_mb", "connection": {"device_serial": ""}}]},
    ],
)
def test_no_usable_meters(cfg: Any) -> None:
    assert derive_meter_config(cfg, types=REMOTE_METER_TYPES) == {}


# ── Remote meters ────────────────────────────────────────────────────


def test_remote_ct_scaling_location_and_filtering() -> None:
    cfg = config(meter(factor=2))
    flat, hierarchy = aggregate_remote_meter_data(cfg, remote_status(500.0, 4.0), derive_meter_config(cfg, ("trm_mb",)))
    assert list(hierarchy) == [f"{METER_DIN}:0"]  # cts[1..3] disabled
    assert hierarchy[f"{METER_DIN}:0"] == {
        "Index": 0,
        "InstRealPower": 1000.0,
        "InstReactivePower": 5.0,
        "InstVoltage": 121.0,
        "InstCurrent": 4.0,
        "EnergyExportedWs": 1000,
        "EnergyImportedWs": 2000,
        "Location": "solar",
        "Timestamp": "2025-01-01T00:00:00-08:00",
    }
    assert flat == {
        f"TRM--{METER_DIN}": {
            "TRM_CT0_InstRealPower": 1000.0,
            "TRM_CT0_InstReactivePower": 5.0,
            "TRM_CT0_InstVoltage": 121.0,
            "TRM_CT0_InstCurrent": 4.0,
            "TRM_CT0_EnergyExportedWs": 1000,
            "TRM_CT0_EnergyImportedWs": 2000,
            "TRM_CT0_Location": "solar",
            "componentParentDin": GATEWAY_DIN,
            "firmwareVersion": "deadbeef0001",
            "lastCommunicationTime": "2025-01-01T00:00:00-08:00",
            "manufacturer": "TESLA",
            "meterAttributes": {"meterLocation": []},
            "serialNumber": METER_DIN,
        }
    }


@pytest.mark.parametrize("power", [None, "junk"])
def test_remote_null_real_power_is_zero(power: Any) -> None:
    cfg = config(meter(factor=3))
    _, hierarchy = aggregate_remote_meter_data(cfg, remote_status(power), derive_meter_config(cfg, ("trm_mb",)))
    assert hierarchy[f"{METER_DIN}:0"]["InstRealPower"] == 0


def test_remote_without_meter_config_includes_every_ct() -> None:
    flat, hierarchy = aggregate_remote_meter_data({"vin": GATEWAY_DIN}, remote_status(), {})
    assert len(hierarchy) == 4
    assert hierarchy[f"{METER_DIN}:0"]["Location"] is None
    assert flat[f"TRM--{METER_DIN}"]["manufacturer"] is None


@pytest.mark.parametrize(
    "status",
    [
        {},
        None,
        {"teslaRemoteMeter": {"meters": None}},
        {"teslaRemoteMeter": {"meters": [None, {"reading": {"ctReadings": []}}, {"din": ""}]}},
    ],
)
def test_remote_no_meters(status: Any) -> None:
    assert aggregate_remote_meter_data({"vin": GATEWAY_DIN}, status, {}) == ({}, {})


def test_remote_meter_without_reading() -> None:
    status = {"teslaRemoteMeter": {"meters": [{"din": METER_DIN, "reading": None}]}}
    flat, hierarchy = aggregate_remote_meter_data(None, status, {})
    assert hierarchy == {}
    assert flat[f"TRM--{METER_DIN}"]["lastCommunicationTime"] is None
    assert flat[f"TRM--{METER_DIN}"]["componentParentDin"] is None


def test_remote_multiple_meters_and_skipped_slots() -> None:
    cfg = config(meter("solar", cts=[True, False, True, False]), meter("site", serial=METER_DIN_2, factor=None))
    status = remote_status(100.0)
    status["teslaRemoteMeter"]["meters"][0]["reading"]["ctReadings"][2] = ct(119.0, 300.0, current=2.5)
    status["teslaRemoteMeter"]["meters"][0]["reading"]["ctReadings"].append("junk")
    status["teslaRemoteMeter"]["meters"].append(remote_status(200.0, din=METER_DIN_2)["teslaRemoteMeter"]["meters"][0])
    _, hierarchy = aggregate_remote_meter_data(cfg, status, derive_meter_config(cfg, REMOTE_METER_TYPES))
    assert list(hierarchy) == [f"{METER_DIN}:0", f"{METER_DIN}:2", f"{METER_DIN_2}:0"]
    assert hierarchy[f"{METER_DIN}:2"]["Index"] == 2 and hierarchy[f"{METER_DIN}:2"]["InstRealPower"] == 300.0
    assert hierarchy[f"{METER_DIN_2}:0"]["InstRealPower"] == 200.0  # no factor: 1
    assert hierarchy[f"{METER_DIN_2}:0"]["Location"] == "site"


def test_remote_meter_readings() -> None:
    cfg = config(meter())
    assert remote_meter_readings(cfg, remote_status())[f"{METER_DIN}:0"]["Location"] == "solar"
    assert remote_meter_readings(cfg, None) == {}
    assert remote_meter_readings(None, remote_status()) == {}
    assert remote_meter_readings({"vin": GATEWAY_DIN}, remote_status()) == {}
    wifi = config(meter(meter_type="trm_wifi", factor=2))
    assert remote_meter_readings(wifi, remote_status(10.0))[f"{METER_DIN}:0"]["InstRealPower"] == 20.0


# ── Neurio ───────────────────────────────────────────────────────────


def test_neurio_flat_and_hierarchy() -> None:
    cfg = config(meter("site", serial=NEURIO, meter_type="neurio_w2_tcp", factor=2))
    flat, hierarchy = aggregate_neurio_data(cfg, neurio_status(neurio_reading()), derive_meter_config(cfg))
    assert hierarchy == {
        "CT0": {
            "Index": 0,
            "InstRealPower": 1288.2,
            "InstReactivePower": -818.7,
            "InstVoltage": 122.2,
            "InstCurrent": 9.7,
            "Location": "site",
        }
    }
    assert flat == {
        f"NEURIO--{NEURIO}": {
            "NEURIO_CT0_InstRealPower": 1288.2,
            "NEURIO_CT0_InstReactivePower": -818.7,
            "NEURIO_CT0_InstVoltage": 122.2,
            "NEURIO_CT0_InstCurrent": 9.7,
            "NEURIO_CT0_Location": "site",
            "componentParentDin": GATEWAY_DIN,
            "firmwareVersion": None,
            "lastCommunicationTime": "2026-10-11T06:32:06-07:00",
            "manufacturer": "NEURIO",
            "meterAttributes": {"meterLocation": []},
            "serialNumber": NEURIO,
        }
    }


def test_neurio_without_config_or_serial() -> None:
    readings = [
        neurio_reading(serial=None, cts=[{"voltageV": 1}, {"realPowerW": None}, "junk"]),
        "junk",
        neurio_reading(cts=None),
    ]
    readings[2]["dataRead"] = None
    flat, hierarchy = aggregate_neurio_data({}, neurio_status(*readings), None)
    assert list(flat) == ["NEURIO--1000", f"NEURIO--{NEURIO}"]  # serial-less readings numbered from 1000
    assert flat["NEURIO--1000"]["NEURIO_CT0_InstRealPower"] == 0  # absent: 0, as pypowerwall
    assert flat["NEURIO--1000"]["NEURIO_CT1_InstRealPower"] is None  # explicit null
    assert flat["NEURIO--1000"]["manufacturer"] is None and flat["NEURIO--1000"]["componentParentDin"] is None
    assert list(hierarchy) == ["CT0", "CT1"]
    assert aggregate_neurio_data(None, None, None) == ({}, {})


# ── Status helpers ───────────────────────────────────────────────────

STATUS = {
    "control": {
        "meterAggregates": [
            {"location": "LOAD", "realPowerW": 1500},
            {"location": "site", "realPowerW": -20},
            {"location": None, "realPowerW": 5},
            "junk",
        ],
        "systemStatus": {"nominalEnergyRemainingWh": 15000, "nominalFullPackEnergyWh": 40000},
    }
}


def test_current_power() -> None:
    assert current_power(STATUS) == {"LOAD": 1500, "SITE": -20}
    assert current_power(STATUS, "load") == 1500
    assert current_power(STATUS, "SOLAR") is None
    assert current_power({"control": {"meterAggregates": None}}) is None
    assert current_power(None, "LOAD") is None


def test_backup_time_and_battery_level() -> None:
    assert backup_time_remaining(STATUS) == 10.0
    assert battery_level(STATUS) == 37.5
    for status in (None, {}, {"control": {"systemStatus": {"nominalEnergyRemainingWh": 0}}}):
        assert backup_time_remaining(status) is None
        assert battery_level(status) is None
    bad = copy.deepcopy(STATUS)
    bad["control"]["systemStatus"] = {"nominalEnergyRemainingWh": "1", "nominalFullPackEnergyWh": "2"}
    bad["control"]["meterAggregates"] = [{"location": "LOAD", "realPowerW": "x"}]
    assert backup_time_remaining(bad) is None
    assert battery_level(bad) is None

"""The classic /api/* JSON built from TEDAPI data (aiopytedapi.local_api).

Many cases are ported from pypowerwall v0.25.0's tests (MIT, Jason A. Cox):
tests/unit/test_tedapi_regressions.py, test_tedapi_remote_meter.py,
test_tedapi_generator_aggregates.py, test_native_energy_merge.py,
test_native_status_uptime.py, test_tedapi_site_info.py and
tests/tedapi/test_gateway_uptime.py. The fixtures under fixtures/local_api
are pypowerwall's anonymized Powerwall 2 DeviceController capture, and
pw2_expected.json is what pypowerwall 0.25.0 answers for it. Serial numbers
and DINs are made up.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from aiopytedapi import local_api as la

FIXTURES = Path(__file__).parent / "fixtures" / "local_api"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


STATUS = load("pw2_device_controller.json")
CONFIG = load("pw2_config.json")
VITALS = load("pw2_vitals.json")
NEURIO = load("pw2_neurio_meters.json")
FIRMWARE = load("pw2_firmware.json")
EXPECTED = load("pw2_expected.json")

GATEWAY_DIN = "1707000-21-M--TESTGW00000001"
REMOTE_METER_DIN = "1234567-00-E--TESTMETER0001"


# ── Against pypowerwall's own answers for a real capture ─────────────


class TestPypowerwallParity:
    def test_meters_aggregates(self) -> None:
        data = la.meters_aggregates(STATUS, CONFIG, neurio_meters=NEURIO)
        assert data == EXPECTED["/api/meters/aggregates"]
        assert data is not None
        assert list(data) == ["site", "battery", "load", "solar"]  # pypowerwall's order
        assert data["site"]["disclaimer"] == "site: voltage/current from Neurio"
        assert data["site"]["i_a_current"] == pytest.approx(9.72)

    def test_system_status(self) -> None:
        blocks = la.battery_blocks_from_vitals(VITALS, CONFIG)
        assert blocks == EXPECTED["blocks"]
        data = la.api_system_status(STATUS, CONFIG, blocks=blocks, device_controller=STATUS)
        assert data == EXPECTED["/api/system_status"]
        assert data is not None
        assert data["available_blocks"] == 4
        assert data["system_island_state"] == "SystemGridConnected"

    def test_small_endpoints(self) -> None:
        assert la.api_system_status_soe(STATUS) == EXPECTED["/api/system_status/soe"]
        assert la.api_system_status_grid_status(STATUS) == EXPECTED["/api/system_status/grid_status"]
        assert la.api_operation(CONFIG) == EXPECTED["/api/operation"]
        assert la.api_site_info(CONFIG) == EXPECTED["/api/site_info"]
        assert la.api_site_info_site_name(CONFIG) == EXPECTED["/api/site_info/site_name"]

    def test_status(self) -> None:
        # The capture has no SYNC_Uptime signal: no uptime, as pypowerwall.
        assert la.gateway_uptime(STATUS) is None
        assert la.api_status(CONFIG, FIRMWARE, uptime=la.gateway_uptime(STATUS)) == EXPECTED["/api/status"]


# ── Helpers ──────────────────────────────────────────────────────────


class TestGoDuration:
    @pytest.mark.parametrize(
        ("ms", "expected"),
        [
            (1434584192, "398h29m44.192s"),
            (459256275, "127h34m16.275s"),
            (3_600_000, "1h0m0s"),
            (3_600_500, "1h0m0.5s"),
            (61_000, "1m1s"),
            (1_500, "1.5s"),
            (999, "999ms"),
            (0, "0s"),
            (-5, "0s"),
            (1434584192.4, "398h29m44.192s"),
        ],
    )
    def test_matches_go_duration_string(self, ms: float, expected: str) -> None:
        assert la.go_duration(ms) == expected


class TestComputeLLVoltage:
    def test_single_phase(self) -> None:
        assert la.compute_ll_voltage(230.0, 0, 0) == 230.0

    def test_split_phase(self) -> None:
        assert la.compute_ll_voltage(121.5, 122, None) == 243.5

    def test_three_phase(self) -> None:
        assert la.compute_ll_voltage(230, 230, 230) == pytest.approx(230 * 3**0.5)

    def test_low_voltage_sums(self) -> None:
        assert la.compute_ll_voltage(10, 20, None) == 30
        assert la.compute_ll_voltage() == 0

    def test_non_numbers_count_as_zero(self) -> None:
        assert la.compute_ll_voltage("x", True, 120.5) == 120.5


class TestParseGatewayTime:
    def test_offset_and_z(self) -> None:
        assert la.parse_gateway_time("2026-09-27T12:14:48-04:00") == datetime(
            2026, 9, 27, 16, 14, 48, tzinfo=timezone.utc
        )
        assert la.parse_gateway_time(" 2026-09-27T16:14:48Z ") == datetime(2026, 9, 27, 16, 14, 48, tzinfo=timezone.utc)

    @pytest.mark.parametrize("value", [None, "", "   ", 5, "not a time", "2026-09-27T12:14:48"])
    def test_unusable(self, value: Any) -> None:
        assert la.parse_gateway_time(value) is None


class TestCurrentPower:
    def test_locations(self) -> None:
        assert la.current_power(STATUS, "site") == pytest.approx(1383.39, abs=0.01)
        assert la.current_power(STATUS, "SOLAR_RGM") == 0
        assert la.current_power(STATUS, "nowhere") is None
        powers = la.current_power(STATUS)
        assert set(powers) == {"BATTERY", "SITE", "LOAD", "SOLAR", "SOLAR_RGM", "GENERATOR", "CONDUCTOR"}

    @pytest.mark.parametrize("status", [None, {}, {"control": None}, {"control": {"meterAggregates": {}}}])
    def test_no_aggregates(self, status: Any) -> None:
        assert la.current_power(status, "site") is None
        assert la.current_power(status) is None

    def test_malformed_entries_skipped(self) -> None:
        status = {"control": {"meterAggregates": [None, {"realPowerW": 5}, {"location": 3}, {"location": "Load"}]}}
        assert la.current_power(status) == {"LOAD": None}


class TestExtractGridStatus:
    def test_alert_wins(self) -> None:
        status = {"control": {"alerts": {"active": ["SystemConnectedToGrid"]}}}
        assert la.extract_grid_status(status) == "SystemGridConnected"

    @pytest.mark.parametrize(
        ("state", "expected"),
        [
            ("ISLAND_GridConnected_Connected", "SystemGridConnected"),
            ("ISLAND_GridConnected_Disconnected", "SystemIslandedActive"),
            (None, None),
            ("", None),
        ],
    )
    def test_islander_state(self, state: Any, expected: Any) -> None:
        status = {
            "control": {"alerts": {"active": "SystemConnectedToGrid"}},  # not a list: ignored
            "esCan": {"bus": {"ISLANDER": {"ISLAND_GridConnection": {"ISLAND_GridConnected": state}}}},
        }
        assert la.extract_grid_status(status) == expected

    def test_none(self) -> None:
        assert la.extract_grid_status(None) is None
        assert la.api_system_status_grid_status(None) is None
        assert la.api_system_status_grid_status({}) is None


# ── Gateway uptime and /api/status ───────────────────────────────────

SYNC_SERIAL = "SYNC_SERIAL_1"
GW_TIME = "2026-10-11T11:58:01-07:00"
UPTIME_MS = 1434584192  # 16 days 14:29:44.192


def controller(
    uptime: Any = UPTIME_MS, sync_serial: Any = SYNC_SERIAL, system_time: Any = GW_TIME, msa: Any = None
) -> dict[str, Any]:
    if msa is None:
        msa = [
            {"partNumber": "1707000-11-M", "serialNumber": "LEADER_SERIAL", "signals": []},
            {"partNumber": "1493315-01-F", "serialNumber": sync_serial, "signals": []},
            {
                "partNumber": "1493315-01-F",
                "serialNumber": sync_serial,
                "signals": [
                    {"name": "SYNC_ExternallyPowered", "value": None, "boolValue": False, "textValue": None},
                    {"name": "SYNC_Uptime", "value": uptime, "boolValue": None, "textValue": None},
                ],
            },
        ]
    return {
        "esCan": {"bus": {"SYNC": {"packagePartNumber": "1493315-01-F", "packageSerialNumber": sync_serial}}},
        "components": {"msa": msa},
        "system": {"time": system_time},
    }


class TestSyncUptime:
    def test_reads_the_sync_serial_component(self) -> None:
        assert la.sync_uptime_ms(controller()) == UPTIME_MS

    def test_ignores_serial_less_and_other_components(self) -> None:
        msa = [
            {"partNumber": "", "serialNumber": "", "signals": [{"name": "SYNC_Uptime", "value": 5}]},
            {"partNumber": "1707000-11-M", "serialNumber": "OTHER", "signals": [{"name": "SYNC_Uptime", "value": 7}]},
        ]
        assert la.sync_uptime_ms(controller(msa=msa)) is None

    @pytest.mark.parametrize(
        "payload",
        [
            None,
            {},
            {"esCan": None},
            {"esCan": {"bus": {"SYNC": None}}},
            controller(sync_serial=None),
            controller(sync_serial=""),
            {"esCan": {"bus": {"SYNC": {"packageSerialNumber": SYNC_SERIAL}}}, "components": None},
            {"esCan": {"bus": {"SYNC": {"packageSerialNumber": SYNC_SERIAL}}}, "components": {"msa": None}},
        ],
    )
    def test_no_sync_device_or_components(self, payload: Any) -> None:
        assert la.sync_uptime_ms(payload) is None

    @pytest.mark.parametrize("value", [None, True, False, "1434584192", -1, float("nan"), float("inf")])
    def test_unusable_values(self, value: Any) -> None:
        assert la.sync_uptime_ms(controller(uptime=value)) is None

    def test_malformed_entries_tolerated(self) -> None:
        msa = [
            None,
            "x",
            {"serialNumber": SYNC_SERIAL, "signals": None},
            {"serialNumber": SYNC_SERIAL, "signals": [None, "y", {"name": "SYNC_Uptime", "value": 42.0}]},
        ]
        assert la.sync_uptime_ms(controller(msa=msa)) == 42.0


class TestGatewayUptime:
    def test_start_time_is_gateway_clock_minus_uptime(self) -> None:
        result = la.gateway_uptime(controller())
        assert result is not None
        now = datetime.fromisoformat(GW_TIME)
        assert result["uptime_ms"] == UPTIME_MS
        assert result["gateway_time"] == now
        assert result["start_time"] == now - timedelta(milliseconds=UPTIME_MS)
        assert result["start_time"].strftime("%Y-%m-%d %H:%M") == "2026-09-24 21:28"

    def test_utc_z_suffix(self) -> None:
        result = la.gateway_uptime(controller(system_time="2026-10-11T18:58:01Z"))
        assert result is not None
        assert result["start_time"].utcoffset() == timedelta(0)

    @pytest.mark.parametrize("system_time", [None, "", "not a time", "2026-10-11T11:58:01"])
    def test_no_usable_clock(self, system_time: Any) -> None:
        assert la.gateway_uptime(controller(system_time=system_time)) is None

    @pytest.mark.parametrize("payload", [None, {}, controller(uptime=None), controller(sync_serial=None)])
    def test_no_uptime(self, payload: Any) -> None:
        assert la.gateway_uptime(payload) is None

    @pytest.mark.parametrize("uptime", [1e300, 9e16])
    def test_out_of_range_uptime_is_none(self, uptime: float) -> None:
        assert la.gateway_uptime(controller(uptime=uptime)) is None

    def test_start_time_steady_across_reads_of_the_same_boot(self) -> None:
        # Consecutive (system.time, SYNC_Uptime) pairs of a 2026-10-11 capture:
        # the raw start wobbles by 1-2 s.
        reads = [
            ("13:07:20", 1438744448),
            ("13:07:23", 1438746624),
            ("13:07:25", 1438748800),
            ("13:07:26", 1438750976),
            ("13:07:29", 1438753280),
            ("13:07:34", 1438757632),
        ]
        last = None
        starts = set()
        for clock, uptime in reads:
            last = la.gateway_uptime(controller(uptime=uptime, system_time=f"2026-10-11T{clock}-07:00"), last)
            assert last is not None
            starts.add(last["start_time"])
        assert len(starts) == 1
        assert next(iter(starts)).strftime("%Y-%m-%d %H:%M:%S") == "2026-09-24 21:28:15"

    def test_reboot_is_reported_at_once(self) -> None:
        before = la.gateway_uptime(controller())
        after = la.gateway_uptime(controller(uptime=90_000, system_time="2026-10-11T12:58:01-07:00"), before)
        assert after is not None
        assert after["start_time"] == datetime.fromisoformat("2026-10-11T12:56:31-07:00")

    def test_older_snapshot_never_rolls_back_a_newer_one(self) -> None:
        newest = la.gateway_uptime(controller(uptime=90_000, system_time="2026-10-11T12:58:01-07:00"))
        stale = la.gateway_uptime(controller(), newest)  # 11:58, before the reboot
        assert stale == newest
        assert stale is not newest

    def test_slow_drift_does_not_move_start_time(self) -> None:
        first = la.gateway_uptime(controller())
        later = la.gateway_uptime(
            controller(uptime=UPTIME_MS + 6 * 3600_000 - 30_000, system_time="2026-10-11T17:58:01-07:00"), first
        )
        assert first is not None and later is not None
        assert later["start_time"] == first["start_time"]

    def test_publish_jitter_is_not_a_reboot(self) -> None:
        first = la.gateway_uptime(controller())
        second = la.gateway_uptime(controller(uptime=UPTIME_MS - 2_200, system_time="2026-10-11T11:58:02-07:00"), first)
        assert first is not None and second is not None
        assert second["start_time"] == first["start_time"]

    def test_drift_beyond_tolerance_relatches(self) -> None:
        first = la.gateway_uptime(controller())
        shifted = UPTIME_MS + int((la.GATEWAY_START_TIME_TOLERANCE_S + 1) * 1000)
        second = la.gateway_uptime(controller(uptime=shifted), first)
        assert first is not None and second is not None
        assert (first["start_time"] - second["start_time"]).total_seconds() == pytest.approx(
            la.GATEWAY_START_TIME_TOLERANCE_S + 1
        )

    @pytest.mark.parametrize("previous", ["x", {}, {"gateway_time": "x", "start_time": None, "uptime_ms": None}])
    def test_malformed_previous_ignored(self, previous: Any) -> None:
        assert la.gateway_uptime(controller(), previous) == la.gateway_uptime(controller())


def uptime_result() -> dict[str, Any]:
    now = datetime.fromisoformat(GW_TIME)
    return {"uptime_ms": UPTIME_MS, "gateway_time": now, "start_time": now - timedelta(milliseconds=UPTIME_MS)}


STATUS_CONFIG = {
    "vin": "1707000-11-M--LEADER_SERIAL",
    "site_info": {"battery_commission_date": "2025-12-15T15:48:57-08:00"},
}
STATUS_FIRMWARE = {
    "system": {"version": {"text": "26.26.11 c4db63ce", "githash": "c4db63cead7447561c1c60c34529d0f90ad2884f"}}
}
# A Backup Gateway 2's own /api/status (firmware 26.34.2)
NATIVE_STATUS = {
    "din": "1118431-00-G--T17I0000000",
    "start_time": "2026-10-29 01:50:22 +0800",
    "up_time_seconds": "279h50m53.630302849s",
    "is_new": False,
    "version": "26.34.2 56d7ba06",
    "device_type": "hec",
    "sync_type": "v1",
}


class TestApiStatus:
    def test_gateway_formats(self) -> None:
        status = la.api_status(STATUS_CONFIG, STATUS_FIRMWARE, uptime=uptime_result())
        assert status is not None
        assert status["start_time"] == "2026-09-24 21:28:16 -0700"
        assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}", status["start_time"])
        assert status["up_time_seconds"] == "398h29m44.192s"
        start = datetime.strptime(status["start_time"], "%Y-%m-%d %H:%M:%S %z")
        assert abs(start + timedelta(milliseconds=UPTIME_MS) - datetime.fromisoformat(GW_TIME)) < timedelta(seconds=1)

    def test_shape(self) -> None:
        status = la.api_status(STATUS_CONFIG, STATUS_FIRMWARE, uptime=uptime_result())
        assert status == {
            "din": "1707000-11-M--LEADER_SERIAL",
            "start_time": "2026-09-24 21:28:16 -0700",
            "up_time_seconds": "398h29m44.192s",
            "is_new": False,
            "version": "26.26.11 c4db63ce",
            "git_hash": "c4db63cead7447561c1c60c34529d0f90ad2884f",
            "commission_count": 0,
            "device_type": None,
            "teg_type": "unknown",
            "sync_type": "unknown",
            "cellular_disabled": False,
            "can_reboot": True,
            "battery_commission_date": "2025-12-15T15:48:57-08:00",
        }

    def test_no_sync_board_gives_none_not_a_placeholder(self) -> None:
        status = la.api_status(STATUS_CONFIG, STATUS_FIRMWARE)
        assert status is not None
        assert status["start_time"] is None
        assert status["up_time_seconds"] is None
        assert status["battery_commission_date"] == "2025-12-15T15:48:57-08:00"

    def test_native_values_used_without_sync_uptime(self) -> None:
        status = la.api_status({"vin": "GW--123", "site_info": {}}, STATUS_FIRMWARE, native_status=NATIVE_STATUS)
        assert status is not None
        assert status["start_time"] == "2026-10-29 01:50:22 +0800"
        assert status["up_time_seconds"] == "279h50m53.630302849s"
        assert status["device_type"] is None
        assert status["sync_type"] == "unknown"
        assert status["din"] == "GW--123"

    def test_sync_uptime_preferred_over_native(self) -> None:
        status = la.api_status(STATUS_CONFIG, STATUS_FIRMWARE, uptime=uptime_result(), native_status=NATIVE_STATUS)
        assert status is not None
        assert status["up_time_seconds"] == "398h29m44.192s"

    @pytest.mark.parametrize("native", [None, "x", []])
    def test_native_unusable(self, native: Any) -> None:
        status = la.api_status(STATUS_CONFIG, STATUS_FIRMWARE, uptime={"start_time": "x"}, native_status=native)
        assert status is not None
        assert status["start_time"] is None and status["up_time_seconds"] is None

    @pytest.mark.parametrize("firmware", [None, {}, {"system": {"version": {"githash": ""}}}, {"system": None}])
    def test_git_hash_missing_is_none(self, firmware: Any) -> None:
        status = la.api_status(STATUS_CONFIG, firmware)
        assert status is not None
        assert status["git_hash"] is None

    def test_git_hash_survives_a_failed_firmware_lookup(self) -> None:
        first = la.api_status(STATUS_CONFIG, STATUS_FIRMWARE)
        assert first is not None
        second = la.api_status(STATUS_CONFIG, None, previous_git_hash=first["git_hash"])
        assert second is not None
        assert second["git_hash"] == "c4db63cead7447561c1c60c34529d0f90ad2884f"
        assert second["version"] is None

    def test_missing_commission_date(self) -> None:
        status = la.api_status({"vin": "X"})
        assert status is not None
        assert status["battery_commission_date"] is None

    @pytest.mark.parametrize("config", [None, [], "x"])
    def test_no_config(self, config: Any) -> None:
        assert la.api_status(config, STATUS_FIRMWARE) is None


# ── /api/site_info, /api/operation, /api/system_status/soe ───────────

SITE_INFO = {
    "site_name": "Test Site",
    "timezone": "America/Los_Angeles",
    "nominal_system_energy_ac": 27,
    "nominal_system_power_ac": 13.44,
    "max_site_meter_power_ac": 1000000000,
    "min_site_meter_power_ac": -1000000000,
    "panel_max_current": 100,
    "grid_code": "60Hz_240V_s_SMC_IEEE1547-2018_UL1741SB-CA-Rule21_2023",
    "country": "United States",
    "state": "California",
    "utility": "Southern California Edison",
    "battery_commission_date": "2025-12-15T15:48:57-08:00",
}
# A real gateway's /api/site_info (pypowerwall's pwsimulator)
GATEWAY_SITE_INFO = json.loads(
    '{"max_system_energy_kWh":27,"max_system_power_kW":10.8,"site_name":"Tesla Energy Gateway",'
    '"timezone":"America/Los_Angeles","max_site_meter_power_kW":1000000000,"min_site_meter_power_kW":-1000000000,'
    '"nominal_system_energy_kWh":27,"nominal_system_power_kW":10.8,"panel_max_current":100,'
    '"grid_code":{"grid_code":"60Hz_240V_s_UL1741SA:2019_California","grid_voltage_setting":240,'
    '"grid_freq_setting":60,"grid_phase_setting":"Split","country":"United States","state":"California",'
    '"utility":"Southern California Edison"}}'
)


class TestSiteInfo:
    def test_fields_come_from_site_info(self) -> None:
        data = la.api_site_info({"vin": "X", "site_info": SITE_INFO})
        assert data is not None
        assert data["site_name"] == "Test Site"
        assert data["max_system_energy_kWh"] == data["nominal_system_energy_kWh"] == 27
        assert data["max_system_power_kW"] == data["nominal_system_power_kW"] == 13.44
        assert data["max_site_meter_power_kW"] == 1000000000
        assert data["min_site_meter_power_kW"] == -1000000000
        assert data["grid_code"] == {
            "grid_code": "60Hz_240V_s_SMC_IEEE1547-2018_UL1741SB-CA-Rule21_2023",
            "grid_voltage_setting": None,
            "grid_freq_setting": None,
            "grid_phase_setting": None,
            "country": "United States",
            "state": "California",
            "utility": "Southern California Edison",
        }

    @pytest.mark.parametrize(
        "config", [{"site_info": SITE_INFO}, {}, {"site_info": None}, {"site_info": "x"}, {"site_info": [1]}]
    )
    def test_same_shape_as_a_gateway(self, config: Any) -> None:
        data = la.api_site_info(config)
        assert data is not None
        assert set(data) == set(GATEWAY_SITE_INFO)
        assert set(data["grid_code"]) == set(GATEWAY_SITE_INFO["grid_code"])

    def test_no_config(self) -> None:
        assert la.api_site_info(None) is None

    def test_site_name(self) -> None:
        assert la.api_site_info_site_name({"site_info": SITE_INFO}) == {
            "site_name": "Test Site",
            "timezone": "America/Los_Angeles",
        }
        assert la.api_site_info_site_name(None) == {"site_name": None, "timezone": None}


class TestOperationAndSoe:
    def test_operation(self) -> None:
        assert la.api_operation({"default_real_mode": "backup", "site_info": {"backup_reserve_percent": 24}}) == {
            "real_mode": "backup",
            "backup_reserve_percent": 24,
        }
        # Solar-only site: no reserve
        assert la.api_operation({}) == {"real_mode": None, "backup_reserve_percent": None}
        assert la.api_operation(None) is None

    def test_soe(self) -> None:
        status = {"control": {"systemStatus": {"nominalEnergyRemainingWh": 13500, "nominalFullPackEnergyWh": 27000}}}
        assert la.api_system_status_soe(status) == {"percentage": 50.0}

    @pytest.mark.parametrize(
        "system_status",
        [
            None,
            {},
            {"nominalEnergyRemainingWh": 0, "nominalFullPackEnergyWh": 27000},
            {"nominalEnergyRemainingWh": 100, "nominalFullPackEnergyWh": 0},
            {"nominalEnergyRemainingWh": "100", "nominalFullPackEnergyWh": 27000},
            {"nominalEnergyRemainingWh": 100, "nominalFullPackEnergyWh": True},
        ],
    )
    def test_soe_missing(self, system_status: Any) -> None:
        assert la.api_system_status_soe({"control": {"systemStatus": system_status}}) is None


# ── /api/system_status (ported from test_tedapi_regressions.py) ──────


def system_status(
    config: Any = None, *, pinv: Any = None, msa: Any = None, blocks: Any = None, status: Any = None
) -> dict[str, Any]:
    if status is None:
        status = {
            "control": {
                "batteryBlocks": [{"din": "PW1"}, {"din": "PW2"}],
                "systemStatus": {"nominalFullPackEnergyWh": 27000, "nominalEnergyRemainingWh": 13500},
                "alerts": {"active": ["SystemConnectedToGrid"]},
            }
        }
        if pinv is not None:
            status["esCan"] = {"bus": {"PINV": pinv}}
    if config is None:
        config = {"site_info": {"nominal_system_power_ac": 10}}
    controller = {"components": {"msa": msa}} if msa is not None else None
    data = la.api_system_status(status, config, blocks=blocks, device_controller=controller)
    assert data is not None
    return data


def pinv_units(*pnoms: Any) -> list[dict[str, Any]]:
    return [{"PINV_PowerCapability": {"PINV_Pnom": p, "isMIA": False}} for p in pnoms] + [
        {"PINV_PowerCapability": {"PINV_Pnom": 0, "isMIA": True}}
    ]


def tepod(charge: Any, dischg: Any) -> list[dict[str, Any]]:
    return [
        {"name": "POD_available_charge_power", "value": charge, "boolValue": None, "textValue": None},
        {"name": "POD_available_dischg_power", "value": dischg, "boolValue": None, "textValue": None},
    ]


class TestSystemStatus:
    def test_counts_and_blocks(self) -> None:
        data = system_status({"vin": "GW--123"}, blocks={"PW1": {"Type": "battery"}})
        assert data["available_blocks"] == 2
        assert data["blocks_controlled"] == 2
        assert data["battery_blocks"] == [{"Type": "battery"}]
        assert data["nominal_full_pack_energy"] == 27000
        assert data["nominal_energy_remaining"] == 13500
        assert data["system_island_state"] == "SystemGridConnected"

    def test_no_blocks(self) -> None:
        data = system_status({"vin": "GW--123"}, blocks=None)
        assert data["battery_blocks"] == []

    def test_stub_fields_kept(self) -> None:
        data = system_status()
        assert data["command_source"] == "Configuration"
        assert data["can_reboot"] == "Yes"
        assert data["last_toggle_timestamp"] == "2023-10-13T04:08:05.957195-07:00"
        assert data["grid_faults"] == []
        assert data["grid_services_power"] is None
        assert data["solar_real_power_limit"] is None
        assert len(data) == 37

    def test_max_power_from_site_nominal_power(self) -> None:
        data = system_status({"site_info": {"nominal_system_power_ac": 13.44}})
        assert data["max_charge_power"] == data["max_discharge_power"] == data["max_apparent_power"] == 13440
        assert isinstance(data["max_charge_power"], int)

    @pytest.mark.parametrize(
        "config",
        [
            {"vin": "GW--123"},
            {"site_info": None},
            {"site_info": {"nominal_system_power_ac": None}},
            {"site_info": {"nominal_system_power_ac": "13.44"}},
            {"site_info": {"nominal_system_power_ac": True}},
            {"site_info": {"nominal_system_power_ac": 0}},
            {"site_info": {"nominal_system_power_ac": -5}},
            {"site_info": {"nominal_system_power_ac": float("inf")}},
        ],
    )
    def test_max_power_none_without_usable_nominal_power(self, config: Any) -> None:
        data = system_status(config)
        assert data["max_charge_power"] is None
        assert data["max_discharge_power"] is None
        assert data["max_apparent_power"] is None

    @pytest.mark.parametrize(
        ("nominal_kw", "pnoms", "expected_max", "expected_inverter"),
        [
            (10, (4600, 4600), 9200, 9200),  # 2x PW2 derated on single phase
            (10.8, (5800, 5800), 10800, 11600),
            (10, (5850, 5850), 10000, 11700),
        ],
    )
    def test_max_power_matches_local_api(
        self, nominal_kw: float, pnoms: tuple[int, ...], expected_max: int, expected_inverter: int
    ) -> None:
        data = system_status({"site_info": {"nominal_system_power_ac": nominal_kw}}, pinv=pinv_units(*pnoms))
        assert data["inverter_nominal_usable_power"] == expected_inverter
        assert data["max_charge_power"] == data["max_discharge_power"] == data["max_apparent_power"] == expected_max

    def test_max_power_from_inverters_without_nameplate(self) -> None:
        assert system_status({"vin": "GW--123"}, pinv=pinv_units(4600, 4600))["max_charge_power"] == 9200

    def test_pw3_max_power_is_nameplate(self) -> None:
        data = system_status({"site_info": {"nominal_system_power_ac": 13.44}}, pinv=pinv_units())
        assert data["max_charge_power"] == 13440
        assert data["inverter_nominal_usable_power"] == 0

    def test_inverter_nominal_usable_power_mia_and_malformed_skipped(self) -> None:
        data = system_status(
            pinv=[
                {"PINV_PowerCapability": {"PINV_Pnom": 4600, "isMIA": False}},
                {"PINV_PowerCapability": {"PINV_Pnom": "4600", "isMIA": False}},
                {"PINV_PowerCapability": {"PINV_Pnom": True}},
                {"PINV_PowerCapability": {}},
                {},
                None,
            ]
        )
        assert data["inverter_nominal_usable_power"] == 4600

    def test_instantaneous_power_from_tepods(self) -> None:
        msa = [
            {"partNumber": "1152100-13-E", "serialNumber": "GW_SERIAL", "signals": []},
            {
                "partNumber": "1092170-05-J",
                "serialNumber": "TETHC_SERIAL_1",
                "signals": [
                    {"name": "THC_State", "value": None, "boolValue": None, "textValue": "THC_STATE_AUTONOMOUSCONTROL"}
                ],
            },
            {"partNumber": "1081100-10-Q", "serialNumber": "MODULE_SERIAL_1", "signals": tepod(7000, 7000)},
            {"partNumber": "1081100-00-W", "serialNumber": "MODULE_SERIAL_2", "signals": tepod(7000, 8570)},
            {"partNumber": "", "serialNumber": "", "signals": tepod(None, None)},
        ]
        data = system_status(msa=msa)
        assert data["instantaneous_max_charge_power"] == 14000
        assert data["instantaneous_max_discharge_power"] == 15570

    def test_instantaneous_power_zero_without_tepods(self) -> None:
        data = system_status()
        assert data["instantaneous_max_charge_power"] == 0
        assert data["instantaneous_max_discharge_power"] == 0

    def test_instantaneous_power_duplicate_serial_counted_once(self) -> None:
        msa = [
            {"serialNumber": "MODULE_SERIAL_1", "signals": tepod(7000, 8570)},
            {"serialNumber": "MODULE_SERIAL_1", "signals": tepod(7000, 8570)},
        ]
        data = system_status(msa=msa)
        assert data["instantaneous_max_charge_power"] == 7000
        assert data["instantaneous_max_discharge_power"] == 8570

    def test_instantaneous_power_malformed_values_block_the_sum(self) -> None:
        msa = [
            None,
            "not-a-component",
            {"serialNumber": "S1", "signals": None},
            {
                "serialNumber": "S2",
                "signals": [
                    {"name": "POD_available_charge_power", "value": "7000"},
                    {"name": "POD_available_dischg_power", "value": True},
                    {"name": "POD_available_charge_power", "value": -5},
                    "x",
                ],
            },
            {"serialNumber": "S3", "signals": tepod(7000, 8570.5)},
        ]
        data = system_status(msa=msa)
        assert data["instantaneous_max_charge_power"] == 0
        assert data["instantaneous_max_discharge_power"] == 0

    @pytest.mark.parametrize(
        ("second", "expected_charge", "expected_discharge"),
        [
            ([{"name": "POD_available_dischg_power", "value": 8570}], 0, 17140),
            ([{"name": "POD_available_charge_power", "value": 7000}], 14000, 0),
            (tepod(0, 0), 7000, 8570),  # 0 is a measurement
            (tepod(None, 7000), 0, 15570),
            (tepod(float("inf"), 8570), 0, 17140),
            (tepod(7000, float("-inf")), 14000, 0),
            (tepod(float("nan"), 8570), 0, 17140),
        ],
    )
    def test_instantaneous_power_needs_every_module(
        self, second: list[dict[str, Any]], expected_charge: int, expected_discharge: int
    ) -> None:
        msa = [
            {"serialNumber": "MODULE_SERIAL_1", "signals": tepod(7000, 8570)},
            {"serialNumber": "MODULE_SERIAL_2", "signals": second},
        ]
        data = system_status(msa=msa)
        assert data["instantaneous_max_charge_power"] == expected_charge
        assert data["instantaneous_max_discharge_power"] == expected_discharge

    def test_instantaneous_power_huge_int_is_still_a_measurement(self) -> None:
        huge = 10**400
        data = system_status(msa=[{"serialNumber": "MODULE_SERIAL_1", "signals": tepod(huge, huge)}])
        assert data["instantaneous_max_charge_power"] == huge

    def test_instantaneous_power_serial_less_slot_skipped(self) -> None:
        msa = [
            {"serialNumber": "MODULE_SERIAL_1", "signals": tepod(7000, 8570)},
            {"serialNumber": "", "signals": tepod(7000, 7000)},
            {"partNumber": "", "signals": tepod(7000, 7000)},
        ]
        data = system_status(msa=msa)
        assert data["instantaneous_max_charge_power"] == 7000
        assert data["instantaneous_max_discharge_power"] == 8570

    @pytest.mark.parametrize("status", [{"control": None}, {"control": {"batteryBlocks": {"a": 1}}}])
    def test_degrades_without_control(self, status: Any) -> None:
        data = system_status(status=status)
        assert data["available_blocks"] == 0
        assert data["nominal_full_pack_energy"] is None
        assert data["system_island_state"] is None

    @pytest.mark.parametrize(("status", "config"), [(None, {}), ({}, None), ([], {})])
    def test_none_without_status_or_config(self, status: Any, config: Any) -> None:
        assert la.api_system_status(status, config) is None


class TestBatteryBlocksFromVitals:
    def test_inverters_and_expansions(self) -> None:
        vitals = {
            "TEPINV--1707000-11-J--TG100": {
                "PINV_Fout": 60.0,
                "PINV_State": "PINV_GridFollowing",
                "PINV_GridState": "Grid_Compliant",
                "PINV_Pout": 1.2,
                "PINV_Vout": 240.1,
            },
            "TEPOD--1707000-11-J--TG100": {"POD_nom_energy_remaining": 10.5, "POD_nom_full_pack_energy": 13.5},
            "TEPOD--1807000-10-B--TG200": {"POD_nom_energy_remaining": 9.0, "POD_nom_full_pack_energy": 13.4},
            "TEPINV--broken": {},
            7: {},
        }
        config = {
            "battery_blocks": [
                {
                    "vin": "1707000-11-J--TG100",
                    "battery_expansions": [
                        {"din": "1807000-10-B--TG200"},
                        {"din": "no-separator"},
                        {"din": None},
                        {},
                        "x",
                    ],
                },
                {"vin": "x", "battery_expansions": None},
                "x",
            ]
        }
        blocks = la.battery_blocks_from_vitals(vitals, config)
        assert blocks is not None
        assert list(blocks) == ["1707000-11-J--TG100", "TG200"]
        pw = blocks["1707000-11-J--TG100"]
        assert pw["Type"] == ""
        assert pw["PackageSerialNumber"] == "TG100"
        assert (pw["pinv_state"], pw["pinv_grid_state"], pw["p_out"], pw["v_out"], pw["f_out"]) == (
            "PINV_GridFollowing",
            "Grid_Compliant",
            1.2,
            240.1,
            60.0,
        )
        assert (pw["nominal_energy_remaining"], pw["nominal_full_pack_energy"]) == (10.5, 13.5)
        assert len(pw) == 22
        expansion = blocks["TG200"]
        assert expansion["Type"] == "BatteryExpansion"
        assert expansion["PackagePartNumber"] == "1807000-10-B"
        assert expansion["nominal_full_pack_energy"] == 13.4
        assert expansion["pinv_state"] is None

    def test_inverter_without_pod(self) -> None:
        blocks = la.battery_blocks_from_vitals({"TEPINV--P--S": {}}, None)
        assert blocks is not None
        assert blocks["P--S"]["nominal_energy_remaining"] is None

    def test_no_vitals(self) -> None:
        assert la.battery_blocks_from_vitals(None, CONFIG) is None


# ── /api/meters/aggregates ───────────────────────────────────────────


def status_with(power: dict[str, Any] | None = None, bus: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    status: dict[str, Any] = {
        "system": {"time": "2025-01-01T00:00:00-08:00"},
        "control": {
            "meterAggregates": [
                {"location": location.upper(), "realPowerW": value} for location, value in (power or {}).items()
            ],
            "alerts": {"active": []},
        },
        "esCan": {"bus": bus or {"SYNC": {}, "MSA": {}, "ISLANDER": {}, "PVAC": [], "PINV": []}},
        "neurio": {"readings": []},
    }
    status.update(extra)
    return status


def remote_ct(index: Any, current: float = 0, power: float = 0, voltage: float = 0, location: Any = None) -> Any:
    return {
        "Index": index,
        "InstCurrent": current,
        "InstRealPower": power,
        "InstVoltage": voltage,
        "Location": location,
    }


def aggregates(status: dict[str, Any], config: Any = None, **kwargs: Any) -> dict[str, Any]:
    data = la.meters_aggregates(status, {} if config is None else config, **kwargs)
    assert data is not None
    return data


class TestSiteSection:
    def test_meter_x_with_negative_power_phases(self) -> None:
        bus = {
            "SYNC": {
                "METER_X_AcMeasurements": {
                    "isMIA": False,
                    "METER_X_CTA_I": 2.5,
                    "METER_X_CTB_I": 2.5,
                    "METER_X_CTC_I": 0,
                    "METER_X_CTA_InstRealPower": -300.0,
                    "METER_X_CTB_InstRealPower": 300.0,
                }
            },
            "ISLANDER": {"ISLAND_AcMeasurements": {"ISLAND_VL1N_Main": 120.0, "ISLAND_VL2N_Main": 120.0}},
        }
        site = aggregates(status_with({"site": -600.0}, bus), remote_meters={"x": remote_ct(0, 9, 9, 9, "site")})[
            "site"
        ]
        assert site["i_a_current"] == -2.5
        assert site["i_b_current"] == 2.5
        assert site["instant_average_voltage"] == 240.0
        assert site["instant_average_current"] == site["instant_total_current"] == -2.5
        assert site["disclaimer"] == "site: voltage/current from Meter X"

    def test_meter_z_when_meter_x_is_mia(self) -> None:
        bus = {
            "SYNC": {"METER_X_AcMeasurements": {"isMIA": True, "METER_X_CTA_I": 99}},
            "MSA": {
                "METER_Z_AcMeasurements": {
                    "isMIA": False,
                    "METER_Z_CTA_I": 3.0,
                    "METER_Z_CTB_I": 4,
                    "METER_Z_CTC_I": 5,
                    "METER_Z_CTC_InstRealPower": -3,
                }
            },
            "ISLANDER": {
                "ISLAND_AcMeasurements": {"ISLAND_VL1N_Main": 230, "ISLAND_VL2N_Main": 230, "ISLAND_VL3N_Main": 230}
            },
        }
        site = aggregates(status_with({"site": 1000}, bus))["site"]
        assert (site["i_a_current"], site["i_b_current"], site["i_c_current"]) == (3.0, 4, -5)
        assert site["instant_average_voltage"] == pytest.approx(398.37, abs=0.01)
        assert site["disclaimer"] == "site: voltage/current from Meter Z"

    def test_falls_back_to_remote_meter_when_nothing_else_available(self) -> None:
        remote = {f"{REMOTE_METER_DIN}:0": remote_ct(0, current=6.25, power=1500.0, voltage=123.5, location="site")}
        site = aggregates(status_with({"site": 1500.0}), remote_meters=remote)["site"]
        assert site["i_a_current"] == 6.25
        assert site["instant_average_voltage"] == 123.5
        assert site["disclaimer"] == "site: voltage/current from Remote Meter"

    def test_remote_meter_for_a_different_location_is_ignored(self) -> None:
        remote = {f"{REMOTE_METER_DIN}:0": remote_ct(0, current=6.25, power=1500.0, voltage=123.5, location="solar")}
        site = aggregates(status_with({"site": 500.0}), remote_meters=remote)["site"]
        assert site["i_a_current"] == 0
        assert site["instant_average_voltage"] is None
        assert site["instant_average_current"] is None
        assert site["disclaimer"] == "site: voltage/current from unknown"

    def test_falls_through_to_remote_meter_when_neurio_has_no_site_ct(self) -> None:
        neurio = {
            "CT0": {"Index": 0, "InstCurrent": 5.0, "InstRealPower": 500.0, "InstVoltage": 120.0, "Location": "solar"}
        }
        remote = {f"{REMOTE_METER_DIN}:0": remote_ct(0, current=3.1, power=750.0, voltage=124.0, location="site")}
        status = status_with({"site": 750.0}, neurio={"readings": [{"serial": "NEURIOSN1"}]})
        site = aggregates(status, neurio_meters=neurio, remote_meters=remote)["site"]
        assert site["disclaimer"] == "site: voltage/current from Remote Meter"
        assert site["i_a_current"] == 3.1

    def test_neurio_provides_site_current_when_available(self) -> None:
        neurio: dict[str, Any] = {
            f"CT{i}": {
                "Index": i,
                "InstCurrent": amps,
                "InstRealPower": watts,
                "InstVoltage": volts,
                "Location": "site",
            }
            for i, (amps, watts, volts) in enumerate(
                [(5.0, 600.0, 120.0), (6.0, -700.0, 121.0), (7.0, 800.0, 122.0), (8.0, 1.0, 1.0)]
            )
        }
        neurio["bad"] = "x"
        status = status_with({"site": 600.0}, neurio={"readings": [{"serial": "NEURIOSN1"}]})
        remote = {"x": remote_ct(0, 99, 99, 99, "site")}
        site = aggregates(status, neurio_meters=neurio, remote_meters=remote)["site"]
        assert site["disclaimer"] == "site: voltage/current from Neurio"
        assert (site["i_a_current"], site["i_b_current"], site["i_c_current"]) == (5.0, -6.0, 7.0)

    def test_neurio_readings_without_hierarchy(self) -> None:
        status = status_with({"site": 600.0}, neurio={"readings": [{"serial": "NEURIOSN1"}]})
        assert aggregates(status)["site"]["disclaimer"] == "site: voltage/current from unknown"

    def test_skipped_ct_slot_maps_to_correct_phase(self) -> None:
        remote = {
            f"{REMOTE_METER_DIN}:0": remote_ct(0, current=4.0, power=400.0, voltage=120.0, location="site"),
            f"{REMOTE_METER_DIN}:2": remote_ct(2, current=5.0, power=-500.0, voltage=121.0, location="site"),
        }
        site = aggregates(status_with({"site": 900.0}), remote_meters=remote)["site"]
        assert (site["i_a_current"], site["i_b_current"], site["i_c_current"]) == (4.0, 0, -5.0)

    def test_three_phase_mapping_and_invalid_index_is_skipped(self) -> None:
        remote = {
            "m:0": remote_ct(0, current=4.0, power=400.0, voltage=120.0, location="site"),
            "m:1": remote_ct(1, current=5.0, power=500.0, voltage=121.0, location="site"),
            "m:2": remote_ct(2, current=6.0, power=600.0, voltage=122.0, location="site"),
            "m:3": remote_ct(3, current=99, power=99, voltage=99, location="site"),
            "m:x": remote_ct(None, current=99, power=99, voltage=99, location="site"),
        }
        site = aggregates(status_with({"site": 1200.0}), remote_meters=remote)["site"]
        assert (site["i_a_current"], site["i_b_current"], site["i_c_current"]) == (4.0, 5.0, 6.0)

    def test_missing_power_gives_no_current(self) -> None:
        remote = {"m:0": remote_ct(0, current=6.25, power=1500.0, voltage=123.5, location="site")}
        site = aggregates(status_with({"load": 5}), remote_meters=remote)["site"]
        assert site["instant_power"] is None
        assert site["instant_average_voltage"] == 123.5
        assert site["instant_average_current"] is None


class TestLoadAndBatterySections:
    def test_load_from_islander(self) -> None:
        bus = {"ISLANDER": {"ISLAND_AcMeasurements": {"ISLAND_VL1N_Load": 120.0, "ISLAND_VL2N_Load": 120.0}}}
        load = aggregates(status_with({"load": 1200.0}, bus))["load"]
        assert load["instant_average_voltage"] == 240.0
        assert load["instant_average_current"] == load["instant_total_current"] == 5.0
        assert (load["i_a_current"], load["i_b_current"], load["i_c_current"]) == (0, 0, 0)
        assert load["num_meters_aggregated"] == 1
        assert load["disclaimer"] == "load: voltage from ISLAND_AcMeasurements, current calculated from power"

    def test_load_without_voltage(self) -> None:
        load = aggregates(status_with({"load": 1200.0}))["load"]
        assert load["instant_average_voltage"] is None
        assert load["instant_average_current"] is None

    def test_battery_average_of_pinv_and_pw3_voltages(self) -> None:
        bus = {"PINV": [{"PINV_Status": {"PINV_Vout": 240.0}}, {"PINV_Status": {"PINV_Vout": 0}}, None]}
        pw3 = {"TEPINV--P--S": {"PINV_Vout": 244.0}, "TEPOD--P--S": {"PINV_Vout": 1000}, "TEPINV--x": "x"}
        battery = aggregates(status_with({"battery": -484.0}, bus), pw3_vitals=pw3)["battery"]
        assert battery["instant_average_voltage"] == 242.0
        assert battery["instant_average_current"] == -2.0
        assert battery["num_meters_aggregated"] == 2
        assert battery["disclaimer"] == "battery: voltage from PINV, calculated current from power"
        assert "i_a_current" in battery  # the stub's 0s

    def test_battery_without_voltage(self) -> None:
        battery = aggregates(status_with({"battery": 100}))["battery"]
        assert battery["instant_average_voltage"] is None
        assert battery["num_meters_aggregated"] == 0


class TestSolarSection:
    @staticmethod
    def pvac_bus(voltage: Any = 245.0) -> dict[str, Any]:
        return {"PVAC": [{"packageSerialNumber": "PVACSN1", "PVAC_Status": {"PVAC_Vout": voltage}}], "SYNC": {}}

    def test_pvac_voltage_with_remote_meter_current(self) -> None:
        remote = {"m:0": remote_ct(0, current=12.5, power=3000.0, voltage=121.0, location="solar")}
        solar = aggregates(status_with({"solar": 3000.0}, self.pvac_bus()), remote_meters=remote)["solar"]
        assert solar["instant_average_voltage"] == 245.0
        assert solar["i_a_current"] == 12.5
        assert solar["num_meters_aggregated"] == 1
        assert solar["disclaimer"] == "solar: voltage from PVAC, current from Remote Meter"

    def test_no_pvac_no_meter_y_full_remote_meter_fallback(self) -> None:
        remote = {"m:0": remote_ct(0, current=6.6, power=800.0, voltage=122.0, location="solar")}
        solar = aggregates(status_with({"solar": 800.0}), remote_meters=remote)["solar"]
        assert solar["instant_average_voltage"] == 122.0
        assert solar["i_a_current"] == 6.6
        assert solar["disclaimer"] == "solar: voltage from Remote Meter, current from Remote Meter"

    def test_remote_meter_without_voltage(self) -> None:
        remote = {"m:0": remote_ct(0, current=6.6, power=800.0, voltage=0, location="solar")}
        solar = aggregates(status_with({"solar": 800.0}), remote_meters=remote)["solar"]
        assert solar["instant_average_voltage"] is None
        assert solar["disclaimer"] == "solar: voltage from unknown, current from Remote Meter"

    def test_meter_y_current_takes_precedence_over_remote_meter(self) -> None:
        bus = self.pvac_bus()
        bus["SYNC"] = {"METER_Y_AcMeasurements": {"METER_Y_CTA_I": 10.0, "METER_Y_CTB_I": 0, "METER_Y_CTC_I": 0}}
        remote = {"m:0": remote_ct(0, current=99, power=99, voltage=99, location="solar")}
        solar = aggregates(status_with({"solar": 3000.0}, bus), remote_meters=remote)["solar"]
        assert solar["i_a_current"] == 10.0
        assert solar["disclaimer"] == "solar: voltage from PVAC, current from Meter Y"

    def test_no_remote_meter_configured_keeps_zero_current(self) -> None:
        solar = aggregates(status_with({"solar": 3000.0}, self.pvac_bus()), remote_meters={})["solar"]
        assert solar["i_a_current"] == 0
        assert solar["instant_average_current"] == pytest.approx(3000.0 / 245.0)
        assert solar["disclaimer"] == "solar: voltage from PVAC, calculated current from power"

    def test_meter_y_voltage_used_when_pvac_reports_none(self) -> None:
        bus = {
            "PVAC": [{"packageSerialNumber": "", "PVAC_Status": {"PVAC_Vout": 999}}, "x"],
            "SYNC": {
                "METER_Y_AcMeasurements": {
                    "METER_Y_CTA_I": 4.0,
                    "METER_Y_VL1N": 120.0,
                    "METER_Y_VL2N": 120.0,
                    "METER_Y_VL3N": 0,
                }
            },
        }
        solar = aggregates(status_with({"solar": 500.0}, bus))["solar"]
        assert solar["instant_average_voltage"] == 240.0
        assert solar["num_meters_aggregated"] == 0
        assert solar["disclaimer"] == "solar: voltage from Meter Y, current from Meter Y"

    def test_pvac_without_voltage_is_skipped(self) -> None:
        solar = aggregates(status_with({"solar": 480.0}, self.pvac_bus("240")))["solar"]
        assert solar["instant_average_voltage"] is None
        assert solar["num_meters_aggregated"] == 0

    def test_meter_y_current_with_remote_meter_voltage(self) -> None:
        bus = {"SYNC": {"METER_Y_AcMeasurements": {"METER_Y_CTA_I": 4.0}}}
        remote = {"m:0": remote_ct(0, current=99, power=99, voltage=121.0, location="solar")}
        solar = aggregates(status_with({"solar": 484.0}, bus), remote_meters=remote)["solar"]
        assert solar["i_a_current"] == 4.0
        assert solar["instant_average_voltage"] == 121.0
        assert solar["disclaimer"] == "solar: voltage from Remote Meter, current from Meter Y"

    def test_pw3_pvac_voltage(self) -> None:
        pw3 = {"PVAC--P--S1": {"PVAC_Vout": 240.0}, "PVAC--P--S2": {"PVAC_Vout": 0}, "PVS--P--S1": {}}
        solar = aggregates(status_with({"solar": 480.0}, self.pvac_bus(250.0)), pw3_vitals=pw3)["solar"]
        assert solar["instant_average_voltage"] == 245.0
        assert solar["num_meters_aggregated"] == 2

    def test_three_phase_mapping_and_invalid_index_is_skipped(self) -> None:
        remote = {
            "m:0": remote_ct(0, current=4.0, power=400.0, voltage=120.0, location="solar"),
            "m:1": remote_ct(1, current=5.0, power=500.0, voltage=121.0, location="solar"),
            "m:2": remote_ct(2, current=6.0, power=600.0, voltage=122.0, location="solar"),
            "m:3": remote_ct(3, current=99, power=99, voltage=99, location="solar"),
        }
        solar = aggregates(status_with({"solar": 1200.0}), remote_meters=remote)["solar"]
        assert (solar["i_a_current"], solar["i_b_current"], solar["i_c_current"]) == (4.0, 5.0, 6.0)
        assert solar["instant_average_voltage"] == pytest.approx(la.compute_ll_voltage(120.0, 121.0, 122.0))

    def test_skipped_ct_slot_maps_to_correct_phase(self) -> None:
        remote = {
            "m:0": remote_ct(0, current=4.0, power=400.0, voltage=120.0, location="solar"),
            "m:2": remote_ct(2, current=5.0, power=500.0, voltage=121.0, location="solar"),
        }
        solar = aggregates(status_with({"solar": 900.0}), remote_meters=remote)["solar"]
        assert (solar["i_a_current"], solar["i_b_current"], solar["i_c_current"]) == (4.0, 0, 5.0)


class TestAggregatesShape:
    def test_timestamps_and_stub_values(self) -> None:
        data = aggregates(status_with({"site": 1, "load": 2, "solar": 3, "battery": 4}))
        assert list(data) == ["site", "battery", "load", "solar"]
        for section in data.values():
            assert section["last_communication_time"] == "2025-01-01T00:00:00-08:00"
            assert section["energy_exported"] == section["energy_imported"] == 0
            assert section["last_phase_voltage_communication_time"] == "0001-01-01T00:00:00Z"
        assert data["solar"]["timeout"] == 1000000000
        assert data["site"]["timeout"] == 1500000000
        assert "num_meters_aggregated" in data["load"]  # set by the load extractor

    @pytest.mark.parametrize(("status", "config"), [(None, {}), ({}, None), ("x", {})])
    def test_none_without_status_or_config(self, status: Any, config: Any) -> None:
        assert la.meters_aggregates(status, config) is None

    def test_control_null_does_not_raise(self) -> None:
        status = status_with({}, control=None)
        data = aggregates(status)
        for name in ("site", "load", "solar", "battery"):
            assert data[name]["instant_power"] is None
            assert data[name]["instant_average_current"] is None

    @pytest.mark.parametrize(
        "bus",
        [
            None,
            "x",
            {"SYNC": "x", "MSA": [], "ISLANDER": 5, "PVAC": {"a": 1}, "PINV": "x"},
            {"SYNC": {"METER_Y_AcMeasurements": {"METER_Y_CTA_I": None, "METER_Y_VL1N": "x"}}},
        ],
    )
    def test_malformed_bus_does_not_raise(self, bus: Any) -> None:
        status = status_with({"site": 5})
        status["esCan"] = {"bus": bus}
        data = aggregates(status, remote_meters="x", neurio_meters=[1], pw3_vitals="x", native_aggregates=[])
        assert data["site"]["instant_power"] == 5

    def test_non_numeric_power_passes_through_without_current(self) -> None:
        bus = {"ISLANDER": {"ISLAND_AcMeasurements": {"ISLAND_VL1N_Load": 120.0, "ISLAND_VL2N_Load": 120.0}}}
        load = aggregates(status_with({"load": "n/a"}, bus))["load"]
        assert load["instant_power"] == "n/a"
        assert load["instant_average_current"] is None


# Shape observed on a Backup Gateway 2 (firmware 26.34.2) with a standby generator
CONFIG_WITH_GENERATOR = {
    "vin": "GW--123",
    "meters": [
        {"location": "site", "type": "neurio_tcp"},
        {"location": "solar", "type": "neurio_tcp"},
        {"location": "generator", "type": "neurio_tcp"},
    ],
}
GENERATOR_POWER = {"site": -15.6, "load": 982.4, "solar": 2099.5, "battery": -1120, "generator": 1.73}
NATIVE = {
    "site": {"instant_power": -51, "energy_exported": 1469391, "energy_imported": 4902666.25},
    "battery": {"instant_power": 1455, "energy_exported": 4712126, "energy_imported": 4803385},
    "load": {"instant_power": 1425, "energy_exported": 0, "energy_imported": 11679089},
    "solar": {"instant_power": 0, "energy_exported": 8337073, "energy_imported": 0},
    "generator": {"instant_power": 1.67, "energy_exported": 271310.88, "energy_imported": 6768.85},
}


class TestGenerator:
    def test_generator_section_when_config_declares_meter(self) -> None:
        data = aggregates(status_with(GENERATOR_POWER), CONFIG_WITH_GENERATOR)
        generator = data["generator"]
        assert list(data) == ["site", "battery", "load", "solar", "generator"]
        assert generator["instant_power"] == 1.73
        assert generator["last_communication_time"] == data["site"]["last_communication_time"]
        assert generator["num_meters_aggregated"] == 1
        assert generator["energy_exported"] == generator["energy_imported"] == 0
        assert generator["disclaimer"] == "generator: power from meterAggregates, no voltage/current"
        assert data["solar"]["instant_power"] == 2099.5

    @pytest.mark.parametrize(
        "config",
        [
            {"vin": "GW--123"},
            {"meters": None},
            {"meters": ["generator", None]},
            {"meters": [{"location": "site"}, {"location": None}]},
        ],
    )
    def test_no_generator_section_without_generator_meter(self, config: Any) -> None:
        data = aggregates(status_with(GENERATOR_POWER), config, native_aggregates=NATIVE)
        assert set(data) == {"site", "battery", "load", "solar"}
        assert data["site"]["energy_imported"] == 4902666.25

    def test_generator_location_is_case_insensitive(self) -> None:
        config = {"meters": [{"location": "GENERATOR"}]}
        assert aggregates(status_with(GENERATOR_POWER), config)["generator"]["instant_power"] == 1.73
        assert la.has_generator_meter(config)
        assert not la.has_generator_meter(None)

    def test_generator_power_missing(self) -> None:
        assert aggregates(status_with({}), CONFIG_WITH_GENERATOR)["generator"]["instant_power"] is None

    def test_native_energy_merge_includes_generator(self) -> None:
        generator = aggregates(status_with(GENERATOR_POWER), CONFIG_WITH_GENERATOR, native_aggregates=NATIVE)[
            "generator"
        ]
        assert generator["energy_exported"] == 271310.88
        assert generator["energy_imported"] == 6768.85
        assert generator["disclaimer"].endswith("; energy from gateway local API")
        assert generator["instant_power"] == 1.73  # still from TEDAPI


class TestNativeEnergyMerge:
    def test_counters_that_cannot_be_read_are_none_not_zero(self) -> None:
        data = aggregates(status_with(GENERATOR_POWER), CONFIG_WITH_GENERATOR, energy_counters=False)
        assert set(data) == {"site", "battery", "load", "solar", "generator"}
        for section in data.values():
            assert section["energy_imported"] is None and section["energy_exported"] is None
        # Even when an answer is passed in.
        data = aggregates(status_with({"site": 0}), native_aggregates=NATIVE, energy_counters=False)
        assert data["site"]["energy_imported"] is None
        assert "energy from gateway local API" not in (data["site"].get("disclaimer") or "")

    def test_merge_success_values_and_disclaimer(self) -> None:
        data = aggregates(status_with({"site": 0}), native_aggregates=NATIVE)
        assert data["site"]["energy_imported"] == 4902666.25
        assert data["site"]["energy_exported"] == 1469391
        assert data["load"]["energy_imported"] == 11679089
        assert data["solar"]["energy_exported"] == 8337073
        assert data["battery"]["energy_exported"] == 4712126
        assert data["site"]["disclaimer"] == "site: voltage/current from unknown; energy from gateway local API"
        assert data["site"]["instant_power"] == 0  # not the native value

    def test_merge_partial_native_payload_untouched_sections(self) -> None:
        data = aggregates(status_with({}), native_aggregates={"site": NATIVE["site"], "load": None})
        assert data["site"]["energy_imported"] == 4902666.25
        for name in ("battery", "load", "solar"):
            assert data[name]["energy_imported"] == 0
            assert "energy from gateway local API" not in data[name]["disclaimer"]

    def test_merge_ignores_non_numeric_energy_values(self) -> None:
        native = {
            "site": {"energy_exported": None, "energy_imported": "n/a"},
            "load": {"energy_exported": True, "energy_imported": False},
        }
        data = aggregates(status_with({}), native_aggregates=native)
        for name in ("site", "load"):
            assert data[name]["energy_imported"] == data[name]["energy_exported"] == 0
            assert "energy from gateway local API" not in data[name]["disclaimer"]

    def test_merge_without_existing_disclaimer(self) -> None:
        # A section the extractors gave no disclaimer gets the note alone.
        data = aggregates(status_with({}), native_aggregates={"site": {"energy_imported": 5}})
        data_section = copy.deepcopy(data["site"])
        assert data_section["disclaimer"].endswith("energy from gateway local API")


# ── Holding solar through a SolarMeterComms dropout ──────────────────

DROPOUT_SYSTEM_TIME = "2026-09-27T12:14:52-04:00"
DROPOUT_READING_TIME = "2026-09-27T12:14:48-04:00"


def dropout(
    alerts: tuple[str, ...] = ("SolarMeterComms",),
    solar: Any = 0.0,
    load: Any = -1752.0,
    retained: float = 2852.6,
    reading_time: Any = DROPOUT_READING_TIME,
    system_time: Any = DROPOUT_SYSTEM_TIME,
    location: str = "solar",
    drop: str | None = None,
) -> dict[str, Any]:
    """A 2026-09-27 dropout on 2x Powerwall 3 with a Wi-Fi Tesla Remote Meter:
    SOLAR 2852.6 -> 0 W, LOAD 1194.1 -> -1752.0 W, SITE unchanged, the meter's
    reading frozen 4 s before the gateway's clock."""
    power = {"site": -600.0, "battery": 0.0, "load": load, "solar": solar}
    if drop is not None:
        power.pop(drop)
    bus = {
        "SYNC": {},
        "MSA": {},
        "PINV": [],
        "ISLANDER": {
            "ISLAND_AcMeasurements": {"ISLAND_VL1N_Load": 120.0, "ISLAND_VL2N_Load": 120.0, "ISLAND_VL3N_Load": 0}
        },
        "PVAC": [{"packageSerialNumber": "PVACSN1", "PVAC_Status": {"PVAC_Vout": 240.0}}],
    }
    status = status_with(power, bus)
    status["control"]["alerts"]["active"] = list(alerts)
    if system_time is None:
        del status["system"]
    else:
        status["system"]["time"] = system_time
    remote = {f"{REMOTE_METER_DIN}:0": {**remote_ct(0, 11.9, retained, 121.0, location), "Timestamp": reading_time}}
    return aggregates(status, remote_meters=remote)


class TestHoldSolarThroughSolarMeterComms:
    @staticmethod
    def assert_untouched(data: dict[str, Any], solar: Any = 0.0, load: Any = -1752.0) -> None:
        assert data["solar"]["instant_power"] == solar
        assert data["load"]["instant_power"] == load
        assert "SolarMeterComms" not in data["solar"]["disclaimer"]

    def test_hold_applied(self) -> None:
        data = dropout()
        assert data["solar"]["instant_power"] == pytest.approx(2852.6)
        assert data["load"]["instant_power"] == pytest.approx(1100.6)
        assert data["site"]["instant_power"] == -600.0
        assert data["solar"]["disclaimer"] == (
            "solar: voltage from PVAC, current from Remote Meter; "
            "solar held from remote meter reading during SolarMeterComms (age 4s)"
        )
        assert data["solar"]["instant_average_current"] == pytest.approx(2852.6 / 240.0)
        assert data["solar"]["instant_total_current"] == pytest.approx(2852.6 / 240.0)
        assert data["load"]["instant_average_current"] == pytest.approx(1100.6 / 240.0)
        assert data["load"]["instant_total_current"] == pytest.approx(1100.6 / 240.0)

    @pytest.mark.parametrize(
        ("reading_time", "system_time", "age"),
        [
            ("2026-09-27T12:13:52-04:00", DROPOUT_SYSTEM_TIME, 60),  # exactly the max age
            ("2026-09-27T16:14:48Z", DROPOUT_SYSTEM_TIME, 4),
            ("2026-09-27T12:14:53-04:00", DROPOUT_SYSTEM_TIME, 0),  # newer than the status
            ("2026-09-27T12:15:52-04:00", DROPOUT_SYSTEM_TIME, 0),  # newer by exactly the max age
        ],
    )
    def test_hold_window(self, reading_time: str, system_time: str, age: int) -> None:
        data = dropout(reading_time=reading_time, system_time=system_time)
        assert data["solar"]["instant_power"] == pytest.approx(2852.6)
        assert f"during SolarMeterComms (age {age}s)" in data["solar"]["disclaimer"]

    def test_hold_applied_when_solar_reads_one_watt(self) -> None:
        data = dropout(solar=1.0, load=-1751.0)
        assert data["solar"]["instant_power"] == pytest.approx(2852.6)
        assert data["load"]["instant_power"] == pytest.approx(1100.6)

    @pytest.mark.parametrize(
        ("kwargs", "solar", "load"),
        [
            ({"alerts": ()}, 0.0, -1752.0),
            ({"solar": 2852.6, "load": 1194.1}, 2852.6, 1194.1),
            ({"solar": la.SOLAR_METER_HOLD_ZERO_W + 1, "load": -1741.0}, la.SOLAR_METER_HOLD_ZERO_W + 1, -1741.0),
            ({"solar": -1.0, "load": -1753.0}, -1.0, -1753.0),
            ({"solar": "x"}, "x", -1752.0),
            ({"reading_time": "2026-09-27T12:13:22-04:00"}, 0.0, -1752.0),  # 90 s old
            ({"reading_time": "2026-09-27T12:16:52-04:00"}, 0.0, -1752.0),  # 120 s ahead
            ({"reading_time": None}, 0.0, -1752.0),
            ({"reading_time": "not a time"}, 0.0, -1752.0),
            ({"system_time": None}, 0.0, -1752.0),
            ({"location": "load"}, 0.0, -1752.0),
            ({"retained": 0.0}, 0.0, -1752.0),
        ],
    )
    def test_not_applied(self, kwargs: dict[str, Any], solar: Any, load: Any) -> None:
        self.assert_untouched(dropout(**kwargs), solar, load)

    def test_solar_none_is_held(self) -> None:
        data = dropout(drop="solar")
        assert data["solar"]["instant_power"] == pytest.approx(2852.6)
        assert data["load"]["instant_power"] == pytest.approx(1100.6)

    def test_load_missing_holds_solar_and_leaves_load_alone(self) -> None:
        data = dropout(drop="load")
        assert data["solar"]["instant_power"] == pytest.approx(2852.6)
        assert data["load"]["instant_power"] is None

    def test_hold_helper_without_voltages_or_load(self) -> None:
        status = {"control": {"alerts": {"active": ["SolarMeterComms"]}}, "system": {"time": DROPOUT_SYSTEM_TIME}}
        remote = {"m:0": {**remote_ct(0, power=2852.6, location="solar"), "Timestamp": DROPOUT_READING_TIME}}
        loads: list[dict[str, Any]] = [
            {"instant_power": None, "instant_average_voltage": 240.0},
            {},
            {"instant_power": 5.0},
        ]
        for load in loads:
            data: dict[str, Any] = {
                "solar": {
                    "instant_power": 0,
                    "instant_average_voltage": None,
                    "instant_average_current": None,
                    "disclaimer": "",
                },
                "load": dict(load),
            }
            la._hold_solar_through_meter_comms(data, status, remote)
            assert data["solar"]["instant_power"] == pytest.approx(2852.6)
            assert data["solar"]["instant_average_current"] is None  # no voltage to divide by
            assert data["solar"]["disclaimer"] == (
                "solar held from remote meter reading during SolarMeterComms (age 4s)"
            )
            if load.get("instant_power") == 5.0:
                assert data["load"] == {"instant_power": pytest.approx(2857.6)}
            else:
                assert data["load"] == load

    def test_alerts_not_a_list(self) -> None:
        data = {"solar": {"instant_power": 0}, "load": {}}
        la._hold_solar_through_meter_comms(data, {"control": {"alerts": {"active": "SolarMeterComms"}}}, {})
        assert data == {"solar": {"instant_power": 0}, "load": {}}

    def test_error_in_hold_leaves_aggregates_intact(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*args: Any) -> None:
            raise RuntimeError("boom")

        monkeypatch.setattr(la, "_hold_solar_through_meter_comms", boom)
        self.assert_untouched(dropout())

    def test_no_remote_meter_site_untouched(self) -> None:
        status = status_with({"solar": 0.0, "load": -1752.0})
        status["control"]["alerts"]["active"] = ["SolarMeterComms"]
        self.assert_untouched(aggregates(status))

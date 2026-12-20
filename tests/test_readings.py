"""Readings derived from the /api/* answers (aiopytedapi.readings).

Many cases are ported from pypowerwall v0.25.0's tests (MIT, Jason A. Cox):
tests/unit/test_powerwall_core.py, test_parse_version.py,
test_strings_vitals_isolation.py and tests/tedapi/test_pw3_temperatures.py.
The golden values in fixtures/local_api/pw2_expected.json are what
pypowerwall 0.25.0's Powerwall methods answer for the same capture. Serial
numbers and DINs are made up.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from aiopytedapi import local_api as la
from aiopytedapi import readings as rd

FIXTURES = Path(__file__).parent / "fixtures" / "local_api"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


STATUS = load("pw2_device_controller.json")
CONFIG = load("pw2_config.json")
VITALS = load("pw2_vitals.json")
NEURIO = load("pw2_neurio_meters.json")
FIRMWARE = load("pw2_firmware.json")
EXPECTED = load("pw2_expected.json")["powerwall"]


class TestPypowerwallParity:
    def test_level_and_power(self) -> None:
        assert rd.battery_level(STATUS) == EXPECTED["level"]
        assert rd.battery_level(STATUS, scale=True) == EXPECTED["level_scaled"]
        aggregates = la.meters_aggregates(STATUS, CONFIG, neurio_meters=NEURIO)
        assert rd.power(aggregates) == EXPECTED["power"]
        assert rd.time_remaining(STATUS) == EXPECTED["time_remaining"]

    def test_grid_and_alerts(self) -> None:
        assert rd.grid_status(STATUS) == EXPECTED["grid_status"]
        assert rd.grid_status(STATUS, "numeric") == EXPECTED["grid_status_numeric"]
        assert rd.alerts(VITALS, STATUS) == EXPECTED["alerts"]

    def test_vitals_readings(self) -> None:
        assert rd.temps(VITALS) == EXPECTED["temps"]
        assert rd.strings(VITALS) == EXPECTED["strings"]
        blocks = la.battery_blocks_from_vitals(VITALS, CONFIG)
        system_status = la.api_system_status(STATUS, CONFIG, blocks=blocks, device_controller=STATUS)
        assert rd.battery_blocks(system_status, VITALS) == EXPECTED["battery_blocks"]

    def test_config_readings(self) -> None:
        assert rd.get_reserve(CONFIG) == EXPECTED["reserve"]
        assert rd.get_reserve(CONFIG, scale=False) == EXPECTED["reserve_raw"]
        assert rd.get_mode(CONFIG) == EXPECTED["mode"]
        assert rd.get_grid_charging(CONFIG) is EXPECTED["grid_charging"]
        assert rd.get_grid_export(CONFIG) == EXPECTED["grid_export"]

    def test_version(self) -> None:
        status = la.api_status(CONFIG, FIRMWARE)
        assert rd.version(status) == EXPECTED["version"]
        assert rd.version(status, int_value=True) == EXPECTED["version_int"]


# ── level, time remaining, power ─────────────────────────────────────


def soe_status(remaining: Any, full: Any = 100.0, load: Any = None) -> dict[str, Any]:
    status: dict[str, Any] = {
        "control": {"systemStatus": {"nominalEnergyRemainingWh": remaining, "nominalFullPackEnergyWh": full}}
    }
    if load is not None:
        status["control"]["meterAggregates"] = [{"location": "LOAD", "realPowerW": load}]
    return status


class TestLevel:
    @pytest.mark.parametrize(("raw", "app"), [(3.9, 0), (5.0, 0), (24.0, 20.0), (100.0, 100.0)])
    def test_scale_matches_tesla_app(self, raw: float, app: float) -> None:
        status = soe_status(raw)
        assert rd.battery_level(status) == pytest.approx(raw)
        scaled = rd.battery_level(status, scale=True)
        assert scaled == pytest.approx(app)
        assert isinstance(scaled, float)  # 0.0, not int 0

    def test_missing(self) -> None:
        assert rd.battery_level(None) is None
        assert rd.battery_level(soe_status(None), scale=True) is None

    def test_app_scale(self) -> None:
        assert rd.app_scale(24.0) == pytest.approx(20.0)
        assert rd.app_scale(0) == 0.0


class TestTimeRemaining:
    def test_hours(self) -> None:
        assert rd.time_remaining(soe_status(13500, 27000, load=1350)) == 10.0

    @pytest.mark.parametrize(
        "status",
        [
            None,
            soe_status(13500, load=0),
            soe_status(0, load=1350),
            soe_status(13500),
            soe_status("13500", load=1350),
            soe_status(13500, load="1350"),
        ],
    )
    def test_missing(self, status: Any) -> None:
        assert rd.time_remaining(status) is None


AGGREGATES = {
    "site": {"instant_power": 1000},
    "solar": {"instant_power": 2000},
    "battery": {"instant_power": -500},
    "load": {"instant_power": 1500},
}


class TestPower:
    def test_power(self) -> None:
        assert rd.power(AGGREGATES) == {"site": 1000, "solar": 2000, "battery": -500, "load": 1500}

    def test_missing_payload_reads_zero(self) -> None:
        assert rd.power(None) == {"site": 0.0, "solar": 0.0, "battery": 0.0, "load": 0.0}

    def test_reading_stops_at_first_missing_section(self) -> None:
        # pypowerwall's quirk: load is present but read as 0.0 after battery is missing
        partial = {"site": {"instant_power": 5}, "solar": {"instant_power": 6}, "load": {"instant_power": 7}}
        assert rd.power(partial) == {"site": 5, "solar": 6, "battery": 0.0, "load": 0.0}
        assert rd.power({"site": {}, "solar": {"instant_power": 6}})["solar"] == 0.0

    @pytest.mark.parametrize(
        ("sensor", "expected"),
        [("site", 1000), ("grid", 1000), ("solar", 2000), ("battery", -500), ("load", 1500), ("home", 1500)],
    )
    def test_fetch_power(self, sensor: str, expected: int) -> None:
        assert rd.fetch_power(AGGREGATES, sensor) == expected

    def test_fetch_power_verbose(self) -> None:
        assert rd.fetch_power(AGGREGATES, "home", verbose=True) == {"instant_power": 1500}
        assert rd.fetch_power(AGGREGATES, "generator", verbose=True) is None
        assert rd.fetch_power(None, "site", verbose=True) is None
        assert rd.fetch_power(AGGREGATES, "generator") is None


# ── grid status and alerts ───────────────────────────────────────────


def grid(state: str | None, active: list[str] | None = None) -> dict[str, Any]:
    return {
        "control": {"alerts": {"active": active or []}},
        "esCan": {"bus": {"ISLANDER": {"ISLAND_GridConnection": {"ISLAND_GridConnected": state}}}},
    }


class TestGridStatus:
    def test_types(self) -> None:
        status = grid("ISLAND_GridConnected_Connected")
        assert rd.grid_status(status) == "UP"
        assert rd.grid_status(status, output_type="numeric") == 1
        out = rd.grid_status(status, output_type="json")
        assert isinstance(out, str)
        assert json.loads(out) == {"grid_services_active": None, "grid_status": "SystemGridConnected"}
        assert out == json.dumps(json.loads(out), indent=4, sort_keys=True)

    def test_boolean_connection(self) -> None:
        # Firmware 27.2.0 sends true / false instead of the enum's name.
        assert rd.grid_status(grid(True)) == "UP"  # type: ignore[arg-type]
        assert rd.grid_status(grid(False)) == "DOWN"  # type: ignore[arg-type]

    def test_islanded(self) -> None:
        status = grid("ISLAND_GridConnected_Disconnected")
        assert rd.grid_status(status) == "DOWN"
        assert rd.grid_status(status, "numeric") == 0

    @pytest.mark.parametrize(
        ("state", "string", "numeric"),
        [
            ("SystemGridConnected", "UP", 1),
            ("SystemIslandedActive", "DOWN", 0),
            ("SystemTransitionToGrid", "SYNCING", -1),
            ("SystemTransitionToIsland", "SYNCING", -1),
            ("SystemIslandedReady", "SYNCING", -1),
            ("SystemMicroGridFaulted", "DOWN", 0),
            ("SystemWaitForUser", "DOWN", 0),
        ],
    )
    def test_map(self, state: str, string: str, numeric: int) -> None:
        assert rd.GRID_STATUS_MAP[state] == {"string": string, "numeric": numeric}

    def test_unknown(self) -> None:
        assert rd.grid_status(None) is None
        assert rd.grid_status(None, "json") is None
        assert rd.grid_status(grid(None)) is None

    def test_bad_output_type(self) -> None:
        with pytest.raises(ValueError, match="output_type"):
            rd.grid_status(grid("ISLAND_GridConnected_Connected"), "bogus")


class TestAlerts:
    STATUS = grid("ISLAND_GridConnected_Connected")

    def test_alertsonly_true_returns_strings(self) -> None:
        vitals = {
            "TETHC--X--SN123": {"alerts": ["ThermalFault", "ThermalFault"]},
            "TEPINV--Y--SN456": {"alerts": ["GridCodesWrite"]},
        }
        out = rd.alerts(vitals, self.STATUS)
        assert out == ["GridCodesWrite", "SystemConnectedToGrid", "ThermalFault"]

    def test_alertsonly_false_returns_device_entries(self) -> None:
        vitals = {
            "TETHC--X--SN123": {"alerts": ["ThermalFault"]},
            "TEPINV--Y--SN456": {"alerts": ["GridCodesWrite"]},
        }
        out = rd.alerts(vitals, self.STATUS, alertsonly=False)
        assert out == [
            "SystemConnectedToGrid",
            {"TEPINV--Y--SN456": "GridCodesWrite"},
            {"TETHC--X--SN123": "ThermalFault"},
        ]
        assert json.loads(json.dumps(out)) == out

    def test_malformed_vitals_skipped(self) -> None:
        vitals = {"A": None, "B": {"alerts": "x"}, "C": {"alerts": [1, "Ok"]}}
        assert rd.alerts(vitals) == ["Ok"]

    def test_islanded_and_grid_services(self) -> None:
        assert rd.alerts({}, grid("ISLAND_GridConnected_Disconnected")) == ["SystemIslandedActive"]
        payload = {"grid_services_active": True, "grid_status": "SystemGridConnected"}
        assert rd._alerts({}, payload, None, True) == ["GridServicesActive"]
        assert rd._alerts({}, {"grid_status": ""}, None, True) == []

    def test_solar_powerwall_fallback_without_vitals(self) -> None:
        solar_powerwall = {
            "pvac_alerts": {"PVAC_a001": True, "PVAC_a002": False},
            "pvs_alerts": {"PVS_a010": True, "PVS_a011": None},
        }
        assert rd.alerts(None, self.STATUS, solar_powerwall=solar_powerwall) == [
            "PVAC_a001",
            "PVS_a010",
            "SystemConnectedToGrid",
        ]
        # only with alertsonly
        assert rd.alerts({}, self.STATUS, solar_powerwall=solar_powerwall, alertsonly=False) == [
            "SystemConnectedToGrid"
        ]
        assert rd.alerts({}, None, solar_powerwall={"pvac_alerts": None}) == []

    def test_no_data(self) -> None:
        assert rd.alerts(None) == []


# ── temps, strings, battery blocks ───────────────────────────────────

LEADER_DIN = "1707000-11-L--TG0000000001"
FOLLOWER_DIN = "1707000-11-L--TG0000000002"
EXPANSION_DIN = "1807000-20-B--TG0000000003"


class TestTemps:
    def test_pw3_reports_pack_max_per_battery_in_vitals_order(self) -> None:
        vitals = {
            f"TEPOD--{LEADER_DIN}": {"HVP_PackTempMax": 39.7},
            f"TEPINV--{LEADER_DIN}": {"PCH_AmbientTemp": 45.4},
            f"TEPOD--{EXPANSION_DIN}": {"HVP_PackTempMax": 38.0},
            f"TEPOD--{FOLLOWER_DIN}": {"HVP_PackTempMax": 39.5},
        }
        assert list(rd.temps(vitals).items()) == [
            (f"TEPOD--{LEADER_DIN}", 39.7),
            (f"TEPOD--{EXPANSION_DIN}", 38.0),
            (f"TEPOD--{FOLLOWER_DIN}", 39.5),
        ]

    def test_inverter_temps_never_feed_temps(self) -> None:
        assert rd.temps({f"TEPINV--{LEADER_DIN}": {"PCH_AmbientTemp": 45.4, "PCH_heatsinkTemp": 50.1}}) == {}

    def test_missing_reading_keeps_its_position(self) -> None:
        vitals = {
            f"TEPOD--{LEADER_DIN}": {"HVP_PackTempMax": None},
            f"TEPOD--{FOLLOWER_DIN}": {"HVP_PackTempMax": 39.5},
        }
        assert list(rd.temps(vitals).items()) == [(f"TEPOD--{LEADER_DIN}", None), (f"TEPOD--{FOLLOWER_DIN}", 39.5)]

    def test_pw3_without_reading_stays_empty(self) -> None:
        assert rd.temps({f"TEPOD--{LEADER_DIN}": {"HVP_PackTempMax": None}}) == {}

    def test_pw2(self) -> None:
        vitals = {
            "TETHC--1092170-03-E--TG1": {"THC_AmbientTemp": 22.5},
            "TETHC--1092170-03-E--TG2": {"THC_AmbientTemp": None},
            "TETHC--1092170-03-E--TG3": None,
            "TEPOD--1081100-10-U--TG1": {"POD_nom_energy_remaining": 1000},
            5: {},
        }
        assert rd.temps(vitals) == {
            "TETHC--1092170-03-E--TG1": 22.5,
            "TETHC--1092170-03-E--TG2": None,
            "TETHC--1092170-03-E--TG3": None,
        }

    def test_no_vitals(self) -> None:
        assert rd.temps(None) == {}


PW3_PVAC = "PVAC--1707000-11-L--TG0002"
STRING_VITALS: dict[str, Any] = {
    "STSTSM--1232100-00-E--TG0001": {"partNumber": "1232100-00-E"},
    # Powerwall 2 style: PVAC/PVS pair with 4 strings
    "PVAC--1538100-00-F--CN1": {
        "PVAC_Pout": 1500.0,
        "PVAC_State": "PVAC_Active",
        "PVAC_PVCurrent_A": 1.5,
        "PVAC_PVCurrent_B": 0.0,
        "PVAC_PVCurrent_C": 2.0,
        "PVAC_PVCurrent_D": 1.0,
        "PVAC_PVMeasuredPower_A": 450.0,
        "PVAC_PVMeasuredPower_B": 0.0,
        "PVAC_PVMeasuredPower_C": 600.0,
        "PVAC_PVMeasuredPower_D": 300.0,
        "PVAC_PVMeasuredVoltage_A": 300.0,
        "PVAC_PVMeasuredVoltage_B": 0.0,
        "PVAC_PVMeasuredVoltage_C": 300.0,
        "PVAC_PVMeasuredVoltage_D": 300.0,
        "PVAC_PvState_A": "PV_Active",
        "PVAC_PvState_B": "PV_Disabled",
        "PVAC_PvState_C": "PV_Active",
        "PVAC_PvState_D": "PV_Active",
    },
    "PVS--1538100-00-F--CN1": {
        "PVS_State": "PVS_Active",
        "PVS_vLL": 240.0,
        "PVS_StringA_Connected": True,
        "PVS_StringB_Connected": False,
        "PVS_StringC_Connected": True,
        "PVS_StringD_Connected": True,
    },
    # Powerwall 3 style: PVAC/PVS pair with strings A-F
    PW3_PVAC: {
        "PVAC_Pout": 2500,
        "PVAC_PVCurrent_E": 3.1,
        "PVAC_PVMeasuredVoltage_E": 350.0,
        "PVAC_PVMeasuredPower_E": 1085.0,
        "PVAC_PVCurrent_F": 2.9,
        "PVAC_PVMeasuredVoltage_F": 351.0,
        "PVAC_PVMeasuredPower_F": 1017.9,
    },
    "PVS--1707000-11-L--TG0002": {
        "PVS_StringA_Connected": True,
        "PVS_StringB_Connected": True,
        "PVS_StringC_Connected": False,
        "PVS_StringD_Connected": False,
        "PVS_StringE_Connected": True,
        "PVS_StringF_Connected": True,
    },
    # PVAC without a PVS partner
    "PVAC--1538100-00-F--CN3": {"PVAC_PVCurrent_A": 0.5, "PVAC_PVMeasuredVoltage_A": 200.0},
}

# json.dumps(strings()) from pypowerwall 0.25.0, key order included
EXPECTED_SIMPLE = (
    '{"A": {"Current": 1.5, "Power": 450.0, "Voltage": 300.0, "State": "PV_Active", "Connected": true}, '
    '"B": {"Current": 0.0, "Power": 0.0, "Voltage": 0.0, "State": "PV_Disabled", "Connected": false}, '
    '"C": {"Current": 2.0, "Power": 600.0, "Voltage": 300.0, "State": "PV_Active", "Connected": true}, '
    '"D": {"Current": 1.0, "Power": 300.0, "Voltage": 300.0, "State": "PV_Active", "Connected": true}, '
    '"E1": {"Current": 3.1, "Voltage": 350.0, "Power": 1085.0, "Connected": true}, '
    '"F1": {"Current": 2.9, "Voltage": 351.0, "Power": 1017.9, "Connected": true}, '
    '"A1": {"Connected": true}, "B1": {"Connected": true}, "C1": {"Connected": false}, '
    '"D1": {"Connected": false}, "A2": {"Current": 0.5, "Voltage": 200.0}}'
)
EXPECTED_VERBOSE = (
    '{"PVAC--1538100-00-F--CN1": {"PVAC_Pout": 1500.0, "PVAC_PVCurrent_A": 1.5, "PVAC_PVCurrent_B": 0.0, '
    '"PVAC_PVCurrent_C": 2.0, "PVAC_PVCurrent_D": 1.0, "PVAC_PVMeasuredPower_A": 450.0, '
    '"PVAC_PVMeasuredPower_B": 0.0, "PVAC_PVMeasuredPower_C": 600.0, "PVAC_PVMeasuredPower_D": 300.0, '
    '"PVAC_PVMeasuredVoltage_A": 300.0, "PVAC_PVMeasuredVoltage_B": 0.0, "PVAC_PVMeasuredVoltage_C": 300.0, '
    '"PVAC_PVMeasuredVoltage_D": 300.0, "PVAC_PvState_A": "PV_Active", "PVAC_PvState_B": "PV_Disabled", '
    '"PVAC_PvState_C": "PV_Active", "PVAC_PvState_D": "PV_Active", "PVS_StringA_Connected": true, '
    '"PVS_StringB_Connected": false, "PVS_StringC_Connected": true, "PVS_StringD_Connected": true}, '
    '"PVAC--1707000-11-L--TG0002": {"PVAC_Pout": 2500, "PVAC_PVCurrent_E": 3.1, "PVAC_PVMeasuredVoltage_E": 350.0, '
    '"PVAC_PVMeasuredPower_E": 1085.0, "PVAC_PVCurrent_F": 2.9, "PVAC_PVMeasuredVoltage_F": 351.0, '
    '"PVAC_PVMeasuredPower_F": 1017.9, "PVS_StringA_Connected": true, "PVS_StringB_Connected": true, '
    '"PVS_StringC_Connected": false, "PVS_StringD_Connected": false, "PVS_StringE_Connected": true, '
    '"PVS_StringF_Connected": true}, '
    '"PVAC--1538100-00-F--CN3": {"PVAC_Pout": null, "PVAC_PVCurrent_A": 0.5, "PVAC_PVMeasuredVoltage_A": 200.0}}'
)


class TestStrings:
    @pytest.mark.parametrize(("verbose", "expected"), [(False, EXPECTED_SIMPLE), (True, EXPECTED_VERBOSE)])
    def test_output_pinned(self, verbose: bool, expected: str) -> None:
        assert json.dumps(rd.strings(STRING_VITALS, verbose=verbose)) == expected

    @pytest.mark.parametrize("verbose", [False, True])
    def test_vitals_not_modified(self, verbose: bool) -> None:
        cached = copy.deepcopy(STRING_VITALS)
        rd.strings(cached, verbose=verbose)
        assert json.dumps(rd.strings(cached, verbose=verbose)) == json.dumps(rd.strings(STRING_VITALS, verbose=verbose))
        assert cached == STRING_VITALS
        assert not any(k.startswith("PVS_String") for k in cached[PW3_PVAC])

    def test_reading_names(self) -> None:
        assert rd._string_reading("PVS_StringA_Connected") == ("A", "Connected")
        assert rd._string_reading("PVAC_PVOther_B") == ("B", "Unknown")

    def test_malformed_blocks_skipped(self) -> None:
        vitals = {"PVAC--a--b": None, 5: {}, "PVACX--a--b": {"PVAC_PVCurrent_A": 1}, "PVAC--c--d": {"x": 1}}
        assert rd.strings(vitals) == {}

    def test_ninth_inverter_wraps_to_no_suffix(self) -> None:
        vitals = {f"PVAC--p--S{i}": {"PVAC_PVCurrent_A": float(i)} for i in range(10)}
        result = rd.strings(vitals)
        assert result["A"] == {"Current": 9.0}  # 10th inverter overwrites the first
        assert result["A1"] == {"Current": 1.0}
        assert result["A8"] == {"Current": 8.0}

    def test_from_solar_powerwall_without_vitals(self) -> None:
        string_vitals = [
            {"string_id": i, "connected": True, "measured_voltage": 300.0 + i, "current": 1.0, "measured_power": 300}
            for i in range(6)
        ]
        solar_powerwall = {"pvac_status": {"string_vitals": [*string_vitals, "x"]}}
        result = rd.strings({}, solar_powerwall=solar_powerwall)
        assert list(result) == ["A", "B", "C", "D", "A1", "B1"]
        assert result["B1"] == {"Connected": True, "Voltage": 305.0, "Current": 1.0, "Power": 300}

    def test_solar_powerwall_extras_beyond_36_dropped(self) -> None:
        solar_powerwall = {"pvac_status": {"string_vitals": [{"connected": False}] * 40}}
        result = rd.strings(None, solar_powerwall=solar_powerwall)
        assert len(result) == 36
        assert list(result)[-1] == "D8"

    @pytest.mark.parametrize("solar_powerwall", [None, {}, {"pvac_status": {"string_vitals": None}}])
    def test_nothing(self, solar_powerwall: Any) -> None:
        assert rd.strings(None, solar_powerwall=solar_powerwall) == {}


class TestBatteryBlocks:
    def test_merges_thc_values(self) -> None:
        system_status = {
            "battery_blocks": [
                {"PackageSerialNumber": "TG1", "PackagePartNumber": "1092170-03-E", "p_out": 10},
                "x",
            ]
        }
        vitals = {
            "TETHC--1092170-03-E--TG1": {"THC_State": "THC_STATE_AUTONOMOUSCONTROL", "THC_AmbientTemp": 22.5},
            "TETHC--1092170-03-E--TG2": None,
            "TETHC--short": {},
            "TEPOD--1092170-03-E--TG1": {},
            7: {},
        }
        assert rd.battery_blocks(system_status, vitals) == {
            "TG1": {
                "PackagePartNumber": "1092170-03-E",
                "p_out": 10,
                "THC_State": "THC_STATE_AUTONOMOUSCONTROL",
                "temperature": 22.5,
            },
            "TG2": {"THC_State": None, "temperature": None},
        }

    def test_no_system_status(self) -> None:
        assert rd.battery_blocks(None, VITALS) is None

    def test_no_blocks_or_vitals(self) -> None:
        assert rd.battery_blocks({"battery_blocks": None}, None) == {}


# ── config.json readings ─────────────────────────────────────────────


def config(reserve: Any = 24.0, mode: Any = "self_consumption", **site_info: Any) -> dict[str, Any]:
    return {"default_real_mode": mode, "site_info": {"backup_reserve_percent": reserve, **site_info}}


class TestReserveAndMode:
    def test_reserve_and_mode(self) -> None:
        assert rd.get_reserve(config()) == pytest.approx(20)
        assert rd.get_reserve(config(), scale=False) == 24.0
        assert rd.get_mode(config()) == "self_consumption"

    def test_low_reserve_never_negative(self) -> None:
        assert rd.get_reserve(config(3)) == 0
        assert rd.get_reserve(config("40"), scale=False) == 40.0

    @pytest.mark.parametrize("cfg", [None, {}, config(None), config("x"), config([1])])
    def test_reserve_none(self, cfg: Any) -> None:
        # solar-only site: no reserve
        assert rd.get_reserve(cfg) is None
        assert rd.get_reserve(cfg, scale=False) is None

    @pytest.mark.parametrize("cfg", [None, {}, config(mode=""), config(mode=None)])
    def test_mode_none(self, cfg: Any) -> None:
        assert rd.get_mode(cfg) is None


class TestGridSettings:
    @pytest.mark.parametrize(("disallow", "expected"), [(True, False), (False, True), (None, True)])
    def test_grid_charging(self, disallow: Any, expected: bool) -> None:
        cfg = config(disallow_charge_from_grid_with_solar_installed=disallow)
        assert rd.get_grid_charging(cfg) is expected

    def test_grid_charging_unset(self) -> None:
        assert rd.get_grid_charging({}) is True
        assert rd.get_grid_charging(None) is None

    @pytest.mark.parametrize(("rule", "expected"), [("never", "never"), ("pv_only", "pv_only"), (None, "battery_ok")])
    def test_grid_export(self, rule: Any, expected: str) -> None:
        assert rd.get_grid_export(config(customer_preferred_export_rule=rule)) == expected

    def test_grid_export_unset(self) -> None:
        assert rd.get_grid_export({}) == "battery_ok"
        assert rd.get_grid_export(None) is None


# ── version, uptime, site name ───────────────────────────────────────


class TestParseVersion:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("1.2.3", 3 + 2 * 100 + 1 * 10000),
            ("2.5", 5 * 100 + 2 * 10000),
            ("v23.44.1-build", 1 + 44 * 100 + 23 * 10000),
            ("26.34.0 7d702867", 263400),
            ("23.44.0.1", 23440001),
        ],
    )
    def test_values(self, text: str, expected: int) -> None:
        assert rd.parse_version(text) == expected

    @pytest.mark.parametrize("text", [None, "unknown", "", 12345, "1..2"])
    def test_none(self, text: Any) -> None:
        assert rd.parse_version(text) is None


STATUS_ANSWER = {"version": "26.34.0 7d702867", "up_time_seconds": "398h29m44.192s"}


class TestStatusReadings:
    def test_version(self) -> None:
        assert rd.version(STATUS_ANSWER) == "26.34.0 7d702867"
        assert rd.version(STATUS_ANSWER, int_value=True) == 263400
        assert rd.version(None) is None
        assert rd.version(None, int_value=True) is None

    def test_uptime(self) -> None:
        assert rd.uptime(STATUS_ANSWER) == "398h29m44.192s"
        assert rd.uptime(None) is None

    def test_site_name(self) -> None:
        assert rd.site_name({"site_info": {"site_name": "Test Site"}}) == "Test Site"
        assert rd.site_name({"site_info": {"site_name": 5}}) is None
        assert rd.site_name(None) is None


class TestTouStrategyAndSolarCurtailment:
    def test_tou_strategy(self) -> None:
        assert rd.get_tou_strategy({"strategy": {"TOU_mode": "economic"}}) == "economic"

    @pytest.mark.parametrize(
        "cfg",
        [
            {},
            {"strategy": {}},
            {"strategy": None},
            {"strategy": {"TOU_mode": ""}},
            {"strategy": {"TOU_mode": 3}},
            None,
            [],
        ],
    )
    def test_tou_strategy_absent_or_wrong_type(self, cfg: Any) -> None:
        assert rd.get_tou_strategy(cfg) is None

    def test_solar_curtailment_on(self) -> None:
        assert rd.get_solar_curtailment(config(on_grid_solar_curtailment_enabled=True)) is True

    def test_solar_curtailment_off_or_absent_is_false(self) -> None:
        assert rd.get_solar_curtailment(config(on_grid_solar_curtailment_enabled=False)) is False
        assert rd.get_solar_curtailment(config()) is False
        assert rd.get_solar_curtailment({"site_info": {}}) is False

    @pytest.mark.parametrize("cfg", [{}, {"site_info": None}, {"site_info": []}, None, "x"])
    def test_solar_curtailment_without_site_info_is_none(self, cfg: Any) -> None:
        assert rd.get_solar_curtailment(cfg) is None

    @pytest.mark.parametrize("value", ["true", 1, None])
    def test_solar_curtailment_wrong_type_is_none(self, value: Any) -> None:
        assert rd.get_solar_curtailment(config(on_grid_solar_curtailment_enabled=value)) is None

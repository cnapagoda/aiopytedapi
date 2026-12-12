"""Vitals, Powerwall 3 vitals, battery blocks, fans and gateway uptime.

The golden tests compare against ``fixtures/pypowerwall_expected.json``:
pypowerwall v0.25.0's TEDAPI output for the same inputs, key order included,
so a consumer switching from pypowerwall sees the same dicts. The other tests
are ported from pypowerwall's tedapi tests (MIT, Jason A. Cox).
"""

from __future__ import annotations

import copy
import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from aiopytedapi.vitals import (
    GATEWAY_START_TIME_TOLERANCE_S,
    PW3_EXTRA_SIGNAL_NAMES,
    _pw2_msa_module_pairing,
    battery_blocks,
    build_blocks,
    build_pw3_vitals,
    build_vitals,
    component_signal_value,
    extract_fan_speeds,
    extract_pw3_fan_speeds,
    fan_speeds,
    gateway_uptime,
    parse_gateway_time,
    signal_value,
    sync_uptime_ms,
)

from .vitals_sites import (
    EXPANSION,
    FIXTURES,
    FOLLOWER,
    GATEWAY_VIN,
    LEADER,
    PACKAGES,
    PW2_DEVICE_CONTROLLER,
    PW2_PART,
    pw2_config,
    pw2_device_controller,
    pw3_components,
    pw3_config,
    pw3_device_controller,
    pw3_site_components,
    sig,
    tepod_component,
)

EXPECTED: dict[str, Any] = json.loads((FIXTURES / "pypowerwall_expected.json").read_text(encoding="utf-8"))


def ordered(value: Any) -> Any:
    """A structure whose equality also checks dict key order."""
    if isinstance(value, dict):
        return [(key, ordered(item)) for key, item in value.items()]
    if isinstance(value, (list, tuple)):
        return [ordered(item) for item in value]
    return (type(value).__name__, value)


def normalized(value: Any) -> Any:
    """As pypowerwall's output was stored: JSON, header values blanked."""
    value = json.loads(json.dumps(value))
    if isinstance(value, dict) and "VITALS" in value:
        value["VITALS"].update(timestamp=0, gateway=None, pyPowerwall=None)
    return value


def vitals_of(device_controller: Any, config: Any = None, **kwargs: Any) -> dict[str, Any]:
    result = build_vitals(device_controller, {"vin": GATEWAY_VIN} if config is None else config, **kwargs)
    assert result is not None
    return result


# ── Parity with pypowerwall ──────────────────────────────────────────


def pw3_vitals() -> dict[str, Any]:
    result = build_pw3_vitals(pw3_config(), pw3_site_components())
    assert result is not None
    return result


@pytest.mark.parametrize(
    ("name", "build"),
    [
        ("pw2_vitals", lambda: build_vitals(pw2_device_controller(), pw2_config())),
        ("pw2_fixture_vitals", lambda: build_vitals(PW2_DEVICE_CONTROLLER, {"vin": GATEWAY_VIN})),
        ("pw3_components_vitals", pw3_vitals),
        ("pw3_vitals", lambda: build_vitals(pw3_device_controller(), pw3_config(), pw3_vitals=pw3_vitals())),
        ("pw2_blocks", lambda: build_blocks(build_vitals(pw2_device_controller(), pw2_config()), pw2_config())),
        (
            "pw2_fixture_blocks",
            lambda: build_blocks(build_vitals(PW2_DEVICE_CONTROLLER, {"vin": GATEWAY_VIN}), {"vin": GATEWAY_VIN}),
        ),
        (
            "pw3_blocks",
            lambda: build_blocks(
                build_vitals(pw3_device_controller(), pw3_config(), pw3_vitals=pw3_vitals()), pw3_config()
            ),
        ),
        ("fan_speeds", lambda: fan_speeds(pw2_device_controller(), pw3_vitals())),
    ],
)
def test_matches_pypowerwall(name: str, build: Any) -> None:
    result = normalized(build())
    if name == "fan_speeds":
        # pypowerwall reads the PVAC_Logging fans in set order (random per
        # process); this port uses a fixed order
        assert (list(result), result) == (list(EXPECTED[name]), EXPECTED[name])
    else:
        assert ordered(result) == ordered(EXPECTED[name])


def test_inputs_are_not_modified() -> None:
    controller, config, components = pw2_device_controller(), pw2_config(), pw3_site_components()
    before = copy.deepcopy((controller, config, components))
    build_vitals(controller, config, pw3_vitals=build_pw3_vitals(config, components))
    build_blocks(build_vitals(controller, config), config)
    assert (controller, config, components) == before


# ── Vitals ───────────────────────────────────────────────────────────


def test_header() -> None:
    from aiopytedapi import __version__

    header = vitals_of(PW2_DEVICE_CONTROLLER, host="192.0.2.10", timestamp=12.5)["VITALS"]
    assert header == {
        "text": "Device vitals generated from Tesla Powerwall Gateway TEDAPI",
        "timestamp": 12.5,
        "gateway": "192.0.2.10",
        "pyPowerwall": __version__,
    }
    assert isinstance(vitals_of(PW2_DEVICE_CONTROLLER)["VITALS"]["timestamp"], float)


@pytest.mark.parametrize(("controller", "config"), [(None, {}), ({}, None), ([], {}), ({}, "x")])
def test_missing_payloads(controller: Any, config: Any) -> None:
    assert build_vitals(controller, config) is None


def test_empty_payloads_keep_the_gateway_blocks() -> None:
    # pypowerwall emits TESYNC--None--None and TESLA--None without a SYNC/MSA
    # device: TESLA--None's componentParentDin is the one place the gateway
    # DIN appears, and consumers depend on it.
    vitals = vitals_of({}, {})
    assert list(vitals) == ["VITALS", "STSTSM--None", "TESLA--None", "TESYNC--None--None"]
    assert vitals["STSTSM--None"]["partNumber"] is None
    vitals = vitals_of({"esCan": {"bus": {"SYNC": [], "MSA": "junk"}}, "components": {"msa": None}})
    assert vitals["TESLA--None"]["componentParentDin"] == f"STSTSM--{GATEWAY_VIN}"
    assert vitals["STSTSM--" + GATEWAY_VIN]["serialNumber"] == "GATEWAY_SERIAL"


def test_backup_switch_from_es_can() -> None:
    msa = {"packagePartNumber": "MSAPN", "packageSerialNumber": "MSASN", "alerts": {"active": ["A"]}}
    vitals = vitals_of({"esCan": {"bus": {"MSA": msa}}})
    assert vitals["TEMSA--MSAPN--MSASN"]["alerts"] == ["A"]
    assert vitals["TEMSA--MSAPN--MSASN"]["METER_Z_CTA_I"] is None
    assert "TESLA--MSASN" in vitals


def test_pod_and_pinv_lists_shorter_than_thc() -> None:
    thc = {"packagePartNumber": "X1", "packageSerialNumber": "S1", "alerts": {"active": []}}
    controller = {"esCan": {"bus": {"THC": [thc, {"packageSerialNumber": ""}, "junk"], "POD": [], "PINV": None}}}
    vitals = vitals_of(controller)
    assert vitals["TEPOD--X1--S1"]["POD_nom_energy_remaining"] is None
    assert vitals["TEPOD--X1--S1"]["POD_nom_energy_to_be_charged"] is None
    assert vitals["TEPINV--X1--S1"]["PINV_Pout"] is None
    assert [k for k in vitals if k.startswith("TETHC--")] == ["TETHC--X1--S1"]


def test_pinv_values_from_the_pinv_entry() -> None:
    controller = {
        "esCan": {
            "bus": {
                "THC": [{"packagePartNumber": "X1", "packageSerialNumber": "S1"}],
                "POD": [{"POD_EnergyStatus": {"POD_nom_energy_remaining": 1000, "POD_nom_full_pack_energy": 2000}}],
                "PINV": [{"PINV_Status": {"PINV_GridState": "Grid_Compliant", "PINV_State": "PINV_GridFollowing"}}],
            }
        }
    }
    vitals = vitals_of(controller)
    assert vitals["TEPINV--X1--S1"]["PINV_GridState"] == "Grid_Compliant"
    assert vitals["TEPINV--X1--S1"]["PINV_State"] == "PINV_GridFollowing"
    assert vitals["TEPOD--X1--S1"]["POD_nom_energy_to_be_charged"] == 1000


def test_pvac_with_missing_readings() -> None:
    # A PV inverter whose logging is missing or null: no power, no exception;
    # no PVS entry for it: PvState stays None; solars malformed: no nameplate
    controller = {
        "esCan": {
            "bus": {
                "PVAC": [
                    {"packagePartNumber": "P", "packageSerialNumber": "S1", "PVAC_Logging": None},
                    {"packagePartNumber": "P", "packageSerialNumber": "S2", "PVAC_Logging": {"PVAC_PVCurrent_A": 1}},
                ],
                "PVS": None,
            }
        }
    }
    vitals = vitals_of(controller, {"vin": GATEWAY_VIN, "solars": [None, {"brand": "acme"}]})
    pvac = vitals["PVAC--P--S1"]
    assert pvac["PVAC_PVMeasuredPower_A"] is None and pvac["PVAC_PvState_A"] is None
    assert "PVAC_Fan_Speed_Actual_RPM" not in pvac
    assert not [k for k in vitals if k.startswith("PVS--")]
    assert vitals["TESLA--P--S1"]["manufacturer"] == "TESLA"
    assert vitals["TESLA--P--S1"]["pvInverterAttributes"] == {"nameplateRealPowerW": None}
    assert vitals["TESLA--P--S2"]["manufacturer"] == "ACME"


def test_pw3_vitals_merged_last() -> None:
    extra = {"TESYNC--None--None": {"replaced": True}, "TEPOD--X": {}}
    vitals = vitals_of({}, pw3_vitals=extra)
    assert vitals["TESYNC--None--None"] == {"replaced": True}
    assert list(vitals)[-1] == "TEPOD--X"


# ── Powerwall 2 MSA signals ──────────────────────────────────────────

PW2_NAMES = [
    "PINV_EnergyCharged",
    "PINV_EnergyDischarged",
    "PINV_LifetimeEnergyCharged",
    "PINV_LifetimeEnergyDischarged",
    "PINV_HeatsinkTemp",
    "PINV_PllFrequency",
    "PINV_PllLocked",
    "PINV_Qout",
    "PINV_ReadyForGridForming",
    "PINV_HardwareEnableLine",
    "PINV_PowerLimiter",
    "THC_State",
    "SYNC_ExternallyPowered",
    "SYNC_SiteSwitchEnabled",
]
PINV_MSA_KEYS = [n for n in PW2_NAMES if n.startswith("PINV_")]


def msa_value(serial: str, name: str) -> Any:
    component = next(c for c in PW2_DEVICE_CONTROLLER["components"]["msa"] if c["serialNumber"] == serial)
    return signal_value(next(s for s in component["signals"] if s["name"] == name))


def tepinv(vitals: dict[str, Any], n: int) -> dict[str, Any]:
    block: dict[str, Any] = vitals[f"TEPINV--{PW2_PART[n]}--PACKAGE_SERIAL_{n}"]
    return block


def thc(serial: str) -> dict[str, Any]:
    return {"partNumber": "1092170-05-J", "serialNumber": serial, "signals": [{"name": "THC_AmbientTemp", "value": 30}]}


def pinv(serial: str) -> dict[str, Any]:
    return {
        "partNumber": "1081100-10-Q",
        "serialNumber": serial,
        "signals": [{"name": "PINV_EnergyCharged", "value": 1}],
    }


def empty(*names: str) -> dict[str, Any]:
    return {"partNumber": "", "serialNumber": "", "signals": [{"name": n, "value": None} for n in names]}


def test_tepinv_filled_from_its_own_module() -> None:
    vitals = vitals_of(copy.deepcopy(PW2_DEVICE_CONTROLLER))
    for n in range(1, 5):
        for key in PINV_MSA_KEYS:
            assert tepinv(vitals, n)[key] == msa_value(f"MODULE_SERIAL_{n}", key), (n, key)
    values = [msa_value(f"MODULE_SERIAL_{n}", "PINV_EnergyCharged") for n in range(1, 5)]
    assert len(set(values)) == 4  # a wrong pairing couldn't pass


def test_values_as_delivered() -> None:
    vitals = vitals_of(PW2_DEVICE_CONTROLLER)
    block = tepinv(vitals, 1)
    assert block["PINV_PllLocked"] is True  # boolValue, not value
    assert block["PINV_PowerLimiter"] is None
    for n in range(1, 5):
        tethc = vitals[f"TETHC--{PW2_PART[n]}--PACKAGE_SERIAL_{n}"]
        assert tethc["THC_State"] == msa_value(f"PACKAGE_SERIAL_{n}", "THC_State")
    sync = vitals["TESYNC--1118431-00-L--GATEWAY_SERIAL"]
    assert sync["SYNC_ExternallyPowered"] is False  # boolValue False must not become None
    assert sync["SYNC_SiteSwitchEnabled"] is False


def test_tepod_available_power_from_its_module() -> None:
    vitals = vitals_of(pw2_device_controller())
    pod1 = vitals[f"TEPOD--{PW2_PART[1]}--PACKAGE_SERIAL_1"]
    pod2 = vitals[f"TEPOD--{PW2_PART[2]}--PACKAGE_SERIAL_2"]
    assert pod1["POD_available_charge_power"] is None
    assert (pod2["POD_available_charge_power"], pod2["POD_available_dischg_power"]) == (7000, 8570)
    assert all(not key.startswith("POD_") for key in tepinv(vitals, 2))


def test_pw2_cell_temperatures_follow_the_paired_module() -> None:
    controller = pw2_device_controller()
    modules = controller["components"]["msa"]
    modules.append(tepod_component("MODULE_SERIAL_3"))
    for module in modules:
        if module.get("serialNumber") == "MODULE_SERIAL_2" and any(
            signal["name"].startswith("POD_") for signal in module["signals"]
        ):
            module["signals"].extend(
                [
                    {"name": "POD_MinCellTemp", "value": 18.5},
                    {"name": "POD_MaxCellTemp", "value": 34.2},
                ]
            )
        elif module.get("serialNumber") == "MODULE_SERIAL_3" and any(
            signal["name"].startswith("POD_") for signal in module["signals"]
        ):
            module["signals"].extend(
                [
                    {"name": "POD_MinCellTemp", "value": -2},
                    {"name": "POD_MaxCellTemp", "value": 0},
                ]
            )
    vitals = vitals_of(controller)
    second = vitals[f"TEPOD--{PW2_PART[2]}--PACKAGE_SERIAL_2"]
    third = vitals[f"TEPOD--{PW2_PART[3]}--PACKAGE_SERIAL_3"]
    assert (second["POD_MinCellTemp"], second["POD_MaxCellTemp"]) == (18.5, 34.2)
    assert (third["POD_MinCellTemp"], third["POD_MaxCellTemp"]) == (-2, 0)
    assert "POD_MinCellTemp" not in vitals[f"TEPOD--{PW2_PART[1]}--PACKAGE_SERIAL_1"]


def test_tepod_without_a_paired_module_stays_none() -> None:
    controller = copy.deepcopy(PW2_DEVICE_CONTROLLER)
    controller["components"]["msa"].append(tepod_component("UNKNOWN_MODULE"))
    assert vitals_of(controller)[f"TEPOD--{PW2_PART[1]}--PACKAGE_SERIAL_1"]["POD_available_charge_power"] is None


def test_ambiguous_pairing_leaves_module_values_none() -> None:
    controller = copy.deepcopy(PW2_DEVICE_CONTROLLER)
    msa = controller["components"]["msa"]
    i = next(i for i, c in enumerate(msa) if c["serialNumber"] == "MODULE_SERIAL_2")
    msa[i], msa[i - 1] = msa[i - 1], msa[i]  # module 2 now precedes package 2
    vitals = vitals_of(controller)
    for n in range(1, 5):
        assert all(tepinv(vitals, n)[key] is None for key in PINV_MSA_KEYS), n
    assert vitals[f"TETHC--{PW2_PART[1]}--PACKAGE_SERIAL_1"]["THC_State"] is not None


def test_every_other_key_unchanged_without_the_extras() -> None:
    stripped = copy.deepcopy(PW2_DEVICE_CONTROLLER)
    for component in stripped["components"]["msa"]:
        component["signals"] = [s for s in component["signals"] if s["name"] not in PW2_NAMES]
    with_extras, without = vitals_of(PW2_DEVICE_CONTROLLER), vitals_of(stripped)
    assert with_extras.keys() == without.keys()
    for name, block in without.items():
        if name == "VITALS":
            continue
        for key, value in block.items():
            assert value is None if key in PW2_NAMES else with_extras[name][key] == value, (name, key)


def test_sync_value_not_masked_by_a_null_echo() -> None:
    controller = copy.deepcopy(PW2_DEVICE_CONTROLLER)
    gateway = next(c for c in controller["components"]["msa"] if c["serialNumber"] == "GATEWAY_SERIAL")
    gateway["signals"] = [sig("SYNC_ExternallyPowered")]
    assert vitals_of(controller)["TESYNC--1118431-00-L--GATEWAY_SERIAL"]["SYNC_ExternallyPowered"] is False


def test_sync_on_a_site_without_powerwall_2() -> None:
    vitals = vitals_of(pw3_device_controller())
    sync = vitals["TESYNC--1232100-00-E--GW2_SERIAL"]
    assert sync["SYNC_ExternallyPowered"] is False and sync["SYNC_Uptime"] == 1434584192
    assert sync["METER_X_CTA_I"] == 3.2 and sync["ISLAND_GridConnected"] == "ISLAND_GridConnected_Connected"
    assert not [k for k in vitals if k.startswith(("TEPINV--", "TETHC--", "PVAC--"))]
    temsa = vitals["TEMSA--1624171-00-E--MSA_SERIAL"]
    assert (temsa["METER_Z_CTA_I"], temsa["METER_Z_VL1N"], temsa["METER_Z_VL2N"]) == (1.5, 121.3, None)


def test_no_msa_at_all() -> None:
    controller = copy.deepcopy(PW2_DEVICE_CONTROLLER)
    controller["components"] = None
    assert all(tepinv(vitals_of(controller), 1)[key] is None for key in PINV_MSA_KEYS)


def test_fixture_pairing() -> None:
    pairs = _pw2_msa_module_pairing(PW2_DEVICE_CONTROLLER["components"]["msa"], PACKAGES)
    assert {pkg: c["serialNumber"] for pkg, c in pairs.items()} == {
        f"PACKAGE_SERIAL_{n}": f"MODULE_SERIAL_{n}" for n in range(1, 5)
    }


def test_pairing_skips_serial_less_slots_even_when_live() -> None:
    live = empty()
    live["signals"] = [{"name": "PINV_EnergyCharged", "value": 5}, sig("ISLAND_GridConnected", text="Connected")]
    msa = [thc("P1"), live, pinv("M1"), empty("THC_State"), thc("P2"), pinv("M2"), tepod_component("M2")]
    pairs = _pw2_msa_module_pairing(msa, ["P1", "P2"])
    assert {k: v["serialNumber"] for k, v in pairs.items()} == {"P1": "M1", "P2": "M2"}


@pytest.mark.parametrize(
    ("msa", "packages"),
    [
        ([pinv("M1"), thc("P1")], ["P1"]),  # module before its package
        ([thc("P1"), thc("P2"), pinv("M1"), pinv("M2")], ["P1", "P2"]),  # two packages in a row
        ([thc("P1"), pinv("M1"), pinv("M2")], ["P1"]),  # two modules for one package
        ([thc("P1"), pinv("M1"), thc("P2")], ["P1", "P2"]),  # last package unpaired
        ([thc("PX"), pinv("M1")], ["P1"]),  # TETHC not in esCan.bus.THC
        ([thc("P1"), pinv("M1")], ["P1", "P2"]),  # fewer pairs than packages
        ([thc("P1"), pinv("M1"), thc("P1"), pinv("M2")], ["P1"]),  # repeated package serial
        ([thc("P1"), pinv("M1"), thc("P2"), pinv("M1")], ["P1", "P2"]),  # repeated module serial
        ([thc("P1"), {"serialNumber": "GW", "signals": []}, pinv("M1")], ["P1"]),  # other device between
        ([thc("P1"), tepod_component("M1"), pinv("M1")], ["P1"]),  # TEPOD before its module
        (None, ["P1"]),
        (["junk", None, 3], ["P1"]),
    ],
)
def test_irregular_layouts_pair_nothing(msa: Any, packages: list[str]) -> None:
    assert _pw2_msa_module_pairing(msa, packages) == {}


# ── Signal values ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("signal", "expected"),
    [
        (sig("x", 9140978), 9140978),
        (sig("x", 0), 0),
        (sig("x", boolean=False), False),
        (sig("x", text="THC_STATE_AUTONOMOUSCONTROL"), "THC_STATE_AUTONOMOUSCONTROL"),
        (sig("x", text=""), ""),
        (sig("x"), None),
        ({"name": "x"}, None),
        (None, None),
        ("junk", None),
    ],
)
def test_signal_value(signal: Any, expected: Any) -> None:
    assert signal_value(signal) == expected
    assert type(signal_value(signal)) is type(expected)


@pytest.mark.parametrize("components", [None, [], [None], [{"signals": None}], ["junk"], [{"signals": ["x"]}]])
def test_component_signal_value_tolerates_malformed_input(components: Any) -> None:
    assert component_signal_value(components, "PCH_AmbientTemp") is None


def test_component_signal_value_first_non_none_wins() -> None:
    components = [{"signals": [sig("X", None), sig("Y", 1)]}, {"signals": [sig("X", 1.5)]}, {"signals": [sig("X", 2)]}]
    assert component_signal_value(components, "X") == 1.5


# ── Powerwall 3 vitals ───────────────────────────────────────────────


def test_pw3_blocks_per_powerwall_and_pack() -> None:
    vitals = pw3_vitals()
    assert list(vitals) == [
        f"TEPOD--{LEADER}",
        f"TEPOD--{EXPANSION}",
        f"PVAC--{LEADER}",
        f"PVS--{LEADER}",
        f"TEPINV--{LEADER}",
        f"TEPOD--{FOLLOWER}",
        f"PVAC--{FOLLOWER}",
        f"PVS--{FOLLOWER}",
        f"TEPINV--{FOLLOWER}",
    ]
    pod = vitals[f"TEPOD--{LEADER}"]
    assert (pod["POD_nom_energy_remaining"], pod["POD_nom_full_pack_energy"]) == (7000, 13500)
    assert pod["POD_nom_energy_to_be_charged"] == 6500
    assert pod["alerts"] == ["PWS_a1", "PCH_a054"]  # first component of each group, no repeats
    assert pod["HVP_PackTempMax"] == 39.7 and pod["HVP_a061_LockoutOnIsoFaultRetry"] is False
    assert pod["BMS_LOG_tempOutOfBounds"] == 1 and pod["BMS_LOG_cacAvg"] is None  # requested, not delivered
    inverter = vitals[f"TEPINV--{LEADER}"]
    assert inverter["PCH_AmbientTemp"] == 45.4 and inverter["PWS_RSD_State"] == "RSD_State_Armed"
    assert inverter["BAGGR_OperationType"] == "BAGGR_OP_TYPE_NONE" and inverter["PWS_pcbaId"] is None
    assert (inverter["PINV_Fout"], inverter["PINV_Pout"], inverter["PINV_State"]) == (60.0, -1.5, "AC_Connected")
    pvac = vitals[f"PVAC--{LEADER}"]
    assert pvac["PVAC_PVMeasuredPower_A"] == pytest.approx(350.2 * 4.1)
    assert (pvac["PVAC_PVCurrent_B"], pvac["PVAC_PVMeasuredVoltage_C"], pvac["PVAC_PvState_D"]) == (0, 0, "Unknown")
    assert vitals[f"PVS--{LEADER}"] == {
        "PVS_StringA_Connected": True,
        "PVS_StringB_Connected": True,
        "PVS_StringC_Connected": False,
        "PVS_StringD_Connected": False,
        "PVS_StringE_Connected": False,
        "PVS_StringF_Connected": False,
    }
    assert vitals[f"TEPINV--{FOLLOWER}"]["PINV_Pout"] == 0  # null battery power


def test_pw3_every_extra_present_even_when_not_delivered() -> None:
    vitals = pw3_vitals()
    for key in ("pchSignalNames", "pwsSignalNames", "baggrSignalNames"):
        assert set(PW3_EXTRA_SIGNAL_NAMES[key]) <= set(vitals[f"TEPINV--{FOLLOWER}"])
    for key in ("bmsSignalNames", "hvpSignalNames"):
        assert set(PW3_EXTRA_SIGNAL_NAMES[key]) <= set(vitals[f"TEPOD--{FOLLOWER}"])


def test_pw3_extra_signals_are_configurable() -> None:
    components = pw3_site_components()
    components[FOLLOWER]["components"]["hvp"][0]["signals"].append(sig("HVP_FutureSignal", 7))
    extras = {"hvpSignalNames": ("HVP_FutureSignal",)}
    vitals = build_pw3_vitals(pw3_config(), components, extra_signals=extras)
    assert vitals is not None
    assert vitals[f"TEPOD--{FOLLOWER}"]["HVP_FutureSignal"] == 7
    assert vitals[f"TEPOD--{LEADER}"]["HVP_FutureSignal"] is None
    assert "PCH_AmbientTemp" not in vitals[f"TEPINV--{LEADER}"]


def test_pw3_malformed_entries_do_not_raise() -> None:
    components = pw3_site_components()
    follower = components[FOLLOWER]["components"]
    follower["hvp"][0] = None
    follower["bms"].insert(0, "junk")
    follower["bms"][1]["signals"].insert(0, {"name": "BMS_nominalFullPackEnergy", "value": "13.5"})
    follower["pch"][0]["activeAlerts"] = None
    follower["pch"].append("junk")
    follower["pws"] = {"not": "a list"}
    follower["baggr"] = []
    vitals = build_pw3_vitals(pw3_config(), components)
    assert vitals is not None
    # the junk BMS entry shifted the slots: the follower's pack is now slot 1
    # with no matching expansion, so no TEPOD for it - as pypowerwall does
    assert f"TEPOD--{FOLLOWER}" not in vitals
    assert vitals[f"TEPINV--{FOLLOWER}"]["PWS_RSD_State"] is None


def test_pw3_null_hvp_entry_gives_none_temps() -> None:
    components = pw3_site_components()
    components[FOLLOWER]["components"]["hvp"][0] = None
    components[FOLLOWER]["components"]["bms"][0]["signals"].append(None)
    vitals = build_pw3_vitals(pw3_config(), components)
    assert vitals is not None
    pod = vitals[f"TEPOD--{FOLLOWER}"]
    assert pod["HVP_PackTempMax"] is None and pod["POD_nom_energy_remaining"] == 6900


def test_pw3_powerwalls_without_answers_are_skipped() -> None:
    components = {LEADER: {"components": {"bms": []}}, FOLLOWER: None}
    assert build_pw3_vitals(pw3_config(), components) == {}
    config = {"battery_blocks": [None, {"vin": "NO-SEPARATOR", "type": "Powerwall3"}, {"vin": LEADER, "type": None}]}
    assert build_pw3_vitals(config, pw3_site_components()) == {}


def test_pw3_strange_signal_values() -> None:
    payload = pw3_components(40.0, [(5.0, 13.5)], ["TG12000000001Z"], battery_power=None)
    payload["components"]["pch"][0]["signals"] += [
        sig("PCH_BatteryPower", "bad"),
        sig("PCH_PvState_D"),
        sig("PCH_PvVoltageD", True),
    ]
    config = {"battery_blocks": [{"vin": LEADER, "type": "Powerwall3", "battery_expansions": [None, {"din": 5}]}]}
    vitals = build_pw3_vitals(config, {LEADER: payload})
    assert vitals is not None
    assert vitals[f"TEPINV--{LEADER}"]["PINV_Pout"] is None
    assert vitals[f"PVAC--{LEADER}"]["PVAC_PvState_D"] is None
    assert vitals[f"PVS--{LEADER}"]["PVS_StringD_Connected"] is False


@pytest.mark.parametrize(
    ("config", "components", "expected"),
    [
        (None, {LEADER: {}}, None),
        (pw3_config(), {}, None),
        (pw3_config(), None, None),
        ({"vin": LEADER}, {LEADER: {}}, {}),
    ],
)
def test_pw3_missing_inputs(config: Any, components: Any, expected: Any) -> None:
    assert build_pw3_vitals(config, components) == expected


# ── Battery blocks ───────────────────────────────────────────────────


def test_battery_blocks() -> None:
    assert battery_blocks(pw3_config()) == pw3_config()["battery_blocks"]
    assert battery_blocks(None) == []
    assert battery_blocks({"battery_blocks": None}) == []


def test_build_blocks_edge_cases() -> None:
    assert build_blocks(None, pw3_config()) is None
    vitals = {"TEPINV--bad": {}, 5: {}, "TEPINV--P--S": None}
    config = {
        "battery_blocks": [
            None,
            {"battery_expansions": None},
            {"battery_expansions": [None, {"din": ""}, {"din": 7}, {"din": "NOSEP"}, {"din": "P--S2"}]},
        ]
    }
    blocks = build_blocks(vitals, config)
    assert blocks is not None
    assert list(blocks) == ["P--S", "S2"]
    assert blocks["P--S"]["pinv_state"] is None and blocks["P--S"]["nominal_energy_remaining"] is None
    assert blocks["S2"]["Type"] == "BatteryExpansion" and blocks["S2"]["nominal_full_pack_energy"] is None
    assert build_blocks({}, None) == {}


# ── Fans ─────────────────────────────────────────────────────────────

ACTUAL = "PVAC_Fan_Speed_Actual_RPM"
TARGET = "PVAC_Fan_Speed_Target_RPM"


def msa_fans(serial: str, actual: Any, target: Any) -> dict[str, Any]:
    return {"partNumber": "P", "serialNumber": serial, "signals": [sig(ACTUAL, actual), sig(TARGET, target)]}


def pvac_fans(serial: Any, actual: Any, target: Any, mia: bool = False) -> dict[str, Any]:
    return {
        "packagePartNumber": "P",
        "packageSerialNumber": serial,
        "PVAC_Logging": {"isMIA": mia, ACTUAL: actual, TARGET: target},
    }


def test_fans_from_both_sources_pvac_logging_winning() -> None:
    data = {
        "esCan": {"bus": {"PVAC": [pvac_fans("SN1", 1300, 1350), pvac_fans("SN3", 0, 0)]}},
        "components": {"msa": [msa_fans("SN1", 999, 999), msa_fans("SN2", 800, 850)]},
    }
    assert extract_fan_speeds(data) == {
        "PVAC--P--SN1": {ACTUAL: 1300, TARGET: 1350},
        "PVAC--P--SN3": {ACTUAL: 0, TARGET: 0},
        "PVAC--P--SN2": {ACTUAL: 800, TARGET: 850},
    }


def test_fans_mia_empty_and_missing_values_skipped() -> None:
    data = {
        "esCan": {
            "bus": {
                "PVAC": [
                    pvac_fans("MIA", 1300, 1350, mia=True),
                    pvac_fans(None, 0, 0),
                    pvac_fans("", 0, 0),
                    {"packagePartNumber": "P", "packageSerialNumber": "NOLOG"},
                    {"packagePartNumber": "P", "packageSerialNumber": "BADLOG", "PVAC_Logging": ["x"]},
                    pvac_fans("NONE", None, None),
                    pvac_fans("HALF", 700, None),
                ]
            }
        },
        "components": {"msa": [msa_fans("MSANONE", None, None), {"serialNumber": "X", "signals": [sig("T", 30)]}]},
    }
    assert extract_fan_speeds(data) == {"PVAC--P--HALF": {ACTUAL: 700}}


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {},
        {"esCan": {"bus": {"PVAC": None}}},
        {"esCan": {"bus": {"PVAC": ["junk", 3]}}},
        {"components": {"msa": None}},
        {"components": {"msa": ["junk"]}},
        {"components": "junk"},
    ],
)
def test_fans_malformed_payloads(data: Any) -> None:
    assert extract_fan_speeds(data) == {}


def test_pw3_fans() -> None:
    fans = extract_pw3_fan_speeds(pw3_vitals())
    assert list(fans) == [f"TEPINV--{LEADER}", f"TEPINV--{FOLLOWER}"]
    assert fans[f"TEPINV--{LEADER}"] == {
        "PCH_FanSpeed_A": 1395,
        "PCH_FanSpeed_B": None,
        "PCH_FanDuty_A": 19.1,
        "PCH_FanDuty_B": None,
    }
    assert extract_pw3_fan_speeds({"TEPINV--X": {"PCH_FanSpeed_A": None}, "TEPINV--Y": None, 3: {}}) == {}
    assert extract_pw3_fan_speeds(None) == {}
    assert fan_speeds(None, None) == {}
    assert list(fan_speeds(pw2_device_controller())) == [
        "PVAC--1538100-00-F--PVAC_SERIAL",
        "PVAC--1538100-00-F--PVAC_MSA",
    ]


# ── Gateway uptime ───────────────────────────────────────────────────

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
                "signals": [sig("SYNC_ExternallyPowered", boolean=False), sig("SYNC_Uptime", uptime)],
            },
        ]
    return {
        "esCan": {"bus": {"SYNC": {"packagePartNumber": "1493315-01-F", "packageSerialNumber": sync_serial}}},
        "components": {"msa": msa},
        "system": {"time": system_time},
    }


def test_sync_uptime_read_from_the_sync_serial_component() -> None:
    assert sync_uptime_ms(controller()) == UPTIME_MS
    assert isinstance(sync_uptime_ms(controller()), int)
    msa = [
        {"partNumber": "", "serialNumber": "", "signals": [{"name": "SYNC_Uptime", "value": 5}]},
        {"partNumber": "X", "serialNumber": "OTHER", "signals": [{"name": "SYNC_Uptime", "value": 7}]},
    ]
    assert sync_uptime_ms(controller(msa=msa)) is None
    msa = [None, "x", {"serialNumber": SYNC_SERIAL, "signals": None}, {"serialNumber": SYNC_SERIAL, "signals": [None]}]
    msa.append({"serialNumber": SYNC_SERIAL, "signals": ["y", {"name": "SYNC_Uptime", "value": 42.0}]})
    assert sync_uptime_ms(controller(msa=msa)) == 42.0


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
def test_sync_uptime_without_sync_device(payload: Any) -> None:
    assert sync_uptime_ms(payload) is None


@pytest.mark.parametrize("value", [None, True, False, "1434584192", -1, math.nan, math.inf])
def test_sync_uptime_unusable_values(value: Any) -> None:
    assert sync_uptime_ms(controller(uptime=value)) is None


def test_vitals_tesync_uptime() -> None:
    vitals = vitals_of(controller())
    assert vitals[f"TESYNC--1493315-01-F--{SYNC_SERIAL}"]["SYNC_Uptime"] == UPTIME_MS
    vitals = vitals_of(controller(uptime=None))
    assert vitals[f"TESYNC--1493315-01-F--{SYNC_SERIAL}"]["SYNC_Uptime"] is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-09-27T12:14:48-04:00", datetime(2026, 9, 27, 16, 14, 48, tzinfo=timezone.utc)),
        (" 2026-10-11T18:58:01Z ", datetime(2026, 10, 11, 18, 58, 1, tzinfo=timezone.utc)),
        ("2026-10-11T18:58:01z", datetime(2026, 10, 11, 18, 58, 1, tzinfo=timezone.utc)),
        ("2026-10-11T11:58:01", None),
        ("not a time", None),
        ("  ", None),
        (None, None),
        (5, None),
    ],
)
def test_parse_gateway_time(value: Any, expected: Any) -> None:
    assert parse_gateway_time(value) == expected


def test_uptime_start_time_is_gateway_clock_minus_uptime() -> None:
    result = gateway_uptime(controller())
    assert result is not None
    now = datetime.fromisoformat(GW_TIME)
    assert result == {
        "uptime_ms": UPTIME_MS,
        "gateway_time": now,
        "start_time": now - timedelta(milliseconds=UPTIME_MS),
    }
    assert result["start_time"].strftime("%Y-%m-%d %H:%M") == "2026-09-24 21:28"


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        controller(uptime=None),
        controller(sync_serial=None),
        controller(system_time=None),
        controller(system_time="2026-10-11T11:58:01"),
        controller(uptime=1e300),
        controller(uptime=9e16),
    ],
)
def test_no_uptime(payload: Any) -> None:
    assert gateway_uptime(payload) is None


def uptime_read(clock: str, uptime: float, previous: Any = None) -> dict[str, Any]:
    result = gateway_uptime(controller(uptime=uptime, system_time=f"2026-10-11T{clock}-07:00"), previous)
    assert result is not None
    return result


def test_start_time_steady_across_reads_of_one_boot() -> None:
    # consecutive (system.time, SYNC_Uptime) pairs from pypowerwall's hardware capture
    reads = [
        ("13:07:20", 1438744448),
        ("13:07:23", 1438746624),
        ("13:07:25", 1438748800),
        ("13:07:26", 1438750976),
        ("13:07:29", 1438753280),
        ("13:07:34", 1438757632),
    ]
    starts, previous = set(), None
    for clock, uptime in reads:
        previous = uptime_read(clock, uptime, previous)
        starts.add(previous["start_time"])
    assert len(starts) == 1
    assert next(iter(starts)).strftime("%Y-%m-%d %H:%M:%S") == "2026-09-24 21:28:15"


def test_reboot_reported_at_once_and_older_snapshot_ignored() -> None:
    before = uptime_read("11:58:01", UPTIME_MS)
    after = uptime_read("12:58:01", 90_000, before)
    assert after["start_time"] == datetime.fromisoformat("2026-10-11T12:56:31-07:00")
    stale = uptime_read("11:58:01", UPTIME_MS, after)
    assert stale == after and stale is not after


def test_drift_within_tolerance_keeps_start_beyond_relatches() -> None:
    first = uptime_read("11:58:01", UPTIME_MS)
    assert uptime_read("17:58:01", UPTIME_MS + 6 * 3600_000 - 30_000, first)["start_time"] == first["start_time"]
    assert uptime_read("11:58:02", UPTIME_MS - 2_200, first)["start_time"] == first["start_time"]
    shifted = UPTIME_MS + int((GATEWAY_START_TIME_TOLERANCE_S + 1) * 1000)
    second = uptime_read("11:58:01", shifted, first)
    assert (first["start_time"] - second["start_time"]).total_seconds() == pytest.approx(
        GATEWAY_START_TIME_TOLERANCE_S + 1
    )


@pytest.mark.parametrize(
    "previous",
    [
        {},
        "junk",
        {"uptime_ms": UPTIME_MS, "gateway_time": datetime(2027, 1, 1), "start_time": datetime(2026, 1, 1)},
        {"uptime_ms": "x", "gateway_time": datetime(2027, 1, 1, tzinfo=timezone.utc), "start_time": None},
    ],
)
def test_unusable_previous_is_ignored(previous: Any) -> None:
    assert gateway_uptime(controller(), previous) == gateway_uptime(controller())


def test_first_delivered_sync_value_wins_and_odd_names_are_ignored() -> None:
    msa = [
        {"serialNumber": SYNC_SERIAL, "signals": [sig("SYNC_SiteSwitchEnabled", boolean=False), {"name": 5}]},
        {"serialNumber": SYNC_SERIAL, "signals": [sig("SYNC_SiteSwitchEnabled", boolean=True)]},
    ]
    block = vitals_of(controller(msa=msa))[f"TESYNC--1493315-01-F--{SYNC_SERIAL}"]
    assert block["SYNC_SiteSwitchEnabled"] is False
    config = {"battery_blocks": [{"vin": None, "type": "Powerwall3"}]}
    assert build_pw3_vitals(config, pw3_site_components()) == {}

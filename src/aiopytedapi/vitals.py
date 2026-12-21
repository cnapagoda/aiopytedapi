"""Device vitals, battery blocks, fan speeds and gateway uptime.

The gateway's original ``/api/devices/vitals`` endpoint is gone; these pure
functions rebuild its dict from what the TEDAPI returns, block by block:

* :func:`build_vitals` from the *full* device controller answer
  (``DeviceControllerQuery`` with the extra MSA signals and components) and
  config.json: ``STSTSM--``, ``PVAC--``, ``PVS--``, ``TESLA--``, ``TETHC--``,
  ``TEPOD--``, ``TEPINV--``, ``TESYNC--``, ``TEMSA--``, ``NEURIO--`` and
  ``TRM--`` blocks, plus the Powerwall 3 blocks of
* :func:`build_pw3_vitals` from each Powerwall 3's ``ComponentsQuery`` answer;
* :func:`build_blocks` (one entry per Powerwall and expansion pack) from those
  vitals and config.json;
* :func:`extract_fan_speeds`, :func:`extract_pw3_fan_speeds`,
  :func:`fan_speeds` and :func:`gateway_uptime`.

Nothing here does I/O or keeps state: the caller fetches the payloads (plain
dicts, as decoded from the gateway's JSON) and passes them in. Missing or
malformed input gives None values or empty dicts, never an exception.

Ported from pypowerwall's ``tedapi`` module (``TEDAPI.vitals``,
``get_pw3_vitals``, ``get_blocks``, ``get_battery_blocks``,
``extract_fan_speeds``, ``extract_pw3_fan_speeds``, ``get_fan_speeds``,
``get_gateway_uptime`` and their helpers; MIT, Copyright (c) Jason A. Cox; see
NOTICE). Block names, keys, units and None placeholders are unchanged, so a
consumer of pypowerwall's TEDAPI vitals keeps working.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from .meters import (
    REMOTE_METER_TYPES,
    aggregate_neurio_data,
    aggregate_remote_meter_data,
    derive_meter_config,
)
from .queries import EXTRA_SIGNAL_NAMES, PW3_FAN_SIGNAL_NAMES, QueryRole

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - only in an unbuilt checkout
    __version__ = "0.0.0"

#: Signals requested beyond the ComponentsQuery capture, per variables key
#: (``pchSignalNames``, ``bmsSignalNames``, ...). :func:`build_pw3_vitals`
#: surfaces each of them on its battery's TEPOD block (bms, hvp) or its
#: Powerwall's TEPINV block (pch, pws, baggr), None when not delivered.
PW3_EXTRA_SIGNAL_NAMES: Mapping[str, Sequence[str]] = EXTRA_SIGNAL_NAMES[QueryRole.COMPONENTS]

#: PVAC fan signals of a Powerwall 2/+ (device controller).
PVAC_FAN_SIGNAL_NAMES = ("PVAC_Fan_Speed_Actual_RPM", "PVAC_Fan_Speed_Target_RPM")

#: A SYNC_Uptime this much (ms) below the last one is a gateway reboot.
GATEWAY_UPTIME_RESET_MS = 10_000
#: A start time that moves further than this (s) within one boot is re-taken.
GATEWAY_START_TIME_TOLERANCE_S = 600.0

_VITALS_TEXT = "Device vitals generated from Tesla Powerwall Gateway TEDAPI"
_PV_STRINGS = ("A", "B", "C", "D", "E", "F")  # Powerwall 3 MPPT inputs
_PVAC_STRINGS = ("A", "B", "C", "D")  # Powerwall+ PV inverter inputs

# Original vitals ECU types
_ECU_PVAC = 296
_ECU_PVS = 297
_ECU_STSTSM = 207
_ECU_TETHC = 224
_ECU_TEPOD = 226
_ECU_TEPINV = 253
_ECU_TESYNC = 259
_ECU_TEMSA = 300

_ISLAND_AC = (
    "FreqL1_Load",
    "FreqL1_Main",
    "FreqL2_Load",
    "FreqL2_Main",
    "FreqL3_Load",
    "FreqL3_Main",
)
_ISLAND_AC_REST = (
    "L1L2PhaseDelta",
    "L1L3PhaseDelta",
    "L1MicrogridOk",
    "L2L3PhaseDelta",
    "L2MicrogridOk",
    "L3MicrogridOk",
    "PhaseL1_Main_Load",
    "PhaseL2_Main_Load",
    "PhaseL3_Main_Load",
    "ReadyForSynchronization",
    "VL1N_Load",
    "VL1N_Main",
    "VL2N_Load",
    "VL2N_Main",
    "VL3N_Load",
    "VL3N_Main",
)
_METER_CTS = tuple(f"CT{ct}_{field}" for ct in ("A", "B", "C") for field in ("I", "InstReactivePower", "InstRealPower"))
_METER_XY = (*_METER_CTS, "LifetimeEnergyExport", "LifetimeEnergyImport", "VL1N", "VL2N", "VL3N")
_METER_Z = (*_METER_CTS, "LifetimeEnergyExport", "LifetimeEnergyImport", "VL1N", "VL2N", "VL3N")


# ── Helpers ──────────────────────────────────────────────────────────


def _lookup(data: Any, *keys: Any) -> Any:
    """``data[k1][k2]...`` or None when a level is missing or not a mapping."""
    for key in keys:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _items(value: Any) -> List[Any]:
    """``value`` when it is a list (a gateway array), else an empty list."""
    return value if isinstance(value, list) else []


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _alerts(data: Any) -> Any:
    """A device's ``alerts.active`` list, ``[]`` when it has none."""
    return _lookup(data, "alerts", "active") or []


def signal_value(signal: Any) -> Any:
    """The value of one gateway signal dict as delivered, or None.

    The gateway puts numbers in ``value``, booleans in ``boolValue`` and
    enums in ``textValue``, leaving the other two null: this returns the first
    of the three that isn't None (so ``False`` and ``""`` come through)."""
    if not isinstance(signal, Mapping):
        return None
    for key in ("value", "boolValue", "textValue"):
        if signal.get(key) is not None:
            return signal[key]
    return None


def component_signal_value(components: Any, name: str) -> Any:
    """The first non-None value of signal ``name`` across a list of
    components (e.g. a ComponentsQuery answer's ``components.pch``), or None.
    Tolerates missing or null ``signals`` lists and non-dict entries."""
    for component in _items(components):
        if not isinstance(component, Mapping):
            continue
        for signal in _items(component.get("signals")):
            if not isinstance(signal, Mapping) or signal.get("name") != name:
                continue
            value = signal_value(signal)
            if value is not None:
                return value
    return None


def _named_signals(component: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    for signal in _items(component.get("signals")):
        if isinstance(signal, Mapping) and isinstance(signal.get("name"), str):
            yield signal


def _msa_signals(component: Mapping[str, Any], prefix: str) -> Dict[str, Any]:
    """``{name: value}`` for an MSA component's signals whose names start with
    ``prefix`` (e.g. ``"PINV_"``); signals echoed without a value map to None."""
    return {s["name"]: signal_value(s) for s in _named_signals(component) if s["name"].startswith(prefix)}


def _msa_family(component: Mapping[str, Any]) -> str:
    """Signal family of an MSA component (``"THC"``, ``"PINV"``, ...) from its
    signal-name prefixes; MSA components carry no type field. ``""`` when the
    prefixes are mixed or there are no signals."""
    families = {s["name"].split("_", 1)[0] for s in _named_signals(component)}
    return families.pop() if len(families) == 1 else ""


def _msa_components(device_controller: Any) -> List[Mapping[str, Any]]:
    """The device controller's ``components.msa`` entries that are mappings."""
    return [c for c in _items(_lookup(device_controller, "components", "msa")) if isinstance(c, Mapping)]


def escan_bus_missing(payload: Any) -> bool:
    """True when the gateway answered with ``esCan.bus: null``, as firmware
    27.2.0 does. A missing or null ``esCan`` is a gateway that isn't
    reporting, so it doesn't count."""
    escan = _lookup(payload, "esCan")
    return isinstance(escan, Mapping) and escan.get("bus") is None


def _bus_devices(device_controller: Any, family: str) -> List[Mapping[str, Any]]:
    """The devices of one ``esCan.bus`` family (``"THC"`` or ``"SYNC"``),
    each a mapping with ``packagePartNumber`` and ``packageSerialNumber``.

    Without ``esCan.bus`` (firmware 27.2.0) the MSA components of that family
    stand in: on real payloads they list the same devices, with the same part
    and serial numbers in the same order (pypowerwall #493). They're matched
    by signal name, as MSA components carry no type; the gateway's own one
    mixes SYNC_ and ISLAND_ signals."""
    if not escan_bus_missing(device_controller):
        devices = _lookup(device_controller, "esCan", "bus", family)
        if isinstance(devices, Mapping):  # SYNC is one object, THC a list
            return [devices]
        return [d for d in _items(devices) if isinstance(d, Mapping)]
    return [
        {"packagePartNumber": c.get("partNumber"), "packageSerialNumber": c["serialNumber"]}
        for c in _msa_components(device_controller)
        if c.get("serialNumber") and _msa_signals(c, f"{family}_")
    ]


def grid_connected_name(value: Any) -> Any:
    """``ISLAND_GridConnected`` as its enum name. Firmware 27.2.0 sends it as
    true / false (pypowerwall 0.28.3, #496): true is connected (seen on live
    gateways), false is taken as islanded (not yet seen during an outage).
    Anything else is returned as it is."""
    if isinstance(value, bool):
        return "ISLAND_GridConnected_Connected" if value else "ISLAND_GridConnected_Island"
    return value


def msa_grid_connected(device_controller: Any) -> Optional[str]:
    """``ISLAND_GridConnected`` from the MSA components
    (``"ISLAND_GridConnected_Connected"`` or ``"ISLAND_GridConnected_Island"``),
    or None when it's missing, unknown, or the components disagree. The
    gateway's stand-in for ``esCan.bus.ISLANDER`` on firmware 27.2.0, where
    it arrives as true / false."""
    values = {
        grid_connected_name(signal_value(s))
        for c in _msa_components(device_controller)
        for s in _named_signals(c)
        if s["name"] == "ISLAND_GridConnected"
    } - {None}
    if values in ({"ISLAND_GridConnected_Connected"}, {"ISLAND_GridConnected_Island"}):
        found: str = values.pop()
        return found
    return None


def _pw2_msa_module_pairing(msa: Any, package_serials: Iterable[str]) -> Dict[str, Mapping[str, Any]]:
    """Map each Powerwall 2 package serial to the MSA TEPINV component of its
    battery module, or ``{}`` when the pairing can't be proven.

    PW2 vitals blocks are named by package serial (``esCan.bus.THC``), but the
    MSA TEPINV components carry the module serial, and nothing in the payload
    links the two except order: each package's TETHC component (serial ==
    package serial) is followed by its TEPINV component. Hardware-validated by
    pypowerwall on two 4x PW2 sites (firmware 26.18.3 and 26.34.0), stable
    across reads and a gateway restart.

    Strict on purpose: serial-less components (empty slots, some with live
    signals) are skipped; a TETHC opens a slot only for a known package and
    the next serial-bearing component must be a TEPINV. Anything irregular (a
    TEPINV without a TETHC before it, something else after a TETHC, a repeated
    serial, an unpaired TETHC, or fewer pairs than packages) returns ``{}`` so
    no pack gets another pack's values. The TEPOD components that follow their
    module's TEPINV (same serial) are passed over."""
    known = set(package_serials)
    pairs: Dict[str, Mapping[str, Any]] = {}
    seen = set()
    pending: Optional[str] = None
    for component in _items(msa):
        if not isinstance(component, Mapping):
            continue
        serial = component.get("serialNumber")
        if not serial or not isinstance(serial, str):
            continue
        family = _msa_family(component)
        if family == "THC":
            if pending is not None or serial in seen or serial not in known:
                return {}
            seen.add(serial)
            pending = serial
        elif family == "PINV":
            if pending is None or serial in seen:
                return {}
            seen.add(serial)
            pairs[pending] = component
            pending = None
        elif pending is not None:
            return {}
    if pending is not None or len(pairs) != len(known):
        return {}
    return pairs


def parse_gateway_time(value: Any) -> Optional[datetime]:
    """A gateway ISO-8601 timestamp with a UTC offset (e.g.
    ``"2026-09-27T12:14:48-04:00"`` or ``"...Z"``) as an aware datetime, or
    None when missing, unparseable or without an offset."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text[-1] in "Zz":  # fromisoformat() takes "Z" only from Python 3.11
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def sync_uptime_ms(device_controller: Any) -> Optional[float]:
    """The Backup Gateway sync board's ``SYNC_Uptime`` (ms) from the full
    device controller answer, or None. Read only from the MSA component with
    the SYNC board's serial, never from a serial-less slot."""
    serial = next(iter(_bus_devices(device_controller, "SYNC")), {}).get("packageSerialNumber")
    if not serial or not isinstance(serial, str):
        return None
    for component in _msa_components(device_controller):
        if component.get("serialNumber") != serial:
            continue
        for signal in _items(component.get("signals")):
            if not isinstance(signal, Mapping) or signal.get("name") != "SYNC_Uptime":
                continue
            value: Any = signal.get("value")
            if _is_number(value) and math.isfinite(value) and value >= 0:
                uptime: float = value  # as delivered (an int on current firmware)
                return uptime
    return None


# ── Gateway uptime ───────────────────────────────────────────────────


def _aware(value: Any) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None


def _uptime_snapshot(value: Any) -> bool:
    """Whether ``value`` is a result of :func:`gateway_uptime`."""
    return (
        isinstance(value, Mapping)
        and _aware(value.get("gateway_time"))
        and _aware(value.get("start_time"))
        and _is_number(value.get("uptime_ms"))
    )


def gateway_uptime(device_controller: Any, previous: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Backup Gateway uptime: ``{"uptime_ms", "gateway_time", "start_time"}``
    (``start_time`` is the gateway clock ``system.time`` minus
    ``SYNC_Uptime``), or None without a sync board, an uptime or a usable
    gateway clock.

    ``device_controller`` is the full device controller answer. Pass the
    previous result as ``previous`` to keep ``start_time`` fixed for a boot,
    as pypowerwall does: the raw value wobbles by a second or two between
    reads and drifts slowly. It changes when the counter goes back by more
    than :data:`GATEWAY_UPTIME_RESET_MS` (a reboot) or the start moves more
    than :data:`GATEWAY_START_TIME_TOLERANCE_S`. A snapshot older than
    ``previous`` returns a copy of ``previous``."""
    if not isinstance(device_controller, Mapping):
        return None
    uptime_ms = sync_uptime_ms(device_controller)
    now = parse_gateway_time(_lookup(device_controller, "system", "time"))
    if uptime_ms is None or now is None:
        return None
    try:
        start = now - timedelta(milliseconds=uptime_ms)
    except OverflowError:
        return None
    if previous is not None and _uptime_snapshot(previous):
        if now < previous["gateway_time"]:
            return dict(previous)
        if (
            uptime_ms > previous["uptime_ms"] - GATEWAY_UPTIME_RESET_MS
            and abs((start - previous["start_time"]).total_seconds()) <= GATEWAY_START_TIME_TOLERANCE_S
        ):
            start = previous["start_time"]  # same boot
    return {"uptime_ms": uptime_ms, "gateway_time": now, "start_time": start}


# ── Fans ─────────────────────────────────────────────────────────────


def extract_fan_speeds(device_controller: Any) -> Dict[str, Dict[str, Any]]:
    """Powerwall 2/+ PV inverter fan speeds from the full device controller
    answer: ``{"PVAC--<part>--<serial>": {"PVAC_Fan_Speed_Actual_RPM": rpm,
    "PVAC_Fan_Speed_Target_RPM": rpm}}``, each holding only the RPMs reported.

    Read from ``esCan.bus.PVAC[].PVAC_Logging`` (skipping serial-less and
    ``isMIA`` slots) and from the ``components.msa`` signals; a device in both
    keeps the PVAC_Logging values."""
    result: Dict[str, Dict[str, Any]] = {}
    if not isinstance(device_controller, Mapping):
        return result
    for pvac in _items(_lookup(device_controller, "esCan", "bus", "PVAC")):
        if not isinstance(pvac, Mapping) or not pvac.get("packageSerialNumber"):
            continue
        logging_data = pvac.get("PVAC_Logging") or {}
        if not isinstance(logging_data, Mapping) or logging_data.get("isMIA"):
            continue
        speeds = {name: logging_data[name] for name in PVAC_FAN_SIGNAL_NAMES if logging_data.get(name) is not None}
        if speeds:
            result[f"PVAC--{pvac.get('packagePartNumber')}--{pvac.get('packageSerialNumber')}"] = speeds
    for component in _msa_components(device_controller):
        speeds = {
            s["name"]: s["value"]
            for s in _named_signals(component)
            if s["name"] in PVAC_FAN_SIGNAL_NAMES and s.get("value") is not None
        }
        if speeds:
            result.setdefault(f"PVAC--{component.get('partNumber')}--{component.get('serialNumber')}", speeds)
    return result


def extract_pw3_fan_speeds(pw3_vitals: Any) -> Dict[str, Dict[str, Any]]:
    """Powerwall 3 inverter fans from :func:`build_pw3_vitals`:
    ``{"TEPINV--<din>": {"PCH_FanSpeed_A": rpm, "PCH_FanSpeed_B": rpm,
    "PCH_FanDuty_A": percent, "PCH_FanDuty_B": percent}}`` in vitals order
    (None where a value wasn't delivered). An inverter without any fan value
    is left out."""
    result: Dict[str, Dict[str, Any]] = {}
    if not isinstance(pw3_vitals, Mapping):
        return result
    for name, block in pw3_vitals.items():
        if not isinstance(name, str) or not name.startswith("TEPINV--") or not isinstance(block, Mapping):
            continue
        fans = {signal: block.get(signal) for signal in PW3_FAN_SIGNAL_NAMES}
        if any(value is not None for value in fans.values()):
            result[name] = fans
    return result


def fan_speeds(device_controller: Any, pw3_vitals: Any = None) -> Dict[str, Dict[str, Any]]:
    """All fan speeds: the Powerwall 2/+ PVAC fans of the full device
    controller answer (:func:`extract_fan_speeds`) and, on a Powerwall 3 site
    (pass its :func:`build_pw3_vitals`), the inverter fans keyed
    ``"TEPINV--<din>"`` (:func:`extract_pw3_fan_speeds`)."""
    fans = extract_fan_speeds(device_controller)
    if pw3_vitals is not None:
        fans.update(extract_pw3_fan_speeds(pw3_vitals))
    return fans


# ── Powerwall 3 vitals ───────────────────────────────────────────────


def _split_pw_din(din: Any) -> Optional[List[str]]:
    """``[part, serial]`` of a ``part--serial`` DIN, None for any other form."""
    if not isinstance(din, str):
        return None
    parts = din.split("--")
    return parts if len(parts) == 2 else None


def _first_alerts(groups: Mapping[str, Any]) -> List[str]:
    """Alert names of the first component of each group, without repeats."""
    alerts: List[str] = []
    for group in groups.values():
        first = group[0] if isinstance(group, list) and group else None
        if not isinstance(first, Mapping):
            continue
        for alert in _items(first.get("activeAlerts")):
            name = alert.get("name") if isinstance(alert, Mapping) else None
            if name and name not in alerts:
                alerts.append(name)
    return alerts


def _expansion_dins(block: Mapping[str, Any]) -> Dict[str, str]:
    """``{serial: din}`` of the expansion packs config.json lists for a Powerwall."""
    expansions: Dict[str, str] = {}
    for expansion in _items(block.get("battery_expansions")):
        exp_din = expansion.get("din", "") if isinstance(expansion, Mapping) else ""
        parts = exp_din.split("--") if isinstance(exp_din, str) else []
        if len(parts) >= 2 and parts[1]:
            expansions[parts[1]] = exp_din
    return expansions


def _bms_energy(bms: Mapping[str, Any]) -> Tuple[int, int]:
    """``(remaining, full pack)`` energy in Wh of a BMS component (0 when absent)."""
    remaining = full = 0
    for signal in _items(bms.get("signals")):
        if not isinstance(signal, Mapping) or not _is_number(signal.get("value")):
            continue
        if signal.get("name") == "BMS_nominalEnergyRemaining":
            remaining = int(signal["value"] * 1000)
        elif signal.get("name") == "BMS_nominalFullPackEnergy":
            full = int(signal["value"] * 1000)
    return remaining, full


def _pw3_pods(
    block: Mapping[str, Any],
    din: str,
    groups: Mapping[str, Any],
    alerts: List[str],
    extras: Mapping[str, Sequence[str]],
) -> Dict[str, Dict[str, Any]]:
    """The TEPOD blocks of one Powerwall 3: its own battery (BMS slot 0) and
    each expansion pack config.json lists (matched by HVP serial). BMS rows
    without energy and rows matching no known pack (empty slots) are skipped."""
    expansions = _expansion_dins(block)
    hvp_list = _items(groups.get("hvp"))
    pods: Dict[str, Dict[str, Any]] = {}
    for index, bms in enumerate(_items(groups.get("bms"))):
        if not isinstance(bms, Mapping):
            continue
        remaining, full = _bms_energy(bms)
        if full == 0:
            continue
        hvp = hvp_list[index] if index < len(hvp_list) else None
        if not isinstance(hvp, Mapping):
            hvp = {}
        hvp_serial = hvp.get("serialNumber")
        if index == 0:
            pod_din = din
        elif isinstance(hvp_serial, str) and hvp_serial in expansions:
            pod_din = expansions[hvp_serial]
        else:
            continue
        pod: Dict[str, Any] = {
            "alerts": list(alerts),
            "POD_nom_energy_remaining": remaining,
            "POD_nom_energy_to_be_charged": full - remaining,
            "POD_nom_full_pack_energy": full,
        }
        for name in extras.get("bmsSignalNames", ()):
            pod[name] = component_signal_value([bms], name)
        for name in extras.get("hvpSignalNames", ()):
            pod[name] = component_signal_value([hvp], name)
        pods[f"TEPOD--{pod_din}"] = pod
    return pods


def _positive(value: Any) -> Any:
    return value if _is_number(value) and value > 0 else 0


def _pw3_inverter(
    din: str, part: str, serial: str, groups: Mapping[str, Any], extras: Mapping[str, Sequence[str]]
) -> Dict[str, Dict[str, Any]]:
    """The PVAC, PVS and TEPINV blocks of one Powerwall 3 from its PCH
    (inverter), PWS and BAGGR components."""
    pch = _items(groups.get("pch"))
    tepinv: Dict[str, Any] = {
        name: component_signal_value(components, name)
        for components, key in (
            (pch, "pchSignalNames"),
            (groups.get("pws"), "pwsSignalNames"),
            (groups.get("baggr"), "baggrSignalNames"),
        )
        for name in extras.get(key, ())
    }
    pvac: Dict[str, Any] = {}
    pvs: Dict[str, Any] = {}
    # One pass over the PCH signals, the last occurrence winning, in signal order.
    strings: Dict[str, Any] = {}
    for component in pch:
        if not isinstance(component, Mapping):
            continue
        for signal in _named_signals(component):
            name, value = signal["name"], signal.get("value")
            if name.startswith(("PCH_PvState_", "PCH_PvVoltage", "PCH_PvCurrent")):
                strings[name] = signal.get("textValue") if name.startswith("PCH_PvState_") else _positive(value)
            elif name == "PCH_AcFrequency":
                pvac["PVAC_Fout"] = tepinv["PINV_Fout"] = value
            elif name == "PCH_AcVoltageAN":
                pvac["PVAC_VL1Ground"] = tepinv["PINV_VSplit1"] = value
            elif name == "PCH_AcVoltageBN":
                pvac["PVAC_VL2Ground"] = tepinv["PINV_VSplit2"] = value
            elif name == "PCH_AcVoltageAB":
                pvac["PVAC_Vout"] = tepinv["PINV_Vout"] = value
            elif name == "PCH_BatteryPower":  # not PCH_AcRealPowerAB
                pvac["PVAC_Pout"] = value
                tepinv["PINV_Pout"] = (value or 0) / 1000 if _is_number(value) or value is None else None
            elif name == "PCH_AcMode":
                pvac["PVAC_State"] = tepinv["PINV_State"] = signal.get("textValue")
    for n in _PV_STRINGS:
        state = strings.get(f"PCH_PvState_{n}", "Unknown")
        voltage = strings.get(f"PCH_PvVoltage{n}", 0)
        current = strings.get(f"PCH_PvCurrent{n}", 0)
        pvac[f"PVAC_PvState_{n}"] = state
        pvac[f"PVAC_PVMeasuredVoltage_{n}"] = voltage
        pvac[f"PVAC_PVCurrent_{n}"] = current
        pvac[f"PVAC_PVMeasuredPower_{n}"] = voltage * current
        pvac["manufacturer"] = "TESLA"
        pvac["partNumber"] = part
        pvac["serialNumber"] = serial
        pvs[f"PVS_String{n}_Connected"] = isinstance(state, str) and "Pv_Active" in state
    return {f"PVAC--{din}": pvac, f"PVS--{din}": pvs, f"TEPINV--{din}": tepinv}


def build_pw3_vitals(
    config: Any,
    components: Optional[Mapping[str, Any]],
    *,
    extra_signals: Mapping[str, Sequence[str]] = PW3_EXTRA_SIGNAL_NAMES,
) -> Optional[Dict[str, Dict[str, Any]]]:
    """Powerwall 3 vitals blocks, Powerwall by Powerwall in config.json order.

    ``config`` is config.json (its ``battery_blocks``; blocks whose ``type``
    isn't a Powerwall 3 are skipped). ``components`` maps a Powerwall's DIN
    (``battery_blocks[].vin``) to the ``ComponentsQuery`` answer that
    Powerwall gave (``{"components": {"pch": [...], "bms": [...], "hvp":
    [...], "pws": [...], "baggr": [...]}}``); the leader answers over the
    gateway connection, a follower when routed to its DIN. A Powerwall without
    an answer, or whose answer has no ``pch`` list, is left out.
    ``extra_signals`` are the signal names requested beyond the capture (the
    default matches :mod:`aiopytedapi.queries`).

    Per Powerwall: ``PVAC--<din>`` (PV strings A-F: state, voltage, current,
    power; AC frequency/voltages/power), ``PVS--<din>`` (string connected
    flags), ``TEPINV--<din>`` (inverter values plus the pch/pws/baggr extras,
    ``PINV_Pout`` in kW) and a ``TEPOD--<din>`` per battery, own and
    expansion packs (energy in Wh plus the bms/hvp extras).

    None when config.json is missing or no components are given (as
    pypowerwall does when it can't read them); ``{}`` when nothing reports."""
    if not components or not isinstance(config, Mapping):
        return None
    response: Dict[str, Dict[str, Any]] = {}
    for block in _items(config.get("battery_blocks")):
        if not isinstance(block, Mapping):
            continue
        din: Any = block.get("vin")
        split = _split_pw_din(din)
        kind = block.get("type")
        if split is None or not isinstance(kind, str) or "Powerwall3" not in kind:
            continue
        groups = _lookup(components.get(din), "components")
        if not isinstance(groups, Mapping) or "pch" not in groups:
            continue
        part, serial = split
        response.update(_pw3_pods(block, din, groups, _first_alerts(groups), extra_signals))
        response.update(_pw3_inverter(din, part, serial, groups, extra_signals))
    return response


# ── Vitals ───────────────────────────────────────────────────────────


def _pv_power(voltage: Any, current: Any) -> Any:
    return voltage * current if _is_number(voltage) and _is_number(current) else None


def _pvac_blocks(device_controller: Any, config: Mapping[str, Any], vin: Any) -> List[Dict[str, Any]]:
    """The PVAC, PVS and TESLA (PV inverter) blocks of a Powerwall+ site:
    ``[pvac, pvs, tesla]``. PVAC, PVS and config.json's ``solars`` are paired
    by index."""
    pvac: Dict[str, Any] = {}
    pvs: Dict[str, Any] = {}
    tesla: Dict[str, Any] = {}
    fans = extract_fan_speeds(device_controller)
    pvs_list = _items(_lookup(device_controller, "esCan", "bus", "PVS"))
    solars = config.get("solars")
    for i, p in enumerate(_items(_lookup(device_controller, "esCan", "bus", "PVAC"))):
        if not isinstance(p, Mapping) or not p.get("packageSerialNumber"):
            continue
        part = p.get("packagePartNumber", str(i))
        serial = p.get("packageSerialNumber", str(i))
        name = f"PVAC--{part}--{serial}"
        logging_data = _mapping(p.get("PVAC_Logging"))
        voltages = {n: logging_data.get(f"PVAC_PVMeasuredVoltage_{n}") for n in _PVAC_STRINGS}
        currents = {n: logging_data.get(f"PVAC_PVCurrent_{n}") for n in _PVAC_STRINGS}
        block: Dict[str, Any] = {
            "PVAC_Fout": _lookup(p, "PVAC_Status", "PVAC_Fout"),
            "PVAC_GridState": None,
            "PVAC_InvState": None,
            "PVAC_Iout": None,
            "PVAC_LifetimeEnergyPV_Total": None,
        }
        block.update({f"PVAC_PVCurrent_{n}": currents[n] for n in _PVAC_STRINGS})
        block.update({f"PVAC_PVMeasuredPower_{n}": _pv_power(voltages[n], currents[n]) for n in _PVAC_STRINGS})
        block.update({f"PVAC_PVMeasuredVoltage_{n}": voltages[n] for n in _PVAC_STRINGS})
        block["PVAC_Pout"] = _lookup(p, "PVAC_Status", "PVAC_Pout")
        # Placeholders, set from the PVS string states below
        block.update({f"PVAC_PvState_{n}": None for n in _PVAC_STRINGS})
        block.update(
            {
                "PVAC_Qout": None,
                "PVAC_State": _lookup(p, "PVAC_Status", "PVAC_State"),
                "PVAC_VHvMinusChassisDC": None,
                "PVAC_VL1Ground": logging_data.get("PVAC_VL1Ground"),
                "PVAC_VL2Ground": logging_data.get("PVAC_VL2Ground"),
                "PVAC_Vout": _lookup(p, "PVAC_Status", "PVAC_Vout"),
                "alerts": _alerts(p),
                "PVI-PowerStatusSetpoint": None,
                "componentParentDin": None,
                "firmwareVersion": None,
                "lastCommunicationTime": None,
                "manufacturer": "TESLA",
                "partNumber": part,
                "serialNumber": serial,
                "teslaEnergyEcuAttributes": {"ecuType": _ECU_PVAC},
            }
        )
        pvac_fans = fans.get(name)
        if pvac_fans:
            block["PVAC_Fan_Speed_Actual_RPM"] = pvac_fans.get("PVAC_Fan_Speed_Actual_RPM")
            block["PVAC_Fan_Speed_Target_RPM"] = pvac_fans.get("PVAC_Fan_Speed_Target_RPM")
        pvac[name] = block

        if i < len(pvs_list):
            pvs_data = pvs_list[i]
            connected = {n: _lookup(pvs_data, "PVS_Status", f"PVS_String{n}_Connected") for n in _PVAC_STRINGS}
            for n in _PVAC_STRINGS:
                block[f"PVAC_PvState_{n}"] = "PV_Active" if connected[n] else "PV_Disabled"
            pvs[f"PVS--{part}--{serial}"] = {
                "PVS_EnableOutput": None,
                "PVS_SelfTestState": _lookup(pvs_data, "PVS_Status", "PVS_SelfTestState"),
                "PVS_State": _lookup(pvs_data, "PVS_Status", "PVS_State"),
                **{f"PVS_String{n}_Connected": connected[n] for n in _PVAC_STRINGS},
                "PVS_vLL": _lookup(pvs_data, "PVS_Status", "PVS_vLL"),
                "alerts": _alerts(pvs_data),
                "componentParentDin": name,
                "firmwareVersion": None,
                "lastCommunicationTime": None,
                "manufacturer": "TESLA",
                "partNumber": part,
                "serialNumber": serial,
                "teslaEnergyEcuAttributes": {"ecuType": _ECU_PVS},
            }

        solar = _mapping(solars[i]) if isinstance(solars, list) and i < len(solars) else {}
        brand = solar.get("brand")
        tesla[f"TESLA--{part}--{serial}"] = {
            "componentParentDin": f"STSTSM--{vin}",
            "firmwareVersion": None,
            "lastCommunicationTime": None,
            "manufacturer": brand.upper() if isinstance(brand, str) and brand else "TESLA",
            "pvInverterAttributes": {"nameplateRealPowerW": solar.get("power_rating_watts")},
            "serialNumber": f"{part}--{serial}",
        }
    return [pvac, pvs, tesla]


def _ststsm_block(device_controller: Any, vin: Any) -> Dict[str, Any]:
    """The gateway (STSTSM) block."""
    return {
        f"STSTSM--{vin}": {
            "STSTSM-Location": "Gateway",
            "alerts": _lookup(device_controller, "control", "alerts", "active") or [],
            "firmwareVersion": None,
            "lastCommunicationTime": None,
            "manufacturer": "TESLA",
            "partNumber": vin.split("--")[0] if isinstance(vin, str) else None,
            "serialNumber": vin.split("--")[-1] if isinstance(vin, str) else None,
            "teslaEnergyEcuAttributes": {"ecuType": _ECU_STSTSM},
        }
    }


def _powerwall2_blocks(device_controller: Any, vin: Any) -> List[Dict[str, Any]]:
    """The TETHC, TEPOD and TEPINV blocks of each Powerwall 2/+ package
    (``esCan.bus.THC``, paired with ``POD`` and ``PINV`` by index), filled
    from the MSA components where they carry the package's signals:
    ``[tethc, tepod, tepinv]``."""
    msa = _msa_components(device_controller)
    temp_sensors: Dict[str, Any] = {}
    for component in msa:
        serial = component.get("serialNumber")
        if not serial:
            continue
        for signal in _items(component.get("signals")):
            if isinstance(signal, Mapping) and signal.get("name") == "THC_AmbientTemp" and "value" in signal:
                temp_sensors[serial] = signal["value"]

    # TETHC components carry the package serial and join directly; TEPINV
    # components carry the module serial and are paired by order; a TEPOD
    # component repeats its module's serial.
    msa_thc: Dict[str, Dict[str, Any]] = {}
    for component in msa:
        if component.get("serialNumber") and _msa_family(component) == "THC":
            msa_thc.setdefault(component["serialNumber"], _msa_signals(component, "THC_"))
    thc_list = _bus_devices(device_controller, "THC")
    package_serials = [t["packageSerialNumber"] for t in thc_list if t.get("packageSerialNumber")]
    modules = _pw2_msa_module_pairing(msa, package_serials)
    msa_pinv = {package: _msa_signals(module, "PINV_") for package, module in modules.items()}
    tepod_components = {c["serialNumber"]: c for c in msa if c.get("serialNumber") and _msa_family(c) == "POD"}
    msa_pod = {
        package: _msa_signals(tepod_components[module["serialNumber"]], "POD_")
        for package, module in modules.items()
        if module.get("serialNumber") in tepod_components
    }

    pod_list = _items(_lookup(device_controller, "esCan", "bus", "POD"))
    pinv_list = _items(_lookup(device_controller, "esCan", "bus", "PINV"))
    tethc: Dict[str, Any] = {}
    tepod: Dict[str, Any] = {}
    tepinv: Dict[str, Any] = {}
    for i, p in enumerate(thc_list):
        if not isinstance(p, Mapping) or not p.get("packageSerialNumber"):
            continue
        part = p.get("packagePartNumber", str(i))
        serial = p.get("packageSerialNumber", str(i))
        parent = f"TETHC--{part}--{serial}"
        tethc[parent] = {
            "THC_AmbientTemp": temp_sensors.get(serial),
            "THC_State": msa_thc.get(serial, {}).get("THC_State"),
            "alerts": _alerts(p),
            "componentParentDin": f"STSTSM--{vin}",
            "firmwareVersion": None,
            "lastCommunicationTime": None,
            "manufacturer": "TESLA",
            "partNumber": part,
            "serialNumber": serial,
            "teslaEnergyEcuAttributes": {"ecuType": _ECU_TETHC},
        }

        pod = pod_list[i] if i < len(pod_list) else {}
        remaining = _lookup(pod, "POD_EnergyStatus", "POD_nom_energy_remaining")
        full = _lookup(pod, "POD_EnergyStatus", "POD_nom_full_pack_energy")
        to_be_charged = full - remaining if remaining and full and _is_number(remaining) and _is_number(full) else None
        pod_msa = msa_pod.get(serial, {})
        tepod[f"TEPOD--{part}--{serial}"] = {
            "POD_ActiveHeating": None,
            "POD_CCVhold": None,
            "POD_ChargeComplete": None,
            "POD_ChargeRequest": None,
            "POD_DischargeComplete": None,
            "POD_PermanentlyFaulted": None,
            "POD_PersistentlyFaulted": None,
            "POD_available_charge_power": pod_msa.get("POD_available_charge_power"),
            "POD_available_dischg_power": pod_msa.get("POD_available_dischg_power"),
            **{key: pod_msa[key] for key in ("POD_MinCellTemp", "POD_MaxCellTemp") if key in pod_msa},
            "POD_enable_line": None,
            "POD_nom_energy_remaining": remaining,
            "POD_nom_energy_to_be_charged": to_be_charged,
            "POD_nom_full_pack_energy": full,
            "POD_state": None,
            "alerts": _alerts(p),
            "componentParentDin": parent,
            "firmwareVersion": None,
            "lastCommunicationTime": None,
            "manufacturer": "TESLA",
            "partNumber": part,
            "serialNumber": serial,
            "teslaEnergyEcuAttributes": {"ecuType": _ECU_TEPOD},
        }

        pinv = pinv_list[i] if i < len(pinv_list) else {}
        pinv_msa = msa_pinv.get(serial, {})
        tepinv[f"TEPINV--{part}--{serial}"] = {
            "PINV_EnergyCharged": pinv_msa.get("PINV_EnergyCharged"),
            "PINV_EnergyDischarged": pinv_msa.get("PINV_EnergyDischarged"),
            "PINV_Fout": _lookup(pinv, "PINV_Status", "PINV_Fout"),
            "PINV_GridState": _lookup(pinv, "PINV_Status", "PINV_GridState"),
            "PINV_HardwareEnableLine": pinv_msa.get("PINV_HardwareEnableLine"),
            "PINV_HeatsinkTemp": pinv_msa.get("PINV_HeatsinkTemp"),
            "PINV_LifetimeEnergyCharged": pinv_msa.get("PINV_LifetimeEnergyCharged"),
            "PINV_LifetimeEnergyDischarged": pinv_msa.get("PINV_LifetimeEnergyDischarged"),
            "PINV_PllFrequency": pinv_msa.get("PINV_PllFrequency"),
            "PINV_PllLocked": pinv_msa.get("PINV_PllLocked"),
            "PINV_Pnom": _lookup(pinv, "PINV_PowerCapability", "PINV_Pnom"),
            "PINV_Pout": _lookup(pinv, "PINV_Status", "PINV_Pout"),
            "PINV_PowerLimiter": pinv_msa.get("PINV_PowerLimiter"),
            "PINV_Qout": pinv_msa.get("PINV_Qout"),
            "PINV_ReadyForGridForming": pinv_msa.get("PINV_ReadyForGridForming"),
            "PINV_State": _lookup(pinv, "PINV_Status", "PINV_State"),
            "PINV_VSplit1": _lookup(pinv, "PINV_AcMeasurements", "PINV_VSplit1"),
            "PINV_VSplit2": _lookup(pinv, "PINV_AcMeasurements", "PINV_VSplit2"),
            "PINV_Vout": _lookup(pinv, "PINV_Status", "PINV_Vout"),
            "alerts": _alerts(pinv),
            "componentParentDin": parent,
            "firmwareVersion": None,
            "lastCommunicationTime": None,
            "manufacturer": "TESLA",
            "partNumber": part,
            "serialNumber": serial,
            "teslaEnergyEcuAttributes": {"ecuType": _ECU_TEPINV},
        }
    return [tethc, tepod, tepinv]


def _tesync_block(device_controller: Any, vin: Any) -> Dict[str, Any]:
    """The gateway sync board (TESYNC) block: islanding, METER_X (site) and
    METER_Y (solar) readings. Emitted even without a sync board, as
    ``TESYNC--None--None``, as pypowerwall does."""
    sync = next(iter(_bus_devices(device_controller, "SYNC")), {})
    islander = _mapping(_lookup(device_controller, "esCan", "bus", "ISLANDER"))
    part = sync.get("packagePartNumber")
    serial = sync.get("packageSerialNumber")
    # SYNC_* from the MSA component(s) with the gateway serial, first value wins
    sync_msa: Dict[str, Any] = {}
    if serial:
        for component in _msa_components(device_controller):
            if component.get("serialNumber") == serial:
                for name, value in _msa_signals(component, "SYNC_").items():
                    if sync_msa.get(name) is None:
                        sync_msa[name] = value
    block: Dict[str, Any] = {
        f"ISLAND_{n}": _lookup(islander, "ISLAND_AcMeasurements", f"ISLAND_{n}") for n in _ISLAND_AC
    }
    block["ISLAND_GridConnected"] = (
        msa_grid_connected(device_controller)
        if escan_bus_missing(device_controller)
        else grid_connected_name(_lookup(islander, "ISLAND_GridConnection", "ISLAND_GridConnected"))
    )
    block["ISLAND_GridState"] = _lookup(islander, "ISLAND_AcMeasurements", "ISLAND_GridState")
    block.update({f"ISLAND_{n}": _lookup(islander, "ISLAND_AcMeasurements", f"ISLAND_{n}") for n in _ISLAND_AC_REST})
    for meter in ("X", "Y"):
        block.update(
            {
                f"METER_{meter}_{n}": _lookup(sync, f"METER_{meter}_AcMeasurements", f"METER_{meter}_{n}")
                for n in _METER_XY
            }
        )
    block.update(
        {
            "SYNC_ExternallyPowered": sync_msa.get("SYNC_ExternallyPowered"),
            "SYNC_SiteSwitchEnabled": sync_msa.get("SYNC_SiteSwitchEnabled"),
            "SYNC_Uptime": sync_uptime_ms(device_controller),
            "alerts": _alerts(sync),
            "componentParentDin": f"STSTSM--{vin}",
            "firmwareVersion": None,
            "manufacturer": "TESLA",
            "partNumber": part,
            "serialNumber": serial,
            "teslaEnergyEcuAttributes": {"ecuType": _ECU_TESYNC},
        }
    )
    return {f"TESYNC--{part}--{serial}": block}


def _msa_backup_switch(device_controller: Any) -> Mapping[str, Any]:
    """``esCan.bus.MSA`` (Backup Switch), or on a Powerwall 3 the first
    serial-bearing MSA component with METER_Z signals, reshaped like it."""
    msa = _mapping(_lookup(device_controller, "esCan", "bus", "MSA"))
    if msa.get("packageSerialNumber"):
        return msa
    for component in _msa_components(device_controller):
        if not component.get("serialNumber") or not any(
            s["name"].startswith("METER_Z") for s in _named_signals(component)
        ):
            continue
        signals = {s["name"]: s.get("value") for s in _named_signals(component)}
        # PW3 reports VL1G/VL2G/VL3G (to ground) for the VLxN values
        measurements = {
            f"METER_Z_{n}": signals.get(f"METER_Z_{n[:3]}G" if n.startswith("VL") else f"METER_Z_{n}") for n in _METER_Z
        }
        return {
            "packagePartNumber": component.get("partNumber"),
            "packageSerialNumber": component.get("serialNumber"),
            "METER_Z_AcMeasurements": measurements,
        }
    return msa


def _temsa_and_tesla_blocks(device_controller: Any, vin: Any) -> List[Dict[str, Any]]:
    """The Backup Switch (TEMSA) block, when there is one, and the
    ``TESLA--<serial>`` meter block named after it (``TESLA--None``
    without one; its componentParentDin carries the gateway DIN)."""
    msa = _msa_backup_switch(device_controller)
    part = msa.get("packagePartNumber")
    serial = msa.get("packageSerialNumber")
    temsa: Dict[str, Any] = {}
    if serial:
        block: Dict[str, Any] = {
            f"METER_Z_{n}": _lookup(msa, "METER_Z_AcMeasurements", f"METER_Z_{n}") for n in _METER_Z
        }
        block.update(
            {
                "alerts": _alerts(msa),
                "componentParentDin": f"STSTSM--{vin}",
                "firmwareVersion": None,
                "manufacturer": "TESLA",
                "partNumber": part,
                "serialNumber": serial,
                "teslaEnergyEcuAttributes": {"ecuType": _ECU_TEMSA},
            }
        )
        temsa[f"TEMSA--{part}--{serial}"] = block
    tesla = {
        f"TESLA--{serial}": {
            "componentParentDin": f"STSTSM--{vin}",
            "lastCommunicationTime": None,
            "manufacturer": "TESLA",
            "meterAttributes": {"meterLocation": [1]},
            "serialNumber": serial,
        }
    }
    return [temsa, tesla]


def build_vitals(
    device_controller: Any,
    config: Any,
    *,
    pw3_vitals: Optional[Mapping[str, Any]] = None,
    host: Optional[str] = None,
    timestamp: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """The device vitals dict, as pypowerwall's TEDAPI ``vitals()`` builds it.

    ``device_controller`` is the full device controller answer (the
    ``DeviceControllerQuery`` with the extra MSA signals and the TEPOD
    component type: ``control``, ``esCan``, ``components.msa``, ``neurio``,
    ``teslaRemoteMeter``, ``system``); ``config`` is config.json. On a
    Powerwall 3 site pass ``pw3_vitals`` (:func:`build_pw3_vitals`): its
    blocks are merged in last, replacing blocks of the same name. ``host``
    and ``timestamp`` (default: now) go into the ``VITALS`` header.

    Keys, in order: ``VITALS``, ``NEURIO--<serial>``, ``TRM--<din>``,
    ``PVAC--``/``PVS--`` (Powerwall+ PV inverter), ``STSTSM--<vin>``
    (gateway), ``TEPINV--``, ``TEPOD--``, ``TESLA--`` (PV inverters and the
    site meter), ``TESYNC--``, ``TETHC--`` (Powerwall 2/+ packages, by package
    part and serial) and ``TEMSA--`` (Backup Switch), then the Powerwall 3
    blocks. None when either payload is missing."""
    if not isinstance(device_controller, Mapping) or not isinstance(config, Mapping):
        return None
    vin = config.get("vin")
    header = {
        "VITALS": {
            "text": _VITALS_TEXT,
            "timestamp": time.time() if timestamp is None else timestamp,
            "gateway": host,
            "pyPowerwall": __version__,
        }
    }
    neurio = aggregate_neurio_data(config, device_controller, derive_meter_config(config))[0]
    remote_meter = aggregate_remote_meter_data(
        config, device_controller, derive_meter_config(config, types=REMOTE_METER_TYPES)
    )[0]
    pvac, pvs, tesla = _pvac_blocks(device_controller, config, vin)
    tethc, tepod, tepinv = _powerwall2_blocks(device_controller, vin)
    tesync = _tesync_block(device_controller, vin)
    temsa, site_meter = _temsa_and_tesla_blocks(device_controller, vin)
    tesla.update(site_meter)
    vitals: Dict[str, Any] = {
        **header,
        **neurio,
        **remote_meter,
        **pvac,
        **pvs,
        **_ststsm_block(device_controller, vin),
        **tepinv,
        **tepod,
        **tesla,
        **tesync,
        **tethc,
        **temsa,
    }
    if pw3_vitals:
        vitals.update(pw3_vitals)
    return vitals


# ── Battery blocks ───────────────────────────────────────────────────


def battery_blocks(config: Any) -> List[Any]:
    """config.json's ``battery_blocks`` (one per Powerwall, with its
    ``battery_expansions``), ``[]`` when config.json is missing."""
    if not isinstance(config, Mapping):
        return []
    return _items(config.get("battery_blocks"))


def _block(kind: str, part: Any, serial: Any, **values: Any) -> Dict[str, Any]:
    block: Dict[str, Any] = {
        "Type": kind,
        "PackagePartNumber": part,
        "PackageSerialNumber": serial,
        "disabled_reasons": [],
        "pinv_state": None,
        "pinv_grid_state": None,
        "nominal_energy_remaining": None,
        "nominal_full_pack_energy": None,
        "p_out": None,
        "q_out": None,
        "v_out": None,
        "f_out": None,
        "i_out": None,
        "energy_charged": None,
        "energy_discharged": None,
        "off_grid": None,
        "vf_mode": None,
        "wobble_detected": None,
        "charge_power_clamped": None,
        "backup_ready": None,
        "OpSeqState": None,
        "version": None,
    }
    block.update(values)
    return block


def build_blocks(vitals: Any, config: Any) -> Optional[Dict[str, Dict[str, Any]]]:
    """Battery blocks in the shape of the original ``system_status``
    ``battery_blocks``, keyed ``"<part>--<serial>"`` for each Powerwall
    (from its ``TEPINV--`` vitals block, with energy from the matching
    ``TEPOD--``) and ``"<serial>"`` for each expansion pack config.json lists
    (``"Type": "BatteryExpansion"``, energy from its ``TEPOD--<din>``).

    ``vitals`` is :func:`build_vitals`'s result, ``config`` config.json. None
    when there are no vitals."""
    if not isinstance(vitals, Mapping):
        return None
    blocks: Dict[str, Dict[str, Any]] = {}
    for key, inverter in vitals.items():
        if not isinstance(key, str) or not key.startswith("TEPINV--"):
            continue
        parts = key.split("--")
        if len(parts) < 3:
            continue
        part, serial = parts[1], parts[2]
        blocks[f"{part}--{serial}"] = _block(
            "",
            part,
            serial,
            pinv_state=_lookup(inverter, "PINV_State"),
            pinv_grid_state=_lookup(inverter, "PINV_GridState"),
            p_out=_lookup(inverter, "PINV_Pout"),
            v_out=_lookup(inverter, "PINV_Vout"),
            f_out=_lookup(inverter, "PINV_Fout"),
        )
        pod_key = f"TEPOD--{part}--{serial}"
        if pod_key in vitals:
            blocks[f"{part}--{serial}"].update(
                nominal_energy_remaining=_lookup(vitals, pod_key, "POD_nom_energy_remaining"),
                nominal_full_pack_energy=_lookup(vitals, pod_key, "POD_nom_full_pack_energy"),
            )
    for battery in battery_blocks(config):
        if not isinstance(battery, Mapping):
            continue
        for expansion in _items(battery.get("battery_expansions")):
            exp_din = expansion.get("din") if isinstance(expansion, Mapping) else None
            if not exp_din or not isinstance(exp_din, str):
                continue
            parts = exp_din.split("--")
            if len(parts) < 2:
                continue
            pod_key = f"TEPOD--{exp_din}"
            blocks[parts[1]] = _block(
                "BatteryExpansion",
                parts[0],
                parts[1],
                nominal_energy_remaining=_lookup(vitals, pod_key, "POD_nom_energy_remaining"),
                nominal_full_pack_energy=_lookup(vitals, pod_key, "POD_nom_full_pack_energy"),
            )
    return blocks


__all__ = [
    "GATEWAY_START_TIME_TOLERANCE_S",
    "GATEWAY_UPTIME_RESET_MS",
    "PVAC_FAN_SIGNAL_NAMES",
    "PW3_EXTRA_SIGNAL_NAMES",
    "battery_blocks",
    "build_blocks",
    "build_pw3_vitals",
    "build_vitals",
    "component_signal_value",
    "escan_bus_missing",
    "extract_fan_speeds",
    "extract_pw3_fan_speeds",
    "fan_speeds",
    "gateway_uptime",
    "grid_connected_name",
    "msa_grid_connected",
    "parse_gateway_time",
    "signal_value",
    "sync_uptime_ms",
]

"""Meter readings in the shape of the gateway's original vitals.

Pure functions over the gateway's ``config.json`` and its device-controller
answer: which meters config.json declares (:func:`derive_meter_config`), and
their CT readings as ``NEURIO--<serial>`` / ``TRM--<din>`` vitals blocks plus a
per-CT hierarchy (:func:`aggregate_neurio_data`,
:func:`aggregate_remote_meter_data`, :func:`remote_meter_readings`). Nothing
here does I/O, and absent or malformed input gives empty results, never an
exception.

Ported from pypowerwall's ``tedapi`` module (``TEDAPI.derive_meter_config``,
``aggregate_neurio_data``, ``aggregate_remote_meter_data`` and
``get_remote_meter_readings``; MIT, Copyright (c) Jason A. Cox; see NOTICE).
Output keys, nesting and units are unchanged so existing consumers keep
working.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Dict, List, Optional, Tuple

#: config.json meter type of a Neurio wired CT meter.
NEURIO_METER_TYPES: Tuple[str, ...] = ("neurio_w2_tcp",)
#: config.json meter types of a Tesla Remote Meter. Both report through the
#: full device controller's ``teslaRemoteMeter`` field, in the same shape.
REMOTE_METER_TYPES: Tuple[str, ...] = ("trm_mb", "trm_wifi")

_CT_SLOTS = 4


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


def derive_meter_config(config: Any, types: Sequence[str] = NEURIO_METER_TYPES) -> Dict[str, Dict[str, Any]]:
    """The meters of ``config.json`` of the given ``types``, keyed by the
    meter's ``connection.device_serial``.

    ``config`` is the gateway's config.json. Each entry is ``{"type",
    "location": [loc] * 4, "cts": [bool] * 4, "inverted", "connection",
    "real_power_scale_factor"}``; config.json lists a meter once per location,
    so the entries of one device are merged CT by CT (an enabled CT takes that
    entry's location). Meters without a device serial are skipped. ``{}`` when
    config.json is missing or has no ``meters`` list (a gateway restarted
    mid re-commissioning returns ``"meters": null``). The input is not
    modified."""
    meter_config: Dict[str, Dict[str, Any]] = {}
    meters = config.get("meters") if isinstance(config, Mapping) else None
    if not isinstance(meters, list):
        return meter_config
    for meter in meters:
        if not isinstance(meter, Mapping) or meter.get("type") not in types:
            continue
        device_serial = _lookup(meter, "connection", "device_serial")
        if not device_serial:
            continue
        cts = meter.get("cts", [False] * _CT_SLOTS)
        cts = list(cts) if isinstance(cts, list) else [False] * _CT_SLOTS
        location = meter.get("location", "")
        entry = meter_config.get(device_serial)
        if entry is None:
            meter_config[device_serial] = {
                "type": meter.get("type"),
                "location": [location] * _CT_SLOTS,
                "cts": cts,
                "inverted": meter.get("inverted"),
                "connection": meter.get("connection"),
                "real_power_scale_factor": meter.get("real_power_scale_factor", 1),
            }
            continue
        # Another location of a meter already seen: merge its enabled CTs.
        for index, enabled in enumerate(cts):
            if not enabled:
                continue
            while len(entry["cts"]) <= index:
                entry["cts"].append(False)
            while len(entry["location"]) <= index:
                entry["location"].append(entry["location"][0] if entry["location"] else "")
            entry["cts"][index] = True
            entry["location"][index] = location
    return meter_config


def has_remote_meter(config: Any) -> bool:
    """Whether config.json declares a Tesla Remote Meter, i.e. whether
    :func:`remote_meter_readings` needs the full device controller at all
    (most sites have none)."""
    return bool(derive_meter_config(config, types=REMOTE_METER_TYPES))


def _ct_enabled(meter_config: Any, serial: Any, index: int) -> bool:
    """Whether CT ``index`` of a meter is shown: unless config.json lists the
    meter with that CT disabled."""
    cts = _lookup(meter_config, serial, "cts")
    return not (isinstance(cts, list) and index < len(cts) and not cts[index])


def _scale_factor(meter_config: Any, serial: Any) -> Any:
    factor = _lookup(meter_config, serial, "real_power_scale_factor")
    return factor if _is_number(factor) and factor else 1


def _ct_location(meter_config: Any, serial: Any, index: int) -> Any:
    location = _lookup(meter_config, serial, "location")
    return location[index] if isinstance(location, list) and len(location) > index else None


def aggregate_neurio_data(
    config: Any, status: Any, meter_config: Any
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Neurio CT readings as ``(flat, hierarchy)``.

    ``config`` is config.json (for the gateway DIN, ``vin``), ``status`` the
    device controller answer (basic or full; ``neurio.readings``) and
    ``meter_config`` the result of :func:`derive_meter_config` for the Neurio
    types. ``flat`` maps ``"NEURIO--<serial>"`` to a vitals block with
    ``NEURIO_CT<i>_InstRealPower`` (scaled by the meter's
    ``real_power_scale_factor``), ``_InstReactivePower``, ``_InstVoltage``,
    ``_InstCurrent`` and ``_Location`` per shown CT; ``hierarchy`` maps
    ``"CT<i>"`` to ``{"Index", "InstRealPower", ...}``. CTs config.json
    disables are left out. A meter's own power reading that is null gives an
    ``InstRealPower`` of None."""
    neurio_flat: Dict[str, Dict[str, Any]] = {}
    neurio_hierarchy: Dict[str, Dict[str, Any]] = {}
    for count, reading in enumerate(_items(_lookup(status, "neurio", "readings")), start=1000):
        if not isinstance(reading, Mapping):
            continue
        serial = reading.get("serial", str(count))
        factor = _scale_factor(meter_config, serial)
        cts_flat: Dict[str, Any] = {}
        for index, ct in enumerate(_items(reading.get("dataRead"))):
            if not isinstance(ct, Mapping) or not _ct_enabled(meter_config, serial, index):
                continue
            power = ct.get("realPowerW", 0)
            ct_hierarchy = {
                "Index": index,
                "InstRealPower": power * factor if _is_number(power) else None,
                "InstReactivePower": ct.get("reactivePowerVAR"),
                "InstVoltage": ct.get("voltageV"),
                "InstCurrent": ct.get("currentA"),
                "Location": _ct_location(meter_config, serial, index),
            }
            neurio_hierarchy[f"CT{index}"] = ct_hierarchy
            cts_flat.update({f"NEURIO_CT{index}_{key}": value for key, value in ct_hierarchy.items() if key != "Index"})
        manufacturer = "NEURIO" if _lookup(meter_config, serial, "type") == "neurio_w2_tcp" else None
        neurio_flat[f"NEURIO--{serial}"] = {
            **cts_flat,
            "componentParentDin": _lookup(config, "vin"),
            "firmwareVersion": None,
            "lastCommunicationTime": reading.get("timestamp"),
            "manufacturer": manufacturer,
            "meterAttributes": {"meterLocation": []},
            "serialNumber": serial,
        }
    return neurio_flat, neurio_hierarchy


def aggregate_remote_meter_data(
    config: Any, status: Any, meter_config: Any
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Tesla Remote Meter CT readings as ``(flat, hierarchy)``.

    ``config`` is config.json (``vin``), ``status`` the *full* device
    controller answer (``teslaRemoteMeter.meters``; the basic status doesn't
    carry it) and ``meter_config`` the result of :func:`derive_meter_config`
    for :data:`REMOTE_METER_TYPES`. ``flat`` maps ``"TRM--<din>"`` to a vitals
    block with ``TRM_CT<i>_InstRealPower`` (scaled; a null reading counts as
    0), ``_InstReactivePower``, ``_InstVoltage``, ``_InstCurrent``,
    ``_EnergyExportedWs``, ``_EnergyImportedWs`` and ``_Location`` per shown
    CT. ``hierarchy`` maps ``"<din>:<ct index>"`` (so a second meter doesn't
    overwrite the first) to the same values plus ``"Index"`` (the CT's slot,
    which maps it to a phase) and ``"Timestamp"`` (the meter's reading time;
    it stays frozen while the meter is out of contact)."""
    remote_flat: Dict[str, Dict[str, Any]] = {}
    remote_hierarchy: Dict[str, Dict[str, Any]] = {}
    for meter in _items(_lookup(status, "teslaRemoteMeter", "meters")):
        if not isinstance(meter, Mapping):
            continue
        din = meter.get("din")
        if not din:
            continue
        reading = meter.get("reading")
        if not isinstance(reading, Mapping):
            reading = {}
        factor = _scale_factor(meter_config, din)
        cts_flat: Dict[str, Any] = {}
        for index, ct in enumerate(_items(reading.get("ctReadings"))):
            if not isinstance(ct, Mapping) or not _ct_enabled(meter_config, din, index):
                continue
            power = ct.get("realPowerW")
            ct_hierarchy = {
                "Index": index,
                "InstRealPower": (power if _is_number(power) else 0) * factor,
                "InstReactivePower": ct.get("reactivePowerVAR"),
                "InstVoltage": ct.get("voltageV"),
                "InstCurrent": ct.get("currentA"),
                "EnergyExportedWs": ct.get("energyExportedWs"),
                "EnergyImportedWs": ct.get("energyImportedWs"),
                "Location": _ct_location(meter_config, din, index),
                "Timestamp": reading.get("timestamp"),
            }
            remote_hierarchy[f"{din}:{index}"] = ct_hierarchy
            cts_flat.update(
                {
                    f"TRM_CT{index}_{key}": value
                    for key, value in ct_hierarchy.items()
                    if key not in ("Index", "Timestamp")
                }
            )
        remote_flat[f"TRM--{din}"] = {
            **cts_flat,
            "componentParentDin": _lookup(config, "vin"),
            "firmwareVersion": reading.get("firmwareVersion"),
            "lastCommunicationTime": reading.get("timestamp"),
            "manufacturer": "TESLA" if _lookup(meter_config, din, "type") else None,
            "meterAttributes": {"meterLocation": []},
            "serialNumber": din,
        }
    return remote_flat, remote_hierarchy


def remote_meter_readings(config: Any, device_controller: Any) -> Dict[str, Dict[str, Any]]:
    """The Tesla Remote Meter CT hierarchy (see
    :func:`aggregate_remote_meter_data`), or ``{}`` when config.json declares
    no remote meter or either input is missing.

    ``config`` is config.json; ``device_controller`` the full device
    controller answer. Check :func:`has_remote_meter` first to skip fetching
    the device controller on the many sites without one."""
    if not isinstance(config, Mapping):
        return {}
    meter_config = derive_meter_config(config, types=REMOTE_METER_TYPES)
    if not meter_config or not isinstance(device_controller, Mapping):
        return {}
    return aggregate_remote_meter_data(config, device_controller, meter_config)[1]


def _meter_aggregates(status: Any) -> Optional[Dict[str, Any]]:
    """``control.meterAggregates`` as ``{LOCATION: realPowerW}``, or None."""
    aggregates = _lookup(status, "control", "meterAggregates")
    if not isinstance(aggregates, list):
        return None
    return {
        meter["location"].upper(): meter.get("realPowerW")
        for meter in aggregates
        if isinstance(meter, Mapping) and isinstance(meter.get("location"), str)
    }


def current_power(status: Any, location: Optional[str] = None) -> Any:
    """Real power in watts at a meter location, from the status
    (DeviceControllerQuery) answer's ``control.meterAggregates``.

    ``location`` is BATTERY, SITE, LOAD, SOLAR, SOLAR_RGM, GENERATOR or
    CONDUCTOR (any case). Without a location, returns ``{LOCATION: watts}``
    for every location reported. None when the status has no aggregates or
    not that location."""
    power_map = _meter_aggregates(status)
    if power_map is None or location is None:
        return power_map
    return power_map.get(location.upper())


def backup_time_remaining(status: Any) -> Optional[float]:
    """Hours of backup at the current load: the status answer's
    ``control.systemStatus.nominalEnergyRemainingWh`` over the LOAD power.
    None when either is missing or zero."""
    remaining = _lookup(status, "control", "systemStatus", "nominalEnergyRemainingWh")
    load = current_power(status, "LOAD")
    if not remaining or not load or not _is_number(remaining) or not _is_number(load):
        return None
    return float(remaining / load)


def battery_level(status: Any) -> Optional[float]:
    """Battery charge in percent from the status answer's
    ``control.systemStatus`` (energy remaining over full pack energy). None
    when either is missing or zero."""
    remaining = _lookup(status, "control", "systemStatus", "nominalEnergyRemainingWh")
    full = _lookup(status, "control", "systemStatus", "nominalFullPackEnergyWh")
    if not remaining or not full or not _is_number(remaining) or not _is_number(full):
        return None
    return float(remaining / full * 100)


__all__ = [
    "NEURIO_METER_TYPES",
    "REMOTE_METER_TYPES",
    "aggregate_neurio_data",
    "aggregate_remote_meter_data",
    "backup_time_remaining",
    "battery_level",
    "current_power",
    "derive_meter_config",
    "has_remote_meter",
    "remote_meter_readings",
]

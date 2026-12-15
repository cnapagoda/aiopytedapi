"""Derived readings: what pypowerwall's ``Powerwall`` methods compute on top
of the ``/api/*`` answers, without I/O.

Ported from pypowerwall v0.25.0 (https://github.com/jasonacox/pypowerwall,
MIT License, Copyright (c) 2021 Jason A. Cox): the pure parts of ``level()``,
``power()``, ``site()`` / ``solar()`` / ``battery()`` / ``load()`` /
``grid()`` / ``home()``, ``status()``, ``version()``, ``uptime()``,
``site_name()``, ``temps()``, ``alerts()``, ``strings()``, ``grid_status()``,
``battery_blocks()``, ``get_reserve()``, ``get_mode()``,
``get_time_remaining()``, ``get_grid_charging()`` and ``get_grid_export()``
(``pypowerwall/__init__.py``, ``pypowerwall_base.py`` and the TEDAPI backend).
Results keep pypowerwall's types, units and None cases.

The inputs are the same as :mod:`aiopytedapi.local_api`'s: the gateway
``status``, ``config.json``, the ``vitals`` dict, or one of the ``/api/*``
answers built there (named for each function).
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from .local_api import (
    _is_number,
    _lookup,
    api_operation,
    api_system_status_grid_status,
    api_system_status_soe,
    current_power,
)

#: pypowerwall's ``grid_status()`` map: the gateway's grid status to
#: ``"string"`` and ``"numeric"`` output.
GRID_STATUS_MAP: Dict[str, Dict[str, Union[str, int]]] = {
    "SystemGridConnected": {"string": "UP", "numeric": 1},
    "SystemIslandedActive": {"string": "DOWN", "numeric": 0},
    "SystemTransitionToGrid": {"string": "SYNCING", "numeric": -1},
    "SystemTransitionToIsland": {"string": "SYNCING", "numeric": -1},
    "SystemIslandedReady": {"string": "SYNCING", "numeric": -1},
    "SystemMicroGridFaulted": {"string": "DOWN", "numeric": 0},
    "SystemWaitForUser": {"string": "DOWN", "numeric": 0},
}
GRID_STATUS_OUTPUT_TYPES = ("json", "string", "numeric")

#: Power sensors of ``/api/meters/aggregates``, and pypowerwall's aliases.
POWER_SENSORS = ("site", "solar", "battery", "load")
_SENSOR_ALIASES = {"grid": "site", "home": "load"}


def app_scale(percent: float) -> float:
    """A raw battery percentage on the Tesla app's scale, which hides the
    bottom 5 %: ``percent / 0.95 - 5 / 0.95``, never below 0."""
    return max(0.0, (percent / 0.95) - (5 / 0.95))


def battery_level(status: Any, scale: bool = False) -> Optional[float]:
    """The battery's state of energy in % (``Powerwall.level()``): remaining /
    full pack energy, or on the Tesla app's scale with ``scale=True`` (0 when
    the battery dips under the hidden 5 %). None when not reported."""
    soe = api_system_status_soe(status)
    if soe is None:
        return None
    level = soe["percentage"]
    return app_scale(level) if scale else level


def time_remaining(status: Any) -> Optional[float]:
    """Backup time left in hours (``get_time_remaining()``): all of the
    remaining battery energy over the current home load. None when either is
    missing or 0."""
    remaining = _lookup(status, ("control", "systemStatus", "nominalEnergyRemainingWh"))
    load = current_power(status, "load")
    if not remaining or not load or not _is_number(remaining) or not _is_number(load):
        return None
    return float(remaining / load)


def power(aggregates: Any) -> Dict[str, Any]:
    """``{"site", "solar", "battery", "load"}`` power (W) from
    ``/api/meters/aggregates`` (``Powerwall.power()``).

    pypowerwall's quirk is kept: every value starts at 0.0, and reading stops
    at the first section that is missing, so a missing or partial payload
    reads as 0 W. Read ``aggregates[section]["instant_power"]`` directly to
    tell a real 0 W from a failed read."""
    values: Dict[str, Any] = dict.fromkeys(POWER_SENSORS, 0.0)
    for sensor in POWER_SENSORS:
        section = aggregates.get(sensor) if isinstance(aggregates, dict) else None
        if not isinstance(section, dict) or "instant_power" not in section:
            break
        values[sensor] = section["instant_power"]
    return values


def fetch_power(aggregates: Any, sensor: str, verbose: bool = False) -> Any:
    """One sensor's power (W) as ``Powerwall.site()`` / ``solar()`` /
    ``battery()`` / ``load()`` / ``grid()`` / ``home()`` give it: from
    :func:`power`, or with ``verbose=True`` the whole
    ``/api/meters/aggregates`` section (None when it's missing). ``grid`` and
    ``home`` are aliases of ``site`` and ``load``."""
    sensor = _SENSOR_ALIASES.get(sensor, sensor)
    if verbose:
        return aggregates.get(sensor) if isinstance(aggregates, dict) else None
    return power(aggregates).get(sensor)


def grid_status(
    status: Any, output_type: str = "string", *, device_controller: Any = None
) -> Optional[Union[str, int]]:
    """The grid status (``Powerwall.grid_status()``) from the gateway status:
    ``"UP"``, ``"DOWN"`` or ``"SYNCING"`` (``output_type="string"``); 1, 0 or -1
    (``"numeric"``); or the ``/api/system_status/grid_status`` JSON as an
    indented, key-sorted string (``"json"``). None when the status doesn't
    say. Raises ValueError for another ``output_type``. ``device_controller``
    is needed on firmware 27.2.0 (see
    :func:`~aiopytedapi.local_api.extract_grid_status`)."""
    if output_type not in GRID_STATUS_OUTPUT_TYPES:
        raise ValueError(f"Invalid value for parameter 'output_type': {output_type}")
    payload = api_system_status_grid_status(status, device_controller)
    if payload is None:
        return None
    if output_type == "json":
        return json.dumps(payload, indent=4, sort_keys=True)
    return GRID_STATUS_MAP.get(payload.get("grid_status") or "", {}).get(output_type)


def _vitals_alerts(devices: Dict[Any, Any]) -> List[Tuple[str, str]]:
    """(device, alert) for every alert of every vitals block."""
    found: List[Tuple[str, str]] = []
    for device, block in devices.items():
        if isinstance(block, dict) and isinstance(block.get("alerts"), list):
            found.extend((str(device), alert) for alert in block["alerts"] if isinstance(alert, str))
    return found


def _solar_powerwall_alerts(solar_powerwall: Any) -> Set[str]:
    """The alerts flagged true in ``/api/solar_powerwall``'s ``pvac_alerts`` and ``pvs_alerts``."""
    names: Set[str] = set()
    for key in ("pvac_alerts", "pvs_alerts"):
        flags = _lookup(solar_powerwall, (key,))
        if isinstance(flags, dict):
            names.update(alert for alert, value in flags.items() if value is True and isinstance(alert, str))
    return names


def _alerts(
    devices: Any, grid_status_payload: Any, solar_powerwall: Any, alertsonly: bool
) -> List[Union[str, Dict[str, str]]]:
    names: Set[str] = set()
    device_alerts: Set[Tuple[str, str]] = set()
    if isinstance(devices, dict) and devices:
        if alertsonly:
            names.update(alert for _, alert in _vitals_alerts(devices))
        else:
            device_alerts.update(_vitals_alerts(devices))
    elif alertsonly:
        # Without vitals: the solar inverter's alerts.
        names.update(_solar_powerwall_alerts(solar_powerwall))
    if isinstance(grid_status_payload, dict):
        if grid_status_payload.get("grid_services_active"):
            names.add("GridServicesActive")
        elif isinstance(grid_status_payload.get("grid_status"), str) and grid_status_payload["grid_status"]:
            names.add(grid_status_payload["grid_status"])
    result: List[Union[str, Dict[str, str]]] = []
    result.extend(sorted({name.replace("SystemGridConnected", "SystemConnectedToGrid") for name in names}))
    if not alertsonly:
        result.extend({device: alert} for device, alert in sorted(device_alerts))
    return result


def alerts(
    vitals: Any,
    status: Any = None,
    *,
    solar_powerwall: Any = None,
    alertsonly: bool = True,
    device_controller: Any = None,
) -> List[Union[str, Dict[str, str]]]:
    """Active alerts (``Powerwall.alerts()``): every vitals block's ``alerts``,
    plus the grid status from ``status`` (``"SystemConnectedToGrid"`` or
    ``"SystemIslandedActive"``), without duplicates. pypowerwall returns them
    in no particular order; here they're sorted.

    With ``alertsonly=False`` the vitals alerts come instead as
    ``{device: alert}`` entries after the (string) grid alert. With no vitals
    (``{}``/None), the true flags of ``solar_powerwall``'s ``pvac_alerts`` and
    ``pvs_alerts`` (the gateway's ``/api/solar_powerwall``) are used.
    ``device_controller`` as for :func:`grid_status`."""
    return _alerts(vitals, api_system_status_grid_status(status, device_controller), solar_powerwall, alertsonly)


def temps(vitals: Any) -> Dict[str, Any]:
    """Powerwall temperatures in °C (``Powerwall.temps()``), keyed by vitals
    block: a Powerwall 2's thermal controller ambient (``TETHC`` blocks,
    ``THC_AmbientTemp``); a Powerwall 3's or expansion pack's hottest pack
    reading (``TEPOD`` blocks with ``HVP_PackTempMax``), listed (None
    included) only once any of them reports one."""
    devices = vitals if isinstance(vitals, dict) else {}
    pw3_blocks = [
        key
        for key, block in devices.items()
        if isinstance(key, str) and key.startswith("TEPOD") and isinstance(block, dict) and "HVP_PackTempMax" in block
    ]
    pw3_has_reading = any(devices[key]["HVP_PackTempMax"] is not None for key in pw3_blocks)
    result: Dict[str, Any] = {}
    for key, block in devices.items():
        if isinstance(key, str) and key.startswith("TETHC"):
            result[key] = block.get("THC_AmbientTemp") if isinstance(block, dict) else None
        elif pw3_has_reading and key in pw3_blocks:
            result[key] = block["HVP_PackTempMax"]
    return result


_STRING_SIGNALS = ("PVAC_PVCurrent", "PVAC_PVMeasuredPower", "PVAC_PVMeasuredVoltage", "PVAC_PvState", "PVS_String")
_DEVICE_SUFFIXES = ("", "1", "2", "3", "4", "5", "6", "7", "8")


def _string_reading(signal: str) -> Tuple[str, str]:
    """(string letter, reading name) of a PVAC/PVS string signal."""
    letter = signal[-1]
    if "Current" in signal:
        return letter, "Current"
    if "Power" in signal:
        return letter, "Power"
    if "Voltage" in signal:
        return letter, "Voltage"
    if "State" in signal:
        return letter, "State"
    if "Connected" in signal:
        return signal[10], "Connected"  # PVS_String<letter>_Connected
    return letter, "Unknown"


def _strings_from_solar_powerwall(solar_powerwall: Any) -> Dict[str, Any]:
    """Strings A, B, C, D, A1, ... from ``/api/solar_powerwall``'s
    ``pvac_status.string_vitals`` (extras beyond 36 dropped)."""
    names = [letter + number for number in _DEVICE_SUFFIXES for letter in "ABCD"]
    string_vitals = _lookup(solar_powerwall, ("pvac_status", "string_vitals"))
    result: Dict[str, Any] = {}
    if not isinstance(string_vitals, list):
        return result
    for name, string in zip(names, [entry for entry in string_vitals if isinstance(entry, dict)]):
        result[name] = {
            "Connected": string.get("connected"),
            "Voltage": string.get("measured_voltage"),
            "Current": string.get("current"),
            "Power": string.get("measured_power"),
        }
    return result


def strings(vitals: Any, *, solar_powerwall: Any = None, verbose: bool = False) -> Dict[str, Any]:
    """Solar string data (``Powerwall.strings()``) from the ``PVAC`` vitals
    blocks and the string flags of their ``PVS`` partners.

    Simplified (default): ``{"A": {"Current", "Power", "Voltage", "State",
    "Connected"}, ...}`` with later inverters' strings numbered (``"A1"``).
    ``verbose=True``: per PVAC block, ``PVAC_Pout`` and every string signal.
    With no vitals, the strings of ``solar_powerwall`` (the gateway's
    ``/api/solar_powerwall``). ``vitals`` is not changed."""
    devices = vitals if isinstance(vitals, dict) else {}
    if not devices:
        return _strings_from_solar_powerwall(solar_powerwall)
    result: Dict[str, Any] = {}
    device_index = 0
    for device, source in devices.items():
        if not isinstance(device, str) or device.split("--")[0] != "PVAC" or not isinstance(source, dict):
            continue
        block = dict(source)  # merge into a copy: the caller's vitals stay as they are
        partner = devices.get("PVS" + device[4:])
        if isinstance(partner, dict):
            block.update({key: value for key, value in partner.items() if isinstance(key, str) and "String" in key})
        signals = [key for key in block if isinstance(key, str) and any(name in key for name in _STRING_SIGNALS)]
        if verbose:
            result[device] = {"PVAC_Pout": block.get("PVAC_Pout")}
            result[device].update({key: block[key] for key in signals})
            continue
        suffix = _DEVICE_SUFFIXES[device_index % len(_DEVICE_SUFFIXES)]
        for key in signals:
            letter, reading = _string_reading(key)
            result.setdefault(letter + suffix, {})[reading] = block[key]
        device_index += 1
    return result


def battery_blocks(system_status: Any, vitals: Any) -> Optional[Dict[str, Any]]:
    """Each battery's details (``Powerwall.battery_blocks()``), keyed by
    package serial number: its ``/api/system_status`` ``battery_blocks`` entry
    (without ``PackageSerialNumber``) plus ``THC_State`` and ``temperature``
    (``THC_AmbientTemp``, °C) from its ``TETHC--<part>--<serial>`` vitals
    block. None when ``system_status`` is None."""
    if system_status is None:
        return None
    result: Dict[Any, Dict[str, Any]] = {}
    for block in _lookup(system_status, ("battery_blocks",)) or []:
        if not isinstance(block, dict):
            continue
        result[block.get("PackageSerialNumber")] = {k: v for k, v in block.items() if k != "PackageSerialNumber"}
    devices = vitals if isinstance(vitals, dict) else {}
    for device, data in devices.items():
        if not isinstance(device, str) or not device.startswith("TETHC--"):
            continue
        parts = device.split("--")
        if len(parts) < 3:
            continue
        thc = data if isinstance(data, dict) else {}
        result.setdefault(parts[2], {}).update(
            {"THC_State": thc.get("THC_State"), "temperature": thc.get("THC_AmbientTemp")}
        )
    return result


def get_reserve(config: Any, scale: bool = True) -> Optional[float]:
    """The backup reserve in % (``Powerwall.get_reserve()``): on the Tesla
    app's scale (default; never below 0) or the gateway's raw scale
    (``scale=False``). None on a solar-only site or without a usable value."""
    operation = api_operation(config)
    value = operation.get("backup_reserve_percent") if operation is not None else None
    if value is None:
        return None
    try:
        percent = float(value)
    except (TypeError, ValueError):
        return None
    if scale:
        percent = max(0, float((percent / 0.95) - (5 / 0.95)))
    return percent


def get_mode(config: Any) -> Optional[str]:
    """The operation mode (``Powerwall.get_mode()``): ``config.json``'s
    ``default_real_mode`` (``"self_consumption"``, ``"backup"``,
    ``"autonomous"``), or None when unset."""
    operation = api_operation(config)
    if operation and operation.get("real_mode"):
        return operation["real_mode"]  # type: ignore[no-any-return]
    return None


def get_grid_charging(config: Any) -> Optional[bool]:
    """Whether the battery may charge from the grid (``get_grid_charging()``):
    the inverse of ``site_info.disallow_charge_from_grid_with_solar_installed``
    (True when unset). None when ``config`` is not a dict."""
    if not isinstance(config, dict):
        return None
    disallow = _lookup(config, ("site_info", "disallow_charge_from_grid_with_solar_installed"))
    if disallow is None:
        return True
    return not disallow


def get_grid_export(config: Any) -> Optional[str]:
    """The grid export rule (``get_grid_export()``):
    ``site_info.customer_preferred_export_rule`` (``"battery_ok"``,
    ``"pv_only"`` or ``"never"``), ``"battery_ok"`` (Tesla's default) when
    unset. None when ``config`` is not a dict."""
    if not isinstance(config, dict):
        return None
    return _lookup(config, ("site_info", "customer_preferred_export_rule")) or "battery_ok"


def get_tou_strategy(config: Any) -> Optional[str]:
    """The time-of-use strategy: ``config.json``'s ``strategy.TOU_mode``
    (``"economic"`` is the one value seen in use). None when it is absent or
    not a non-empty string."""
    if not isinstance(config, dict):
        return None
    value = _lookup(config, ("strategy", "TOU_mode"))
    return value if isinstance(value, str) and value else None


def get_solar_curtailment(config: Any) -> Optional[bool]:
    """Whether solar curtailment while on grid is on:
    ``site_info.on_grid_solar_curtailment_enabled``. The gateway is reported
    to drop the key when it is off, so absent means False. None when there is
    no ``site_info`` object (nothing was read) or the value is not a bool."""
    site_info = config.get("site_info") if isinstance(config, dict) else None
    if not isinstance(site_info, dict):
        return None
    value = site_info.get("on_grid_solar_curtailment_enabled", False)
    return value if isinstance(value, bool) else None


def parse_version(version: Any) -> Optional[int]:
    """A firmware version as an integer (``"23.44.1"`` -> 234401: two digits
    per part, missing parts as 0), for comparing versions. None when it has
    no number to read."""
    if version is None or not isinstance(version, str):
        return None
    text = "".join(c for c in version.split(" ")[0] if c.isdigit() or c in "./\\")
    while len(text.split(".")) < 3:
        text += ".0"
    try:
        parts = [int(part, 10) for part in text.split(".")]
    except ValueError:
        return None
    value = 0
    for part in parts:  # two decimal digits per part, the last part lowest
        value = value * 100 + part
    return value


def version(api_status: Any, int_value: bool = False) -> Union[int, str, None]:
    """The firmware version from ``/api/status`` (``Powerwall.version()``), or
    as an integer (:func:`parse_version`) with ``int_value=True``."""
    text = api_status.get("version") if isinstance(api_status, dict) else None
    return parse_version(text) if int_value else text


def uptime(api_status: Any) -> Any:
    """The gateway's uptime from ``/api/status`` (``Powerwall.uptime()``):
    ``up_time_seconds``, a Go duration such as ``"398h29m44.192s"``, or None."""
    return api_status.get("up_time_seconds") if isinstance(api_status, dict) else None


def site_name(config: Any) -> Optional[str]:
    """The site name (``Powerwall.site_name()``), or None."""
    name = _lookup(config, ("site_info", "site_name"))
    return name if isinstance(name, str) else None

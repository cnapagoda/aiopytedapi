"""The classic gateway ``/api/*`` JSON, built from TEDAPI data without I/O.

Ported from pypowerwall v0.25.0 (https://github.com/jasonacox/pypowerwall,
MIT License, Copyright (c) 2021 Jason A. Cox): the ``get_api_*`` builders of
``PyPowerwallTEDAPI`` (``pypowerwall/tedapi/pypowerwall_tedapi.py``) and the
pure helpers of ``TEDAPI`` they rely on (``pypowerwall/tedapi/__init__.py``).
Output shapes, key names, units, string values and None placeholders are kept
exactly as pypowerwall produces them, so code written against pypowerwall's
``poll("/api/...")`` keeps working.

Where pypowerwall fetches data itself, these functions take it as arguments:

``status``
    The gateway status JSON (pypowerwall's ``TEDAPI.get_status()``): the
    ``control`` (``meterAggregates``, ``alerts.active``, ``systemStatus``,
    ``batteryBlocks``), ``esCan.bus`` (``ISLANDER``, ``SYNC``, ``MSA``,
    ``PVAC``, ``PINV``), ``neurio.readings`` and ``system.time`` sections.
``config``
    The gateway's ``config.json`` (``TedapiClient.get_config()``).
``device_controller``
    The DeviceController (Full) query's JSON (pypowerwall's
    ``TEDAPI.get_device_controller()``): ``components.msa``, ``esCan``,
    ``system.time``, ``teslaRemoteMeter``.
``firmware``
    The firmware details (pypowerwall's ``get_firmware_version(details=True)``):
    ``{"system": {"version": {"text": "26.26.11 c4db63ce", "githash": "..."}}}``.
``vitals``
    The vitals dict (pypowerwall's ``TEDAPI.vitals()``): ``{"<TYPE>--<part>--<serial>":
    {signal: value, ...}, ...}``, as built by the vitals builders.
``pw3_vitals``
    Powerwall 3 only: the Powerwall 3 vitals (pypowerwall's ``get_pw3_vitals()``),
    keyed ``"PVAC--<part>--<serial>"`` (``PVAC_Vout``) and
    ``"TEPINV--<part>--<serial>"`` (``PINV_Vout``). Leave it None on other
    systems, as pypowerwall only reads it when it detected a Powerwall 3.
``remote_meters``
    The Tesla Remote Meter CT readings (pypowerwall's
    ``get_remote_meter_readings()``, the hierarchy half of
    ``aggregate_remote_meter_data()``): ``{"<din>:<ct index>": {"Index",
    "InstRealPower", "InstReactivePower", "InstVoltage", "InstCurrent",
    "EnergyExportedWs", "EnergyImportedWs", "Location", "Timestamp"}}``;
    ``{}``/None without a remote meter.
``neurio_meters``
    The Neurio CT readings (the hierarchy half of pypowerwall's
    ``aggregate_neurio_data()``): ``{"CT<i>": {"Index", "InstRealPower",
    "InstReactivePower", "InstVoltage", "InstCurrent", "Location"}}``.

Missing or malformed data never raises: it gives what pypowerwall gives for
absent data (None, an empty dict or list, or the stub's placeholder values).
"""

from __future__ import annotations

import copy
import logging
import math
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Tuple, Union

from .meters import current_power
from .vitals import (
    GATEWAY_START_TIME_TOLERANCE_S,
    GATEWAY_UPTIME_RESET_MS,
    escan_bus_missing,
    gateway_uptime,
    grid_connected_name,
    msa_grid_connected,
    parse_gateway_time,
    sync_uptime_ms,
)
from .vitals import build_blocks as battery_blocks_from_vitals

if TYPE_CHECKING:
    from typing import TypeGuard

_LOGGER = logging.getLogger(__name__)

Number = Union[int, float]

#: ``start_time`` format of a real gateway's ``/api/status``.
GATEWAY_START_TIME_FORMAT = "%Y-%m-%d %H:%M:%S %z"

#: Gateway SOLAR aggregate (W) at or below which solar counts as "missing"
#: while the ``SolarMeterComms`` alert is active (usually 0, seen as 1 W).
SOLAR_METER_HOLD_ZERO_W = 10
#: Seconds a retained Tesla Remote Meter reading may be from the gateway's
#: clock (older or newer) to be held through a ``SolarMeterComms`` dropout.
SOLAR_METER_HOLD_MAX_AGE = 60


#: The msa TEPOD signals carrying each POD module's available power (W).
POD_POWER_SIGNAL_NAMES = ("POD_available_charge_power", "POD_available_dischg_power")

#: Line-to-neutral voltage above which a leg counts as active.
SIGNIFICANT_VOLTAGE = 100

_UNSET_TIME = "0001-01-01T00:00:00Z"


def _section_template(timeout: int, num_meters: Optional[int], *, with_num_meters: bool = True) -> Dict[str, Any]:
    section: Dict[str, Any] = {
        "last_communication_time": None,
        "instant_power": None,
        "instant_reactive_power": 0,
        "instant_apparent_power": 0,
        "frequency": 0,
        "energy_exported": 0,
        "energy_imported": 0,
        "instant_average_voltage": 0,
        "instant_average_current": 0,
        "i_a_current": 0,
        "i_b_current": 0,
        "i_c_current": 0,
        "last_phase_voltage_communication_time": _UNSET_TIME,
        "last_phase_power_communication_time": _UNSET_TIME,
        "last_phase_energy_communication_time": _UNSET_TIME,
        "timeout": timeout,
    }
    if with_num_meters:
        section["num_meters_aggregated"] = num_meters
    section["instant_total_current"] = None
    return section


# pypowerwall's API_METERS_AGGREGATES_STUB (tedapi/stubs.py), section order kept.
_METERS_AGGREGATES_TEMPLATE: Dict[str, Dict[str, Any]] = {
    "site": _section_template(1500000000, 1),
    "battery": _section_template(1500000000, None),
    "load": _section_template(1500000000, None, with_num_meters=False),
    "solar": _section_template(1000000000, None),
}
_GENERATOR_TEMPLATE: Dict[str, Any] = _section_template(1500000000, 1)

# pypowerwall's API_SYSTEM_STATUS_STUB (tedapi/stubs.py).
_SYSTEM_STATUS_TEMPLATE: Dict[str, Any] = {
    "command_source": "Configuration",
    "battery_target_power": 0,
    "battery_target_reactive_power": 0,
    "nominal_full_pack_energy": None,
    "nominal_energy_remaining": None,
    "max_power_energy_remaining": 0,
    "max_power_energy_to_be_charged": 0,
    "max_charge_power": None,
    "max_discharge_power": None,
    "max_apparent_power": None,
    "instantaneous_max_discharge_power": 0,
    "instantaneous_max_charge_power": 0,
    "instantaneous_max_apparent_power": 0,
    "hardware_capability_charge_power": 0,
    "hardware_capability_discharge_power": 0,
    "grid_services_power": None,
    "system_island_state": None,
    "available_blocks": None,
    "available_charger_blocks": 0,
    "battery_blocks": [],
    "ffr_power_availability_high": 0,
    "ffr_power_availability_low": 0,
    "load_charge_constraint": 0,
    "max_sustained_ramp_rate": 0,
    "grid_faults": [],
    "can_reboot": "Yes",
    "smart_inv_delta_p": 0,
    "smart_inv_delta_q": 0,
    "last_toggle_timestamp": "2023-10-13T04:08:05.957195-07:00",
    "solar_real_power_limit": None,
    "score": 10000,
    "blocks_controlled": None,
    "primary": True,
    "auxiliary_load": 0,
    "all_enable_lines_high": True,
    "inverter_nominal_usable_power": 0,
    "expected_energy_remaining": 0,
}


# ── Small helpers ────────────────────────────────────────────────────


def _lookup(data: Any, keys: Iterable[Any]) -> Any:
    """``data[k1][k2]...``, or None when a key is missing or a level is not
    a dict (pypowerwall's ``lookup``)."""
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _is_number(value: Any) -> TypeGuard[Number]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _num(value: Any) -> Number:
    """A number as given, anything else (None, text, bool) as 0."""
    return value if _is_number(value) else 0


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _values(hierarchy: Any) -> List[Dict[str, Any]]:
    """The CT entries of a remote meter / Neurio hierarchy that are dicts."""
    if not isinstance(hierarchy, dict):
        return []
    return [entry for entry in hierarchy.values() if isinstance(entry, dict)]


def go_duration(milliseconds: Number) -> str:
    """Milliseconds as Go's ``time.Duration.String()`` writes them
    (``"398h29m44.192s"``), the format of the gateway's ``up_time_seconds``."""
    ms = round(float(milliseconds))
    if ms <= 0:
        return "0s"
    if ms < 1000:
        return f"{ms}ms"
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, frac = divmod(rem, 1000)
    sec = f"{seconds}.{frac:03d}".rstrip("0") if frac else str(seconds)
    if hours:
        return f"{hours}h{minutes}m{sec}s"
    if minutes:
        return f"{minutes}m{sec}s"
    return f"{sec}s"


def compute_ll_voltage(v1n: Any = 0, v2n: Any = 0, v3n: Any = 0) -> Number:
    """Line-to-line voltage from up to three line-to-neutral voltages.

    Legs above :data:`SIGNIFICANT_VOLTAGE` count as active: one active leg is
    single phase (its voltage), two are split phase (their sum), three are
    three phase (the average of the three line-to-line voltages). With no
    active leg, the sum of all three. None (and anything not a number)
    counts as 0."""
    legs = [v if _is_number(v) else 0 for v in (v1n, v2n, v3n)]
    active = [v for v in legs if v and abs(v) > SIGNIFICANT_VOLTAGE]
    if not active:
        return legs[0] + legs[1] + legs[2]
    if len(active) == 1:
        return active[0]
    if len(active) == 2:
        return active[0] + active[1]
    v1, v2, v3 = legs
    v12 = math.sqrt(v1**2 + v2**2 + v1 * v2)
    v23 = math.sqrt(v2**2 + v3**2 + v2 * v3)
    v31 = math.sqrt(v3**2 + v1**2 + v3 * v1)
    return (v12 + v23 + v31) / 3


# ── Gateway uptime (for /api/status) ─────────────────────────────────


# ── Grid status and meter power ──────────────────────────────────────


def extract_grid_status(status: Any, device_controller: Any = None) -> Optional[str]:
    """``"SystemGridConnected"`` or ``"SystemIslandedActive"`` from the gateway
    status (its active alerts, then the islander's grid connection), or None
    when neither says.

    Firmware 27.2.0 sends ``esCan.bus: null``: the islander's grid connection
    is then read from the MSA components of ``device_controller`` (the full
    device controller answer, see :func:`~aiopytedapi.vitals.escan_bus_missing`)."""
    if status is None:
        return None
    alerts = _lookup(status, ("control", "alerts", "active"))
    if isinstance(alerts, list) and "SystemConnectedToGrid" in alerts:
        return "SystemGridConnected"
    if escan_bus_missing(status):
        grid_state = msa_grid_connected(device_controller)
    else:
        grid_state = grid_connected_name(
            _lookup(status, ("esCan", "bus", "ISLANDER", "ISLAND_GridConnection", "ISLAND_GridConnected"))
        )
    if not grid_state:
        return None
    if grid_state == "ISLAND_GridConnected_Connected":
        return "SystemGridConnected"
    return "SystemIslandedActive"


def _current(power: Any, voltage: Any) -> Optional[float]:
    """Power / voltage when both are usable, else None."""
    if voltage and _is_number(voltage) and _is_number(power):
        return float(power / voltage)
    return None


# ── /api/meters/aggregates ───────────────────────────────────────────


def _remote_phases(cts: List[Dict[str, Any]]) -> Tuple[List[Any], List[Any]]:
    """Per-phase (voltages, signed currents) of remote meter CTs, each on the
    phase of its own CT slot (``Index`` 0-2; others skipped), so a skipped
    slot keeps the phases in place."""
    volts: List[Any] = [0, 0, 0]
    amps: List[Any] = [0, 0, 0]
    for ct_reading in cts:
        index = ct_reading.get("Index")
        if index not in (0, 1, 2):
            continue
        slot = int(index)
        amps[slot] = math.copysign(_num(ct_reading.get("InstCurrent")), _num(ct_reading.get("InstRealPower")))
        volts[slot] = ct_reading.get("InstVoltage") or 0
    return volts, amps


def _sync_meter_phases(status: Dict[str, Any], letter: str, readings: Dict[str, Any]) -> Tuple[List[Any], List[Any]]:
    """Per-phase (voltages, currents) of a gateway site meter (X or Z): the
    islander's grid-side voltages, and each CT's current, negative when its
    real power is."""
    islander = _dict(_lookup(status, ("esCan", "bus", "ISLANDER", "ISLAND_AcMeasurements")))
    volts: List[Any] = [islander.get(f"ISLAND_VL{phase}N_Main", 0) for phase in ("1", "2", "3")]
    amps: List[Any] = []
    for ct in ("A", "B", "C"):
        amp = readings.get(f"METER_{letter}_CT{ct}_I", 0)
        real_power = readings.get(f"METER_{letter}_CT{ct}_InstRealPower")
        if _is_number(real_power) and real_power < 0 and _is_number(amp):
            amp = -abs(amp)
        amps.append(amp)
    return volts, amps


def _neurio_phases(neurio_meters: Any) -> Tuple[List[Any], List[Any], bool]:
    """Per-phase (voltages, signed currents) of the Neurio CTs assigned to the
    site, in order (up to three), and whether there was one."""
    volts: List[Any] = [0, 0, 0]
    amps: List[Any] = [0, 0, 0]
    site_cts = [ct for ct in _values(neurio_meters) if ct.get("Location") == "site"]
    for slot, ct_reading in enumerate(site_cts[:3]):
        amps[slot] = math.copysign(_num(ct_reading.get("InstCurrent")), _num(ct_reading.get("InstRealPower")))
        volts[slot] = ct_reading.get("InstVoltage", 0)
    return volts, amps, bool(site_cts)


def _site_section(status: Dict[str, Any], remote_meters: Any, neurio_meters: Any) -> Dict[str, Any]:
    """Site (grid): voltage and per-phase current from Meter X, then Meter Z,
    then Neurio, then a Tesla Remote Meter; a phase's current is negative
    when its real power is."""
    grid_power = current_power(status, "site")
    meter_x = _dict(_lookup(status, ("esCan", "bus", "SYNC", "METER_X_AcMeasurements")))
    meter_z = _dict(_lookup(status, ("esCan", "bus", "MSA", "METER_Z_AcMeasurements")))
    volts: List[Any] = [0, 0, 0]
    amps: List[Any] = [0, 0, 0]
    used_meter: Optional[str] = None
    if meter_x and not meter_x.get("isMIA", False):
        volts, amps = _sync_meter_phases(status, "X", meter_x)
        used_meter = "Meter X"
    elif meter_z and not meter_z.get("isMIA", False):
        volts, amps = _sync_meter_phases(status, "Z", meter_z)
        used_meter = "Meter Z"
    elif _lookup(status, ("neurio", "readings")):
        volts, amps, found = _neurio_phases(neurio_meters)
        used_meter = "Neurio" if found else None
    if used_meter is None:
        # Also when Neurio has no CT on the site: its CTs then measure other circuits.
        site_cts = [ct for ct in _values(remote_meters) if ct.get("Location") == "site"]
        if site_cts:
            volts, amps = _remote_phases(site_cts)
            used_meter = "Remote Meter"
    vll_site: Optional[Number] = compute_ll_voltage(volts[0], volts[1], None if volts[2] == 0 else volts[2])
    if vll_site == 0:
        vll_site = None
    i_site = _current(grid_power, vll_site)
    return {
        "instant_power": grid_power,
        "instant_average_voltage": vll_site,
        "instant_average_current": i_site,
        "i_a_current": amps[0],
        "i_b_current": amps[1],
        "i_c_current": amps[2],
        "instant_total_current": i_site,
        "num_meters_aggregated": 1,
        "disclaimer": f"site: voltage/current from {used_meter or 'unknown'}",
    }


def _load_section(status: Dict[str, Any]) -> Dict[str, Any]:
    """Load (home): voltage from the islander's load side, current from power."""
    load_power = current_power(status, "load")
    islander = _dict(_lookup(status, ("esCan", "bus", "ISLANDER", "ISLAND_AcMeasurements")))
    vll_load: Optional[Number] = compute_ll_voltage(
        islander.get("ISLAND_VL1N_Load", 0), islander.get("ISLAND_VL2N_Load", 0), islander.get("ISLAND_VL3N_Load", 0)
    )
    if vll_load == 0:
        vll_load = None
    i_load = _current(load_power, vll_load)
    return {
        "instant_power": load_power,
        "instant_average_voltage": vll_load,
        "instant_average_current": i_load,
        "i_a_current": 0,
        "i_b_current": 0,
        "i_c_current": 0,
        "instant_total_current": i_load,
        "num_meters_aggregated": 1,
        "disclaimer": "load: voltage from ISLAND_AcMeasurements, current calculated from power",
    }


def _pw3_voltages(pw3_vitals: Any, prefix: str, signal: str) -> List[Number]:
    """The non-zero ``signal`` values of the ``prefix`` blocks of Powerwall 3 vitals."""
    found: List[Number] = []
    for key, block in _dict(pw3_vitals).items():
        if isinstance(key, str) and key.startswith(prefix) and isinstance(block, dict):
            value = block.get(signal)
            if value and _is_number(value):
                found.append(value)
    return found


def _pvac_voltages(status: Dict[str, Any], pw3_vitals: Any) -> List[Number]:
    """The output voltages of the solar inverters that report one (Powerwall 3
    PVAC vitals, then esCan PVAC devices with a serial), so zeros don't drag
    the average down."""
    volts = _pw3_voltages(pw3_vitals, "PVAC--", "PVAC_Vout")
    for pvac in _list(_lookup(status, ("esCan", "bus", "PVAC"))):
        if not isinstance(pvac, dict) or not pvac.get("packageSerialNumber"):
            continue
        value = _lookup(pvac, ("PVAC_Status", "PVAC_Vout"))
        if value and _is_number(value):
            volts.append(value)
    return volts


def _solar_section(status: Dict[str, Any], remote_meters: Any, pw3_vitals: Any) -> Dict[str, Any]:
    """Solar: voltage from PVAC, then Meter Y, then a Tesla Remote Meter;
    per-phase current from Meter Y, then a Tesla Remote Meter. The voltage and
    current sources are picked independently: a remote-metered solar circuit
    has no Meter Y."""
    solar_power = current_power(status, "solar")
    pvac_volts = _pvac_voltages(status, pw3_vitals)
    count_solar = len(pvac_volts)
    vll_solar: Optional[Number] = sum(pvac_volts) / count_solar if count_solar else 0
    voltage_source = "PVAC" if vll_solar else None
    meter_y = _dict(_lookup(status, ("esCan", "bus", "SYNC", "METER_Y_AcMeasurements")))
    amps: List[Any] = [meter_y.get(f"METER_Y_CT{ct}_I", 0) for ct in ("A", "B", "C")]
    current_source = "Meter Y" if (amps[0] or amps[1] or amps[2]) else None
    if not vll_solar:
        vll_solar = compute_ll_voltage(
            meter_y.get("METER_Y_VL1N", 0), meter_y.get("METER_Y_VL2N", 0), meter_y.get("METER_Y_VL3N", 0)
        )
        if vll_solar:
            voltage_source = "Meter Y"
    solar_cts = [ct for ct in _values(remote_meters) if ct.get("Location") == "solar"]
    if (not vll_solar or not current_source) and solar_cts:
        volts, remote_amps = _remote_phases(solar_cts)
        if not current_source:
            amps = remote_amps
            current_source = "Remote Meter"
        if not vll_solar:
            vll_solar = compute_ll_voltage(volts[0], volts[1], None if volts[2] == 0 else volts[2]) or 0
            if vll_solar:
                voltage_source = "Remote Meter"
    # Without a current source the wording is pypowerwall's original fixed string.
    current_desc = f"current from {current_source}" if current_source else "calculated current from power"
    disclaimer = f"solar: voltage from {voltage_source or 'unknown'}, {current_desc}"
    if vll_solar == 0:
        vll_solar = None
    i_solar = _current(solar_power, vll_solar)
    return {
        "instant_power": solar_power,
        "instant_average_voltage": vll_solar,
        "instant_average_current": i_solar,
        "i_a_current": amps[0],
        "i_b_current": amps[1],
        "i_c_current": amps[2],
        "instant_total_current": i_solar,
        "num_meters_aggregated": count_solar,
        "disclaimer": disclaimer,
    }


def _battery_section(status: Dict[str, Any], pw3_vitals: Any) -> Dict[str, Any]:
    """Battery: the average inverter output voltage (PINV), current from power."""
    battery_power = current_power(status, "battery")
    volts = _pw3_voltages(pw3_vitals, "TEPINV--", "PINV_Vout")
    for pinv in _list(_lookup(status, ("esCan", "bus", "PINV"))):
        value = _lookup(pinv, ("PINV_Status", "PINV_Vout"))
        if value and _is_number(value):
            volts.append(value)
    count_battery = len(volts)
    vll_battery: Optional[Number] = sum(volts) / count_battery if count_battery else 0
    if vll_battery == 0:
        vll_battery = None
    i_battery = _current(battery_power, vll_battery)
    return {
        "instant_power": battery_power,
        "instant_average_voltage": vll_battery,
        "instant_average_current": i_battery,
        "instant_total_current": i_battery,
        "num_meters_aggregated": count_battery,
        "disclaimer": "battery: voltage from PINV, calculated current from power",
    }


def has_generator_meter(config: Any) -> bool:
    """True when ``config.json`` declares a generator meter (a ``meters``
    entry with location ``generator``, any case)."""
    meters = config.get("meters") if isinstance(config, dict) else None
    if not isinstance(meters, list):
        return False
    return any(isinstance(m, dict) and str(m.get("location") or "").lower() == "generator" for m in meters)


def _hold_solar_through_meter_comms(data: Dict[str, Any], status: Dict[str, Any], remote_meters: Any) -> None:
    """Hold solar at the Tesla Remote Meter's retained reading through a
    ``SolarMeterComms`` dropout.

    A Wi-Fi Tesla Remote Meter misses a packet for 8-28 s now and then. Then
    the gateway reports solar as 0 (or None, or a watt or so) with the
    ``SolarMeterComms`` alert active, takes the missing solar off load (which
    goes negative), and keeps the meter's last good reading with its
    timestamp frozen. While the alert is active and the gateway's solar is
    None or within 0..:data:`SOLAR_METER_HOLD_ZERO_W`, solar is set to the
    retained reading (the sum of the solar CTs' ``InstRealPower``) and the
    missing amount is added back to load, if every solar CT's reading is
    within :data:`SOLAR_METER_HOLD_MAX_AGE` seconds of the gateway's clock
    (either way: the reading is fetched a moment after the status). Anything
    else leaves the gateway's values as they are.

    Changes ``data["solar"]`` / ``data["load"]`` in place, only once every
    value has been computed."""
    alerts = _lookup(status, ("control", "alerts", "active")) or []
    if not isinstance(alerts, list) or "SolarMeterComms" not in alerts:
        return
    solar = data["solar"]
    load = data["load"]
    gateway_solar = solar.get("instant_power")
    if gateway_solar is not None and (
        not _is_number(gateway_solar) or not 0 <= gateway_solar <= SOLAR_METER_HOLD_ZERO_W
    ):
        return
    solar_cts = [ct for ct in _values(remote_meters) if ct.get("Location") == "solar"]
    if not solar_cts:
        _LOGGER.debug("SolarMeterComms active with solar 0, but no remote solar CT to hold from")
        return
    retained = sum(_num(ct.get("InstRealPower")) for ct in solar_cts)
    if retained <= 0:
        _LOGGER.debug("SolarMeterComms active, retained remote solar reading is %s W - not holding", retained)
        return
    # Every solar CT must be datable; with several, the oldest governs.
    system_time = parse_gateway_time(_lookup(status, ("system", "time")))
    ages: List[float] = []
    for ct in solar_cts:
        reading_time = parse_gateway_time(ct.get("Timestamp"))
        if system_time is None or reading_time is None:
            _LOGGER.debug("SolarMeterComms active, reading age unknown - not holding")
            return
        ages.append((system_time - reading_time).total_seconds())
    age = max(ages)
    if age > SOLAR_METER_HOLD_MAX_AGE or min(ages) < -SOLAR_METER_HOLD_MAX_AGE:
        _LOGGER.debug("SolarMeterComms active, retained reading age %.1fs outside the hold window", age)
        return

    solar_updates: Dict[str, Any] = {"instant_power": retained}
    v_solar = solar.get("instant_average_voltage")
    if _is_number(v_solar) and v_solar:
        solar_updates["instant_average_current"] = retained / v_solar
        solar_updates["instant_total_current"] = retained / v_solar
    # A reading newer than the status snapshot (negative age) reads as age 0.
    note = f"solar held from remote meter reading during SolarMeterComms (age {max(age, 0):.0f}s)"
    existing = solar.get("disclaimer")
    solar_updates["disclaimer"] = f"{existing}; {note}" if existing else note
    load_updates: Dict[str, Any] = {}
    load_power = load.get("instant_power")
    if _is_number(load_power):
        # The gateway took exactly the missing solar off load: add it back.
        new_load = load_power + retained - (gateway_solar or 0)
        load_updates["instant_power"] = new_load
        v_load = load.get("instant_average_voltage")
        if _is_number(v_load) and v_load:
            load_updates["instant_average_current"] = new_load / v_load
            load_updates["instant_total_current"] = new_load / v_load
    solar.update(solar_updates)
    load.update(load_updates)


def meters_aggregates(
    status: Any,
    config: Any,
    *,
    remote_meters: Optional[Dict[str, Any]] = None,
    neurio_meters: Optional[Dict[str, Any]] = None,
    pw3_vitals: Optional[Dict[str, Any]] = None,
    native_aggregates: Optional[Dict[str, Any]] = None,
    energy_counters: bool = True,
) -> Optional[Dict[str, Any]]:
    """``/api/meters/aggregates``: ``site``, ``battery``, ``load``, ``solar``
    and, when ``config.json`` declares a generator meter, ``generator``.

    Power (W) is the gateway's ``control.meterAggregates``; a section's power
    and current are None when its location isn't reported. Voltage (V) and
    current (A) come from the sources each section's ``disclaimer`` names.
    ``last_communication_time`` is the gateway's ``system.time`` in every
    section. ``native_aggregates`` (the gateway's own ``/api/meters/aggregates``,
    when the customer login can read it) supplies the lifetime
    ``energy_exported`` / ``energy_imported`` (Wh); without it they stay 0.
    With ``energy_counters`` False (a connection that can't read them) they
    are None instead: not known, rather than zero.

    None when ``status`` or ``config`` is not a dict."""
    if not isinstance(config, dict) or not isinstance(status, dict):
        return None
    timestamp = _lookup(status, ("system", "time"))
    data = copy.deepcopy(_METERS_AGGREGATES_TEMPLATE)
    data["site"].update(_site_section(status, remote_meters, neurio_meters))
    data["load"].update(_load_section(status))
    data["solar"].update(_solar_section(status, remote_meters, pw3_vitals))
    try:
        _hold_solar_through_meter_comms(data, status, remote_meters)
    except Exception as err:  # noqa: BLE001 - never allowed to break the aggregates
        _LOGGER.debug("SolarMeterComms solar hold skipped after error: %r", err)
    data["battery"].update(_battery_section(status, pw3_vitals))
    if has_generator_meter(config):
        data["generator"] = copy.deepcopy(_GENERATOR_TEMPLATE)
        data["generator"].update(
            {
                "instant_power": current_power(status, "generator"),
                "disclaimer": "generator: power from meterAggregates, no voltage/current",
            }
        )
    for section in data.values():
        section["last_communication_time"] = timestamp
    if not energy_counters:
        for section in data.values():
            section["energy_exported"] = section["energy_imported"] = None
    elif isinstance(native_aggregates, dict):
        for name, section in data.items():
            native = native_aggregates.get(name)
            if not isinstance(native, dict):
                continue
            merged = False
            for field in ("energy_exported", "energy_imported"):
                value = native.get(field)
                if _is_number(value):
                    section[field] = value
                    merged = True
            if merged:
                note = "energy from gateway local API"
                existing = section.get("disclaimer")
                section["disclaimer"] = f"{existing}; {note}" if existing else note
    return data


# ── /api/system_status and friends ───────────────────────────────────


def _inverter_usable_power(status: Any) -> Number:
    """The sum of the active inverters' ``PINV_Pnom`` (W); 0 when none reports
    one (a Powerwall 3 has no esCan PINV values)."""
    total: Number = 0
    for pinv in _list(_lookup(status, ("esCan", "bus", "PINV"))):
        if _lookup(pinv, ("PINV_PowerCapability", "isMIA")):
            continue
        value = _lookup(pinv, ("PINV_PowerCapability", "PINV_Pnom"))
        if _is_number(value) and value > 0:
            total += value
    return total


def _pod_available_power(device_controller: Any) -> Tuple[Number, Number]:
    """The sums of the POD modules' available charge and discharge power (W)
    from the DeviceController's msa components; each sum is 0 unless every
    POD module reported a usable value (0 included) for it."""
    charge_signal, discharge_signal = POD_POWER_SIGNAL_NAMES
    pod_power: Dict[str, Dict[str, Number]] = {}
    for component in _list(_lookup(device_controller, ("components", "msa"))):
        if not isinstance(component, dict):
            continue
        serial = component.get("serialNumber")
        if not serial or not isinstance(serial, str):
            continue
        for signal in _list(component.get("signals")):
            if not isinstance(signal, dict) or signal.get("name") not in POD_POWER_SIGNAL_NAMES:
                continue
            # The serial counts even when its value is unusable: that sum is then incomplete.
            pod_power.setdefault(serial, {})
            value = signal.get("value")
            # int is always finite (math.isfinite would overflow on huge ints).
            if _is_number(value) and (isinstance(value, int) or math.isfinite(value)) and value >= 0:
                pod_power[serial][signal["name"]] = value
    sums: List[Number] = []
    for name in (charge_signal, discharge_signal):
        values = [readings.get(name) for readings in pod_power.values()]
        sums.append(sum(v for v in values if v is not None) if values and None not in values else 0)
    return sums[0], sums[1]


def api_system_status(
    status: Any,
    config: Any,
    *,
    blocks: Optional[Dict[str, Any]] = None,
    device_controller: Any = None,
) -> Optional[Dict[str, Any]]:
    """``/api/system_status``.

    ``blocks`` is :func:`battery_blocks_from_vitals`'s result (pypowerwall's
    ``get_blocks()``); its values become ``battery_blocks``. ``device_controller``
    supplies the POD modules' available power (``instantaneous_max_*``; 0
    without it). ``max_charge_power`` / ``max_discharge_power`` /
    ``max_apparent_power`` are the site nameplate (``nominal_system_power_ac``,
    in W) capped at the inverters' usable power. ``available_blocks`` and
    ``blocks_controlled`` count the gateway's ``control.batteryBlocks``.

    None when ``status`` or ``config`` is not a dict."""
    if not isinstance(status, dict) or not isinstance(config, dict):
        return None
    battery_blocks = _lookup(status, ("control", "batteryBlocks"))
    battery_count = len(battery_blocks) if isinstance(battery_blocks, list) else 0
    inverter_usable = _inverter_usable_power(status)
    nominal_kw = _lookup(config, ("site_info", "nominal_system_power_ac"))
    nameplate = None
    if _is_number(nominal_kw) and nominal_kw > 0 and math.isfinite(nominal_kw):
        nameplate = round(nominal_kw * 1000)
    limits = [v for v in (nameplate, inverter_usable) if v]
    max_power = min(limits) if limits else None
    charge, discharge = _pod_available_power(device_controller)
    data = copy.deepcopy(_SYSTEM_STATUS_TEMPLATE)
    data.update(
        {
            "nominal_full_pack_energy": _lookup(status, ("control", "systemStatus", "nominalFullPackEnergyWh")),
            "nominal_energy_remaining": _lookup(status, ("control", "systemStatus", "nominalEnergyRemainingWh")),
            "max_charge_power": max_power,
            "max_discharge_power": max_power,
            "max_apparent_power": max_power,
            "instantaneous_max_charge_power": charge,
            "instantaneous_max_discharge_power": discharge,
            "inverter_nominal_usable_power": inverter_usable,
            "grid_services_power": None,
            "system_island_state": extract_grid_status(status, device_controller),
            "available_blocks": battery_count,
            "solar_real_power_limit": None,
            "blocks_controlled": battery_count,
            "battery_blocks": list(blocks.values()) if isinstance(blocks, dict) else [],
        }
    )
    return data


def api_system_status_soe(status: Any) -> Optional[Dict[str, float]]:
    """``/api/system_status/soe``: ``{"percentage": <state of energy, %>}``
    (remaining / full pack energy, the gateway's raw scale), or None when
    either energy is missing or 0."""
    remaining = _lookup(status, ("control", "systemStatus", "nominalEnergyRemainingWh"))
    full = _lookup(status, ("control", "systemStatus", "nominalFullPackEnergyWh"))
    if not remaining or not full or not _is_number(remaining) or not _is_number(full):
        return None
    return {"percentage": remaining / full * 100}


def api_system_status_grid_status(status: Any, device_controller: Any = None) -> Optional[Dict[str, Any]]:
    """``/api/system_status/grid_status``: ``{"grid_status": "SystemGridConnected"
    | "SystemIslandedActive", "grid_services_active": None}``, or None when the
    status doesn't say. ``device_controller`` as for :func:`extract_grid_status`."""
    grid_status = extract_grid_status(status, device_controller)
    if grid_status is None:
        return None
    return {"grid_status": grid_status, "grid_services_active": None}


# ── /api/status, /api/site_info, /api/operation ──────────────────────


def api_status(
    config: Any,
    firmware: Any = None,
    *,
    uptime: Optional[Dict[str, Any]] = None,
    native_status: Any = None,
    previous_git_hash: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """``/api/status``.

    ``firmware`` is the firmware details (``system.version.text`` and
    ``.githash``). ``uptime`` is :func:`gateway_uptime`'s result:
    ``start_time`` (``"2026-09-24 21:28:16 -0700"``) and ``up_time_seconds``
    (``"398h29m44.192s"``) in the gateway's own formats. Without it, both are
    taken verbatim from ``native_status`` (the gateway's own ``/api/status``)
    when given, else None. ``git_hash`` falls back to ``previous_git_hash``
    (the last one returned) so a failed firmware lookup doesn't change it.

    None when ``config`` is not a dict."""
    if not isinstance(config, dict):
        return None
    start_time: Any = None
    up_time_seconds: Any = None
    if (
        isinstance(uptime, dict)
        and isinstance(uptime.get("start_time"), datetime)
        and _is_number(uptime.get("uptime_ms"))
    ):
        start_time = uptime["start_time"].strftime(GATEWAY_START_TIME_FORMAT)
        up_time_seconds = go_duration(uptime["uptime_ms"])
    elif isinstance(native_status, dict):
        start_time = native_status.get("start_time")
        up_time_seconds = native_status.get("up_time_seconds")
    return {
        "din": config.get("vin"),
        "start_time": start_time,
        "up_time_seconds": up_time_seconds,
        "is_new": False,
        "version": _lookup(firmware, ("system", "version", "text")),
        "git_hash": _lookup(firmware, ("system", "version", "githash")) or previous_git_hash,
        "commission_count": 0,
        "device_type": None,
        "teg_type": "unknown",
        "sync_type": "unknown",
        "cellular_disabled": False,
        "can_reboot": True,
        "battery_commission_date": _lookup(config, ("site_info", "battery_commission_date")),
    }


def api_site_info(config: Any) -> Optional[Dict[str, Any]]:
    """``/api/site_info`` from ``config.json``'s ``site_info`` (kW / kWh as
    stored; the grid voltage, frequency and phase settings aren't in
    ``config.json`` and stay None). None when ``config`` is not a dict."""
    if not isinstance(config, dict):
        return None
    site_info = _dict(config.get("site_info"))
    return {
        "max_system_energy_kWh": site_info.get("nominal_system_energy_ac"),
        "max_system_power_kW": site_info.get("nominal_system_power_ac"),
        "site_name": site_info.get("site_name"),
        "timezone": site_info.get("timezone"),
        "max_site_meter_power_kW": site_info.get("max_site_meter_power_ac"),
        "min_site_meter_power_kW": site_info.get("min_site_meter_power_ac"),
        "nominal_system_energy_kWh": site_info.get("nominal_system_energy_ac"),
        "nominal_system_power_kW": site_info.get("nominal_system_power_ac"),
        "panel_max_current": site_info.get("panel_max_current"),
        "grid_code": {
            "grid_code": site_info.get("grid_code"),
            "grid_voltage_setting": None,
            "grid_freq_setting": None,
            "grid_phase_setting": None,
            "country": site_info.get("country"),
            "state": site_info.get("state"),
            "utility": site_info.get("utility"),
        },
    }


def api_site_info_site_name(config: Any) -> Dict[str, Any]:
    """``/api/site_info/site_name``: ``{"site_name", "timezone"}`` (None values
    when ``config.json`` doesn't have them)."""
    return {
        "site_name": _lookup(config, ("site_info", "site_name")),
        "timezone": _lookup(config, ("site_info", "timezone")),
    }


def api_operation(config: Any) -> Optional[Dict[str, Any]]:
    """``/api/operation``: ``{"real_mode", "backup_reserve_percent"}`` from
    ``config.json`` (the reserve on the gateway's raw scale; None on a
    solar-only site). None when ``config`` is not a dict."""
    if not isinstance(config, dict):
        return None
    return {
        "real_mode": config.get("default_real_mode"),
        "backup_reserve_percent": _lookup(config, ("site_info", "backup_reserve_percent")),
    }


__all__ = [
    "GATEWAY_START_TIME_FORMAT",
    "GATEWAY_START_TIME_TOLERANCE_S",
    "GATEWAY_UPTIME_RESET_MS",
    "POD_POWER_SIGNAL_NAMES",
    "SIGNIFICANT_VOLTAGE",
    "SOLAR_METER_HOLD_MAX_AGE",
    "SOLAR_METER_HOLD_ZERO_W",
    "api_operation",
    "api_site_info",
    "api_site_info_site_name",
    "api_status",
    "api_system_status",
    "api_system_status_grid_status",
    "api_system_status_soe",
    "battery_blocks_from_vitals",
    "compute_ll_voltage",
    "current_power",
    "extract_grid_status",
    "gateway_uptime",
    "go_duration",
    "has_generator_meter",
    "meters_aggregates",
    "parse_gateway_time",
    "sync_uptime_ms",
]

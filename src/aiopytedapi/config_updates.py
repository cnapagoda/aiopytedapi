"""The ``config.json`` changes behind the battery settings, without I/O.

Ported from pypowerwall v0.25.0 (https://github.com/jasonacox/pypowerwall,
MIT License, Copyright (c) 2021 Jason A. Cox): the input checks of
``Powerwall.set_operation()`` / ``set_reserve()`` / ``set_mode()`` /
``set_grid_export()`` (``pypowerwall/__init__.py``) and the ``config.json``
writes the TEDAPI backend makes for them (``post_api_operation()``,
``set_grid_charging()``, ``set_grid_export()`` in
``pypowerwall/tedapi/pypowerwall_tedapi.py``).

Each function checks its input and returns the dotted ``config.json`` paths
and values to write, for a read-modify-write such as
``TedapiClient._update_config``::

    reserve_updates(20)  # {"site_info.backup_reserve_percent": 24.0}

Invalid input raises ValueError. The checks are stricter than pypowerwall's
where it would write a value the gateway doesn't know: the operation mode
must be one of :data:`OPERATION_MODES` (pypowerwall writes any non-empty
string), and grid charging takes a real bool (pypowerwall uses ``bool(mode)``,
so ``"off"`` would enable it).
"""

from __future__ import annotations

from typing import Any, Dict, Optional

#: ``config.json`` paths of the settings.
RESERVE_PATH = "site_info.backup_reserve_percent"
MODE_PATH = "default_real_mode"
GRID_CHARGING_PATH = "site_info.disallow_charge_from_grid_with_solar_installed"
GRID_EXPORT_PATH = "site_info.customer_preferred_export_rule"
TOU_STRATEGY_PATH = "strategy.TOU_mode"
SOLAR_CURTAILMENT_PATH = "site_info.on_grid_solar_curtailment_enabled"

#: The paths :class:`aiopytedapi.SettingsCapture` can hold.
CAPTURED_PATHS = (
    RESERVE_PATH,
    MODE_PATH,
    GRID_CHARGING_PATH,
    GRID_EXPORT_PATH,
    TOU_STRATEGY_PATH,
    SOLAR_CURTAILMENT_PATH,
)
#: The captured paths that hold an on/off flag: restoring one that was absent
#: writes False.
FLAG_PATHS = (GRID_CHARGING_PATH, SOLAR_CURTAILMENT_PATH)

#: The operation modes (``default_real_mode``).
OPERATION_MODES = ("self_consumption", "backup", "autonomous")
#: The grid export rules (``customer_preferred_export_rule``).
GRID_EXPORT_MODES = ("battery_ok", "pv_only", "never")


def reserve_to_raw(level: float) -> float:
    """A backup reserve on the Tesla app's scale (0-100 %) on the gateway's raw
    scale, which counts the hidden bottom 5 %: ``level * 0.95 + 5``. The
    inverse of :func:`aiopytedapi.readings.get_reserve`'s scaling."""
    return float(level * 0.95 + 5)


def _validate_level(level: Any) -> float:
    if isinstance(level, bool) or not isinstance(level, (int, float)):
        raise ValueError("level must be a number from 0 to 100")
    if not 0 <= level <= 100:  # NaN fails this too
        raise ValueError("Level can be in range of 0 to 100 only.")
    return float(level)


def reserve_updates(level: float) -> Dict[str, float]:
    """Set the backup reserve to ``level`` % on the Tesla app's scale (0-100;
    0 is the hidden 5 %). The gateway stores it on its raw scale:
    ``{"site_info.backup_reserve_percent": level * 0.95 + 5}``."""
    return {RESERVE_PATH: reserve_to_raw(_validate_level(level))}


def mode_updates(mode: str) -> Dict[str, str]:
    """Set the operation mode: ``{"default_real_mode": mode}``, for one of
    :data:`OPERATION_MODES`."""
    if mode not in OPERATION_MODES:
        raise ValueError(f"Invalid value for parameter 'mode': {mode}")
    return {MODE_PATH: mode}


def operation_updates(level: Optional[float] = None, mode: Optional[str] = None) -> Dict[str, Any]:
    """Set the backup reserve and/or the operation mode (``set_operation()``):
    only what is given is written. At least one is needed."""
    if level is None and mode is None:
        raise ValueError("No operation to set - pass level and/or mode.")
    updates: Dict[str, Any] = {}
    if level is not None:
        updates.update(reserve_updates(level))
    if mode is not None:
        updates.update(mode_updates(mode))
    return updates


def operation_result(updates: Dict[str, Any]) -> Dict[str, Any]:
    """What pypowerwall's TEDAPI ``set_operation()`` / ``set_reserve()`` /
    ``set_mode()`` return once the ``updates`` were written:
    ``set_backup_reserve_percent`` (with the raw reserve written) and/or
    ``set_operation`` (with the mode), each with a 200 result."""
    result: Dict[str, Any] = {}
    if RESERVE_PATH in updates:
        result["set_backup_reserve_percent"] = {
            "backup_reserve_percent": updates[RESERVE_PATH],
            "result": {"response": {"Message": "Backup reserve updated", "Code": 200}},
        }
    if MODE_PATH in updates:
        result["set_operation"] = {
            "real_mode": updates[MODE_PATH],
            "result": {"response": {"Message": "Operation mode updated", "Code": 200}},
        }
    return result


def grid_charging_updates(enabled: bool) -> Dict[str, bool]:
    """Allow (True) or stop (False) charging the battery from the grid. The
    gateway stores the opposite:
    ``{"site_info.disallow_charge_from_grid_with_solar_installed": not enabled}``."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be True or False")
    return {GRID_CHARGING_PATH: not enabled}


def grid_export_updates(mode: str) -> Dict[str, str]:
    """Set the grid export rule (``set_grid_export()``):
    ``{"site_info.customer_preferred_export_rule": mode}``, for one of
    :data:`GRID_EXPORT_MODES`."""
    if mode not in GRID_EXPORT_MODES:
        raise ValueError(f"Invalid value for parameter 'mode': {mode}")
    return {GRID_EXPORT_PATH: mode}


def tou_strategy_updates(strategy: str) -> Dict[str, str]:
    """Set the time-of-use strategy: ``{"strategy.TOU_mode": strategy}``
    (``"economic"`` is the one value seen in use). The value is written as
    given, without surrounding whitespace, and must be a non-empty string.
    The gateway is reported to store whatever string it is given without
    checking it, so a typo sets a strategy the gateway doesn't know. A
    Powerwall 3 (firmware 26.42.2) stored ``"balanced"`` and ``"economic"``."""
    if not isinstance(strategy, str) or not strategy.strip():
        raise ValueError("strategy must be a non-empty string")
    return {TOU_STRATEGY_PATH: strategy.strip()}


def solar_curtailment_updates(enabled: bool) -> Dict[str, bool]:
    """Turn solar curtailment while on grid on (True) or off (False):
    ``{"site_info.on_grid_solar_curtailment_enabled": enabled}``. The gateway
    keeps the key only while it is enabled and drops it when set to false
    (seen on a Powerwall 3, firmware 26.42.2)."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be True or False")
    return {SOLAR_CURTAILMENT_PATH: enabled}

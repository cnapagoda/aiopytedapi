"""A typed reading of the whole site, and what a connection can do.

:class:`SiteSnapshot` is the high-level answer for an application that wants
the site's state without learning Tesla's classic API shapes: the four power
flows, the battery's charge, the grid state, the settings and the alerts, with
fixed units and sign conventions. :class:`Capabilities` says what the
connection and the site allow, so an application can build its controls
without trying each request.

Both are built without I/O from the data :class:`~aiopytedapi.Powerwall`
reads (``Powerwall.snapshot()`` and ``Powerwall.capabilities()``).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, FrozenSet, Iterable, Optional, Tuple

from . import readings
from .local_api import _is_number, _lookup, extract_grid_status


class GridState(str, Enum):
    """Whether the site is connected to the grid. The gateway's local data
    doesn't tell a transition apart: it reads as one of the two."""

    ON_GRID = "on_grid"
    OFF_GRID = "off_grid"
    UNKNOWN = "unknown"


_GRID_STATES = {"UP": GridState.ON_GRID, "DOWN": GridState.OFF_GRID}


def _number(value: Any) -> Optional[float]:
    return float(value) if _is_number(value) else None


def _instant_power(aggregates: Any, section: str) -> Optional[float]:
    return _number(_lookup(aggregates, (section, "instant_power")))


@dataclass(frozen=True)
class EnergyCounters:
    """The gateway's lifetime energy counters, in Wh. They come from the
    classic API with the customer login, which not every firmware serves."""

    grid_imported: Optional[float]
    grid_exported: Optional[float]
    solar_generated: Optional[float]
    battery_charged: Optional[float]
    battery_discharged: Optional[float]
    home_consumed: Optional[float]

    @classmethod
    def from_aggregates(cls, native_aggregates: Any) -> Optional[EnergyCounters]:
        """From the gateway's own ``/api/meters/aggregates`` answer, or None
        without one."""
        if not isinstance(native_aggregates, dict):
            return None

        def counter(section: str, name: str) -> Optional[float]:
            return _number(_lookup(native_aggregates, (section, name)))

        return cls(
            grid_imported=counter("site", "energy_imported"),
            grid_exported=counter("site", "energy_exported"),
            solar_generated=counter("solar", "energy_exported"),
            battery_charged=counter("battery", "energy_imported"),
            battery_discharged=counter("battery", "energy_exported"),
            home_consumed=counter("load", "energy_imported"),
        )

    def to_dict(self) -> Dict[str, Optional[float]]:
        return dict(self.__dict__)


@dataclass(frozen=True)
class SiteSnapshot:
    """One reading of the site. A value the gateway didn't report is None
    (never 0).

    Power is in W: ``grid_power`` is positive when importing and negative
    when exporting; ``battery_power`` is positive when discharging and
    negative when charging; ``solar_power`` is generation; ``home_power`` is
    what the home uses. Energy is in Wh, levels and the reserve in %."""

    grid_power: Optional[float]
    solar_power: Optional[float]
    battery_power: Optional[float]
    home_power: Optional[float]
    #: The battery's charge on the gateway's scale: remaining / full energy.
    battery_level: Optional[float]
    #: The charge as the Tesla app shows it (the bottom 5 % hidden).
    battery_level_app: Optional[float]
    energy_remaining: Optional[float]
    energy_capacity: Optional[float]
    #: Hours the remaining energy lasts at the current home power.
    hours_remaining: Optional[float]
    grid_state: GridState
    #: The gateway's own grid status, such as ``"SystemGridConnected"``.
    grid_status: Optional[str]
    #: The backup reserve as the Tesla app shows it.
    reserve: Optional[float]
    #: ``"self_consumption"``, ``"autonomous"`` or ``"backup"``.
    mode: Optional[str]
    grid_charging: Optional[bool]
    #: ``"battery_ok"``, ``"pv_only"`` or ``"never"``.
    grid_export: Optional[str]
    #: Active alert names, sorted; None when the alerts weren't read.
    alerts: Optional[Tuple[str, ...]]
    firmware: Optional[str]
    energy: Optional[EnergyCounters]

    @classmethod
    def from_payloads(
        cls,
        status: Any,
        config: Any,
        aggregates: Any,
        *,
        alerts: Optional[Iterable[Any]] = None,
        firmware: Optional[str] = None,
        native_aggregates: Any = None,
        device_controller: Any = None,
    ) -> SiteSnapshot:
        """Build a snapshot from the gateway ``status``, ``config.json`` and
        the ``/api/meters/aggregates`` answer
        (:func:`~aiopytedapi.local_api.meters_aggregates`). ``alerts`` is
        :func:`~aiopytedapi.readings.alerts`'s list, ``native_aggregates`` the
        gateway's own aggregates with the lifetime counters, ``device_controller``
        the full device controller answer, needed for the grid status on
        firmware 27.2.0 (see :func:`~aiopytedapi.local_api.extract_grid_status`)."""
        raw_level = readings.battery_level(status)
        grid_text = readings.grid_status(status, device_controller=device_controller)
        return cls(
            grid_power=_instant_power(aggregates, "site"),
            solar_power=_instant_power(aggregates, "solar"),
            battery_power=_instant_power(aggregates, "battery"),
            home_power=_instant_power(aggregates, "load"),
            battery_level=raw_level,
            battery_level_app=None if raw_level is None else readings.app_scale(raw_level),
            energy_remaining=_number(_lookup(status, ("control", "systemStatus", "nominalEnergyRemainingWh"))),
            energy_capacity=_number(_lookup(status, ("control", "systemStatus", "nominalFullPackEnergyWh"))),
            hours_remaining=readings.time_remaining(status),
            grid_state=_GRID_STATES.get(str(grid_text), GridState.UNKNOWN),
            grid_status=extract_grid_status(status, device_controller),
            reserve=readings.get_reserve(config),
            mode=readings.get_mode(config),
            grid_charging=readings.get_grid_charging(config),
            grid_export=readings.get_grid_export(config),
            alerts=None if alerts is None else tuple(sorted(a for a in alerts if isinstance(a, str))),
            firmware=firmware,
            energy=EnergyCounters.from_aggregates(native_aggregates),
        )

    def to_dict(self) -> Dict[str, Any]:
        """The snapshot as JSON-ready values."""
        data: Dict[str, Any] = dict(self.__dict__)
        data["grid_state"] = self.grid_state.value
        data["alerts"] = None if self.alerts is None else list(self.alerts)
        data["energy"] = None if self.energy is None else self.energy.to_dict()
        return data


class Feature(str, Enum):
    """Something a connection to a site can do."""

    #: Change the reserve, mode, grid charging and export rule.
    SETTINGS = "settings"
    MAX_BACKUP = "max_backup"
    OFF_GRID = "off_grid"
    BATTERY_DISPATCH = "battery_dispatch"
    #: Set the site import and export limits (reading them always works).
    SITE_LIMITS = "site_limits"
    CALIBRATION_DELAY = "calibration_delay"
    #: Add and remove registered keys (listing them always works).
    KEY_MANAGEMENT = "key_management"
    NETWORK_STATUS = "network_status"
    #: Vitals of the follower Powerwall 3s as well as the leader's.
    FOLLOWER_READINGS = "follower_readings"
    LIFETIME_COUNTERS = "lifetime_counters"
    WIFI_FAILOVER = "wifi_failover"


#: What only the signed connection can do.
SIGNED_FEATURES: FrozenSet[Feature] = frozenset(
    {
        Feature.SETTINGS,
        Feature.MAX_BACKUP,
        Feature.OFF_GRID,
        Feature.BATTERY_DISPATCH,
        Feature.SITE_LIMITS,
        Feature.CALIBRATION_DELAY,
        Feature.KEY_MANAGEMENT,
    }
)


@dataclass(frozen=True)
class Capabilities:
    """What this connection to this site can do.

    It reflects the connection and the hardware, not the firmware: a gateway
    may still answer a listed feature with
    :class:`~aiopytedapi.NotSupportedError`."""

    #: ``"signed"`` or ``"gateway_wifi"``.
    connection: str
    #: True when the connection can change settings and send commands.
    can_control: bool
    powerwall3: bool
    battery_count: int
    features: FrozenSet[Feature]

    @classmethod
    def build(
        cls,
        config: Any,
        *,
        signed: bool,
        follower_readings: bool = False,
        lifetime_counters: bool = False,
        wifi_failover: bool = False,
    ) -> Capabilities:
        """From ``config.json`` and how the connection is set up."""
        blocks = [block for block in _lookup(config, ("battery_blocks",)) or [] if isinstance(block, dict)]
        powerwall3 = any("Powerwall3" in str(block.get("type", "")) for block in blocks)
        features = set(SIGNED_FEATURES) if signed else set()
        # A Powerwall 2 answers the network status over the Gateway Wi-Fi only.
        if powerwall3 or not signed:
            features.add(Feature.NETWORK_STATUS)
        if powerwall3 and len(blocks) > 1 and follower_readings:
            features.add(Feature.FOLLOWER_READINGS)
        if lifetime_counters:
            features.add(Feature.LIFETIME_COUNTERS)
        if signed and wifi_failover:
            features.add(Feature.WIFI_FAILOVER)
        return cls(
            connection="signed" if signed else "gateway_wifi",
            can_control=signed,
            powerwall3=powerwall3,
            battery_count=len(blocks),
            features=frozenset(features),
        )

    def supports(self, feature: Feature) -> bool:
        return feature in self.features

    def to_dict(self) -> Dict[str, Any]:
        return {
            "connection": self.connection,
            "can_control": self.can_control,
            "powerwall3": self.powerwall3,
            "battery_count": self.battery_count,
            "features": sorted(feature.value for feature in self.features),
        }

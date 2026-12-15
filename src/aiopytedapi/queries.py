"""The gateway's signed GraphQL queries.

The gateway answers live-data requests (status, device controller, Powerwall 3
components) only for query texts that Tesla signed: each query here is a text
and the ECDSA signature the gateway checks it against. The variables (which
components and signals to return) are not signed, so the library appends the
extra signals and component types below to the captured variables. The gateway
returns the signals it knows and drops unknown names; one unknown component
type, though, fails the whole query.

The captures (``queries_v2024_06.json``) and the extra signal lists, with
their hardware validation, are from pypowerwall's ``tedapi/queries`` (MIT,
Copyright (c) Jason A. Cox and contributors; see NOTICE).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Dict, Mapping, Sequence, Tuple


class QueryRole(str, Enum):
    """Which query to send."""

    #: The gateway status ("DeviceControllerQuery" without the extras):
    #: power, battery, grid, alerts and system status.
    DEVICE_CONTROLLER_BASIC = "device_controller_basic"
    #: The full device controller: also the MSA components (Powerwall 2
    #: modules, inverters, gateway sync board) and remote meters.
    DEVICE_CONTROLLER_FULL = "device_controller_full"
    #: A Powerwall 3's components (inverter, battery, PV strings), asked of
    #: one Powerwall by DIN.
    COMPONENTS = "components"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class Query:
    """A signed query: its text, Tesla's signature over the text, and the
    (unsigned) variables JSON."""

    text: str
    signature: bytes
    variables: str = "{}"


#: Powerwall 3 inverter fans, A and B: speed (RPM) and drive duty (%).
PW3_FAN_SIGNAL_NAMES: Tuple[str, ...] = ("PCH_FanSpeed_A", "PCH_FanSpeed_B", "PCH_FanDuty_A", "PCH_FanDuty_B")
#: The Backup Gateway sync board's uptime (ms), on its MSA component.
GATEWAY_MSA_SIGNAL_NAMES: Tuple[str, ...] = ("SYNC_Uptime",)
#: Powerwall 3 signals the Tesla app requests that the capture doesn't.
PW3_APP_SIGNAL_NAMES: Dict[str, Tuple[str, ...]] = {
    "pchSignalNames": ("PCH_AcRealPowerSum", "PCH_AcVoltageCN", "PCH_AcVoltageLL", "PCH_pcbaId", "PCH_usageId"),
    "bmsSignalNames": (
        "BMS_kwhDischargeTotal",
        "BMS_LOG_ahDischargeTotal",
        "BMS_LOG_cacAvg",
        "BMS_LOG_numFullBattCycles",
        "BMS_LOG_overDischargeCounter",
        "BMS_LOG_selfDischargeRate",
    ),
    "hvpSignalNames": ("HVP_SafetyBiDisconnectState", "HVP_a061_LockoutOnIsoFaultRetry"),
    "pwsSignalNames": (
        "PWS_ExtSwitch_State",
        "PWS_RSDSelfTest_Result",
        "PWS_RSDSelfTest_State",
        "PWS_RSD_State",
        "PWS_assemblyId",
        "PWS_pcbaId",
        "PWS_reversePolarityStrings",
    ),
    "baggrSignalNames": ("BAGGR_ExpectedEnergyRemaining", "BAGGR_ExpectedFullPackEnergy", "BAGGR_OperationType"),
}
#: Powerwall 2 per-module signals (energy counters, temperatures, PLL state).
PW2_MSA_SIGNAL_NAMES: Tuple[str, ...] = (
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
)
#: Powerwall 2 instantaneous available charge / discharge power, on TEPOD.
PW2_POD_POWER_SIGNAL_NAMES: Tuple[str, ...] = ("POD_available_charge_power", "POD_available_dischg_power")
PW2_POD_CELL_TEMP_SIGNAL_NAMES: Tuple[str, ...] = ("POD_MinCellTemp", "POD_MaxCellTemp")
#: The grid connection on the gateway's MSA components: the same
#: ``ISLAND_GridConnected`` enum as ``esCan.bus.ISLANDER``, which firmware
#: 27.2.0 no longer sends (pypowerwall #493: matched ISLANDER on-grid on 2x
#: Powerwall 3 + Backup Gateway 2, and a Powerwall 2 site returned it too).
GRID_MSA_SIGNAL_NAMES: Tuple[str, ...] = ("ISLAND_GridConnected",)
#: Component types added to the full device controller's MSA filter.
PW2_MSA_COMPONENT_TYPES: Tuple[str, ...] = ("TEPOD",)

#: Signals requested beyond each capture, per variables key (appended).
EXTRA_SIGNAL_NAMES: Dict[QueryRole, Dict[str, Tuple[str, ...]]] = {
    QueryRole.COMPONENTS: {
        "pchSignalNames": ("PCH_AmbientTemp", "PCH_heatsinkTemp")
        + PW3_FAN_SIGNAL_NAMES
        + PW3_APP_SIGNAL_NAMES["pchSignalNames"],
        "bmsSignalNames": ("BMS_LOG_tempOutOfBounds", "BMS_LOG_tempOutOfBoundsCharge")
        + PW3_APP_SIGNAL_NAMES["bmsSignalNames"],
        "hvpSignalNames": ("HVP_PackTempMax", "HVP_PackTempMin", "HVP_ShuntTemperature")
        + PW3_APP_SIGNAL_NAMES["hvpSignalNames"],
        "pwsSignalNames": PW3_APP_SIGNAL_NAMES["pwsSignalNames"],
        "baggrSignalNames": PW3_APP_SIGNAL_NAMES["baggrSignalNames"],
    },
    QueryRole.DEVICE_CONTROLLER_FULL: {
        "msaSignals": GATEWAY_MSA_SIGNAL_NAMES
        + PW2_MSA_SIGNAL_NAMES
        + PW2_POD_POWER_SIGNAL_NAMES
        + PW2_POD_CELL_TEMP_SIGNAL_NAMES
        + GRID_MSA_SIGNAL_NAMES,
    },
}
#: Component types requested beyond each capture (appended to ``types``).
EXTRA_COMPONENT_TYPES: Dict[QueryRole, Dict[str, Tuple[str, ...]]] = {
    QueryRole.DEVICE_CONTROLLER_FULL: {"msaComp": PW2_MSA_COMPONENT_TYPES},
}


def _load_captures() -> Dict[QueryRole, Query]:
    raw = json.loads((Path(__file__).parent / "queries_v2024_06.json").read_text(encoding="utf-8"))
    return {
        QueryRole(role): Query(text=rec["text"], signature=bytes.fromhex(rec["code"]), variables=rec["b_value"])
        for role, rec in raw.items()
    }


def with_extra_signals(query: Query, extras: Mapping[str, Sequence[str]]) -> Query:
    """``query`` with ``extras`` appended to its variables' signal lists."""
    if not extras:
        return query
    variables = json.loads(query.variables)
    for key, names in extras.items():
        current = variables.get(key) or []
        variables[key] = current + [name for name in names if name not in current]
    # Compact separators reproduce the (compact) capture byte for byte, so the
    # only difference on the wire is the appended names.
    return Query(query.text, query.signature, json.dumps(variables, separators=(",", ":")))


def with_extra_component_types(query: Query, extras: Mapping[str, Sequence[str]]) -> Query:
    """``query`` with ``extras`` appended to its variables' component types."""
    if not extras:
        return query
    variables = json.loads(query.variables)
    for key, names in extras.items():
        component_filter = variables.get(key)
        if not isinstance(component_filter, dict):
            continue
        current = component_filter.get("types") or []
        component_filter["types"] = current + [name for name in names if name not in current]
    return Query(query.text, query.signature, json.dumps(variables, separators=(",", ":")))


#: The captures as sent: each with its extra signals and component types.
CAPTURES: Dict[QueryRole, Query] = _load_captures()
QUERIES: Dict[QueryRole, Query] = {
    role: with_extra_component_types(
        with_extra_signals(query, EXTRA_SIGNAL_NAMES.get(role, {})), EXTRA_COMPONENT_TYPES.get(role, {})
    )
    for role, query in CAPTURES.items()
}


def get_query(role: QueryRole | str) -> Query:
    """The query sent for ``role``."""
    return QUERIES[QueryRole(role)]


__all__ = [
    "EXTRA_COMPONENT_TYPES",
    "EXTRA_SIGNAL_NAMES",
    "GATEWAY_MSA_SIGNAL_NAMES",
    "GRID_MSA_SIGNAL_NAMES",
    "PW2_MSA_COMPONENT_TYPES",
    "PW2_MSA_SIGNAL_NAMES",
    "PW2_POD_POWER_SIGNAL_NAMES",
    "PW3_APP_SIGNAL_NAMES",
    "PW3_FAN_SIGNAL_NAMES",
    "QUERIES",
    "Query",
    "QueryRole",
    "get_query",
    "with_extra_component_types",
    "with_extra_signals",
]

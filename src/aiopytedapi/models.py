"""What the gateway reports, as plain frozen dataclasses.

Each model is built from the gateway's protobuf answer (``from_proto``) and
renders a JSON-safe dict (``to_dict``). Values that identify a home or a
person (Wi-Fi SSID, MAC and IP addresses, key descriptions) are kept out of
``repr`` so they don't end up in debug logs, and ``to_dict`` only includes
them with ``details=True``. The gateway's Wi-Fi password is never parsed: the
schema doesn't model that field.
"""

from __future__ import annotations

import base64
import math
import time
import types
from dataclasses import dataclass, field
from datetime import datetime, timezone
from ipaddress import IPv4Address
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

from google.protobuf.internal.enum_type_wrapper import EnumTypeWrapper
from google.protobuf.json_format import MessageToDict

from ._proto import tedapi_pb2 as pb
from .config_updates import CAPTURED_PATHS
from .keys import fingerprint
from .vitals import parse_gateway_time

Number = Union[int, float]


def enum_name(enum_type: EnumTypeWrapper, value: int, prefix: str = "") -> str:
    """The name of a protobuf enum value without ``prefix``, or
    ``"UNKNOWN (<value>)"`` for a value this schema doesn't define, so newer
    firmware can't break the output."""
    try:
        name = enum_type.Name(value)
    except ValueError:
        return f"UNKNOWN ({value})"
    return name[len(prefix) :] if prefix and name.startswith(prefix) else name


# ── Network status ───────────────────────────────────────────────────

#: Interface keys in the order the gateway reports them.
INTERFACES = ("wifi", "eth", "gsm")


def format_ipv4(value: int) -> Optional[str]:
    """Dotted quad for a fixed32 IPv4 value (first octet in the most
    significant byte), or None when unset (0)."""
    return str(IPv4Address(value)) if value else None


def format_mac(value: bytes) -> Optional[str]:
    """``aa:bb:cc:dd:ee:ff`` for MAC address bytes, or None when there is
    none (the cellular interface has no MAC)."""
    return ":".join(f"{octet:02x}" for octet in value) if value else None


@dataclass(frozen=True)
class IPv4Settings:
    """An interface's IPv4 settings."""

    dhcp_enabled: bool
    address: Optional[str]
    subnet_mask: Optional[str]
    gateway: Optional[str]
    dns: Tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dhcp_enabled": self.dhcp_enabled,
            "address": self.address,
            "subnet_mask": self.subnet_mask,
            "gateway": self.gateway,
            "dns": list(self.dns),
        }


@dataclass(frozen=True)
class NetworkInterfaceStatus:
    """Status of one gateway network interface.

    ``signal_strength_percent``, ``rssi`` and ``snr`` are None when the
    gateway doesn't report them (a Powerwall 3 on firmware 26.34.3 reports
    only the percentage)."""

    enabled: bool = False
    active_route: bool = False  # carries the default route
    connected_physical: bool = False  # link / association is up
    connected_internet: bool = False
    connected_tesla: bool = False  # can reach Tesla's servers
    signal_strength_percent: Optional[int] = None
    rssi: Optional[int] = None  # dBm
    snr: Optional[int] = None  # dB
    device_state: str = "NETWORK_DEVICE_STATE_INVALID"
    device_state_reason: str = "NETWORK_DEVICE_STATE_REASON_INVALID"
    mac_address: Optional[str] = field(default=None, repr=False)
    ipv4: Optional[IPv4Settings] = field(default=None, repr=False)

    @classmethod
    def from_proto(cls, interface: pb.NetworkInterface) -> NetworkInterfaceStatus:
        status = interface.connectivity_status
        rssi = status.rssi
        ipv4 = None
        if interface.HasField("ipv4_config"):
            config = interface.ipv4_config
            ipv4 = IPv4Settings(
                dhcp_enabled=config.dhcp_enabled,
                address=format_ipv4(config.address),
                subnet_mask=format_ipv4(config.subnet_mask),
                gateway=format_ipv4(config.gateway),
                dns=tuple(str(IPv4Address(dns)) for dns in config.dns if dns),
            )
        return cls(
            enabled=interface.enabled,
            active_route=interface.active_route,
            connected_physical=status.connected_physical,
            connected_internet=status.connected_internet,
            connected_tesla=status.connected_tesla,
            # A wrapper type: presence is explicit, so a real 0 % is kept.
            signal_strength_percent=(
                rssi.signal_strength_percent.value if rssi.HasField("signal_strength_percent") else None
            ),
            # A plain sint32 can't tell unset from 0, and 0 dBm is not a
            # reading a radio reports: 0 means "not reported".
            rssi=rssi.value or None,
            snr=status.snr.value if status.HasField("snr") else None,
            device_state=enum_name(pb.NetworkDeviceState, interface.device_state),
            device_state_reason=enum_name(pb.NetworkDeviceStateReason, interface.device_state_reason),
            mac_address=format_mac(interface.mac_address),
            ipv4=ipv4,
        )

    def to_dict(self, details: bool = False) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "enabled": self.enabled,
            "active_route": self.active_route,
            "connected_physical": self.connected_physical,
            "connected_internet": self.connected_internet,
            "connected_tesla": self.connected_tesla,
            "signal_strength_percent": self.signal_strength_percent,
            "rssi": self.rssi,
            "snr": self.snr,
            "device_state": self.device_state,
            "device_state_reason": self.device_state_reason,
        }
        if details:
            data["mac_address"] = self.mac_address
            data["ipv4"] = self.ipv4.to_dict() if self.ipv4 else None
        return data


@dataclass(frozen=True)
class NetworkStatus:
    """The gateway's networking status: one entry per interface (None when
    the gateway left it out), and the configured Wi-Fi network's SSID and
    security type (never its password)."""

    wifi: Optional[NetworkInterfaceStatus] = None
    eth: Optional[NetworkInterfaceStatus] = None
    gsm: Optional[NetworkInterfaceStatus] = None
    wifi_ssid: Optional[str] = field(default=None, repr=False)
    wifi_security_type: Optional[str] = None

    @classmethod
    def from_proto(cls, response: pb.CommonAPIGetNetworkingStatusResponse) -> NetworkStatus:
        has_config = response.HasField("wifi_config")
        return cls(
            wifi=NetworkInterfaceStatus.from_proto(response.wifi) if response.HasField("wifi") else None,
            eth=NetworkInterfaceStatus.from_proto(response.eth) if response.HasField("eth") else None,
            gsm=NetworkInterfaceStatus.from_proto(response.gsm) if response.HasField("gsm") else None,
            wifi_ssid=(response.wifi_config.ssid or None) if has_config else None,
            wifi_security_type=(
                enum_name(pb.WifiNetworkSecurityType, response.wifi_config.security_type) if has_config else None
            ),
        )

    @classmethod
    def from_internet_check(cls, response: pb.CommonAPICheckInternetResponse) -> NetworkStatus:
        """The interfaces of an internet check's answer (it has no Wi-Fi
        network details)."""
        return cls(
            wifi=NetworkInterfaceStatus.from_proto(response.wifi) if response.HasField("wifi") else None,
            eth=NetworkInterfaceStatus.from_proto(response.eth) if response.HasField("eth") else None,
            gsm=NetworkInterfaceStatus.from_proto(response.gsm) if response.HasField("gsm") else None,
        )

    @property
    def interfaces(self) -> List[str]:
        """Names of the interfaces the gateway reported."""
        return [name for name in INTERFACES if getattr(self, name) is not None]

    @property
    def active(self) -> Optional[str]:
        """The interface carrying the default route, if any."""
        for name in INTERFACES:
            interface: Optional[NetworkInterfaceStatus] = getattr(self, name)
            if interface is not None and interface.active_route:
                return name
        return None

    def to_dict(self, details: bool = False) -> Dict[str, Any]:
        data: Dict[str, Any] = {}
        for name in INTERFACES:
            interface: Optional[NetworkInterfaceStatus] = getattr(self, name)
            data[name] = None if interface is None else interface.to_dict(details=details)
        if details:
            data["wifi_config"] = (
                None
                if self.wifi_security_type is None
                else {"ssid": self.wifi_ssid, "security_type": self.wifi_security_type}
            )
        return data


# ── Battery calibration delay ────────────────────────────────────────

MAX_UINT32 = 2**32 - 1


def validate_calibration_delay(delay_hours: int) -> None:
    """Reject an invalid delay before any I/O. ``delay_hours`` is a uint32 on
    the wire; the gateway's own limit is not documented."""
    if type(delay_hours) is not int or not 1 <= delay_hours <= MAX_UINT32:
        raise ValueError("delay_hours must be a positive integer")


@dataclass(frozen=True)
class CalibrationDelayStatus:
    """The gateway's battery calibration delay counters, as reported."""

    calibration_delays_left: int = 0
    calibration_delay_remaining_seconds: int = 0
    max_calibration_delays: int = 0

    @classmethod
    def from_proto(cls, response: pb.TEGAPIGetDelayBatteryCalibrationStatusResponse) -> CalibrationDelayStatus:
        return cls(
            calibration_delays_left=response.calibration_delays_left,
            calibration_delay_remaining_seconds=response.calibration_delay_remaining_seconds,
            max_calibration_delays=response.max_calibration_delays,
        )

    def to_dict(self) -> Dict[str, int]:
        return {
            "calibration_delays_left": self.calibration_delays_left,
            "calibration_delay_remaining_seconds": self.calibration_delay_remaining_seconds,
            "max_calibration_delays": self.max_calibration_delays,
        }


# ── Site import / export limits ──────────────────────────────────────

IMPORT_LIMIT_KEY = "max_site_meter_power_ac"
EXPORT_LIMIT_KEY = "min_site_meter_power_ac"
#: The magnitude the gateway stores when the site has no limit (kW).
UNLIMITED_KW = 1000000000


def validate_site_limit(kilowatts: Optional[Number]) -> None:
    """Reject an invalid limit before any I/O: a number of kilowatts from 0
    up to (not including) the gateway's "no limit" value, or None for no
    limit. NaN and infinity fail the range check."""
    if kilowatts is None:
        return
    if isinstance(kilowatts, bool) or not isinstance(kilowatts, (int, float)) or not 0 <= kilowatts < UNLIMITED_KW:
        raise ValueError("limit must be None or a number of kilowatts, 0 or more")


def _normalize(kilowatts: Number) -> Number:
    """Whole numbers as int, the way the gateway stores them; never -0.0."""
    return int(kilowatts) if float(kilowatts).is_integer() else float(kilowatts)


def import_limit_value(kilowatts: Optional[Number]) -> Number:
    """The stored ``max_site_meter_power_ac`` for an import limit (None: no limit)."""
    validate_site_limit(kilowatts)
    return UNLIMITED_KW if kilowatts is None else _normalize(kilowatts)


def export_limit_value(kilowatts: Optional[Number]) -> Number:
    """The stored ``min_site_meter_power_ac`` for an export limit (None: no
    limit). The gateway stores it as a negative site meter power."""
    validate_site_limit(kilowatts)
    return -UNLIMITED_KW if kilowatts is None else -_normalize(kilowatts)


def _limit(value: Any, sign: int) -> Optional[Number]:
    """A stored site meter power as a limit in kW: None when absent, not a
    number, or at the "no limit" value. A value on the wrong side of zero
    leaves no room in that direction, so it reads as 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or math.isnan(value):
        return None
    limit = sign * value
    if limit >= UNLIMITED_KW:
        return None
    return _normalize(max(0, limit))


@dataclass(frozen=True)
class SiteLimits:
    """The site import and export limits in kW, both positive. None means the
    gateway reports no limit.

    An installer may have set these to meet the site's grid connection
    agreement (for example a network export limit)."""

    import_limit_kw: Optional[Number] = None
    export_limit_kw: Optional[Number] = None

    @classmethod
    def from_config(cls, config: Dict[str, Any]) -> SiteLimits:
        """The limits in the gateway's config.json (its ``site_info``)."""
        return cls.from_site_info(config.get("site_info") if isinstance(config, dict) else None)

    @classmethod
    def from_site_info(cls, site_info: Any) -> SiteLimits:
        """The limits in a ``site_info`` document: the gateway's own, or the
        cloud's (the Owner and Fleet API ``site_info`` carry the same
        ``max_site_meter_power_ac`` / ``min_site_meter_power_ac`` keys).
        Anything but a mapping reads as no limits."""
        if not isinstance(site_info, dict):
            site_info = {}
        return cls(
            import_limit_kw=_limit(site_info.get(IMPORT_LIMIT_KEY), 1),
            export_limit_kw=_limit(site_info.get(EXPORT_LIMIT_KEY), -1),
        )

    def to_dict(self) -> Dict[str, Optional[Number]]:
        return {"import_limit_kw": self.import_limit_kw, "export_limit_kw": self.export_limit_kw}


# ── Authorized clients (registered keys) ─────────────────────────────


def _timestamp(value: Any) -> Optional[datetime]:
    if not value.seconds and not value.nanos:
        return None
    return datetime.fromtimestamp(value.seconds + value.nanos / 1e9, tz=timezone.utc)


@dataclass(frozen=True)
class AuthorizedClient:
    """One authorized client: a public key that may send signed commands.

    ``state`` is ``VERIFIED``, ``PENDING_VERIFICATION``,
    ``PENDING_VERIFICATION_TIMEOUT``, and so on. The description (often a
    person's or device's name), identifier and key are kept out of ``repr``."""

    fingerprint: str
    type: str
    key_type: str
    roles: Tuple[str, ...]
    state: str
    verification: str
    added_time: Optional[datetime]
    authorized_by: Optional[str]  # fingerprint of the key that vouched for it
    public_key: bytes = field(repr=False)
    description: str = field(default="", repr=False)
    identifier: str = field(default="", repr=False)

    @classmethod
    def from_proto(cls, record: pb.AuthorizationRecord) -> AuthorizedClient:
        return cls(
            fingerprint=fingerprint(record.public_key),
            type=enum_name(pb.AuthorizedClientType, record.type, "AUTHORIZED_CLIENT_TYPE_"),
            key_type=enum_name(pb.AuthorizedKeyType, record.key_type, "AUTHORIZED_KEY_TYPE_"),
            roles=tuple(enum_name(pb.AuthorizationRole, role, "AUTHORIZATION_ROLE_") for role in record.roles),
            state=enum_name(pb.AuthorizedState, record.state, "AUTHORIZED_STATE_"),
            verification=enum_name(pb.AuthorizedVerificationType, record.verification, "AUTHORIZED_VERIFICATION_TYPE_"),
            added_time=_timestamp(record.added_time) if record.HasField("added_time") else None,
            authorized_by=fingerprint(record.authorized_by_public_key) if record.authorized_by_public_key else None,
            public_key=bytes(record.public_key),
            description=record.description,
            identifier=record.identifier,
        )

    def to_dict(self, details: bool = False, current_key: Optional[bytes] = None) -> Dict[str, Any]:
        """JSON-safe dict. ``current_key`` (the key this connection signs
        with) sets ``current_key``; ``details`` adds the description,
        identifier and base64 public key."""
        data: Dict[str, Any] = {
            "fingerprint": self.fingerprint,
            "type": self.type,
            "key_type": self.key_type,
            "roles": list(self.roles),
            "state": self.state,
            "verification": self.verification,
            "added_time": self.added_time.isoformat() if self.added_time else None,
            "authorized_by": self.authorized_by,
            "current_key": None if current_key is None else self.public_key == current_key,
        }
        if details:
            data["description"] = self.description or None
            data["identifier"] = self.identifier or None
            data["public_key"] = base64.b64encode(self.public_key).decode("ascii") if self.public_key else None
        return data


@dataclass(frozen=True)
class AuthorizedClients:
    """Every authorized client, in the gateway's order, and its
    ``enable_line_switch_off`` flag (meaning not documented)."""

    clients: Tuple[AuthorizedClient, ...] = ()
    enable_line_switch_off: bool = False

    @classmethod
    def from_proto(cls, response: pb.AuthorizationAPIListAuthorizedClientsResponse) -> AuthorizedClients:
        return cls(
            clients=tuple(AuthorizedClient.from_proto(r) for r in response.clients),
            enable_line_switch_off=response.enable_line_switch_off,
        )

    def find(self, prefix: str) -> List[AuthorizedClient]:
        """Clients whose fingerprint starts with ``prefix`` (case-insensitive)."""
        prefix = prefix.strip().lower()
        return [client for client in self.clients if client.fingerprint.startswith(prefix)]

    def to_dict(self, details: bool = False, current_key: Optional[bytes] = None) -> Dict[str, Any]:
        return {
            "clients": [client.to_dict(details=details, current_key=current_key) for client in self.clients],
            "enable_line_switch_off": self.enable_line_switch_off,
        }


@dataclass(frozen=True)
class RemoteServiceAccess:
    """Remote Service Access (Tesla app: Settings > Manage Access): while it's
    open, the gateway takes signed commands that Tesla's cloud relays, such as
    battery dispatch on firmware 27.2.0, which refuses it locally.

    ``enabled`` is None when the gateway doesn't say; ``expires`` is when the
    window closes (aware). The support session id is kept out of ``repr``."""

    enabled: Optional[bool]
    expires: Optional[datetime]
    begins: Optional[datetime] = None
    session_id: str = field(default="", repr=False)

    @classmethod
    def from_device_controller(cls, device_controller: Any) -> Optional[RemoteServiceAccess]:
        """From the device controller's ``system.supportMode.remoteService``,
        or None when the gateway doesn't report it (older firmware)."""
        grant: Any = device_controller
        for key in ("system", "supportMode", "remoteService"):
            grant = grant.get(key) if isinstance(grant, Mapping) else None
        if not isinstance(grant, Mapping):
            return None
        enabled = grant.get("isEnabled")
        session = grant.get("sessionId")
        return cls(
            enabled=enabled if isinstance(enabled, bool) else None,
            expires=parse_gateway_time(grant.get("expiryTime")),
            session_id=session if isinstance(session, str) else "",
        )

    @classmethod
    def from_proto(cls, response: pb.AuthorizationAPIConfigureRemoteServiceResponse) -> RemoteServiceAccess:
        """From the gateway's answer to opening or closing the window: open
        while the expiry it gives is still ahead."""
        expires = _timestamp(response.expiry_time) if response.HasField("expiry_time") else None
        return cls(
            enabled=expires is not None and expires > datetime.now(timezone.utc),
            expires=expires,
            begins=_timestamp(response.begin_time) if response.HasField("begin_time") else None,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "expires": self.expires.isoformat() if self.expires else None,
            "begins": self.begins.isoformat() if self.begins else None,
        }


# ── System info (firmware) ───────────────────────────────────────────


def _githash(value: bytes) -> str:
    """A firmware githash as text: printable ASCII as is, else hex."""
    try:
        text = value.decode("ascii")
    except UnicodeDecodeError:
        return value.hex()
    return text if text.isprintable() else value.hex()


@dataclass(frozen=True)
class RadioDevice:
    """A gateway radio's regulatory identity (Wi-Fi module, cellular modem)."""

    company: str
    model: str
    fcc_id: str
    ic: str

    @classmethod
    def from_proto(cls, message: pb.RadioDevice) -> RadioDevice:
        return cls(message.company.value, message.model.value, message.fcc_id.value, message.ic.value)


@dataclass(frozen=True)
class SystemInfo:
    """The gateway's firmware version and identity. Read-only; both
    connections.

    ``version`` is the firmware version string, e.g. ``"25.10.1 a1b2c3d4"``.
    The serial number and DIN identify the site: kept out of ``repr``."""

    version: str
    githash: str
    din: str = field(repr=False)
    part_number: str
    serial_number: str = field(repr=False)
    device_type: int
    system_update: Dict[str, Any] = field(repr=False)
    installed_firmware_signature: str = field(repr=False)
    offline_firmware_signature: str = field(repr=False)
    wireless: Tuple[RadioDevice, ...] = ()

    @classmethod
    def from_proto(cls, message: pb.CommonAPIGetSystemInfoResponse) -> SystemInfo:
        from google.protobuf.json_format import MessageToDict  # noqa: PLC0415 - rarely needed

        return cls(
            version=message.version.text,
            githash=_githash(message.version.githash),
            din=message.din,
            part_number=message.gateway.part_number,
            serial_number=message.gateway.serial_number,
            device_type=message.device_type,
            system_update=MessageToDict(message.system_update, preserving_proto_field_name=True),
            installed_firmware_signature=message.installed_firmware_signature.hex(),
            offline_firmware_signature=message.offline_firmware_signature.hex(),
            wireless=tuple(RadioDevice.from_proto(device) for device in message.wireless.device),
        )

    def to_dict(self) -> Dict[str, Any]:
        """pypowerwall's ``get_firmware_version(details=True)`` shape, with the
        enums left as numbers."""
        return {
            "system": {
                "gateway": {"partNumber": self.part_number, "serialNumber": self.serial_number},
                "din": self.din,
                "version": {"text": self.version, "githash": self.githash},
                "deviceType": self.device_type,
                "systemUpdate": self.system_update,
                "installedFirmwareSignature": self.installed_firmware_signature,
                "offlineFirmwareSignature": self.offline_firmware_signature,
                "wireless": {
                    "device": [
                        {"company": d.company, "model": d.model, "fcc_id": d.fcc_id, "ic": d.ic} for d in self.wireless
                    ]
                },
            }
        }


# ── Backup events (max backup) ───────────────────────────────────────

#: The priority a manual backup event is scheduled with (the highest).
MAX_PRIORITY = (1 << 64) - 1
#: The shortest manual backup event the library schedules (seconds).
MIN_BACKUP_SECONDS = 60


@dataclass(frozen=True)
class ManualBackupEvent:
    """The manual backup event (max backup): the battery is held full from
    ``start_time`` for ``duration_seconds``. Times are Unix seconds."""

    start_time: int
    duration_seconds: int
    priority: int

    @property
    def end_time(self) -> int:
        return self.start_time + self.duration_seconds

    def active(self, now: Optional[float] = None) -> bool:
        """Whether the event is running at ``now`` (default: the current time).
        An expired event stays listed until it's cancelled or replaced."""
        return int(time.time() if now is None else now) < self.end_time


@dataclass(frozen=True)
class BackupEvent:
    """A scheduled backup event, e.g. one Storm Watch set."""

    id: str
    name: str
    start_time: int
    duration_seconds: int
    priority: int


@dataclass(frozen=True)
class BackupEvents:
    """The gateway's manual backup event (if any) and scheduled backup
    events. Read-only; signed connection."""

    manual_backup: Optional[ManualBackupEvent]
    backup_events: Tuple[BackupEvent, ...] = ()

    @classmethod
    def from_proto(cls, message: pb.TEGAPIGetBackupEventsResponse) -> BackupEvents:
        manual = None
        if message.HasField("manual_backup_event"):
            info = message.manual_backup_event.scheduling_info
            manual = ManualBackupEvent(info.start_time.seconds, info.duration_seconds, info.priority)
        events = tuple(
            BackupEvent(
                event.id,
                event.name,
                event.scheduling_info.start_time.seconds,
                event.scheduling_info.duration_seconds,
                event.scheduling_info.priority,
            )
            for event in message.backup_events
        )
        return cls(manual, events)

    def to_dict(self, now: Optional[float] = None) -> Dict[str, Any]:
        """pypowerwall's ``get_backup_events()`` shape."""
        manual = self.manual_backup
        return {
            "manual_backup": None
            if manual is None
            else {
                "start_time": manual.start_time,
                "duration_seconds": manual.duration_seconds,
                "end_time": manual.end_time,
                "active": manual.active(now),
                "priority": manual.priority,
            },
            "backup_events": [
                {
                    "id": event.id,
                    "name": event.name,
                    "start_time": event.start_time,
                    "duration_seconds": event.duration_seconds,
                    "priority": event.priority,
                }
                for event in self.backup_events
            ],
        }


# ── Controllable device programs (Backup Switch, smart breakers) ─────


def lower_enum_name(enum_type: EnumTypeWrapper, value: int, prefix: str) -> str:
    """The lower-case name of a protobuf enum value without ``prefix``, or
    ``"unknown_<value>"`` for a number this schema doesn't define."""
    try:
        name = enum_type.Name(value)
    except ValueError:
        return f"unknown_{value}"
    return (name[len(prefix) :] if name.startswith(prefix) else name).lower()


def _boundary_condition(enum_type: EnumTypeWrapper, value: int, prefix: str) -> Optional[str]:
    """A boundary condition's name, or None when it is not set (0 is the
    schema's INVALID, which is also the default)."""
    return lower_enum_name(enum_type, value, prefix) if value else None


@dataclass(frozen=True)
class ProgramBoundary:
    """One edge of a program's schedule. The schema lets a boundary carry any
    of these conditions side by side; a condition the gateway left out is
    None. ``timestamp`` is whole seconds since the epoch."""

    static_condition: Optional[str] = None
    timestamp: Optional[int] = None
    islanding_state: Optional[str] = None
    state_of_energy: Optional[str] = None

    @classmethod
    def from_proto(cls, message: pb.ControllableDeviceProgram_Schedule_Boundary) -> ProgramBoundary:
        boundary = pb.ControllableDeviceProgram_Schedule_Boundary
        return cls(
            static_condition=_boundary_condition(
                boundary.StaticCondition, message.static_condition, "STATIC_CONDITION_"
            ),
            timestamp=message.timestamp.seconds if message.HasField("timestamp") else None,
            islanding_state=_boundary_condition(boundary.IslandingState, message.islanding_state, "ISLANDING_STATE_"),
            state_of_energy=_boundary_condition(boundary.StateOfEnergy, message.state_of_energy, "STATE_OF_ENERGY_"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "static_condition": self.static_condition,
            "timestamp": self.timestamp,
            "islanding_state": self.islanding_state,
            "state_of_energy": self.state_of_energy,
        }


@dataclass(frozen=True)
class DeviceProgram:
    """One load program of a controllable device. ``priority`` and
    ``contactor_state`` are the schema's enum names in lower case without
    their common prefix (``"customer_override"``, ``"closed"``), or
    ``"unknown_<n>"`` for a number the schema doesn't define. A schedule
    boundary the gateway left out is None."""

    device_id: str
    priority: str
    contactor_state: str
    start: Optional[ProgramBoundary] = None
    end: Optional[ProgramBoundary] = None
    expiry: Optional[ProgramBoundary] = None

    @classmethod
    def from_proto(cls, message: pb.ControllableDeviceProgram) -> DeviceProgram:
        schedule = message.schedule

        def boundary(name: str) -> Optional[ProgramBoundary]:
            return ProgramBoundary.from_proto(getattr(schedule, name)) if schedule.HasField(name) else None

        return cls(
            device_id=message.key.device_id,
            priority=lower_enum_name(pb.ControllableDeviceProgram_Key.Priority, message.key.priority, "PRIORITY_"),
            contactor_state=lower_enum_name(
                pb.ControllableDeviceProgram_Settings.ContactorState,
                message.settings.contactor_state,
                "CONTACTOR_STATE_",
            ),
            start=boundary("start"),
            end=boundary("end"),
            expiry=boundary("expiry"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "device_id": self.device_id,
            "priority": self.priority,
            "contactor_state": self.contactor_state,
            "start": None if self.start is None else self.start.to_dict(),
            "end": None if self.end is None else self.end.to_dict(),
            "expiry": None if self.expiry is None else self.expiry.to_dict(),
        }


@dataclass(frozen=True)
class DevicePrograms:
    """The gateway's active and inactive controllable device programs.
    Read-only; signed connection."""

    active: Tuple[DeviceProgram, ...] = ()
    inactive: Tuple[DeviceProgram, ...] = ()

    @classmethod
    def from_proto(cls, message: pb.TEGAPIGetControllableDeviceProgramsResponse) -> DevicePrograms:
        return cls(
            active=tuple(DeviceProgram.from_proto(program) for program in message.active_programs),
            inactive=tuple(DeviceProgram.from_proto(program) for program in message.inactive_programs),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "active": [program.to_dict() for program in self.active],
            "inactive": [program.to_dict() for program in self.inactive],
        }


# ── Island mode (off-grid) and battery dispatch ──────────────────────

#: Island mode: open the grid contactor (go off-grid), with force.
ISLAND_MODE_OFF_GRID = 6
#: Island mode: close the grid contactor (reconnect).
ISLAND_MODE_RECONNECT = 1
#: The island mode result the gateway answers on success.
ISLAND_RESULT_OK = 1
#: The longest battery dispatch (seconds): one day.
MAX_DISPATCH_SECONDS = 86400


@dataclass(frozen=True)
class IslandModeResult:
    """The gateway's answer to an island mode request. ``result`` 1 is the
    observed success value; others are undocumented, and None means the
    answer had no result."""

    mode: int
    force: bool
    result: Optional[int]

    @property
    def ok(self) -> bool:
        return self.result == ISLAND_RESULT_OK

    def to_dict(self) -> Dict[str, Any]:
        """pypowerwall's ``go_off_grid()`` / ``reconnect_grid()`` shape."""
        return {"mode": self.mode, "force": self.force, "result": self.result}


def validate_battery_dispatch(power_watts: Number, duration_seconds: int) -> None:
    """Raise ValueError unless ``power_watts`` is a finite number (positive
    discharges, negative charges, zero holds) and ``duration_seconds`` an int
    from 1 to 86400."""
    if isinstance(power_watts, bool) or not isinstance(power_watts, (int, float)):
        raise ValueError("power_watts must be a finite number")
    try:
        finite = math.isfinite(power_watts)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("power_watts must be a finite number")
    if type(duration_seconds) is not int or not 1 <= duration_seconds <= MAX_DISPATCH_SECONDS:
        raise ValueError(f"duration_seconds must be an integer from 1 to {MAX_DISPATCH_SECONDS}")


# ── Wi-Fi scan, cellular info ────────────────────────────────────────


@dataclass(frozen=True)
class WifiNetwork:
    """A Wi-Fi network the gateway sees."""

    ssid: str
    rssi: Optional[int] = None  # dBm
    signal_strength_percent: Optional[int] = None
    security_type: str = "WIFI_NETWORK_SECURITY_TYPE_INVALID"

    @classmethod
    def from_proto(cls, network: pb.WifiNetwork) -> WifiNetwork:
        has_rssi = network.HasField("rssi")
        percent = (
            network.rssi.signal_strength_percent.value
            if has_rssi and network.rssi.HasField("signal_strength_percent")
            else None
        )
        # The newer ``rssi`` message wins over the older plain value.
        rssi = network.rssi.value if has_rssi else (network.rssiValue or None)
        return cls(
            ssid=network.ssid,
            rssi=rssi,
            signal_strength_percent=percent,
            security_type=enum_name(pb.WifiNetworkSecurityType, network.securityType),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ssid": self.ssid,
            "rssi": self.rssi,
            "signal_strength_percent": self.signal_strength_percent,
            "security_type": self.security_type,
        }


@dataclass(frozen=True)
class CellularInfo:
    """The gateway's cellular modem: its eSIM identifier (EID) and the
    profiles it supports."""

    eid: Optional[str] = field(default=None, repr=False)
    supported_profiles: Tuple[int, ...] = ()

    @classmethod
    def from_proto(cls, response: pb.CommonAPIGetCellularInfoResponse) -> CellularInfo:
        return cls(
            eid=(response.eid.value or None) if response.HasField("eid") else None,
            supported_profiles=tuple(response.supported_profiles),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {"eid": self.eid, "supported_profiles": list(self.supported_profiles)}


# ── Wall Connector ───────────────────────────────────────────────────


def _wrapped(message: Any, name: str) -> Optional[float]:
    """A wrapper-typed field's value, or None when the device left it out."""
    return float(getattr(message, name).value) if message.HasField(name) else None


@dataclass(frozen=True)
class WallConnectorVitals:
    """A Wall Connector's live readings. ``raw`` holds every field the
    device sent, by its schema name (it includes the vehicle's VIN)."""

    uptime_seconds: int = 0
    contactor_closed: bool = False
    vehicle_connected: bool = False
    fault_status: str = "WC_FAULT_STATUS_STATE_INVALID"
    alerts: Tuple[int, ...] = ()
    power_watts: Optional[float] = None
    line_current_amps: Optional[float] = None
    grid_voltage: Optional[float] = None
    grid_frequency: Optional[float] = None
    session_seconds: int = 0
    session_energy_wh: Optional[float] = None
    pcba_temperature: Optional[float] = None  # °C
    handle_temperature: Optional[float] = None  # °C
    mcu_temperature: Optional[float] = None  # °C
    vin: Optional[str] = field(default=None, repr=False)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_proto(cls, response: pb.WCAPIGetVitalsResponse) -> WallConnectorVitals:
        vitals = response.vitals
        has_grid = vitals.HasField("ac_measurement_grid")
        return cls(
            uptime_seconds=vitals.uptime_s,
            contactor_closed=vitals.contactor_closed,
            vehicle_connected=vitals.vehicle_connected,
            fault_status=enum_name(pb.WCFaultStatusState, vitals.fault_status),
            alerts=tuple(vitals.alerts),
            power_watts=_wrapped(vitals, "instantaneous_power_watts"),
            line_current_amps=_wrapped(vitals, "instantaneous_line_current"),
            grid_voltage=vitals.ac_measurement_grid.voltage_vrms if has_grid else None,
            grid_frequency=vitals.ac_measurement_grid.frequency_hz if has_grid else None,
            session_seconds=vitals.session_duration_s,
            session_energy_wh=vitals.session_energy.energy_wh if vitals.HasField("session_energy") else None,
            pcba_temperature=vitals.pcba_temp_c,
            handle_temperature=vitals.handle_temp_c,
            mcu_temperature=vitals.mcu_temp_c,
            vin=(vitals.vin.value or None) if vitals.HasField("vin") else None,
            raw=MessageToDict(vitals, preserving_proto_field_name=True),
        )


@dataclass(frozen=True)
class WallConnectorLifetimeStats:
    """A Wall Connector's lifetime counters."""

    uptime_seconds: int = 0
    alert_count: int = 0
    contactor_cycles: int = 0
    contactor_cycles_loaded: int = 0
    connector_cycles: int = 0
    thermal_foldbacks: int = 0
    average_startup_temperature: float = 0.0  # °C
    charge_starts: int = 0
    charging_seconds: int = 0
    charging_energy_wh: Optional[float] = None

    @classmethod
    def from_proto(cls, response: pb.WCAPIGetLifetimeStatsResponse) -> WallConnectorLifetimeStats:
        stats = response.lifetime_stats
        return cls(
            uptime_seconds=stats.uptime_s,
            alert_count=stats.alert_count,
            contactor_cycles=stats.contactor_cycles,
            contactor_cycles_loaded=stats.contactor_cycles_loaded,
            connector_cycles=stats.connector_cycles,
            thermal_foldbacks=stats.thermal_foldbacks,
            average_startup_temperature=stats.avg_startup_temp_c,
            charge_starts=stats.charge_starts,
            charging_seconds=stats.charging_time_s,
            charging_energy_wh=stats.charging_energy.energy_wh if stats.HasField("charging_energy") else None,
        )

    def to_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


# ── Config writes: before and after ─────────────────────────────────

_NUMBER_TOLERANCE = 1e-6


def config_path_value(config: Mapping[str, Any], path: str) -> Any:
    """The value at a dotted ``path`` in a config.json dict, or None when the
    path, or any parent on the way, is missing or not an object."""
    node: Any = config
    for key in path.split("."):
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def config_values_equal(actual: Any, requested: Any) -> bool:
    """Whether a config value (None when absent) matches the value asked for.

    Numbers (not bool) match within 1e-6, and a bool never equals a number.
    A requested None matches an absent path, and so does a requested False:
    a gateway may drop a flag instead of storing false (a Powerwall 3 on
    26.42.2 does for the solar curtailment flag). Everything else uses ``==``."""
    if actual is None and (requested is None or requested is False):
        return True
    if isinstance(actual, bool) or isinstance(requested, bool):
        return isinstance(actual, bool) and isinstance(requested, bool) and actual == requested
    if isinstance(actual, (int, float)) and isinstance(requested, (int, float)):
        return abs(actual - requested) <= _NUMBER_TOLERANCE
    return bool(actual == requested)


@dataclass(frozen=True)
class ConfigValueChange:
    """One config.json value: what it was, what was asked, and (after a
    verified write) what the gateway holds now."""

    path: str  # dotted config.json path
    before: Any  # value before (None when the path was absent)
    requested: Any  # value asked for
    after: Any = None  # value read back after the write (None when not read back or absent)

    @property
    def changed(self) -> bool:
        """Whether the requested value differs from the value before."""
        return not config_values_equal(self.before, self.requested)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "before": self.before,
            "requested": self.requested,
            "after": self.after,
            "changed": self.changed,
        }


@dataclass(frozen=True)
class ConfigChange:
    """What a config.json update changes, or changed."""

    values: Tuple[ConfigValueChange, ...]
    written: bool  # a write was sent to the gateway
    verified: bool  # the config was read back after the write

    @property
    def changed(self) -> Tuple[ConfigValueChange, ...]:
        """The entries whose requested value differs from the value before."""
        return tuple(value for value in self.values if value.changed)

    @property
    def unconfirmed(self) -> Tuple[str, ...]:
        """The paths whose read-back differs from the requested value. Empty
        unless the config was read back."""
        if not self.verified:
            return ()
        return tuple(v.path for v in self.values if not config_values_equal(v.after, v.requested))

    @property
    def confirmed(self) -> Optional[bool]:
        """None when the config was not read back, else whether every
        requested value was found."""
        return None if not self.verified else not self.unconfirmed

    def to_dict(self) -> Dict[str, Any]:
        return {
            "values": [value.to_dict() for value in self.values],
            "written": self.written,
            "verified": self.verified,
            "changed": [value.path for value in self.changed],
            "unconfirmed": list(self.unconfirmed),
            "confirmed": self.confirmed,
        }


@dataclass(frozen=True)
class SettingsCapture:
    """The settings an application may override, as config.json holds them.

    ``values`` maps each dotted path of :data:`aiopytedapi.config_updates.CAPTURED_PATHS`
    to the raw value in config.json (None when the key is absent). The values
    are raw: the reserve is the gateway's percent (not the Tesla app scale) and
    grid charging is the ``disallow`` flag, so a restore writes back exactly
    what was read. The mapping is read-only."""

    values: Mapping[str, Any]

    def __post_init__(self) -> None:
        unknown = [path for path in self.values if path not in CAPTURED_PATHS]
        if unknown:
            raise ValueError(f"not a capturable setting: {', '.join(map(str, unknown))}")
        object.__setattr__(self, "values", types.MappingProxyType(dict(self.values)))

    def to_dict(self) -> Dict[str, Any]:
        """``{"version": 1, "values": {...}}``, serialisable with ``json``."""
        return {"version": 1, "values": dict(self.values)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SettingsCapture:
        """The capture :meth:`to_dict` made. Raises ValueError for a wrong
        version or shape, or a path that is not capturable."""
        if not isinstance(data, Mapping):
            raise ValueError("a settings capture must be a mapping")
        version = data.get("version")
        if isinstance(version, bool) or version != 1:
            raise ValueError(f"unsupported settings capture version: {version!r}")
        values = data.get("values")
        if not isinstance(values, Mapping):
            raise ValueError("a settings capture needs a 'values' mapping")
        return cls(values)

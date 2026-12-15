"""aiopytedapi: an async client for the Tesla Powerwall gateway's local TEDAPI.

Talks to the gateway over the signed connection (an RSA key registered with
the gateway) or the Gateway Wi-Fi connection (the Wi-Fi password). Uses an
aiohttp session the caller provides.

:class:`Powerwall` is the high-level client, with pypowerwall's ``Powerwall``
methods; :class:`TedapiClient` sends single TEDAPI requests. The Tesla cloud
side (sign-in, Owner API) is in :mod:`aiopytedapi.cloud`, an optional extra.
"""

from __future__ import annotations

from .client import NOT_IMPLEMENTED, TedapiClient
from .doctor import Check, CheckStatus, DoctorReport, diagnose
from .events import EventType, SiteEvent, SiteWatcher, compare_snapshots
from .exceptions import (
    CustomerLoginRequiredError,
    GatewayAuthError,
    GatewayBusyError,
    GatewayConnectionError,
    GatewayRejectedError,
    KeyNotAuthorizedError,
    KeyPendingVerificationError,
    MessageFaultError,
    NotAvailableError,
    NotRoutableError,
    NotSupportedError,
    QueryError,
    ReplayMissError,
    SignedConnectionRequired,
    TedapiError,
    UnexpectedResponseError,
)
from .failover import FailoverTransport
from .inventory import BatteryInventory, BatteryUnit, UnitRole, split_din
from .keys import RsaKey, fingerprint, public_key_bytes, rsa_public_key_der
from .models import (
    AuthorizedClient,
    AuthorizedClients,
    BackupEvent,
    BackupEvents,
    CalibrationDelayStatus,
    CellularInfo,
    ConfigChange,
    ConfigValueChange,
    DeviceProgram,
    DevicePrograms,
    IPv4Settings,
    IslandModeResult,
    ManualBackupEvent,
    NetworkInterfaceStatus,
    NetworkStatus,
    ProgramBoundary,
    RadioDevice,
    RemoteServiceAccess,
    SettingsCapture,
    SiteLimits,
    SystemInfo,
    WallConnectorLifetimeStats,
    WallConnectorVitals,
    WifiNetwork,
)
from .native import NativeApi
from .powerwall import Powerwall
from .queries import QueryRole
from .recording import (
    Exchange,
    Recording,
    RecordingNativeApi,
    RecordingTransport,
    ReplayNativeApi,
    ReplayTransport,
)
from .scan import FoundGateway
from .snapshot import Capabilities, EnergyCounters, Feature, GridState, SiteSnapshot
from .transport import WIFI_HOST, SignedTransport, Transport, WifiTransport

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - only in an unbuilt checkout
    __version__ = "0.0.0"

__all__ = [
    "NOT_IMPLEMENTED",
    "WIFI_HOST",
    "AuthorizedClient",
    "AuthorizedClients",
    "BackupEvent",
    "BackupEvents",
    "BatteryInventory",
    "BatteryUnit",
    "CalibrationDelayStatus",
    "Capabilities",
    "CellularInfo",
    "Check",
    "CheckStatus",
    "ConfigChange",
    "ConfigValueChange",
    "CustomerLoginRequiredError",
    "DeviceProgram",
    "DevicePrograms",
    "DoctorReport",
    "EnergyCounters",
    "EventType",
    "Exchange",
    "FailoverTransport",
    "Feature",
    "FoundGateway",
    "GatewayAuthError",
    "GatewayBusyError",
    "GatewayConnectionError",
    "GatewayRejectedError",
    "GridState",
    "IPv4Settings",
    "IslandModeResult",
    "KeyNotAuthorizedError",
    "KeyPendingVerificationError",
    "ManualBackupEvent",
    "MessageFaultError",
    "NativeApi",
    "NetworkInterfaceStatus",
    "NetworkStatus",
    "NotAvailableError",
    "NotRoutableError",
    "NotSupportedError",
    "Powerwall",
    "ProgramBoundary",
    "QueryError",
    "QueryRole",
    "RadioDevice",
    "Recording",
    "RecordingNativeApi",
    "RecordingTransport",
    "RemoteServiceAccess",
    "ReplayMissError",
    "ReplayNativeApi",
    "ReplayTransport",
    "RsaKey",
    "SettingsCapture",
    "SignedConnectionRequired",
    "SignedTransport",
    "SiteEvent",
    "SiteLimits",
    "SiteSnapshot",
    "SiteWatcher",
    "SystemInfo",
    "TedapiClient",
    "TedapiError",
    "Transport",
    "UnexpectedResponseError",
    "UnitRole",
    "WallConnectorLifetimeStats",
    "WallConnectorVitals",
    "WifiNetwork",
    "WifiTransport",
    "__version__",
    "compare_snapshots",
    "diagnose",
    "fingerprint",
    "public_key_bytes",
    "rsa_public_key_der",
    "split_din",
]

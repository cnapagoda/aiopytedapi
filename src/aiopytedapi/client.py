"""The gateway client.

:class:`TedapiClient` sends TEDAPI requests over one :class:`Transport`:

    async with aiohttp.ClientSession() as session:
        key = RsaKey.from_pem(pem_bytes)
        client = TedapiClient.signed(session, "192.168.1.50", key, password="ABCDE")
        await client.connect()
        status = await client.get_network_status()

Every method raises a :class:`~aiopytedapi.exceptions.TedapiError` subclass on
failure; none returns None to mean "it failed". Commands that change settings
need the signed connection and log a WARNING when they're sent.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, cast

import aiohttp

from ._proto import tedapi_pb2 as pb
from ._sync import LazyLock
from .exceptions import (
    GatewayRejectedError,
    NotRoutableError,
    NotSupportedError,
    QueryError,
    SignedConnectionRequired,
    TedapiError,
    UnexpectedResponseError,
)
from .inventory import BatteryInventory
from .keys import KeyInput, RsaKey, fingerprint, public_key_bytes, rsa_public_key_der
from .models import (
    EXPORT_LIMIT_KEY,
    IMPORT_LIMIT_KEY,
    ISLAND_MODE_OFF_GRID,
    ISLAND_MODE_RECONNECT,
    ISLAND_RESULT_OK,
    MAX_PRIORITY,
    MIN_BACKUP_SECONDS,
    AuthorizedClient,
    AuthorizedClients,
    BackupEvents,
    CalibrationDelayStatus,
    CellularInfo,
    ConfigChange,
    ConfigValueChange,
    DevicePrograms,
    IslandModeResult,
    NetworkStatus,
    Number,
    RemoteServiceAccess,
    SiteLimits,
    SystemInfo,
    WallConnectorLifetimeStats,
    WallConnectorVitals,
    WifiNetwork,
    config_path_value,
    export_limit_value,
    import_limit_value,
    validate_battery_dispatch,
    validate_calibration_delay,
)
from .queries import QueryRole, get_query
from .transport import DEFAULT_TIMEOUT, WIFI_HOST, SignedTransport, Transport, WifiTransport

_LOGGER = logging.getLogger(__name__)

#: Remote Service Access windows: 30 minutes by default; the Tesla app opens
#: 30 days, the longest this library sends.
REMOTE_SERVICE_DEFAULT_SECONDS = 1800
REMOTE_SERVICE_MIN_SECONDS = 60
REMOTE_SERVICE_MAX_SECONDS = 30 * 86400

#: The error code a gateway answers for a request its firmware doesn't implement.
NOT_IMPLEMENTED = 12
_FINGERPRINT_PREFIX = re.compile(r"[0-9a-fA-F]{8,64}")


class TedapiClient:
    """A TEDAPI client for one gateway, over one transport."""

    def __init__(self, transport: Transport, *, din: Optional[str] = None) -> None:
        self.transport = transport
        self._din = din
        self._connect_lock = LazyLock()

    @classmethod
    def signed(
        cls,
        session: aiohttp.ClientSession,
        host: str,
        key: RsaKey,
        *,
        password: Optional[str] = None,
        din: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> TedapiClient:
        """A client on the signed connection (``/tedapi/v1r``), on the
        gateway's home-network address or its Wi-Fi address. ``password`` is
        the customer login password, needed for the DIN unless ``din`` is
        given."""
        return cls(SignedTransport(session, host, key, password=password, timeout=timeout), din=din)

    @classmethod
    def wifi(
        cls,
        session: aiohttp.ClientSession,
        password: str,
        *,
        host: str = WIFI_HOST,
        din: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> TedapiClient:
        """A read-only client on the Gateway Wi-Fi connection (``/tedapi/v1``)
        with the gateway's Wi-Fi password."""
        return cls(WifiTransport(session, password, host=host, timeout=timeout), din=din)

    # ── Connection ───────────────────────────────────────────────────

    @property
    def din(self) -> Optional[str]:
        """The gateway's DIN, once known."""
        return self._din

    @property
    def signed_connection(self) -> bool:
        """True when this client can send commands that change settings."""
        return self.transport.signed

    async def connect(self) -> str:
        """Fetch the gateway's DIN (needed by every request) and return it."""
        async with self._connect_lock:
            self._din = await self.transport.get_din()
            return self._din

    async def _connected(self) -> str:
        """The DIN, fetched once however many requests start together."""
        async with self._connect_lock:
            if self._din is None:
                self._din = await self.transport.get_din()
            return self._din

    async def _send(self, envelope: pb.MessageEnvelope, *, device: Optional[str] = None) -> pb.MessageEnvelope:
        din = self._din if self._din is not None else await self._connected()
        envelope.recipient.din = din
        if device is None:
            return await self.transport.send(envelope, din)
        if device != din and not self.transport.routes_followers:
            raise NotRoutableError("this connection can't reach a follower Powerwall: use the Gateway Wi-Fi")
        return await self.transport.send(envelope, din, device=device)

    @staticmethod
    def _read_envelope() -> pb.MessageEnvelope:
        """A read request: delivered over local HTTPS from the installer. The
        gateway answers it on both transports."""
        envelope = pb.MessageEnvelope()
        envelope.deliveryChannel = pb.DELIVERY_CHANNEL_LOCAL_HTTPS
        envelope.sender.local = pb.LOCAL_PARTICIPANT_INSTALLER
        return envelope

    @staticmethod
    def _command_envelope() -> pb.MessageEnvelope:
        """A signed command: delivered as a Hermes command from the customer
        app client the signing key is registered as."""
        envelope = pb.MessageEnvelope()
        envelope.deliveryChannel = pb.DELIVERY_CHANNEL_HERMES_COMMAND
        envelope.sender.authorizedClient = pb.AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP
        return envelope

    def _require_signed(self, what: str) -> None:
        if not self.transport.signed:
            raise SignedConnectionRequired(f"{what} needs the signed connection")

    @staticmethod
    def _check_error(envelope: pb.MessageEnvelope, what: str) -> None:
        """Raise for a ``common.error_response`` answer."""
        if envelope.WhichOneof("payload") == "common" and envelope.common.WhichOneof("message") == "error_response":
            status = envelope.common.error_response.status
            if status.code == NOT_IMPLEMENTED:
                raise NotSupportedError(status.code, f"{what} is not supported by this gateway's firmware")
            raise GatewayRejectedError(status.code, status.message)

    @classmethod
    def _reply(cls, envelope: pb.MessageEnvelope, payload: str, field: str, what: str) -> Any:
        """The ``<payload>.<field>`` answer message, or raise."""
        cls._check_error(envelope, what)
        if envelope.WhichOneof("payload") == payload:
            group = getattr(envelope, payload)
            if group.WhichOneof("message") == field:
                return getattr(group, field)
        raise UnexpectedResponseError(f"{what}: the gateway's answer was not {field}")

    # ── Configuration (config.json) ──────────────────────────────────

    async def _read_config(self) -> Tuple[Dict[str, Any], bytes]:
        """config.json and its hash (the write's optimistic lock)."""
        envelope = self._command_envelope() if self.transport.signed else self._read_envelope()
        request = envelope.filestore.readFileRequest
        request.domain = pb.FILE_STORE_API_DOMAIN_CONFIG_JSON
        request.name = "config.json"
        reply = self._reply(await self._send(envelope), "filestore", "readFileResponse", "config read")
        try:
            config = json.loads(reply.file.blob.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as err:
            raise UnexpectedResponseError("config.json could not be decoded") from err
        if not isinstance(config, dict):
            raise UnexpectedResponseError("config.json is not an object")
        return config, bytes(reply.hash)

    async def get_config(self) -> Dict[str, Any]:
        """The gateway's configuration (config.json). Read-only. It holds the
        site's settings and identifiers: don't log or publish it."""
        config, _ = await self._read_config()
        return config

    async def _update_config(self, updates: Dict[str, Any], what: str) -> Dict[str, Any]:
        """Read-modify-write config.json over the signed connection. The
        write carries the hash of the config that was read, so the gateway
        refuses it if the config changed in between. ``updates`` maps dotted
        paths (``site_info.max_site_meter_power_ac``) to values."""
        _, written = await self._modify_config(updates, what)
        return cast(Dict[str, Any], written)  # only skip_unchanged can skip the write

    async def _modify_config(
        self, updates: Dict[str, Any], what: str, *, skip_unchanged: bool = False, announce: bool = False
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        """The read-modify-write behind :meth:`_update_config`: returns the
        values before (path to value, None when absent) and the config as
        written, or None for the config when ``skip_unchanged`` and no value
        would change (nothing is sent then). One read, one write. ``announce``
        logs the written paths (never the values) at INFO just before the write."""
        self._require_signed(what)
        config, config_hash = await self._read_config()
        # Copies: the write below changes ``config`` in place.
        before = {path: copy.deepcopy(config_path_value(config, path)) for path in updates}
        if skip_unchanged and not any(ConfigValueChange(p, before[p], v).changed for p, v in updates.items()):
            return before, None
        if announce:
            _LOGGER.info("Writing config.json: %s", ", ".join(sorted(updates)))
        for path, value in updates.items():
            *parents, leaf = path.split(".")
            node = config
            for key in parents:
                child = node.get(key)
                if not isinstance(child, dict):
                    child = node[key] = {}
                node = child
            node[leaf] = value
        envelope = self._command_envelope()
        request = envelope.filestore.updateFileRequest
        request.domain = pb.FILE_STORE_API_DOMAIN_CONFIG_JSON
        request.file.name = "config.json"
        request.file.blob = json.dumps(config).encode("utf-8")
        request.hash = config_hash
        answer = await self._send(envelope)
        self._check_error(answer, what)
        if answer.WhichOneof("payload") != "filestore" or answer.filestore.WhichOneof("message") not in (
            None,
            "updateFileResponse",
        ):
            raise UnexpectedResponseError(f"{what}: the gateway did not acknowledge the config write")
        return before, config

    async def update_config(self, updates: Mapping[str, Any]) -> Dict[str, Any]:
        """Change config.json values and return the config as written. Signed
        connection only. ``updates`` maps dotted paths
        (``site_info.backup_reserve_percent``) to values; missing parents are
        created. The write carries the hash of the config it changed, so the
        gateway refuses it if the config changed in between.

        This writes whatever it's given: a wrong value can stop the Powerwall
        working as set up. Prefer the specific setters."""
        if not updates:
            raise ValueError("no config values to update")
        self._require_signed("writing the config")
        _LOGGER.info("Writing config.json: %s", ", ".join(sorted(updates)))
        return await self._update_config(dict(updates), "writing the config")

    async def preview_config_update(self, updates: Mapping[str, Any]) -> ConfigChange:
        """What :meth:`update_config` would change, without writing. Reads
        config.json once and sends nothing else; both connections. ``after``
        is None in every entry. Raises ValueError for an empty ``updates``."""
        if not updates:
            raise ValueError("no config values to update")
        config, _ = await self._read_config()
        values = tuple(ConfigValueChange(p, config_path_value(config, p), v) for p, v in updates.items())
        return ConfigChange(values, written=False, verified=False)

    async def apply_config_update(
        self, updates: Mapping[str, Any], *, verify: bool = True, skip_unchanged: bool = True
    ) -> ConfigChange:
        """Change config.json values like :meth:`update_config` and report
        before and after. Signed connection only. With ``skip_unchanged``, no
        write is sent when no value would change. With ``verify``, config.json
        is read once more after the write and ``after`` holds what the gateway
        kept (check :attr:`ConfigChange.confirmed`). If that read fails the
        write still went through: the change comes back with ``verified``
        False instead of an error. A requested False counts as unchanged when
        the key is absent (see :func:`~aiopytedapi.models.config_values_equal`):
        pass ``skip_unchanged=False`` to write it anyway. Raises ValueError
        for an empty ``updates``, SignedConnectionRequired on the Wi-Fi
        connection, and the errors of :meth:`update_config`. The same warning
        applies: this writes whatever it's given."""
        if not updates:
            raise ValueError("no config values to update")
        what = "writing the config"
        self._require_signed(what)
        requested = dict(updates)
        before, written = await self._modify_config(requested, what, skip_unchanged=skip_unchanged, announce=True)
        if written is None:
            values = tuple(ConfigValueChange(p, before[p], v) for p, v in requested.items())
            return ConfigChange(values, written=False, verified=False)
        after: Dict[str, Any] = {}
        verified = False
        if verify:
            try:
                config, _ = await self._read_config()
            except TedapiError as err:
                # The write was acknowledged: failing here would hide that.
                _LOGGER.warning("The config was written but could not be read back: %s", type(err).__name__)
            else:
                after = {path: config_path_value(config, path) for path in requested}
                verified = True
        values = tuple(ConfigValueChange(p, before[p], v, after.get(p)) for p, v in requested.items())
        return ConfigChange(values, written=True, verified=verified)

    # ── Live data (signed queries) ───────────────────────────────────

    async def query(self, role: QueryRole | str, *, device: Optional[str] = None) -> Dict[str, Any]:
        """Run one of the gateway's signed GraphQL queries and return its JSON
        answer. ``device`` is a follower Powerwall's DIN, to ask that
        Powerwall (Gateway Wi-Fi only). Read-only; both connections.

        Raises QueryError when the gateway answers with query errors and no
        data, UnexpectedResponseError when the answer isn't a JSON object."""
        query = get_query(role)
        envelope = self._read_envelope()
        request = envelope.graphql.query_request
        request.format = 2
        request.query.version = 1
        request.query.text = query.text
        request.signature = query.signature
        request.variables.value = query.variables
        what = f"the {QueryRole(role).value} query"
        reply = self._reply(await self._send(envelope, device=device), "graphql", "query_response", what)
        if not reply.data:
            if reply.errors:
                raise QueryError([(error.code, error.message) for error in reply.errors])
            raise UnexpectedResponseError(f"{what}: the answer has no data")
        if reply.errors:
            # The gateway still answered: say which parts it couldn't, so a
            # failing field can be told from the log.
            _LOGGER.debug(
                "%s answered with %d errors: %s",
                what,
                len(reply.errors),
                "; ".join(f"{error.code} {error.message}" for error in reply.errors),
            )
        try:
            data = json.loads(reply.data)
        except ValueError as err:
            raise UnexpectedResponseError(f"{what}: the answer could not be decoded") from err
        if not isinstance(data, dict):
            raise UnexpectedResponseError(f"{what}: the answer is not an object")
        return data

    async def get_status(self) -> Dict[str, Any]:
        """The gateway status: ``control`` (meter aggregates, battery blocks,
        islanding, system status, alerts), ``esCan`` (Powerwall 2 and
        Powerwall+ CAN bus devices), ``neurio``, ``pw3Can`` and ``system``.
        Read-only; both connections."""
        return await self.query(QueryRole.DEVICE_CONTROLLER_BASIC)

    async def get_device_controller(self) -> Dict[str, Any]:
        """The status plus ``components`` (MSA components: Powerwall 2
        modules, inverters, the gateway's sync board), ``teslaRemoteMeter``
        and ``ieee20305``. Read-only; both connections."""
        return await self.query(QueryRole.DEVICE_CONTROLLER_FULL)

    async def get_components(self, din: Optional[str] = None) -> Dict[str, Any]:
        """A Powerwall 3's components (``pch`` inverter, ``bms``/``hvp``
        battery, ``pws`` PV strings, ``baggr``) and ``pw3Can``. Read-only.

        Without ``din``: the gateway's own Powerwall, asked directly (a site
        with one Powerwall). With ``din``: that Powerwall, asked through the
        gateway, as pypowerwall asks each Powerwall of a site with several.
        Only the Gateway Wi-Fi connection reaches a follower."""
        return await self.query(QueryRole.COMPONENTS, device=din)

    async def get_system_info(self) -> SystemInfo:
        """The gateway's firmware version and identity. Read-only; both
        connections."""
        envelope = self._read_envelope()
        envelope.common.get_system_info_request.SetInParent()
        reply = self._reply(await self._send(envelope), "common", "get_system_info_response", "the system info")
        return SystemInfo.from_proto(reply)

    async def get_firmware_version(self) -> str:
        """The gateway's firmware version, e.g. ``"25.10.1 a1b2c3d4"``."""
        return (await self.get_system_info()).version

    # ── Backup events (max backup) ───────────────────────────────────

    async def get_backup_events(self) -> BackupEvents:
        """The manual backup event (max backup), if any, and the scheduled
        backup events. Read-only; signed connection only."""
        self._require_signed("reading the backup events")
        envelope = self._command_envelope()
        envelope.teg.get_backup_events_request.SetInParent()
        reply = self._reply(
            await self._send(envelope), "teg", "get_backup_events_response", "reading the backup events"
        )
        return BackupEvents.from_proto(reply)

    async def get_device_programs(self, device_ids: Optional[Sequence[str]] = None) -> DevicePrograms:
        """The load programs of the gateway's controllable devices (Backup
        Switch, smart breakers), active and inactive. ``device_ids`` limits the
        answer to those devices; None or empty asks for every device.
        Read-only; signed connection only.

        Raises ValueError for a bare string (pass a list), and NotSupportedError
        for firmware that doesn't implement the request."""
        if isinstance(device_ids, str):
            raise ValueError("device_ids must be a list of device ids, not a string")
        self._require_signed("reading the device programs")
        envelope = self._command_envelope()
        request = envelope.teg.get_controllable_device_programs_request
        request.SetInParent()
        request.device_ids.extend(device_ids or ())
        reply = self._reply(
            await self._send(envelope),
            "teg",
            "get_controllable_device_programs_response",
            "reading the device programs",
        )
        return DevicePrograms.from_proto(reply)

    async def cancel_max_backup(self) -> None:
        """Cancel the manual backup event. Signed connection only."""
        self._require_signed("cancelling max backup")
        envelope = self._command_envelope()
        envelope.teg.cancel_manual_backup_event_request.SetInParent()
        self._reply(await self._send(envelope), "teg", "cancel_manual_backup_event_response", "cancelling max backup")
        _LOGGER.info("Cancelled max backup")

    async def schedule_max_backup(self, duration_seconds: int = 7200) -> None:
        """Hold the battery full (max backup) from now for
        ``duration_seconds`` (at least 60). Any manual backup event is
        cancelled first: the gateway needs that before it accepts a new one.
        Signed connection only."""
        if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int):
            raise ValueError("duration_seconds must be an integer")
        duration = max(MIN_BACKUP_SECONDS, duration_seconds)
        self._require_signed("scheduling max backup")
        try:
            await self.cancel_max_backup()
        except GatewayRejectedError as err:
            # Nothing to cancel is fine; the schedule below reports real trouble.
            _LOGGER.debug("Cancelling before max backup failed: %s", err)
        envelope = self._command_envelope()
        info = envelope.teg.schedule_manual_backup_event_request.scheduling_info
        info.start_time.seconds = int(time.time())
        info.duration_seconds = duration
        info.priority = MAX_PRIORITY
        self._reply(await self._send(envelope), "teg", "schedule_manual_backup_event_response", "scheduling max backup")
        _LOGGER.info("Scheduled max backup for %d s", duration)

    # ── Island mode (off-grid) ───────────────────────────────────────

    async def _set_island_mode(self, mode: int, force: bool, what: str) -> IslandModeResult:
        self._require_signed(what)
        envelope = self._command_envelope()
        request = envelope.teg.setIslandModeRequest
        request.mode = mode
        request.force = force
        answer = await self._send(envelope)
        self._check_error(answer, what)
        result: Optional[int] = None
        if answer.WhichOneof("payload") == "teg" and answer.teg.WhichOneof("message") == "setIslandModeResponse":
            result = answer.teg.setIslandModeResponse.result
        if result != ISLAND_RESULT_OK:
            _LOGGER.warning("%s: the gateway answered result %s (1 is success)", what, result)
        return IslandModeResult(mode, force, result)

    async def go_off_grid(self) -> IslandModeResult:
        """Open the grid contactor: the site runs from the Powerwall alone
        (intentional islanding) until :meth:`reconnect_grid`. Signed
        connection only.

        Everything in the home runs from the battery: when it's empty, the
        power goes off. Check ``result.ok``: other results are undocumented."""
        _LOGGER.warning("Going off-grid")
        return await self._set_island_mode(ISLAND_MODE_OFF_GRID, True, "going off-grid")

    async def reconnect_grid(self) -> IslandModeResult:
        """Close the grid contactor after :meth:`go_off_grid`. Signed
        connection only."""
        _LOGGER.warning("Reconnecting to the grid")
        return await self._set_island_mode(ISLAND_MODE_RECONNECT, False, "reconnecting to the grid")

    async def request_black_start(self) -> None:
        """Ask the gateway to start the off-grid transition now (its
        black-start request). For a gateway that accepts :meth:`go_off_grid`
        and stays on the grid: send this after it, then check the grid
        status. Signed connection only. Firmware without the command raises
        NotSupportedError.

        Not tested on hardware by this library. The warning of
        :meth:`go_off_grid` applies: the home runs from the battery alone."""
        self._require_signed("requesting a black start")
        envelope = self._command_envelope()
        envelope.teg.triggerIslandingBlackStartRequest.SetInParent()
        # The answer's shape is unconfirmed: only an error answer is a failure.
        self._check_error(await self._send(envelope), "requesting a black start")
        _LOGGER.warning("Black start requested")

    # ── Battery dispatch ─────────────────────────────────────────────

    async def dispatch_battery_power(self, power_watts: Number, duration_seconds: int) -> None:
        """Run the battery at ``power_watts`` for ``duration_seconds`` (1 to
        86400): positive discharges, negative charges, zero holds. Signed
        connection only. Firmware without the command raises
        NotSupportedError.

        Use at your own risk: a dispatch overrides the backup reserve and grid
        export settings, and could void your warranty. The acknowledgement
        confirms the gateway accepted it, not the power the battery runs at."""
        validate_battery_dispatch(power_watts, duration_seconds)
        self._require_signed("battery dispatch")
        envelope = self._command_envelope()
        command = envelope.teg.dispatch_battery_power_request.real_power
        command.power_watts = float(power_watts)
        command.duration_seconds = duration_seconds
        self._reply(await self._send(envelope), "teg", "dispatch_battery_power_response", "battery dispatch")
        action = "discharge" if power_watts > 0 else "charge" if power_watts < 0 else "hold"
        _LOGGER.info(
            "Battery dispatch accepted: %s %g W for %d s. A dispatch overrides the backup reserve and grid "
            "export settings and could void your warranty.",
            action,
            abs(float(power_watts)),
            duration_seconds,
        )

    async def resume_battery_operation(self) -> None:
        """End a battery dispatch: the Powerwall goes back to its operating
        mode. Signed connection only."""
        self._require_signed("resuming battery operation")
        envelope = self._command_envelope()
        envelope.teg.dispatch_battery_power_request.resume_device_mode.SetInParent()
        self._reply(await self._send(envelope), "teg", "dispatch_battery_power_response", "resuming battery operation")
        _LOGGER.info("Battery operation resumed")

    # ── Battery inventory ────────────────────────────────────────────

    async def get_battery_inventory(self, components: Optional[Mapping[str, Any]] = None) -> BatteryInventory:
        """The site's Powerwalls and expansion packs, from config.json, with
        each one's slot in ``components``: component readings (ComponentsQuery
        payloads) keyed by the DIN of the Powerwall they came from. Without
        readings every unit is listed with ``slot`` None. Read-only; both
        connections. See :class:`~aiopytedapi.inventory.BatteryInventory`."""
        config = await self.get_config()
        din = self._din if self._din is not None else await self._connected()
        return BatteryInventory.from_payloads(config, gateway_din=din, components=components)

    # ── Network status ───────────────────────────────────────────────

    async def get_network_status(self) -> NetworkStatus:
        """Each network interface's state (Wi-Fi, Ethernet, cellular):
        enabled, active route, link / internet / Tesla connectivity and
        signal strength. Read-only.

        A Powerwall 3 answers on both connections. A Powerwall 2 answers only
        on the Gateway Wi-Fi connection: over the signed connection it raises
        MessageFaultError (``MESSAGEFAULT_ERROR_TIMEOUT``)."""
        envelope = self._read_envelope()
        envelope.common.get_networking_status_request.SetInParent()
        reply = self._reply(await self._send(envelope), "common", "get_networking_status_response", "network status")
        return NetworkStatus.from_proto(reply)

    async def get_internet_status(self) -> NetworkStatus:
        """Ask the gateway to test its internet connection now, and return
        each interface's result (link, internet, Tesla's servers). Read-only;
        both connections. Firmware without the check raises
        NotSupportedError."""
        envelope = self._read_envelope()
        envelope.common.check_internet_request.SetInParent()
        reply = self._reply(await self._send(envelope), "common", "check_internet_response", "the internet check")
        return NetworkStatus.from_internet_check(reply)

    async def scan_wifi_networks(
        self, max_seconds: Optional[int] = None, max_networks: Optional[int] = None
    ) -> List[WifiNetwork]:
        """The Wi-Fi networks the gateway sees, after a scan of up to
        ``max_seconds`` returning at most ``max_networks`` (the gateway's
        defaults when left out). Changes no setting. Not tested on hardware
        by this library."""
        for name, value in (("max_seconds", max_seconds), ("max_networks", max_networks)):
            if value is not None and (type(value) is not int or not 1 <= value <= 255):
                raise ValueError(f"{name} must be an integer from 1 to 255")
        envelope = self._read_envelope()
        request = envelope.common.wifi_scan_request
        request.SetInParent()
        if max_seconds is not None:
            request.max_scan_duration_s = max_seconds
        if max_networks is not None:
            request.maximum_total_aps = max_networks
        reply = self._reply(await self._send(envelope), "common", "wifi_scan_response", "the Wi-Fi scan")
        return [WifiNetwork.from_proto(network) for network in reply.wifi_networks]

    async def get_cellular_modem_info(self) -> CellularInfo:
        """The gateway's cellular modem identity. Read-only. A Powerwall 3
        on firmware 26.34.3 doesn't implement it (NotSupportedError)."""
        envelope = self._read_envelope()
        envelope.common.get_cellular_info_request.SetInParent()
        reply = self._reply(await self._send(envelope), "common", "get_cellular_info_response", "the cellular info")
        return CellularInfo.from_proto(reply)

    async def request_update_check(self) -> None:
        """Ask the gateway to look for a firmware update now. It never asks
        for a download: the gateway keeps installing updates on Tesla's
        schedule. The answer carries no data. Not tested on hardware by this
        library."""
        envelope = self._read_envelope()
        envelope.common.check_for_update_request.download_if_available = False
        envelope.common.check_for_update_request.SetInParent()
        self._reply(await self._send(envelope), "common", "check_for_update_response", "the update check")

    # ── Wall Connector ───────────────────────────────────────────────

    async def get_wall_connector_vitals(self, din: str) -> WallConnectorVitals:
        """The live readings of the Wall Connector ``din``, asked through
        the gateway. Read-only. Not tested on hardware by this library: only
        a connection that routes to other devices (the Gateway Wi-Fi) can
        send it, and the route to a Wall Connector is unconfirmed."""
        envelope = self._read_envelope()
        envelope.wc.get_vitals_request.SetInParent()
        reply = self._reply(
            await self._send(envelope, device=din), "wc", "get_vitals_response", "the Wall Connector vitals"
        )
        return WallConnectorVitals.from_proto(reply)

    async def get_wall_connector_lifetime_stats(self, din: str) -> WallConnectorLifetimeStats:
        """The lifetime counters of the Wall Connector ``din``. Read-only;
        the notes of :meth:`get_wall_connector_vitals` apply."""
        envelope = self._read_envelope()
        envelope.wc.get_lifetime_stats_request.SetInParent()
        reply = self._reply(
            await self._send(envelope, device=din),
            "wc",
            "get_lifetime_stats_response",
            "the Wall Connector lifetime statistics",
        )
        return WallConnectorLifetimeStats.from_proto(reply)

    # ── Site import / export limits ──────────────────────────────────

    async def get_site_limits(self) -> SiteLimits:
        """The site's import and export limits (kW). Read-only."""
        return SiteLimits.from_config(await self.get_config())

    async def set_import_limit(self, kilowatts: Optional[Number]) -> SiteLimits:
        """Set the most power the site may import from the grid (kW); None
        removes the limit. Signed connection only.

        An installer may have set this limit to meet the grid connection
        agreement: don't raise or remove it unless you're allowed to."""
        value = import_limit_value(kilowatts)
        self._require_signed("setting the import limit")
        _LOGGER.info("Setting the site import limit to %s kW", "none" if kilowatts is None else kilowatts)
        config = await self._update_config({f"site_info.{IMPORT_LIMIT_KEY}": value}, "setting the import limit")
        return SiteLimits.from_config(config)

    async def set_export_limit(self, kilowatts: Optional[Number]) -> SiteLimits:
        """Set the most power the site may export to the grid (kW); None
        removes the limit. Signed connection only.

        An installer may have set this limit to meet the grid connection
        agreement (a network export limit): don't raise or remove it unless
        you're allowed to."""
        value = export_limit_value(kilowatts)
        self._require_signed("setting the export limit")
        _LOGGER.info("Setting the site export limit to %s kW", "none" if kilowatts is None else kilowatts)
        config = await self._update_config({f"site_info.{EXPORT_LIMIT_KEY}": value}, "setting the export limit")
        return SiteLimits.from_config(config)

    # ── Battery calibration delay ────────────────────────────────────

    async def get_battery_calibration_delay_status(self) -> CalibrationDelayStatus:
        """How many calibration delays are left, and the time left on the
        current one. Read-only; signed connection only.

        A Powerwall 3 on firmware 26.34.3 raises NotSupportedError."""
        self._require_signed("the calibration delay status")
        envelope = self._command_envelope()
        envelope.teg.get_delay_battery_calibration_status_request.SetInParent()
        reply = self._reply(
            await self._send(envelope),
            "teg",
            "get_delay_battery_calibration_status_response",
            "the calibration delay status",
        )
        return CalibrationDelayStatus.from_proto(reply)

    async def delay_battery_calibration(self, delay_hours: int) -> None:
        """Postpone the gateway's next battery calibration by ``delay_hours``.
        The gateway allows a limited number of delays, and each accepted
        request may use one. Signed connection only.

        A calibration can't be started locally: this only postpones one. An
        acknowledgement is not proof the calibration moved."""
        validate_calibration_delay(delay_hours)
        self._require_signed("delaying the battery calibration")
        envelope = self._command_envelope()
        envelope.teg.delay_battery_calibration_request.delay_hours = delay_hours
        _LOGGER.info("Delaying the battery calibration by %d h", delay_hours)
        self._reply(
            await self._send(envelope), "teg", "delay_battery_calibration_response", "delaying the battery calibration"
        )

    # ── Authorized clients (registered keys) ─────────────────────────

    async def get_authorized_clients(self) -> AuthorizedClients:
        """The keys that may send the gateway signed commands (the Tesla app,
        vehicles, clients like this one) and each key's state. Read-only;
        both connections."""
        envelope = self._read_envelope()
        envelope.authorization.list_authorized_clients_request.SetInParent()
        reply = self._reply(
            await self._send(envelope),
            "authorization",
            "list_authorized_clients_response",
            "the authorized clients list",
        )
        return AuthorizedClients.from_proto(reply)

    @property
    def current_key(self) -> Optional[bytes]:
        """PKCS#1 DER of the key this client signs with (signed connection)."""
        return self.transport.public_key_der

    async def add_authorized_client(
        self, public_key: KeyInput | RsaKey, description: str = "aiopytedapi"
    ) -> AuthorizedClient:
        """Add an RSA public key as a customer app client. Signed connection
        only (the signing key must be VERIFIED).

        The new key starts in PENDING_VERIFICATION and times out unless it's
        verified within about 10 minutes. A key added this way is not vouched
        for by the signing key, and keys added locally have not been seen to
        verify: registering a key that verifies still needs Tesla's cloud."""
        key_der = rsa_public_key_der(public_key)
        self._require_signed("adding a key")
        envelope = self._command_envelope()
        request = envelope.authorization.add_authorized_client_request
        request.type = pb.AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP
        request.key_type = pb.AUTHORIZED_KEY_TYPE_RSA
        request.public_key = key_der
        request.description = description
        reply = self._reply(
            await self._send(envelope), "authorization", "add_authorized_client_response", "adding a key"
        )
        client = AuthorizedClient.from_proto(reply.client)
        _LOGGER.warning("Added key %s (%s)", client.fingerprint[:16], client.state)
        return client

    async def remove_authorized_client(self, public_key: KeyInput | RsaKey, *, allow_current_key: bool = False) -> None:
        """Remove a client's key. It can no longer send signed commands, and
        re-adding it needs registration and verification again. Signed
        connection only.

        ``public_key`` is the key as listed (DER bytes or the base64
        string), a PEM key, an RsaKey, or a fingerprint prefix of 8 or more
        hex characters that matches exactly one client. Removing the key this
        client signs with would lock it out, so it's refused unless
        ``allow_current_key``."""
        self._require_signed("removing a key")
        key = await self._resolve_key(public_key)
        if key == self.current_key and not allow_current_key:
            raise ValueError("refusing to remove the key this client signs with (pass allow_current_key=True)")
        envelope = self._command_envelope()
        envelope.authorization.remove_authorized_client_request.public_key = key
        self._reply(await self._send(envelope), "authorization", "remove_authorized_client_response", "removing a key")
        _LOGGER.warning("Removed key %s", fingerprint(key)[:16])

    # ── Remote Service Access ────────────────────────────────────────

    async def get_remote_service_access(self) -> Optional[RemoteServiceAccess]:
        """Whether Remote Service Access is open and until when, from the
        device controller; None when the gateway doesn't report it.
        Read-only; both connections."""
        return RemoteServiceAccess.from_device_controller(await self.get_device_controller())

    async def open_remote_service_access(
        self, duration_seconds: int = REMOTE_SERVICE_DEFAULT_SECONDS
    ) -> RemoteServiceAccess:
        """Open Remote Service Access for ``duration_seconds`` (60 to 30
        days), as the Tesla app's Settings > Manage Access does: the gateway
        then takes signed commands relayed by Tesla's cloud, which firmware
        27.2.0 needs for battery dispatch. Signed connection only.

        It also lets Tesla's support reach the gateway for that time, so keep
        the window short. An open window, also one opened in the Tesla app,
        then ends ``duration_seconds`` from now, which may be sooner than
        before: read :meth:`get_remote_service_access` first and leave an
        open window alone. Tried on a Powerwall 3 (firmware 26.42.2) over the
        local signed connection."""
        if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int):
            raise ValueError("duration_seconds must be an integer")
        if not REMOTE_SERVICE_MIN_SECONDS <= duration_seconds <= REMOTE_SERVICE_MAX_SECONDS:
            raise ValueError(
                f"duration_seconds must be from {REMOTE_SERVICE_MIN_SECONDS} to {REMOTE_SERVICE_MAX_SECONDS}"
            )
        access = await self._configure_remote_service(duration_seconds, "opening Remote Service Access")
        _LOGGER.warning(
            "Remote Service Access opened for %d s (until %s)",
            duration_seconds,
            access.expires.isoformat() if access.expires else "unknown",
        )
        return access

    async def close_remote_service_access(self) -> RemoteServiceAccess:
        """Close Remote Service Access now (a window of 0 seconds), also a
        window opened in the Tesla app. Signed connection only. Tried on a
        Powerwall 3 (firmware 26.42.2) over the local signed connection."""
        access = await self._configure_remote_service(0, "closing Remote Service Access")
        _LOGGER.warning("Remote Service Access closed")
        return access

    async def _configure_remote_service(self, duration_seconds: int, what: str) -> RemoteServiceAccess:
        self._require_signed(what)
        envelope = self._command_envelope()
        envelope.authorization.configure_remote_service_request.duration_seconds = duration_seconds
        reply = self._reply(await self._send(envelope), "authorization", "configure_remote_service_response", what)
        return RemoteServiceAccess.from_proto(reply)

    async def _resolve_key(self, public_key: KeyInput | RsaKey) -> bytes:
        if isinstance(public_key, str) and _FINGERPRINT_PREFIX.fullmatch(public_key.strip()):
            matches = (await self.get_authorized_clients()).find(public_key)
            if len(matches) != 1:
                raise ValueError(f"the fingerprint prefix matches {len(matches)} clients (need exactly 1)")
            return matches[0].public_key
        return public_key_bytes(public_key)


__all__ = [
    "NOT_IMPLEMENTED",
    "REMOTE_SERVICE_DEFAULT_SECONDS",
    "REMOTE_SERVICE_MAX_SECONDS",
    "REMOTE_SERVICE_MIN_SECONDS",
    "TedapiClient",
]

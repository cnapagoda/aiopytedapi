"""An async Powerwall client with pypowerwall's ``Powerwall`` interface.

:class:`Powerwall` puts the pieces of this package together the way
pypowerwall's local TEDAPI modes do: the gateway's data read over TEDAPI and
mapped to the classic ``/api/*`` answers, the settings in config.json, the
signed commands, the Powerwall 3 vitals of every Powerwall on the site, the
customer login's classic API for the lifetime energy counters, and the
failover from the home network to the gateway's Wi-Fi. Method names,
arguments and results follow pypowerwall's, so code written against
pypowerwall's ``Powerwall`` moves over with an ``await`` per call.

Two connections, as pypowerwall's ``tedapi_mode``:

``"v1r"``
    The signed connection (``key``), with the customer password
    (``password``, or the last 5 characters of ``gw_pwd``), or with
    ``din`` and ``customer_login=False`` without any login. It reads and
    changes settings. With ``gw_pwd`` and ``wifi_host``, follower Powerwall 3s
    are read over the Gateway Wi-Fi; with ``wifi_v1r_fallback`` too, the
    signed connection fails over to ``wifi_host`` when the home network
    address stops answering.
``"full"``
    The Gateway Wi-Fi connection with the gateway's Wi-Fi password
    (``gw_pwd``). Read-only.

Unlike pypowerwall, a failed read raises a :class:`~aiopytedapi.TedapiError`
instead of returning None, and so does a command the connection can't send.
The exceptions are the extras pypowerwall also treats as optional: the
classic API's counters, the firmware details and each follower Powerwall,
which leave their part out when they can't be read.

Ported from pypowerwall v0.25.0 (https://github.com/jasonacox/pypowerwall,
MIT License, Copyright (c) 2021 Jason A. Cox): ``Powerwall``
(``pypowerwall/__init__.py``), ``PyPowerwallTEDAPI``
(``pypowerwall/tedapi/pypowerwall_tedapi.py``) and the caching, cooldown,
follower and classic API logic of ``TEDAPI``
(``pypowerwall/tedapi/__init__.py``).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import inspect
import logging
import time
from typing import (
    Any,
    AsyncContextManager,
    AsyncIterator,
    Awaitable,
    Callable,
    Dict,
    List,
    Optional,
    Sequence,
    Tuple,
    TypeVar,
    Union,
    cast,
)

import aiohttp

from . import config_updates, models, readings
from .client import REMOTE_SERVICE_DEFAULT_SECONDS, TedapiClient
from .diagnostics import redact
from .events import SiteWatcher
from .exceptions import GatewayBusyError, TedapiError
from .failover import FailoverTransport, backoff
from .keys import RsaKey
from .local_api import (
    _lookup,
    api_operation,
    api_site_info,
    api_site_info_site_name,
    api_status,
    api_system_status,
    api_system_status_grid_status,
    api_system_status_soe,
    meters_aggregates,
)
from .local_api_stubs import STUB_ENDPOINTS, stub_endpoint
from .meters import aggregate_neurio_data, derive_meter_config, has_remote_meter, remote_meter_readings
from .models import ConfigChange, RemoteServiceAccess, SettingsCapture
from .native import NativeApi
from .recording import (
    CHANNEL_FOLLOWER,
    CHANNEL_MAIN,
    CHANNEL_NATIVE,
    CHANNEL_NATIVE_WIFI,
    KIND_DIN,
    Exchange,
    Recording,
    RecordingNativeApi,
    RecordingTransport,
    ReplayNativeApi,
    ReplayTransport,
)
from .snapshot import Capabilities, SiteSnapshot
from .transport import DEFAULT_TIMEOUT, WIFI_HOST, SignedTransport, Transport, WifiTransport
from .vitals import build_blocks, build_pw3_vitals, build_vitals, escan_bus_missing, gateway_uptime

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - only in an unbuilt checkout
    __version__ = "0.0.0"

_LOGGER = logging.getLogger(__name__)

T = TypeVar("T")

MODE_V1R = "v1r"
MODE_FULL = "full"

#: Seconds reads pause after the gateway answers 429 or 503 (pypowerwall's
#: rate-limit cooldown). Cached answers are served meanwhile.
BUSY_COOLDOWN = 300.0
#: Seconds before asking again for a classic API endpoint that failed.
NATIVE_RETRY = 300.0

_POWERWALL3 = "Powerwall3"


def _valid_native_status(data: Dict[str, Any]) -> bool:
    return all(isinstance(data.get(key), str) and data.get(key) for key in ("start_time", "up_time_seconds"))


def _valid_native_aggregates(data: Dict[str, Any]) -> bool:
    return all(isinstance(data.get(section), dict) for section in ("site", "battery", "load", "solar"))


# When a ``force=True`` call began: every answer it needs is fetched once,
# however many of the readings it builds on ask for it.
_FORCED_SINCE: contextvars.ContextVar[Optional[float]] = contextvars.ContextVar(
    "aiopytedapi_forced_since", default=None
)

_Method = TypeVar("_Method", bound=Callable[..., Awaitable[Any]])


def _one_fetch_per_call(method: _Method) -> _Method:
    """Mark where a ``force=True`` call begins (see ``Powerwall._cached``)."""
    position = list(inspect.signature(method).parameters).index("force") - 1

    @functools.wraps(method)
    async def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        forced = kwargs.get("force", args[position] if len(args) > position else False)
        if not forced or _FORCED_SINCE.get() is not None:
            return await method(self, *args, **kwargs)
        token = _FORCED_SINCE.set(time.monotonic())
        try:
            return await method(self, *args, **kwargs)
        finally:
            _FORCED_SINCE.reset(token)

    return cast(_Method, wrapper)


class Powerwall:
    """One Tesla Energy Gateway, read and controlled locally, with
    pypowerwall's ``Powerwall`` methods.

    ``session`` is an :class:`aiohttp.ClientSession` the caller owns.
    ``cache_seconds`` is how long a gateway answer is reused (pypowerwall's
    ``pwcacheexpire``).

    ``customer_login=False`` never logs in as the customer, on the home
    network or on the Wi-Fi failover address. With ``key`` it needs ``din``
    (the gateway's DIN). ``gw_pwd`` then only reads follower Powerwall 3s
    over the Gateway Wi-Fi. The classic API is off:
    :meth:`get_native_status` and :meth:`get_native_meters_aggregates`
    return None, and ``energy_exported`` / ``energy_imported`` in
    ``/api/meters/aggregates`` are None. A gateway that wants the login
    raises :class:`~aiopytedapi.CustomerLoginRequiredError`."""

    tedapi_mode: str
    _follower_transport: Optional[Transport]
    _native: Optional[NativeApi]
    _native_wifi: Optional[NativeApi]
    _cache: Dict[str, Tuple[float, Any]]
    _locks: Dict[str, asyncio.Lock]
    _native_retry: Dict[str, float]
    _uptime: Optional[Dict[str, Any]]
    _git_hash: Optional[str]
    _recording: Optional[Recording]

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = WIFI_HOST,
        *,
        gw_pwd: str = "",
        key: Optional[RsaKey] = None,
        password: str = "",
        wifi_host: str = "",
        wifi_v1r_fallback: bool = False,
        din: str = "",
        customer_login: bool = True,
        cache_seconds: float = 5.0,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self._setup(host, cache_seconds, customer_login)
        if not customer_login and password:
            raise ValueError("customer_login=False and a customer password can't be combined")
        transport: Transport
        if key is not None:
            # Without the login nothing stands in for the customer password:
            # gw_pwd then only reads follower Powerwalls over the Wi-Fi.
            customer = (password or gw_pwd[-5:]) if customer_login else None
            if customer_login and not customer:
                raise ValueError(
                    "the signed connection needs the customer password or the gateway Wi-Fi password"
                    " (or din= with customer_login=False)"
                )
            if not customer_login and not din:
                raise ValueError("the signed connection without the customer login needs the gateway's DIN")
            self.tedapi_mode = MODE_V1R
            transport = SignedTransport(session, host, key, password=customer, timeout=timeout)
            if customer:
                self._native = NativeApi(session, host, customer, timeout=timeout)
            if wifi_v1r_fallback and wifi_host and wifi_host != host:
                fallback = SignedTransport(session, wifi_host, key, password=customer, timeout=timeout)
                transport = FailoverTransport(transport, fallback, din=din or None)
                if customer:
                    self._native_wifi = NativeApi(session, wifi_host, customer, timeout=timeout)
            if gw_pwd and wifi_host:
                self._follower_transport = WifiTransport(session, gw_pwd, host=wifi_host, timeout=timeout)
        elif gw_pwd:
            self.tedapi_mode = MODE_FULL
            transport = WifiTransport(session, gw_pwd, host=host, timeout=timeout)
            if customer_login and len(gw_pwd) >= 5:
                self._native = NativeApi(session, host, gw_pwd[-5:], timeout=timeout)
        else:
            raise ValueError("a key (signed connection) or the gateway Wi-Fi password is needed")
        self.client = TedapiClient(transport, din=din or None)

    def _setup(self, host: str, cache_seconds: float, customer_login: bool) -> None:
        """The state every Powerwall starts with, whether it talks to a
        gateway or replays a recording."""
        self.host = host
        self.cache_seconds = cache_seconds
        self.customer_login = customer_login
        self._follower_transport = None
        self._native_wifi = None
        self._native = None
        self._cache = {}
        self._locks = {}
        self._cooldown_until = 0.0
        self._native_retry = {}
        self._follower_failures = 0
        self._follower_retry_at = 0.0
        self._uptime = None
        self._git_hash = None
        self._recording = None

    @classmethod
    def from_transport(
        cls,
        transport: Transport,
        *,
        din: Optional[str] = None,
        cache_seconds: float = 5.0,
        tedapi_mode: str = MODE_V1R,
    ) -> Powerwall:
        """A Powerwall over a transport you built: a
        :class:`~aiopytedapi.cloud.CloudRelayTransport`, say, which has no
        gateway address and no session of its own. ``din`` is the gateway's
        (the client asks the gateway otherwise); ``tedapi_mode`` names the
        connection (``"v1r"`` for a signed one). No customer login and no
        follower connection: the classic API is off, as with
        ``customer_login=False``. Whether writes get through is the
        transport's business (the cloud relay refuses them by default)."""
        pw = cls.__new__(cls)
        host = getattr(transport, "host", None)
        pw._setup(host if isinstance(host, str) and host else WIFI_HOST, cache_seconds, False)
        pw.tedapi_mode = tedapi_mode
        pw.client = TedapiClient(transport, din=din or None)
        return pw

    @classmethod
    def replay(cls, recording: Recording, *, cache_seconds: float = 5.0) -> Powerwall:
        """A Powerwall that answers from ``recording`` (see
        :mod:`aiopytedapi.recording`): no session, no network. It has the
        connections the recording has channels for, and the recording's
        ``tedapi_mode``; ``customer_login`` is true when the recording holds
        classic API exchanges. Writes replay their recorded answers and change
        nothing."""
        channels = {exchange.channel for exchange in recording.exchanges}
        pw = cls.from_transport(
            ReplayTransport(recording, CHANNEL_MAIN),
            cache_seconds=cache_seconds,
            tedapi_mode=recording.mode or MODE_FULL,
        )
        pw.customer_login = CHANNEL_NATIVE in channels or CHANNEL_NATIVE_WIFI in channels
        if CHANNEL_FOLLOWER in channels:
            pw._follower_transport = ReplayTransport(recording, CHANNEL_FOLLOWER)
        if CHANNEL_NATIVE in channels:
            pw._native = ReplayNativeApi(recording, CHANNEL_NATIVE)
        if CHANNEL_NATIVE_WIFI in channels:
            pw._native_wifi = ReplayNativeApi(recording, CHANNEL_NATIVE_WIFI)
        return pw

    def record(self) -> AsyncContextManager[Recording]:
        """Record the gateway's answers while the block runs. The block's reads
        go to the gateway (the cache is cleared first); the answers of the main
        and follower transports and of the classic API are appended to the
        yielded :class:`~aiopytedapi.Recording`, which is **not masked**: call
        ``masked_copy()`` and read the result before sending it anywhere. The
        original connections are put back when the block ends, also after an
        error. Raises RuntimeError when already recording."""
        return self._recording_block()

    @contextlib.asynccontextmanager
    async def _recording_block(self) -> AsyncIterator[Recording]:
        if self._recording is not None:
            raise RuntimeError("already recording")
        recording = Recording(mode=self.tedapi_mode, library_version=__version__)
        client = self.client
        originals = (client.transport, self._follower_transport, self._native, self._native_wifi)
        if client.din:
            # Known already (given, or fetched before): no request will ask for it.
            recording.exchanges.append(Exchange(KIND_DIN, CHANNEL_MAIN, response=client.din))
        self._recording = recording
        self._invalidate()
        self._native_retry.clear()
        client.transport = RecordingTransport(originals[0], recording, CHANNEL_MAIN)
        if originals[1] is not None:
            self._follower_transport = RecordingTransport(originals[1], recording, CHANNEL_FOLLOWER)
        if originals[2] is not None:
            self._native = RecordingNativeApi(originals[2], recording, CHANNEL_NATIVE)
        if originals[3] is not None:
            self._native_wifi = RecordingNativeApi(originals[3], recording, CHANNEL_NATIVE_WIFI)
        try:
            yield recording
        finally:
            client.transport, self._follower_transport, self._native, self._native_wifi = originals
            self._recording = None

    # ── Connection ──────────────────────────────────────────────────

    async def connect(self) -> str:
        """Fetch the gateway's DIN and return it. Without the customer login
        on the signed connection, the ``din`` that was given is returned and
        nothing is sent: the first read shows whether the gateway answers."""
        if not self.customer_login and self.tedapi_mode == MODE_V1R and self.client.din:
            return self.client.din
        return await self.client.connect()

    @property
    def lan_failed(self) -> bool:
        """True while the signed connection has failed over to the Wi-Fi."""
        transport = self._failover()
        return transport is not None and transport.lan_failed

    def _failover(self) -> Optional[FailoverTransport]:
        """The connection's failover transport, if it has one (also while
        recording)."""
        transport = self.client.transport
        if isinstance(transport, RecordingTransport):
            transport = transport.inner
        return transport if isinstance(transport, FailoverTransport) else None

    def _invalidate(self, *keys: str) -> None:
        for key in keys or tuple(self._cache):
            self._cache.pop(key, None)

    async def _leader(self) -> str:
        return self.client.din or await self.client.connect()

    # ── Caching ─────────────────────────────────────────────────────

    def _fresh(self, key: str) -> Optional[Tuple[float, Any]]:
        entry = self._cache.get(key)
        if entry is not None and time.monotonic() - entry[0] < self.cache_seconds:
            return entry
        return None

    def _fetched_in_this_call(self, key: str) -> Optional[Tuple[float, Any]]:
        """The answer the running ``force=True`` call already fetched."""
        since = _FORCED_SINCE.get()
        entry = self._cache.get(key)
        if since is not None and entry is not None and entry[0] >= since:
            return entry
        return None

    async def _cached(self, key: str, fetch: Callable[[], Awaitable[T]], force: bool = False) -> T:
        """``fetch()``'s answer, reused for ``cache_seconds``. Concurrent
        reads of one key share one request. While the gateway asks to slow
        down, the last answer is served (or GatewayBusyError raised)."""
        if not force and (entry := self._fresh(key)) is not None:
            return entry[1]  # type: ignore[no-any-return]
        if force and (current := self._fetched_in_this_call(key)) is not None:
            return current[1]  # type: ignore[no-any-return]
        if self._cooldown_until > time.monotonic():
            if key in self._cache:
                return self._cache[key][1]  # type: ignore[no-any-return]
            raise GatewayBusyError("the gateway asked to slow down: waiting before asking again")
        async with self._locks.setdefault(key, asyncio.Lock()):
            if not force and (entry := self._fresh(key)) is not None:
                return entry[1]  # type: ignore[no-any-return]
            if force and (current := self._fetched_in_this_call(key)) is not None:
                return current[1]  # type: ignore[no-any-return]
            try:
                value = await fetch()
            except GatewayBusyError:
                self._cooldown_until = time.monotonic() + BUSY_COOLDOWN
                raise
            self._cache[key] = (time.monotonic(), value)
            return value

    # ── Gateway data ────────────────────────────────────────────────

    @_one_fetch_per_call
    async def get_config(self, force: bool = False) -> Dict[str, Any]:
        """config.json. It holds the site's settings and identifiers: don't
        log or publish it."""
        return await self._cached("config", self.client.get_config, force)

    @_one_fetch_per_call
    async def get_status(self, force: bool = False) -> Dict[str, Any]:
        """The gateway status (the DeviceController basic query)."""
        return await self._cached("status", self.client.get_status, force)

    @_one_fetch_per_call
    async def get_device_controller(self, force: bool = False) -> Dict[str, Any]:
        """The status plus components and remote meters (the DeviceController
        full query)."""
        return await self._cached("device_controller", self.client.get_device_controller, force)

    @_one_fetch_per_call
    async def get_firmware(self, force: bool = False) -> Optional[Dict[str, Any]]:
        """The firmware details in pypowerwall's
        ``get_firmware_version(details=True)`` shape, or None when the gateway
        doesn't answer the system info request."""

        async def fetch() -> Optional[Dict[str, Any]]:
            try:
                return (await self.client.get_system_info()).to_dict()
            except GatewayBusyError:
                raise
            except TedapiError as err:
                _LOGGER.debug("Firmware details unavailable: %s", err)
                return None

        return await self._cached("firmware", fetch, force)

    @_one_fetch_per_call
    async def is_powerwall3(self, force: bool = False) -> bool:
        """Whether config.json lists a Powerwall 3."""
        blocks = (await self.get_config(force)).get("battery_blocks") or []
        return any(_POWERWALL3 in str(block.get("type", "")) for block in blocks if isinstance(block, dict))

    async def _follower_components(self, din: str, leader: str) -> Optional[Dict[str, Any]]:
        """A follower Powerwall 3's components over the Gateway Wi-Fi, with
        pypowerwall's backoff after a failure (60 s doubling, up to 128 min)."""
        if self._follower_transport is None or time.monotonic() < self._follower_retry_at:
            return None
        try:
            answer = await TedapiClient(self._follower_transport, din=leader).get_components(din)
        except TedapiError as err:
            self._follower_failures += 1
            wait = backoff(self._follower_failures)
            self._follower_retry_at = time.monotonic() + wait
            _LOGGER.debug("Follower Powerwall unreachable over the Wi-Fi (retry in %.0f s): %s", wait, err)
            return None
        self._follower_failures = 0
        return answer

    @_one_fetch_per_call
    async def get_pw3_vitals(self, force: bool = False) -> Optional[Dict[str, Dict[str, Any]]]:
        """The Powerwall 3 vitals blocks of every Powerwall 3 the gateway
        reaches (see :func:`~aiopytedapi.vitals.build_pw3_vitals`), or None
        without a Powerwall 3. A Powerwall that can't be read is left out."""

        async def fetch() -> Optional[Dict[str, Dict[str, Any]]]:
            config = await self.get_config(force)
            blocks = [block for block in config.get("battery_blocks") or [] if isinstance(block, dict)]
            leader = await self._leader()
            single = len(blocks) == 1
            components: Dict[str, Any] = {}
            for block in blocks:
                din = block.get("vin")
                if not isinstance(din, str) or _POWERWALL3 not in str(block.get("type", "")):
                    continue
                answer: Optional[Dict[str, Any]]
                try:
                    if single:
                        answer = await self.client.get_components()
                    elif din != leader and self.tedapi_mode == MODE_V1R:
                        answer = await self._follower_components(din, leader)
                    else:
                        answer = await self.client.get_components(din)
                except GatewayBusyError:
                    raise
                except TedapiError as err:
                    _LOGGER.debug("Powerwall 3 components unavailable, skipping one Powerwall: %s", err)
                    continue
                if answer is not None:
                    components[din] = answer
            return build_pw3_vitals(config, components) if components else None

        if not await self.is_powerwall3(force):
            return None
        return await self._cached("pw3_vitals", fetch, force)

    async def _native_get(
        self, key: str, path: str, valid: Callable[[Dict[str, Any]], bool], force: bool
    ) -> Optional[Dict[str, Any]]:
        """A classic API endpoint with the customer login, cached; after a
        failure, the last good answer for :data:`NATIVE_RETRY` seconds."""
        if self._native is None:
            return None
        entry = self._fetched_in_this_call(key) if force else self._fresh(key)
        if entry is not None:
            return entry[1]  # type: ignore[no-any-return]
        last = self._cache.get(key, (0.0, None))[1]
        if self._native_retry.get(key, 0.0) > time.monotonic():
            # force asks for fresh data, not for an endpoint that just failed
            return last  # type: ignore[no-any-return]
        async with self._locks.setdefault(key, asyncio.Lock()):
            if not force and (entry := self._fresh(key)) is not None:
                return entry[1]  # type: ignore[no-any-return]
            api = self._native_wifi if self.lan_failed and self._native_wifi is not None else self._native
            try:
                data: Any = await api.get(path)
            except TedapiError as err:
                _LOGGER.debug("Classic API %s unavailable: %s", path, err)
                data = None
            if isinstance(data, dict) and valid(data):
                self._cache[key] = (time.monotonic(), data)
                return data
            self._native_retry[key] = time.monotonic() + NATIVE_RETRY
            return last  # type: ignore[no-any-return]

    @_one_fetch_per_call
    async def get_native_status(self, force: bool = False) -> Optional[Dict[str, Any]]:
        """The gateway's own ``/api/status`` (customer login), when it has
        ``start_time`` and ``up_time_seconds``; else None."""
        return await self._native_get("native_status", "/api/status", _valid_native_status, force)

    @_one_fetch_per_call
    async def get_native_meters_aggregates(self, force: bool = False) -> Optional[Dict[str, Any]]:
        """The gateway's own ``/api/meters/aggregates`` (customer login), with
        the lifetime energy counters; else None."""
        return await self._native_get(
            "native_meters_aggregates", "/api/meters/aggregates", _valid_native_aggregates, force
        )

    # ── The classic /api answers ────────────────────────────────────

    @_one_fetch_per_call
    async def vitals(self, force: bool = False) -> Optional[Dict[str, Any]]:
        """The device vitals (pypowerwall's ``vitals()``)."""
        device_controller = await self.get_device_controller(force)
        config = await self.get_config(force)
        pw3_vitals = await self.get_pw3_vitals(force)
        return build_vitals(device_controller, config, pw3_vitals=pw3_vitals, host=self.host)

    async def _meters_aggregates(self, force: bool) -> Optional[Dict[str, Any]]:
        config = await self.get_config(force)
        status = await self.get_status(force)
        remote = (
            remote_meter_readings(config, await self.get_device_controller(force)) if has_remote_meter(config) else {}
        )
        neurio = None
        if (status.get("neurio") or {}).get("readings"):
            neurio = aggregate_neurio_data(config, status, derive_meter_config(config))[1]
        return meters_aggregates(
            status,
            config,
            remote_meters=remote,
            neurio_meters=neurio,
            pw3_vitals=await self.get_pw3_vitals(force),
            native_aggregates=await self.get_native_meters_aggregates(force),
            energy_counters=self.customer_login,
        )

    async def _api_status(self, force: bool) -> Optional[Dict[str, Any]]:
        config = await self.get_config(force)
        firmware = await self.get_firmware(force)
        uptime = gateway_uptime(await self.get_device_controller(force), self._uptime)
        if uptime is not None:
            self._uptime = uptime
        native = await self.get_native_status(force) if uptime is None else None
        data = api_status(config, firmware, uptime=uptime, native_status=native, previous_git_hash=self._git_hash)
        if data is not None:
            self._git_hash = data.get("git_hash")
        return data

    async def _api_system_status(self, force: bool) -> Optional[Dict[str, Any]]:
        status = await self.get_status(force)
        config = await self.get_config(force)
        device_controller = await self.get_device_controller(force)
        blocks = build_blocks(await self.vitals(force), config)
        return api_system_status(status, config, blocks=blocks, device_controller=device_controller)

    async def _grid_controller(self, status: Any, force: bool) -> Optional[Dict[str, Any]]:
        """The device controller answer when the grid status needs it: only
        when ``status`` has no ``esCan.bus`` (firmware 27.2.0), so other
        firmware is spared the larger query."""
        return await self.get_device_controller(force) if escan_bus_missing(status) else None

    async def _api_grid_status(self, force: bool) -> Optional[Dict[str, Any]]:
        status = await self.get_status(force)
        return api_system_status_grid_status(status, await self._grid_controller(status, force))

    def _from_status(self, build: Callable[[Any], Any]) -> Callable[[bool], Awaitable[Any]]:
        async def answer(force: bool) -> Any:
            return build(await self.get_status(force))

        return answer

    def _from_config(self, build: Callable[[Any], Any]) -> Callable[[bool], Awaitable[Any]]:
        async def answer(force: bool) -> Any:
            return build(await self.get_config(force))

        return answer

    @_one_fetch_per_call
    async def poll(self, api: str = "/api/site_info/site_name", force: bool = False) -> Any:
        """The answer the gateway's classic ``api`` path would give, built from
        TEDAPI data as pypowerwall's TEDAPI mode builds it. Paths TEDAPI has no
        data for get pypowerwall's placeholders, and an unknown path
        ``{"ERROR": "Unknown API: <path>"}``."""
        builders: Dict[str, Callable[[bool], Awaitable[Any]]] = {
            "/api/meters/aggregates": self._meters_aggregates,
            "/api/status": self._api_status,
            "/api/system_status": self._api_system_status,
            "/api/system_status/soe": self._from_status(api_system_status_soe),
            "/api/system_status/grid_status": self._api_grid_status,
            "/api/operation": self._from_config(api_operation),
            "/api/site_info": self._from_config(api_site_info),
            "/api/site_info/site_name": self._from_config(api_site_info_site_name),
            "/vitals": self.vitals,
        }
        if api in builders:
            return await builders[api](force)
        if api not in STUB_ENDPOINTS:
            _LOGGER.debug("Unknown API: %s", api)
        return stub_endpoint(api)

    # ── Readings ────────────────────────────────────────────────────

    @_one_fetch_per_call
    async def status(self, param: Optional[str] = None, force: bool = False) -> Any:
        """``/api/status``, or its ``param`` value (None when absent)."""
        payload = await self._api_status(force)
        if param is None or payload is None:
            return payload
        return payload.get(param)

    @_one_fetch_per_call
    async def din(self, force: bool = False) -> Optional[str]:
        """The gateway's DIN, from config.json (pypowerwall's ``din()``)."""
        return await self.status("din", force)  # type: ignore[no-any-return]

    @_one_fetch_per_call
    async def version(self, int_value: bool = False, force: bool = False) -> Union[int, str, None]:
        """The firmware version, as text or (``int_value``) a number."""
        return readings.version(await self._api_status(force), int_value)

    @_one_fetch_per_call
    async def uptime(self, force: bool = False) -> Any:
        """The gateway's uptime (``up_time_seconds``)."""
        return readings.uptime(await self._api_status(force))

    @_one_fetch_per_call
    async def level(self, scale: bool = False, force: bool = False) -> Optional[float]:
        """The battery level in %; on the Tesla app's scale with ``scale``."""
        return readings.battery_level(await self.get_status(force), scale)

    @_one_fetch_per_call
    async def power(self, force: bool = False) -> Dict[str, Any]:
        """``{"site", "solar", "battery", "load"}`` power in W."""
        return readings.power(await self._meters_aggregates(force))

    @_one_fetch_per_call
    async def grid_status(self, output_type: str = "string", force: bool = False) -> Optional[Union[str, int]]:
        """The grid status: ``"UP"``, ``"DOWN"`` or ``"SYNCING"`` (or see
        :func:`aiopytedapi.readings.grid_status` for ``output_type``)."""
        status = await self.get_status(force)
        return readings.grid_status(status, output_type, device_controller=await self._grid_controller(status, force))

    @_one_fetch_per_call
    async def system_status(self, force: bool = False) -> Optional[Dict[str, Any]]:
        """``/api/system_status``."""
        return await self._api_system_status(force)

    @_one_fetch_per_call
    async def alerts(self, alertsonly: bool = True, force: bool = False) -> List[Union[str, Dict[str, str]]]:
        """The active alerts, from the vitals and the grid status."""
        vitals = await self.vitals(force)
        status = await self.get_status(force)
        return readings.alerts(
            vitals,
            status,
            solar_powerwall={},
            alertsonly=alertsonly,
            device_controller=await self._grid_controller(status, force),
        )

    @_one_fetch_per_call
    async def get_time_remaining(self, force: bool = False) -> Optional[float]:
        """Backup time left in hours at the current home load."""
        return readings.time_remaining(await self.get_status(force))

    # ── The site at a glance ────────────────────────────────────────

    @_one_fetch_per_call
    async def snapshot(self, alerts: bool = True, force: bool = False) -> SiteSnapshot:
        """One typed reading of the site: power flows, battery charge, grid
        state, settings, alerts and firmware version (see
        :class:`~aiopytedapi.SiteSnapshot` for units and signs). Without
        ``alerts`` the vitals aren't read, which spares the gateway its
        largest query on most sites."""
        status = await self.get_status(force)
        config = await self.get_config(force)
        aggregates = await self._meters_aggregates(force)
        return SiteSnapshot.from_payloads(
            status,
            config,
            aggregates,
            alerts=await self.alerts(force=force) if alerts else None,
            firmware=_lookup(await self.get_firmware(force), ("system", "version", "text")),
            native_aggregates=await self.get_native_meters_aggregates(force),
            device_controller=await self._grid_controller(status, force),
        )

    def watch(self, *, interval: float = 10.0, alerts: bool = True) -> SiteWatcher:
        """A :class:`~aiopytedapi.SiteWatcher` that polls this Powerwall
        every ``interval`` seconds and reports what changed. ``interval`` must
        be at least ``cache_seconds`` (ValueError otherwise)."""
        return SiteWatcher(self, interval=interval, alerts=alerts)

    @_one_fetch_per_call
    async def capabilities(self, force: bool = False) -> Capabilities:
        """What this connection to this site can do (see
        :class:`~aiopytedapi.Capabilities`). Nothing is sent to the gateway
        to try a feature: config.json and the lifetime counters are read."""
        signed = self.tedapi_mode == MODE_V1R
        return Capabilities.build(
            await self.get_config(force),
            signed=signed,
            follower_readings=not signed or self._follower_transport is not None,
            lifetime_counters=await self.get_native_meters_aggregates(force) is not None,
            wifi_failover=self._failover() is not None,
        )

    async def diagnostics(self) -> Dict[str, Any]:
        """The site's data for a support request, with serial numbers, DINs,
        the site name and other identifying values masked (see
        :func:`aiopytedapi.diagnostics.redact`). A part that can't be read is
        listed under ``errors`` instead. Read it before publishing it."""
        report: Dict[str, Any] = {"library": __version__, "connection": self.tedapi_mode, "lan_failed": self.lan_failed}
        errors: Dict[str, str] = {}

        async def snapshot() -> Dict[str, Any]:
            return (await self.snapshot()).to_dict()

        async def capabilities() -> Dict[str, Any]:
            return (await self.capabilities()).to_dict()

        parts: Dict[str, Callable[[], Awaitable[Any]]] = {
            "capabilities": capabilities,
            "snapshot": snapshot,
            "firmware": self.get_firmware,
            "config": self.get_config,
            "status": self.get_status,
        }
        for name, read in parts.items():
            try:
                report[name] = await read()
            except TedapiError as err:
                errors[name] = f"{type(err).__name__}: {err}"
        report["errors"] = errors
        secrets = [self.client.din] if self.client.din else []
        return redact(report, secrets=secrets)  # type: ignore[no-any-return]

    # ── Settings ────────────────────────────────────────────────────

    @_one_fetch_per_call
    async def get_reserve(self, scale: bool = True, force: bool = False) -> Optional[float]:
        """The backup reserve in % (the Tesla app's scale by default)."""
        return readings.get_reserve(await self.get_config(force), scale)

    @_one_fetch_per_call
    async def get_mode(self, force: bool = False) -> Optional[str]:
        """The operation mode (``self_consumption``, ``autonomous``, ``backup``)."""
        return readings.get_mode(await self.get_config(force))

    @_one_fetch_per_call
    async def get_grid_charging(self, force: bool = False) -> Optional[bool]:
        """Whether the battery may charge from the grid."""
        return readings.get_grid_charging(await self.get_config(force))

    @_one_fetch_per_call
    async def get_grid_export(self, force: bool = False) -> Optional[str]:
        """The grid export rule (``battery_ok``, ``pv_only``, ``never``)."""
        return readings.get_grid_export(await self.get_config(force))

    @_one_fetch_per_call
    async def get_tou_strategy(self, force: bool = False) -> Optional[str]:
        """The time-of-use strategy (``economic`` is the one value seen in use)."""
        return readings.get_tou_strategy(await self.get_config(force))

    @_one_fetch_per_call
    async def get_solar_curtailment(self, force: bool = False) -> Optional[bool]:
        """Whether solar curtailment while on grid is on (False when the
        gateway has no such key; None when the config has no ``site_info``)."""
        return readings.get_solar_curtailment(await self.get_config(force))

    async def write_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Change config.json values (dotted paths) and return the config as
        written. Signed connection only; see
        :meth:`TedapiClient.update_config <aiopytedapi.TedapiClient.update_config>`."""
        try:
            return await self.client.update_config(updates)
        finally:
            self._invalidate("config")

    async def preview_config(self, updates: Dict[str, Any]) -> ConfigChange:
        """What :meth:`write_config` would change, without writing. Reads
        config.json from the gateway (not the cache); both connections. See
        :meth:`TedapiClient.preview_config_update <aiopytedapi.TedapiClient.preview_config_update>`."""
        return await self.client.preview_config_update(updates)

    async def apply_config(
        self, updates: Dict[str, Any], *, verify: bool = True, skip_unchanged: bool = True
    ) -> ConfigChange:
        """Change config.json values and report before and after (a
        :class:`ConfigChange`). Signed connection only; skips the write when
        nothing would change, and reads the config back when ``verify``. See
        :meth:`TedapiClient.apply_config_update <aiopytedapi.TedapiClient.apply_config_update>`."""
        try:
            return await self.client.apply_config_update(updates, verify=verify, skip_unchanged=skip_unchanged)
        finally:
            self._invalidate("config")

    async def set_operation(self, level: Optional[float] = None, mode: Optional[str] = None) -> Dict[str, Any]:
        """Set the backup reserve (Tesla app scale) and/or the operation mode."""
        updates = config_updates.operation_updates(level, mode)
        await self.write_config(updates)
        return config_updates.operation_result(updates)

    async def set_reserve(self, level: float) -> Dict[str, Any]:
        """Set the backup reserve (Tesla app scale, 0-100)."""
        return await self.set_operation(level=level)

    async def set_mode(self, mode: str) -> Dict[str, Any]:
        """Set the operation mode."""
        return await self.set_operation(mode=mode)

    async def set_grid_charging(self, mode: bool) -> bool:
        """Allow (True) or stop (False) charging from the grid."""
        await self.write_config(config_updates.grid_charging_updates(bool(mode)))
        return True

    async def set_grid_export(self, mode: str) -> bool:
        """Set the grid export rule (``battery_ok``, ``pv_only``, ``never``)."""
        await self.write_config(config_updates.grid_export_updates(mode))
        return True

    async def set_tou_strategy(self, strategy: str, *, verify: bool = True) -> ConfigChange:
        """Set the time-of-use strategy. Signed connection only; see
        :meth:`apply_config`. The gateway is reported to accept any string, so
        a typo sets a strategy it doesn't know (a Powerwall 3 on 26.42.2 stored
        ``"balanced"`` and ``"economic"`` as given)."""
        return await self.apply_config(config_updates.tou_strategy_updates(strategy), verify=verify)

    async def set_solar_curtailment(self, enabled: bool, *, verify: bool = True) -> ConfigChange:
        """Turn solar curtailment while on grid on or off. Signed connection
        only; see :meth:`apply_config`."""
        return await self.apply_config(config_updates.solar_curtailment_updates(enabled), verify=verify)

    # ── Capture and restore settings ─────────────────────────────────

    async def capture_settings(self) -> SettingsCapture:
        """The current raw value of every setting in
        :data:`aiopytedapi.config_updates.CAPTURED_PATHS` (None for a key the
        config doesn't hold), from one fresh read of config.json. Works on
        both connections."""
        config = await self.get_config(force=True)
        return SettingsCapture({path: models.config_path_value(config, path) for path in config_updates.CAPTURED_PATHS})

    async def restore_settings(self, capture: SettingsCapture, *, verify: bool = True) -> ConfigChange:
        """Write the values of ``capture`` back through :meth:`apply_config`
        (nothing is written when nothing differs). A key that was absent when
        captured can't be removed again: an on/off flag
        (:data:`aiopytedapi.config_updates.FLAG_PATHS`) is set to False
        instead, which the gateway is reported to treat as absent, and any
        other absent path is left alone. Raises ValueError when that leaves
        nothing to restore. Signed connection only."""
        values = self._restorable(capture)
        if not values:
            raise ValueError("the capture holds no values to restore")
        return await self.apply_config(values, verify=verify)

    @staticmethod
    def _restorable(capture: SettingsCapture) -> Dict[str, Any]:
        """What a restore of ``capture`` writes (see :meth:`restore_settings`)."""
        values: Dict[str, Any] = {}
        for path, value in capture.values.items():
            if value is not None:
                values[path] = value
            elif path in config_updates.FLAG_PATHS:
                values[path] = False
        return values

    @contextlib.asynccontextmanager
    async def settings_override(
        self, updates: Dict[str, Any], *, verify: bool = True
    ) -> AsyncIterator[SettingsCapture]:
        """Change settings for the length of an ``async with`` block and put
        them back afterwards. ``updates`` maps dotted config.json paths (each
        one of :data:`aiopytedapi.config_updates.CAPTURED_PATHS`) to values,
        built with the functions of :mod:`aiopytedapi.config_updates`; a
        ValueError is raised before any request for an empty ``updates`` or
        another path. On entering, the settings are captured and ``updates`` is
        applied; the block gets the :class:`SettingsCapture`. On leaving, by
        normal end, exception or cancellation, the captured values of the
        overridden paths are restored (see :meth:`restore_settings`: an
        on/off flag that was absent is set to False, and another path that was
        absent stays as the block left it, with a warning in the log). A
        restore failure never hides an exception
        from the block: it is logged (paths only) and the block's exception
        propagates; without one, the restore failure propagates. If applying
        ``updates`` fails, a restore is still tried and the original error
        propagates. Signed connection only.

        If the process dies inside the block nothing is restored: save
        ``capture.to_dict()`` first and call :meth:`restore_settings` after a
        restart."""
        if not updates:
            raise ValueError("no settings to override")
        unknown = [path for path in updates if path not in config_updates.CAPTURED_PATHS]
        if unknown:
            raise ValueError(f"not an overridable setting: {', '.join(unknown)}")
        capture = await self.capture_settings()
        original = SettingsCapture({path: capture.values[path] for path in updates})
        try:
            await self.apply_config(updates, verify=verify)
        except BaseException:
            await self._restore_quietly(original, verify)
            raise
        try:
            yield capture
        except BaseException:
            await self._restore_quietly(original, verify)
            raise
        await self._restore_override(original, verify)

    async def _restore_override(self, capture: SettingsCapture, verify: bool) -> None:
        """Put back what an override changed; a path that can't be put back
        (absent before, and not a flag) is named in a warning."""
        values = self._restorable(capture)
        stuck = [path for path in capture.values if path not in values]
        if stuck:
            _LOGGER.warning("These settings were not set before and can't be removed again: %s", ", ".join(stuck))
        if values:
            await self.apply_config(values, verify=verify)

    async def _restore_quietly(self, capture: SettingsCapture, verify: bool) -> None:
        """Restore ``capture`` and log a failure (paths and error type only)."""
        try:
            await self._restore_override(capture, verify)
        except Exception as err:  # noqa: BLE001 - never hide the error being handled
            _LOGGER.error("Restoring the settings %s failed: %s", ", ".join(capture.values), type(err).__name__)

    # ── Commands (signed connection) ────────────────────────────────

    async def get_backup_events(self) -> Dict[str, Any]:
        """``{"manual_backup": {...} | None, "backup_events": [...]}``."""
        return (await self.client.get_backup_events()).to_dict(time.time())

    async def get_device_programs(self, device_ids: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        """``{"active": [...], "inactive": [...]}``: the load programs of the
        controllable devices (Backup Switch, smart breakers). ``device_ids``
        limits the answer; None asks for every device."""
        return (await self.client.get_device_programs(device_ids)).to_dict()

    async def schedule_max_backup(self, duration_seconds: int = 7200) -> bool:
        """Hold the battery full for ``duration_seconds`` (at least 60)."""
        await self.client.schedule_max_backup(duration_seconds)
        return True

    async def cancel_max_backup(self) -> bool:
        """Cancel the manual backup event."""
        await self.client.cancel_max_backup()
        return True

    async def go_off_grid(self, confirm: bool = False) -> Dict[str, Any]:
        """Open the grid contactor: the home runs on battery and solar alone.
        Needs ``confirm=True``. USE WITH EXTREME CARE, and check the grid
        status afterwards."""
        if not confirm:
            raise ValueError("go_off_grid needs confirm=True")
        try:
            return (await self.client.go_off_grid()).to_dict()
        finally:
            self._invalidate("status", "device_controller")

    async def request_black_start(self, confirm: bool = False) -> bool:
        """Ask the gateway to start the off-grid transition now, for a
        gateway that accepts :meth:`go_off_grid` and stays on the grid. Needs
        ``confirm=True``. Not tested on hardware: USE WITH EXTREME CARE, and
        check the grid status afterwards."""
        if not confirm:
            raise ValueError("request_black_start needs confirm=True")
        try:
            await self.client.request_black_start()
        finally:
            self._invalidate("status", "device_controller")
        return True

    async def reconnect_grid(self) -> Dict[str, Any]:
        """Close the grid contactor. Check the grid status afterwards."""
        try:
            return (await self.client.reconnect_grid()).to_dict()
        finally:
            self._invalidate("status", "device_controller")

    async def dispatch_battery_power(self, power_watts: float, duration_seconds: int) -> Dict[str, Any]:
        """Run the battery at ``power_watts`` (positive discharges) for
        ``duration_seconds``. USE AT YOUR OWN RISK: see
        :meth:`TedapiClient.dispatch_battery_power <aiopytedapi.TedapiClient.dispatch_battery_power>`."""
        await self.client.dispatch_battery_power(power_watts, duration_seconds)
        return {"power_watts": float(power_watts), "duration_seconds": duration_seconds}

    async def resume_battery_operation(self) -> Dict[str, bool]:
        """End a dispatch and return to the configured operation."""
        await self.client.resume_battery_operation()
        return {"resume_battery_operation": True}

    @_one_fetch_per_call
    async def remote_service_access(self, force: bool = False) -> Optional[RemoteServiceAccess]:
        """Whether Remote Service Access is open and until when; None when
        the gateway doesn't report it."""
        return RemoteServiceAccess.from_device_controller(await self.get_device_controller(force))

    async def open_remote_service_access(
        self, duration_seconds: int = REMOTE_SERVICE_DEFAULT_SECONDS
    ) -> RemoteServiceAccess:
        """Open Remote Service Access for ``duration_seconds``: see
        :meth:`TedapiClient.open_remote_service_access <aiopytedapi.TedapiClient.open_remote_service_access>`."""
        access = await self.client.open_remote_service_access(duration_seconds)
        self._invalidate("device_controller")
        return access

    async def close_remote_service_access(self) -> RemoteServiceAccess:
        """Close Remote Service Access now."""
        access = await self.client.close_remote_service_access()
        self._invalidate("device_controller")
        return access

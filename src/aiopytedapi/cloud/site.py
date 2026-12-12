"""One Tesla energy site over the Owner API: its settings, live status and
tariff, and the settings commands (operation mode, backup reserve, grid
charging, grid export, Storm Watch, off-grid vehicle charging reserve,
time-of-use tariff).

A port of pypowerwall's cloud mode (``pypowerwall/cloud/pypowerwall_cloud.py``
and the cloud paths of its ``Powerwall`` facade; MIT, Jason A. Cox), with the
endpoints of TeslaPy's ``endpoints.json`` (MIT, Tim Dorssers), all under
``api/1/energy_sites/{site_id}/``:

* :meth:`~EnergySiteClient.get_site_info`: ``GET site_info?language=en`` (SITE_CONFIG)
* :meth:`~EnergySiteClient.get_live_status`: ``GET live_status?counter=n&language=en`` (SITE_DATA)
* :meth:`~EnergySiteClient.get_tariff`: ``GET tariff_rate`` (SITE_TARIFF)
* :meth:`~EnergySiteClient.get_history`: ``GET calendar_history?kind=..&period=..&time_zone=..``
  (CALENDAR_HISTORY_DATA; start_date and end_date optional)
* :meth:`~EnergySiteClient.get_charge_sessions`: ``GET telemetry_history?kind=charge&..``
  (ENERGY_SITE_TELEMETRY_HISTORY; Wall Connector charge sessions)
* :meth:`~EnergySiteClient.set_reserve`: ``POST backup`` (BACKUP_RESERVE)
* :meth:`~EnergySiteClient.set_mode`: ``POST operation`` (OPERATION_MODE)
* :meth:`~EnergySiteClient.set_grid_charging`, :meth:`~EnergySiteClient.set_grid_export`:
  ``POST grid_import_export`` (ENERGY_SITE_IMPORT_EXPORT_CONFIG)
* :meth:`~EnergySiteClient.set_storm_watch`: ``POST storm_mode`` (STORM_MODE_SETTINGS)
* :meth:`~EnergySiteClient.set_off_grid_reserve`: ``POST off_grid_vehicle_charging_reserve``
* :meth:`~EnergySiteClient.set_tariff`: ``POST time_of_use_settings`` (TIME_OF_USE_SETTINGS)

Reads are cached as pypowerwall caches them (site_info 59 s, the others 5 s
by default, history 300 s); a settings write drops the cached reads it
affects. Every
method raises a :class:`~aiopytedapi.cloud.exceptions.CloudError` subclass on
failure; none returns None to mean "it failed".
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, Mapping, Optional, Tuple, Union

from .._sync import LazyLock
from .api import CloudApi, EnergySite
from .exceptions import CloudCommandError, CloudError, CloudResponseError, CloudSiteNotFoundError

_LOGGER = logging.getLogger(__name__)

#: How long a site_info read is reused (pypowerwall's SITE_CONFIG_TTL).
SITE_INFO_SECONDS = 59.0
#: How long live status and tariff reads are reused (pypowerwall's
#: ``pwcacheexpire`` default).
DEFAULT_CACHE_SECONDS = 5.0
#: live_status's ``counter`` wraps at this value (pypowerwall's COUNTER_MAX).
COUNTER_MAX = 64
#: Minimum time between two attempts to recover from a site Tesla no longer
#: lists (pypowerwall's SITE_RECOVERY_COOLDOWN).
SITE_RECOVERY_COOLDOWN = 60.0
#: The grid export rules Tesla takes.
GRID_EXPORT_RULES = ("battery_ok", "pv_only", "never")
#: The ``kind`` values of calendar_history that need no extra parameters
#: (TeslaPy's list, without "savings", which also takes a tariff).
HISTORY_KINDS = (
    "backup",
    "energy",
    "power",
    "self_consumption",
    "soe",
    "time_of_use_energy",
    "time_of_use_self_consumption",
)
#: The ``period`` values of calendar_history ("week" is listed by pypowerwall's
#: Fleet API client, not by TeslaPy).
HISTORY_PERIODS = ("day", "week", "month", "year", "lifetime")
#: How long a history read is reused.
HISTORY_CACHE_SECONDS = 300.0
#: How many history reads are kept; the oldest is dropped beyond this.
HISTORY_CACHE_ENTRIES = 32
_ACCEPTED = (200, 201)
_ON = ("on", "yes")
_OFF = ("off", "no")

_SITE_INFO = "site_info"
_LIVE_STATUS = "live_status"
_TARIFF = "tariff"
_HISTORY = "history:"

#: Called when the client moves to another site because Tesla no longer
#: lists the selected one: save the new site ID to keep using it.
SiteCallback = Callable[[EnergySite], None]


def _unwrap(data: Any) -> Any:
    """Tesla's ``response`` envelope removed, and a JSON string inside it
    decoded (pypowerwall's ``_unwrap_tesla_response``)."""
    if isinstance(data, dict):
        data = data.get("response", data)
    if isinstance(data, str):
        try:
            return json.loads(data)
        except ValueError:
            return data.strip()
    return data


def _lower_keys(data: Mapping[str, Any]) -> dict[str, Any]:
    return {str(key).lower(): value for key, value in data.items()}


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True)
class SiteHistory:
    """An answer of Tesla's history requests: calendar history (``kind`` and
    ``period`` as asked) or Wall Connector charge sessions (``period`` is "").

    ``series`` holds Tesla's entries as given, in Tesla's order; ``raw`` is the
    unwrapped answer, for fields this class does not model."""

    kind: str
    period: str
    time_zone: str
    series: Tuple[Mapping[str, Any], ...]
    raw: Mapping[str, Any]

    def total(self, key: str) -> float:
        """The sum of ``key`` over the series, counting only finite numbers
        (a bool is not a number); 0.0 when no entry has it."""
        total = 0.0
        for entry in self.series:
            value = entry.get(key) if isinstance(entry, Mapping) else None
            if isinstance(value, (int, float)) and _number(value):
                total += value
        return total

    def to_dict(self) -> Dict[str, Any]:
        """The history as plain data (copies of the series entries and raw)."""
        return {
            "kind": self.kind,
            "period": self.period,
            "time_zone": self.time_zone,
            "series": [dict(entry) if isinstance(entry, Mapping) else entry for entry in self.series],
            "raw": dict(self.raw),
        }


def _history_date(value: datetime, name: str) -> str:
    """``value`` as Tesla expects it (TeslaPy's ``2021-02-28T07:59:59.999Z``):
    UTC, to the millisecond. Raises ValueError for a naive datetime."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")
    utc = value.astimezone(timezone.utc)
    return f"{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z"


def _history_range(start: Optional[datetime], end: Optional[datetime]) -> Dict[str, str]:
    params: Dict[str, str] = {}
    if start is not None:
        params["start_date"] = _history_date(start, "start")
    if end is not None:
        params["end_date"] = _history_date(end, "end")
    if start is not None and end is not None and start > end:
        raise ValueError("start must not be after end")
    return params


class EnergySiteClient:
    """The Owner API client for one energy site, as pypowerwall's cloud mode
    uses it.

    ``site_id`` pins the site (for example from
    :func:`~aiopytedapi.cloud.token_file.read_site_file`); without it the
    account's first site is used: its first Powerwall site, else its first
    solar-only site. The site is looked up on first use, or with
    :meth:`connect`.

    When a site request gets HTTP 404 because Tesla no longer lists the
    selected site, the client moves to the site with the same gateway (or the
    only site with the same name, or the account's only site) and repeats the
    request once; ``on_site_change`` is told so the new ID can be saved.
    """

    def __init__(
        self,
        api: CloudApi,
        *,
        site_id: int | None = None,
        cache_seconds: float = DEFAULT_CACHE_SECONDS,
        site_info_seconds: float = SITE_INFO_SECONDS,
        on_site_change: Optional[SiteCallback] = None,
    ) -> None:
        self._api = api
        self._site_id = site_id
        self._site: EnergySite | None = None
        self._cache_seconds = cache_seconds
        self._site_info_seconds = site_info_seconds
        self._on_site_change = on_site_change
        self._cache: dict[str, tuple[float, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._connect_lock = LazyLock()
        self._recovery_lock = LazyLock()
        self._recovery_at = -math.inf
        self._counter = 0

    @property
    def api(self) -> CloudApi:
        return self._api

    @property
    def site(self) -> EnergySite | None:
        """The selected site, once connected."""
        return self._site

    @property
    def site_id(self) -> int | None:
        """The selected (or pinned) site ID."""
        return self._site.site_id if self._site is not None else self._site_id

    # ── Sites ────────────────────────────────────────────────────────

    async def sites(self) -> list[EnergySite]:
        """The account's Powerwall sites, then its solar-only sites
        (TeslaPy's ``battery_list() + solar_list()``)."""
        products = await self._api.products()
        ordered = [p for p in products if p.get("resource_type") == "battery"]
        ordered += [p for p in products if p.get("resource_type") == "solar"]
        found = (EnergySite.from_product(product) for product in ordered)
        return [site for site in found if site is not None]

    async def connect(self) -> EnergySite:
        """Look up the site to use (pypowerwall's ``connect``). Raises
        :class:`CloudSiteNotFoundError` when the account has no site, or not
        the pinned one."""
        async with self._connect_lock:
            sites = await self.sites()
            if not sites:
                raise CloudSiteNotFoundError("no energy site on this Tesla account")
            if self._site_id is None:
                site = sites[0]
            else:
                match = next((s for s in sites if s.site_id == self._site_id), None)
                if match is None:
                    raise CloudSiteNotFoundError("the chosen energy site is not on this Tesla account")
                site = match
            self._select(site)
            _LOGGER.debug("Connected to the Tesla cloud (%d site(s) on the account)", len(sites))
            return site

    async def change_site(self, site_id: int) -> EnergySite:
        """Use another site of the account (pypowerwall's ``change_site``)."""
        site_id = int(site_id)
        sites = await self.sites()
        match = next((s for s in sites if s.site_id == site_id), None)
        if match is None:
            raise CloudSiteNotFoundError("that energy site is not on this Tesla account")
        self._select(match)
        return match

    def _select(self, site: EnergySite) -> None:
        if self._site is not None and self._site.site_id != site.site_id:
            self.invalidate_cache()
        self._site = site
        self._site_id = site.site_id

    async def _require_site(self) -> EnergySite:
        if self._site is None:
            return await self.connect()
        return self._site

    async def _recover_stale_site(self) -> bool:
        """After HTTP 404 on a site request: move away from the selected site
        if Tesla no longer lists it (pypowerwall's ``_recover_stale_site``).
        Returns whether the site changed."""
        if self._recovery_lock.locked():
            return False
        async with self._recovery_lock:
            now = time.monotonic()
            if now - self._recovery_at < SITE_RECOVERY_COOLDOWN:
                return False
            self._recovery_at = now
            replacement = await self._stale_site_replacement()
            if replacement is None:
                return False
            self._select(replacement)
            _LOGGER.warning("The Tesla site is no longer available: switched to the account's matching site")
        if self._on_site_change is not None:
            self._on_site_change(replacement)
        return True

    async def _stale_site_replacement(self) -> EnergySite | None:
        """The site to move to, or None when the selected site is still
        listed or no site can safely take over."""
        current = self._site
        if current is None:  # pragma: no cover - only called with a site selected
            return None
        try:
            sites = await self.sites()
        except CloudError as err:
            _LOGGER.error("Unable to refresh the Tesla site list after HTTP 404: %s", err)
            return None
        if not sites:
            _LOGGER.error("Unable to recover the Tesla site: the account lists no site")
            return None
        if any(site.site_id == current.site_id for site in sites):
            # The 404 was about the endpoint, not the site.
            return None
        return self._replacement(current, sites)

    @staticmethod
    def _replacement(current: EnergySite, sites: list[EnergySite]) -> EnergySite | None:
        """The site that takes over from one Tesla no longer lists: the one
        with the same gateway, else the only one with the same name, else the
        account's only site."""
        if current.din:
            same_gateway = next((s for s in sites if s.din == current.din), None)
            if same_gateway is not None:
                return same_gateway
        if current.site_name:
            named = [s for s in sites if s.site_name == current.site_name]
            if len(named) == 1:
                return named[0]
        if len(sites) == 1:
            return sites[0]
        # Several sites and none matches: a wrong guess would send later
        # writes to another installation.
        _LOGGER.error(
            "The Tesla site is no longer available and none of the %d sites matches its gateway or name: "
            "choose the site again",
            len(sites),
        )
        return None

    async def _site_request(
        self,
        method: str,
        endpoint: str,
        *,
        params: Mapping[str, str | int] | None = None,
        json_body: Any = None,
    ) -> Any:
        """A request for the selected site, repeated once on another site if
        Tesla no longer lists this one."""
        site = await self._require_site()
        try:
            return await self._api.request(
                method, f"api/1/energy_sites/{site.site_id}/{endpoint}", params=params, json=json_body
            )
        except CloudError as err:
            if err.status != 404:
                raise
            recovered = await self._recover_stale_site()
            current = self._site
            if current is None or not (recovered or current.site_id != site.site_id):
                raise
            _LOGGER.warning("Retrying a Tesla site request once on the recovered site")
            return await self._api.request(
                method, f"api/1/energy_sites/{current.site_id}/{endpoint}", params=params, json=json_body
            )

    # ── Cache ────────────────────────────────────────────────────────

    def invalidate_cache(self, *names: str) -> None:
        """Forget cached reads ("site_info", "live_status", "tariff"; all
        when no name is given), so the next read asks Tesla."""
        for name in names or tuple(self._cache):
            self._cache.pop(name, None)

    async def _cached(self, name: str, ttl: float, force: bool, fetch: Callable[[], Awaitable[Any]]) -> Any:
        """``fetch()``'s result, reused for ``ttl`` seconds. One fetch per
        name at a time: a caller that waited gets the fresh result."""
        if not force:
            entry = self._cache.get(name)
            if entry is not None and time.monotonic() - entry[0] < ttl:
                return entry[1]
        lock = self._locks.setdefault(name, asyncio.Lock())
        async with lock:
            if not force:
                entry = self._cache.get(name)
                if entry is not None and time.monotonic() - entry[0] < ttl:
                    return entry[1]
            value = await fetch()
            self._cache[name] = (time.monotonic(), value)
            return value

    # ── Reads ────────────────────────────────────────────────────────

    async def get_site_info(self, force: bool = False) -> dict[str, Any]:
        """The site's configuration (``site_info``: mode, backup reserve,
        ``components``, ``user_settings``, tariff, ...), Tesla's ``response``
        object. It holds the site's address and IDs: don't log it."""

        async def fetch() -> dict[str, Any]:
            data = await self._site_request("GET", "site_info", params={"language": "en"})
            info = data.get("response") if isinstance(data, dict) else None
            if not isinstance(info, dict):
                raise CloudResponseError("the site_info answer has no response object")
            return info

        result: dict[str, Any] = await self._cached(_SITE_INFO, self._site_info_seconds, force, fetch)
        return result

    async def get_live_status(self, force: bool = False) -> dict[str, Any]:
        """The site's live status (``live_status``: power flows, battery
        level, grid status, Storm Watch activity, Wall Connectors), Tesla's
        ``response`` object."""

        async def fetch() -> dict[str, Any]:
            data = await self._site_request(
                "GET", "live_status", params={"counter": self._counter + 1, "language": "en"}
            )
            self._counter = (self._counter + 1) % COUNTER_MAX
            live = data.get("response") if isinstance(data, dict) else None
            if not isinstance(live, dict):
                raise CloudResponseError("the live_status answer has no response object")
            return live

        result: dict[str, Any] = await self._cached(_LIVE_STATUS, self._cache_seconds, force, fetch)
        return result

    async def get_tariff(self, force: bool = False) -> dict[str, Any]:
        """The site's utility tariff (``tariff_rate``: code, name, utility,
        seasons, energy charges, ...)."""

        async def fetch() -> dict[str, Any]:
            tariff = _unwrap(await self._site_request("GET", "tariff_rate"))
            if not isinstance(tariff, dict):
                raise CloudResponseError("the tariff answer is not an object")
            return tariff

        result: dict[str, Any] = await self._cached(_TARIFF, self._cache_seconds, force, fetch)
        return result

    async def _history_zone(self, time_zone: Optional[str]) -> str:
        if time_zone is not None:
            if not isinstance(time_zone, str) or not time_zone:
                raise ValueError("time_zone must be an IANA time zone name")
            return time_zone
        zone = (await self.get_site_info()).get("installation_time_zone")
        if not isinstance(zone, str) or not zone:
            raise CloudResponseError("the site has no time zone: pass time_zone")
        return zone

    async def _history(
        self, endpoint: str, params: Dict[str, str], list_key: str, force: bool
    ) -> tuple[Mapping[str, Any], tuple[Mapping[str, Any], ...]]:
        """One history request, cached per distinct request: Tesla's unwrapped
        answer and the list under ``list_key``."""
        name = _HISTORY + endpoint + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))

        async def fetch() -> tuple[Mapping[str, Any], tuple[Mapping[str, Any], ...]]:
            raw = _unwrap(await self._site_request("GET", endpoint, params=params))
            if raw is None or raw == "":
                return {}, ()  # Tesla's answer for a kind the site has no data for
            if not isinstance(raw, dict):
                raise CloudResponseError(f"the {endpoint} answer is not an object")
            if list_key not in raw:
                raise CloudResponseError(f"the {endpoint} answer has no {list_key} list")
            series = raw[list_key]
            if series is None:
                return raw, ()  # as Tesla answers a site without charge sessions
            if not isinstance(series, list):
                raise CloudResponseError(f"the {endpoint} answer has no {list_key} list")
            return raw, tuple(series)

        result: tuple[Mapping[str, Any], tuple[Mapping[str, Any], ...]] = await self._cached(
            name, HISTORY_CACHE_SECONDS, force, fetch
        )
        self._trim_history()
        return result

    def _trim_history(self) -> None:
        """Keep at most HISTORY_CACHE_ENTRIES history reads, dropping the oldest."""
        names = sorted((n for n in self._cache if n.startswith(_HISTORY)), key=lambda n: self._cache[n][0])
        for name in names[: max(0, len(names) - HISTORY_CACHE_ENTRIES)]:
            del self._cache[name]
            self._locks.pop(name, None)

    async def get_history(
        self,
        kind: str,
        period: str = "day",
        *,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        time_zone: Optional[str] = None,
        force: bool = False,
    ) -> SiteHistory:
        """Energy, backup, power or charge-level history from Tesla's cloud
        (``calendar_history``); the gateway keeps none. ``kind`` is one of
        :data:`HISTORY_KINDS`, ``period`` one of :data:`HISTORY_PERIODS`.

        ``start`` and ``end`` are timezone-aware datetimes (either, both or
        neither; Tesla picks the period around the end, now by default).
        ``time_zone`` is an IANA name, the site's own when None. Reads are
        cached for :data:`HISTORY_CACHE_SECONDS`.

        ``series`` is Tesla's ``time_series`` list, and for the ``backup``
        kind its ``events`` list (each a ``timestamp`` and a ``duration``;
        ``raw`` also has ``total_events``). A kind the site has no data for
        gives an empty ``series`` (Tesla answers the time-of-use kinds with
        an empty answer on a site without a time-of-use plan). Raises
        ValueError for invalid input and :class:`CloudResponseError` when the
        site has no time zone or the answer has no such list."""
        if kind not in HISTORY_KINDS:
            raise ValueError(f"kind must be one of {', '.join(HISTORY_KINDS)}")
        if period not in HISTORY_PERIODS:
            raise ValueError(f"period must be one of {', '.join(HISTORY_PERIODS)}")
        dates = _history_range(start, end)
        zone = await self._history_zone(time_zone)
        params = {"kind": kind, "period": period, "time_zone": zone, **dates}
        list_key = "events" if kind == "backup" else "time_series"
        raw, series = await self._history("calendar_history", params, list_key, force)
        return SiteHistory(kind, period, zone, series, raw)

    async def get_charge_sessions(
        self, start: datetime, end: datetime, *, time_zone: Optional[str] = None, force: bool = False
    ) -> SiteHistory:
        """Wall Connector charge sessions between two timezone-aware
        datetimes (``telemetry_history?kind=charge``); ``series`` is Tesla's
        ``charge_history`` list, empty for a site without sessions.
        ``time_zone`` is an IANA name, the site's own when None. Raises like
        :meth:`get_history`."""
        dates = _history_range(start, end)
        if len(dates) != 2:
            raise ValueError("start and end are required")
        zone = await self._history_zone(time_zone)
        params = {"kind": "charge", "time_zone": zone, **dates}
        raw, series = await self._history("telemetry_history", params, "charge_history", force)
        return SiteHistory("charge", "", zone, series, raw)

    async def get_mode(self, force: bool = False) -> str | None:
        """The operation mode (``default_real_mode``: self_consumption,
        autonomous, backup), or None when the site reports none."""
        mode = (await self.get_site_info(force)).get("default_real_mode")
        return mode if isinstance(mode, str) and mode else None

    async def get_reserve(self, force: bool = False) -> float | None:
        """The backup reserve on the Tesla app's scale (percent), or None for
        a site without one (solar only)."""
        value = (await self.get_site_info(force)).get("backup_reserve_percent")
        return float(value) if isinstance(value, (int, float)) and _number(value) else None

    async def _components(self, force: bool) -> dict[str, Any]:
        components = (await self.get_site_info(force)).get("components")
        return components if isinstance(components, dict) else {}

    async def get_grid_charging(self, force: bool = False) -> bool:
        """Whether the Powerwall may charge from the grid
        (not ``disallow_charge_from_grid_with_solar_installed``)."""
        return not (await self._components(force)).get("disallow_charge_from_grid_with_solar_installed")

    async def get_grid_export(self, force: bool = False) -> str:
        """The grid export rule: "never" when the site has
        ``non_export_configured`` (as pypowerwall reports it), else
        ``customer_preferred_export_rule``, "battery_ok" when unset.

        ``non_export_configured`` can stay set on sites that do export; read
        ``components`` from :meth:`get_site_info` for the rule alone."""
        components = await self._components(force)
        if components.get("non_export_configured"):
            return "never"
        rule = components.get("customer_preferred_export_rule")
        return rule if isinstance(rule, str) and rule else "battery_ok"

    # ── Writes ───────────────────────────────────────────────────────

    @staticmethod
    def _result(data: Any, what: str) -> dict[str, Any]:
        """Tesla's answer to a settings write, unwrapped. Raises
        :class:`CloudCommandError` for an ``error`` field or a result code
        other than 200/201."""
        if isinstance(data, dict) and data.get("error"):
            raise CloudCommandError(f"Tesla refused the {what} change", data)
        result = _unwrap(data)
        if isinstance(result, dict):
            code = _lower_keys(result).get("code")
            if code is not None and code not in _ACCEPTED:
                raise CloudCommandError(f"Tesla did not accept the {what} change (code {code})", data)
            return result
        return {} if result is None else {"result": result}

    async def _write(self, endpoint: str, body: dict[str, Any], what: str, *caches: str) -> dict[str, Any]:
        try:
            data = await self._site_request("POST", endpoint, json_body=body)
        finally:
            # Read the setting back next time, whatever happened.
            self.invalidate_cache(*(caches or (_SITE_INFO,)))
        _LOGGER.debug("Sent the %s change to the Tesla cloud", what)
        return self._result(data, what)

    async def _command(self, endpoint: str, body: dict[str, Any], what: str) -> dict[str, Any]:
        """A product command (TeslaPy's ``Product.command``): Tesla must
        answer with code 200 or 201."""
        result = await self._write(endpoint, body, what)
        if _lower_keys(result).get("code") not in _ACCEPTED:
            raise CloudCommandError(f"Tesla did not accept the {what} change", result)
        return result

    async def set_reserve(self, percent: float) -> dict[str, Any]:
        """Set the backup reserve (percent, 0-100, on the Tesla app's scale;
        sent as a whole number). Returns Tesla's result (``code``,
        ``message``)."""
        if not _number(percent) or not 0 <= percent <= 100:
            raise ValueError("the backup reserve must be between 0 and 100")
        return await self._command("backup", {"backup_reserve_percent": int(percent)}, "backup reserve")

    async def set_mode(self, mode: str) -> dict[str, Any]:
        """Set the operation mode (self_consumption, autonomous, backup).
        Returns Tesla's result (``code``, ``message``)."""
        if not isinstance(mode, str) or not mode:
            raise ValueError("the operation mode must be a non-empty string")
        return await self._command("operation", {"default_real_mode": mode}, "operation mode")

    async def set_operation(self, *, mode: str | None = None, reserve: float | None = None) -> dict[str, Any]:
        """Set the backup reserve and/or the operation mode, the reserve
        first, as pypowerwall's cloud mode does. Only the values given are
        sent. Returns {"backup": result, "operation": result} for those sent."""
        if reserve is not None and (not _number(reserve) or not 0 <= reserve <= 100):
            raise ValueError("the backup reserve must be between 0 and 100")
        if mode is None and reserve is None:
            raise ValueError("pass a mode and/or a reserve")
        results: dict[str, Any] = {}
        if reserve is not None:
            results["backup"] = await self.set_reserve(reserve)
        if mode is not None:
            results["operation"] = await self.set_mode(mode)
        return results

    async def set_grid_charging(self, enabled: Union[bool, str]) -> dict[str, Any]:
        """Allow (True, "on", "yes") or stop (False, "off", "no") charging the
        Powerwall from the grid."""
        if enabled is True or enabled in _ON:
            disallow = False
        elif enabled is False or enabled in _OFF:
            disallow = True
        else:
            raise ValueError("grid charging must be True or False")
        return await self._write(
            "grid_import_export", {"disallow_charge_from_grid_with_solar_installed": disallow}, "grid charging"
        )

    async def set_grid_export(self, rule: str) -> dict[str, Any]:
        """Set the grid export rule: "battery_ok", "pv_only" or "never"."""
        if rule not in GRID_EXPORT_RULES:
            raise ValueError(f"the grid export rule must be one of {', '.join(GRID_EXPORT_RULES)}")
        return await self._write("grid_import_export", {"customer_preferred_export_rule": rule}, "grid export")

    async def set_storm_watch(self, enabled: bool) -> dict[str, Any]:
        """Turn Storm Watch on or off (a cloud-only setting)."""
        return await self._write("storm_mode", {"enabled": bool(enabled)}, "Storm Watch")

    async def set_off_grid_reserve(self, percent: int) -> dict[str, Any]:
        """Set the off-grid vehicle charging reserve (percent, sent as a
        whole number; a cloud-only setting)."""
        if not _number(percent):
            raise ValueError("the off-grid vehicle charging reserve must be a number")
        return await self._write(
            "off_grid_vehicle_charging_reserve",
            {"off_grid_vehicle_charging_reserve_percent": int(percent)},
            "off-grid vehicle charging reserve",
        )

    async def set_tariff(self, tou_settings: Mapping[str, Any]) -> dict[str, Any]:
        """Write time-of-use settings, sent as ``{"tou_settings":
        tou_settings}`` (for example ``{"tariff_content_v2": {...}}``; the v2
        schema differs from :meth:`get_tariff`'s). Returns Tesla's result,
        e.g. ``{"Message": "Updated", "Code": 201}``."""
        if not isinstance(tou_settings, Mapping):
            raise TypeError("tou_settings must be a mapping")
        return await self._write(
            "time_of_use_settings", {"tou_settings": dict(tou_settings)}, "time-of-use", _TARIFF, _SITE_INFO
        )


__all__ = [
    "COUNTER_MAX",
    "DEFAULT_CACHE_SECONDS",
    "GRID_EXPORT_RULES",
    "HISTORY_CACHE_ENTRIES",
    "HISTORY_CACHE_SECONDS",
    "HISTORY_KINDS",
    "HISTORY_PERIODS",
    "SITE_INFO_SECONDS",
    "SITE_RECOVERY_COOLDOWN",
    "EnergySiteClient",
    "SiteCallback",
    "SiteHistory",
]

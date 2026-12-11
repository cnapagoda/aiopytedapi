"""Find out which connection set-up works for a gateway.

:func:`diagnose` tries each piece of a set-up once, one after another, and
reports what works and which keyword arguments to pass to
:class:`~aiopytedapi.Powerwall`. It only reads: the customer login request,
``GET /tedapi/din``, one config.json read for each connection, one classic API
read and one system info read. It sends no write and no command.

Nothing here is tried on hardware: what a real gateway answers to each check
is for the maintainer to confirm.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional, Tuple

import aiohttp

from .client import TedapiClient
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
    TedapiError,
    UnexpectedResponseError,
)
from .keys import RsaKey
from .native import NativeApi
from .transport import DEFAULT_TIMEOUT, WIFI_HOST, SignedTransport, WifiTransport

REACHABLE = "reachable"
CUSTOMER_LOGIN = "customer_login"
SIGNED_WITH_LOGIN = "signed_with_login"
SIGNED_WITHOUT_LOGIN = "signed_without_login"
GATEWAY_WIFI = "gateway_wifi"
WIFI_FAILOVER = "wifi_failover"
CLASSIC_API = "classic_api"
FIRMWARE = "firmware"

#: The checks, in the order they run.
CHECK_NAMES = (
    REACHABLE,
    CUSTOMER_LOGIN,
    SIGNED_WITH_LOGIN,
    SIGNED_WITHOUT_LOGIN,
    GATEWAY_WIFI,
    WIFI_FAILOVER,
    CLASSIC_API,
    FIRMWARE,
)

_CAUGHT = (TedapiError, OSError, asyncio.TimeoutError)
_POWERWALL3 = "Powerwall3"
_NEEDS_DIN = (
    "needs the gateway's DIN: pass it (din=), or give a customer password or the gateway Wi-Fi password so it can be"
    " learned (the gateway only tells its DIN to a logged-in or Wi-Fi-password request)"
)


class CheckStatus(str, Enum):
    """How a check ended."""

    OK = "ok"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class Check:
    """One check: its stable ``name``, how it ended, one plain sentence on what
    was seen (never a secret, DIN, serial number or site name) and, when it
    failed, the name of the exception class."""

    name: str
    status: CheckStatus
    detail: str
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "status": self.status.value, "detail": self.detail, "error": self.error}


@dataclass(frozen=True)
class DoctorReport:
    """What :func:`diagnose` found.

    ``powerwall_options`` names the keyword arguments of ``Powerwall(...)``
    that would work. Secrets and the DIN appear as ``True``, meaning "pass
    yours": never as their value. It is empty when nothing works. ``din`` is
    the DIN that was given or learned; ``to_dict()`` leaves it out unless
    asked."""

    checks: Tuple[Check, ...]
    recommendation: str
    powerwall_options: Mapping[str, Any] = field(default_factory=dict)
    din: str = ""

    def check(self, name: str) -> Optional[Check]:
        """The check called ``name``, or None."""
        return next((check for check in self.checks if check.name == name), None)

    @property
    def ok(self) -> bool:
        """True when at least one way to read the gateway works."""
        names = (SIGNED_WITH_LOGIN, SIGNED_WITHOUT_LOGIN, GATEWAY_WIFI, WIFI_FAILOVER)
        return any(self._passed(name) for name in names)

    def _passed(self, name: str) -> bool:
        check = self.check(name)
        return check is not None and check.status is CheckStatus.OK

    def to_dict(self, *, show_din: bool = False) -> Dict[str, Any]:
        """The report as plain data. The DIN is included only with
        ``show_din=True``."""
        answer: Dict[str, Any] = {
            "ok": self.ok,
            "checks": [check.to_dict() for check in self.checks],
            "recommendation": self.recommendation,
            "powerwall_options": dict(self.powerwall_options),
        }
        if show_din:
            answer["din"] = self.din
        return answer


def _explain(err: BaseException, which: str = "password") -> str:  # noqa: PLR0911
    """A plain sentence for ``err``. Never the exception's own text."""
    if isinstance(err, KeyPendingVerificationError):
        return (
            "the key is registered but not verified yet: switch a Powerwall's On/Off switch off and on within"
            " about 10 minutes of registering it"
        )
    if isinstance(err, KeyNotAuthorizedError):
        return (
            "the gateway does not accept this key: it isn't registered on this gateway, or the registration isn't"
            " confirmed yet (registering needs the Tesla cloud once, see 'Tesla cloud' in the README)"
        )
    if isinstance(err, CustomerLoginRequiredError):
        return "this gateway insists on the customer login: the key alone is refused"
    if isinstance(err, GatewayAuthError):
        return f"the gateway refused the {which}"
    if isinstance(err, GatewayBusyError):
        return "the gateway is rate limiting requests: wait a few minutes and run the check again"
    if isinstance(err, GatewayConnectionError) or not isinstance(err, TedapiError):
        return "no connection to the gateway, or no answer in time"
    if isinstance(err, MessageFaultError):
        return f"the gateway answered with a message fault ({err.fault})"
    if isinstance(err, NotAvailableError):
        return "the gateway doesn't serve this on its firmware, or answered with something unexpected"
    if isinstance(err, GatewayRejectedError):
        return f"the gateway rejected the request (error {err.code})"
    if isinstance(err, UnexpectedResponseError):
        return "the gateway's answer could not be understood"
    return "the gateway could not be read"


def _failed(name: str, err: BaseException, which: str = "password") -> Check:
    return Check(name, CheckStatus.FAILED, _explain(err, which), type(err).__name__)


def _skipped(name: str, reason: str) -> Check:
    return Check(name, CheckStatus.SKIPPED, reason)


def _ok(name: str, detail: str) -> Check:
    return Check(name, CheckStatus.OK, detail)


class _Diagnosis:
    """The state of one run of :func:`diagnose`."""

    def __init__(  # noqa: PLR0917
        self,
        session: aiohttp.ClientSession,
        host: str,
        key: Optional[RsaKey],
        gw_pwd: str,
        password: str,
        wifi_host: str,
        din: str,
        timeout: float,
    ) -> None:
        self.session = session
        self.host = host
        self.key = key
        self.gw_pwd = gw_pwd
        self.wifi_host = wifi_host
        self.din = din
        self.timeout = timeout
        self.customer = password or gw_pwd[-5:]
        self.customer_source = (
            "the customer password" if password else "the last 5 characters of the gateway Wi-Fi password"
        )
        self.checks: Dict[str, Check] = {}
        self.native: Optional[NativeApi] = None
        self.login_transport: Optional[SignedTransport] = None
        self.failover_login = False
        # Clients whose config read worked, in check order, for the firmware check.
        self.readable: List[Tuple[TedapiClient, Dict[str, Any]]] = []

    def passed(self, name: str) -> bool:
        check = self.checks.get(name)
        return check is not None and check.status is CheckStatus.OK

    def record(self, check: Check) -> None:
        self.checks[check.name] = check

    @property
    def wifi_target(self) -> str:
        return self.wifi_host or self.host

    async def run(self) -> None:
        for step in (
            self.reachable,
            self.customer_login,
            self.signed_with_login,
            self.signed_without_login,
            self.gateway_wifi,
            self.wifi_failover,
            self.classic_api,
            self.firmware,
        ):
            self.record(await step())

    async def _read(self, client: TedapiClient) -> None:
        """One config.json read; the client is kept when it worked."""
        try:
            config = await client.get_config()
        finally:
            if client.din and not self.din:
                self.din = client.din
        self.readable.append((client, config))

    # ── The checks ──────────────────────────────────────────────────

    async def reachable(self) -> Check:
        try:
            async with self.session.request(
                "GET", f"https://{self.host}/api/status", ssl=False, timeout=aiohttp.ClientTimeout(total=self.timeout)
            ) as resp:
                status = resp.status
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as err:
            return Check(
                REACHABLE,
                CheckStatus.FAILED,
                "nothing answered at this address: check the address and that this machine is on the same network",
                type(err).__name__,
            )
        return _ok(REACHABLE, f"the gateway answers over HTTPS (HTTP {status})")

    async def customer_login(self) -> Check:
        if not self.passed(REACHABLE):
            return _skipped(CUSTOMER_LOGIN, "the gateway did not answer at its address")
        if not self.customer:
            return _skipped(CUSTOMER_LOGIN, "needs the customer password (password=) or the gateway Wi-Fi password")
        native = NativeApi(self.session, self.host, self.customer, timeout=self.timeout)
        # With a key, the login is made by the signed transport that then reads
        # the config (it keeps the session cookie), and the classic API check
        # reuses its token: one login request in all.
        transport = None
        if self.key is not None:
            transport = SignedTransport(self.session, self.host, self.key, password=self.customer, timeout=self.timeout)
        try:
            if transport is not None:
                await transport._login()
            else:
                await native.login()
        except _CAUGHT as err:
            return _failed(CUSTOMER_LOGIN, err, "customer password")
        if transport is not None:
            native._token = transport._token
            native._token_time = time.monotonic()
        self.native = native
        self.login_transport = transport
        return _ok(CUSTOMER_LOGIN, f"the gateway accepts the customer login with {self.customer_source}")

    async def signed_with_login(self) -> Check:
        if self.key is None:
            return _skipped(SIGNED_WITH_LOGIN, "needs the registered key (key=)")
        if self.login_transport is None:
            return _skipped(SIGNED_WITH_LOGIN, "needs the customer login to be accepted first")
        transport = self.login_transport
        client = TedapiClient(transport, din=self.din or None)
        try:
            await self._read(client)
        except _CAUGHT as err:
            return _failed(SIGNED_WITH_LOGIN, err, "customer password")
        return _ok(SIGNED_WITH_LOGIN, "the signed connection with the customer login reads the gateway's config")

    async def signed_without_login(self) -> Check:
        if self.key is None:
            return _skipped(SIGNED_WITHOUT_LOGIN, "needs the registered key (key=)")
        if not self.passed(REACHABLE):
            return _skipped(SIGNED_WITHOUT_LOGIN, "the gateway did not answer at its address")
        if not self.din:
            return _skipped(SIGNED_WITHOUT_LOGIN, _NEEDS_DIN)
        client = TedapiClient(SignedTransport(self.session, self.host, self.key, timeout=self.timeout), din=self.din)
        try:
            await self._read(client)
        except _CAUGHT as err:
            return _failed(SIGNED_WITHOUT_LOGIN, err)
        return _ok(SIGNED_WITHOUT_LOGIN, "the signed connection reads the gateway's config without the customer login")

    async def gateway_wifi(self) -> Check:
        if not self.gw_pwd:
            return _skipped(GATEWAY_WIFI, "needs the gateway Wi-Fi password (gw_pwd=)")
        if not self.wifi_host and not self.passed(REACHABLE):
            return _skipped(GATEWAY_WIFI, "the gateway did not answer at its address")
        client = TedapiClient(
            WifiTransport(self.session, self.gw_pwd, host=self.wifi_target, timeout=self.timeout),
            din=self.din or None,
        )
        try:
            await self._read(client)
        except _CAUGHT as err:
            check = _failed(GATEWAY_WIFI, err, "gateway Wi-Fi password")
            if not self.wifi_host and self.host != WIFI_HOST:
                hint = f"{check.detail} (this connection may only answer on the gateway's own Wi-Fi: try wifi_host)"
                check = Check(GATEWAY_WIFI, check.status, hint, check.error)
            return check
        return _ok(GATEWAY_WIFI, "the Gateway Wi-Fi connection reads the gateway's config (read-only)")

    async def wifi_failover(self) -> Check:
        if self.key is None:
            return _skipped(WIFI_FAILOVER, "needs the registered key (key=)")
        if not self.wifi_host or self.wifi_host == self.host:
            return _skipped(WIFI_FAILOVER, "needs the gateway's Wi-Fi address (wifi_host=), different from the address")
        # Tried the way the recommended set-up would use it: without the
        # login when that works on the main address, else with it.
        login = self.native is not None and not self.passed(SIGNED_WITHOUT_LOGIN)
        if not login and not self.din:
            return _skipped(WIFI_FAILOVER, _NEEDS_DIN)
        transport = SignedTransport(
            self.session, self.wifi_host, self.key, password=self.customer if login else None, timeout=self.timeout
        )
        try:
            await self._read(TedapiClient(transport, din=self.din or None))
        except _CAUGHT as err:
            return _failed(WIFI_FAILOVER, err, "customer password")
        self.failover_login = login
        how = "with" if login else "without"
        return _ok(WIFI_FAILOVER, f"the signed connection also works on the Wi-Fi address, {how} the customer login")

    async def classic_api(self) -> Check:
        if self.native is None:
            return _skipped(CLASSIC_API, "needs the customer login to be accepted first")
        try:
            data = await self.native.get("/api/meters/aggregates")
            if not all(isinstance(data.get(part), dict) for part in ("site", "battery", "load", "solar")):
                raise NotAvailableError("no meter aggregates")
        except _CAUGHT as err:
            return _failed(CLASSIC_API, err, "customer password")
        return _ok(CLASSIC_API, "the classic API gives the meters and the lifetime energy counters")

    async def firmware(self) -> Check:
        if not self.readable:
            return _skipped(FIRMWARE, "needs one connection that can read the gateway")
        client, config = self.readable[0]
        blocks = config.get("battery_blocks") or []
        pw3 = any(_POWERWALL3 in str(block.get("type", "")) for block in blocks if isinstance(block, dict))
        model = "a Powerwall 3" if pw3 else "no Powerwall 3 listed in config.json"
        try:
            version = (await client.get_system_info()).version
        except _CAUGHT as err:
            check = _failed(FIRMWARE, err)
            return Check(FIRMWARE, check.status, f"{check.detail} ({model})", check.error)
        return _ok(FIRMWARE, f"firmware {version}: {model}")


def _extras(run: _Diagnosis, options: Dict[str, Any]) -> List[str]:
    """Add what a working Wi-Fi read and failover add to ``options``; the
    sentences that say so."""
    sentences: List[str] = []
    if run.passed(GATEWAY_WIFI):
        options["gw_pwd"] = True
        options["wifi_host"] = run.wifi_target
        sentences.append("Add gw_pwd and wifi_host to also read follower Powerwall 3s over the Gateway Wi-Fi.")
    if run.passed(WIFI_FAILOVER) and options["host"] == run.host:
        options["wifi_host"] = run.wifi_host
        options["wifi_v1r_fallback"] = True
        sentences.append("Add wifi_v1r_fallback=True to fail over to the Wi-Fi address if the home network drops.")
    return sentences


def _nothing_works(run: _Diagnosis) -> str:
    """What to fix first when no way to read the gateway works."""
    first = next((check for check in run.checks.values() if check.status is CheckStatus.FAILED), None)
    if first is not None:
        return f"Nothing works yet. Fix this first ({first.name}): {first.detail}."
    if run.passed(CUSTOMER_LOGIN):
        return (
            "The customer login works, but reading the gateway needs a registered key (key=) or the gateway"
            " Wi-Fi password (gw_pwd=) as well."
        )
    if run.key is not None:
        return (
            "Nothing was tried with the key: also give the customer password (password=), the gateway Wi-Fi"
            " password (gw_pwd=) or the gateway's DIN (din=)."
        )
    return (
        "Nothing was tried: give the registered key (key=) with the customer password or the gateway's DIN,"
        " or the gateway Wi-Fi password (gw_pwd=)."
    )


def _recommend(run: _Diagnosis) -> Tuple[str, Dict[str, Any]]:
    """The recommended set-up and the matching ``Powerwall`` options."""
    options: Dict[str, Any] = {"host": run.host}
    if run.passed(SIGNED_WITHOUT_LOGIN):
        options.update({"key": True, "customer_login": False, "din": True})
        text = (
            "Use the signed connection without the customer login: Powerwall(session, host, key=key, din=din,"
            " customer_login=False)."
        )
        extra = _extras(run, options)
        if run.passed(CLASSIC_API):
            extra.append(
                "The lifetime energy counters come from the classic API, which needs the customer login: leave out"
                " customer_login=False and pass the customer password (or gw_pwd) instead if you want them."
            )
        return " ".join([text, *extra]), options
    if run.passed(SIGNED_WITH_LOGIN):
        options.update({"key": True, "customer_login": True})
        options["password" if run.customer_source == "the customer password" else "gw_pwd"] = True
        text = "Use the signed connection with the customer login: Powerwall(session, host, key=key, password=...)."
        return " ".join([text, *_extras(run, options)]), options
    if run.passed(WIFI_FAILOVER):
        # The key works on the Wi-Fi address only: use that as the address.
        options = {"host": run.wifi_host, "key": True, "customer_login": run.failover_login}
        if run.failover_login:
            options["password" if run.customer_source == "the customer password" else "gw_pwd"] = True
        else:
            options["din"] = True
        text = (
            "The signed connection works only on the Wi-Fi address (wifi_host): pass it as the host of"
            " Powerwall(session, host, key=key, ...)."
        )
        return " ".join([text, *_extras(run, options)]), options
    if run.passed(GATEWAY_WIFI):
        options = {"host": run.wifi_target, "gw_pwd": True}
        if run.key is None:
            missing = "To change settings too, register a key (see 'Tesla cloud' in the README) and pass it as key=."
        else:
            signed = (run.checks[SIGNED_WITH_LOGIN], run.checks[SIGNED_WITHOUT_LOGIN])
            why = next((check for check in signed if check.status is CheckStatus.FAILED), signed[1])
            missing = f"Changing settings needs a working key, and it doesn't work yet ({why.name}): {why.detail}."
        text = f"Use the read-only Gateway Wi-Fi set-up: Powerwall(session, host, gw_pwd=...). {missing}"
        return text, options
    return _nothing_works(run), {}


async def diagnose(
    session: aiohttp.ClientSession,
    host: str = WIFI_HOST,
    *,
    key: Optional[RsaKey] = None,
    gw_pwd: str = "",
    password: str = "",
    wifi_host: str = "",
    din: str = "",
    timeout: float = DEFAULT_TIMEOUT,
) -> DoctorReport:
    """Try each connection set-up once, read-only, and report which work.

    ``host`` is the gateway's address. ``key`` is the registered RSA key,
    ``gw_pwd`` the gateway Wi-Fi password, ``password`` the customer password
    (else the last 5 characters of ``gw_pwd``, as :class:`Powerwall` does),
    ``wifi_host`` the gateway's Wi-Fi address and ``din`` its DIN if known.
    Nothing is needed to run it: without a key and a password it checks that
    the gateway answers and says what is needed.

    The checks run one after another and each at most once; a check whose
    precondition is missing is skipped. A gateway problem becomes a failed
    check, never an exception. Raises ValueError for an unusable argument."""
    if not host:
        raise ValueError("the gateway's address is needed")
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    run = _Diagnosis(session, host, key, gw_pwd, password, wifi_host, din, timeout)
    await run.run()
    recommendation, options = _recommend(run)
    return DoctorReport(tuple(run.checks[name] for name in CHECK_NAMES), recommendation, options, run.din)


__all__ = ["Check", "CheckStatus", "DoctorReport", "diagnose"]

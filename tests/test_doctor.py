"""``diagnose`` against a scripted fake gateway: what each check sends, how
each failure is explained, and which set-up is recommended."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
import pytest

from aiopytedapi import CheckStatus, DoctorReport, Powerwall, RsaKey, diagnose
from aiopytedapi._proto import tedapi_pb2 as pb
from aiopytedapi.doctor import _explain
from aiopytedapi.exceptions import TedapiError
from aiopytedapi.transport import WIFI_HOST, is_command

from .fakes import Answer, Call, FakeSession, _RequestContext

HOST = "192.0.2.10"
WIFI = "192.0.2.20"
DIN = "1232100-00-E--TG0SECRETDIN"
SERIAL = "TG0SECRETSERIAL"
SITE = "Secret Site Name"
GW_PWD = "WIFIPW12345"
PASSWORD = "CUSTOMERPW"
CUSTOMER_FROM_GW = GW_PWD[-5:]
FIRMWARE = "25.10.1 a1b2c3d4"
CONFIG = {
    "site_info": {"site_name": SITE},
    "battery_blocks": [{"type": "Powerwall3", "package_serial_number": SERIAL}],
}
AGGREGATES = {"site": {}, "battery": {}, "load": {}, "solar": {}}
ALL = [
    "reachable",
    "customer_login",
    "signed_with_login",
    "signed_without_login",
    "gateway_wifi",
    "wifi_failover",
    "classic_api",
    "firmware",
]


@dataclass
class Site:
    """How one address of the fake gateway answers."""

    up: bool = True
    status_code: int = 200
    login: int = 200
    signed: str = "ok"  # ok, rejected, pending, busy, fault, timeout, garbage, denied, boom
    needs_login: bool = False  # a signed request without the login gets 401
    wifi: str = "ok"  # ok, busy, garbage
    aggregates: str = "ok"  # ok, missing, not_found
    system_info: str = "ok"  # ok, unsupported
    config_error: str = ""  # a config.json read that fails: boom


@dataclass
class Gateway(FakeSession):
    sites: Dict[str, Site] = field(default_factory=dict)

    def __post_init__(self) -> None:
        FakeSession.__init__(self)
        self.log: List[Tuple[str, str, str]] = []
        self.envelopes: List[pb.MessageEnvelope] = []
        self.inflight = 0
        self.max_inflight = 0

    def request(self, method: str, url: str, **kwargs: Any) -> _RequestContext:
        host, _, path = url.removeprefix("https://").partition("/")
        self.log.append((method, host, "/" + path))
        self.requests[(method, url)].append(Call(kwargs))
        answer = self.respond(method, self.sites[host], "/" + path, kwargs)

        async def delayed() -> Answer:
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)
            await asyncio.sleep(0)
            self.inflight -= 1
            return answer

        return _RequestContext(Answer(callback=delayed))

    def respond(self, method: str, site: Site, path: str, kwargs: Dict[str, Any]) -> Answer:  # noqa: PLR0911
        headers = kwargs.get("headers") or {}
        if not site.up:
            return Answer(exception=aiohttp.ClientConnectionError())
        if path == "/api/status":
            return Answer(status=site.status_code, body=b"{}")
        if path == "/api/login/Basic":
            body = json.dumps({"token": "TOKEN"}).encode() if site.login == 200 else b""
            return Answer(status=site.login, body=body, cookies={"AuthCookie": "COOKIE"})
        if path == "/api/meters/aggregates":
            if site.aggregates == "not_found":
                return Answer(status=404)
            return Answer(body=json.dumps(AGGREGATES if site.aggregates == "ok" else {"site": {}}).encode())
        if path == "/tedapi/din":
            if "Authorization" not in headers and not (site.signed == "ok" and not site.needs_login):
                return Answer(status=403)
            return Answer(body=DIN.encode())
        if path == "/tedapi/v1":
            return self.wifi_answer(site, kwargs)
        assert path == "/tedapi/v1r", path
        return self.signed_answer(site, kwargs)

    def read(self, site: Site, envelope: pb.MessageEnvelope) -> pb.MessageEnvelope:
        self.envelopes.append(envelope)
        answer = pb.MessageEnvelope()
        if envelope.WhichOneof("payload") == "common":
            if site.system_info == "unsupported":
                answer.common.error_response.status.code = 12
            else:
                answer.common.get_system_info_response.version.text = FIRMWARE
            return answer
        assert envelope.filestore.readFileRequest.name == "config.json"
        answer.filestore.readFileResponse.file.blob = json.dumps(CONFIG).encode()
        return answer

    def signed_answer(self, site: Site, kwargs: Dict[str, Any]) -> Answer:  # noqa: PLR0911
        cookie = (kwargs.get("headers") or {}).get("Cookie", "")
        if site.needs_login and "AuthCookie" not in cookie:
            return Answer(status=401)
        mode = site.signed
        if mode == "denied":
            return Answer(status=401)
        if mode == "busy":
            return Answer(status=429)
        if mode == "timeout":
            return Answer(exception=asyncio.TimeoutError())
        if mode == "garbage":
            return Answer(body=b"\xff\xff\xff\xff")
        if mode == "boom":
            return Answer(exception=RuntimeError("a bug"))
        routable = pb.RoutableMessage()
        routable.ParseFromString(kwargs["data"])
        reply = pb.RoutableMessage()
        if mode in ("rejected", "fault"):
            fault = pb.MESSAGEFAULT_ERROR_UNKNOWN_KEY_ID if mode == "rejected" else pb.MESSAGEFAULT_ERROR_TIMEOUT
            reply.signed_message_status.message_fault = fault
        elif mode == "pending":
            reply.protobuf_message_as_bytes = b"authorization not verified"
        else:
            envelope = pb.MessageEnvelope()
            envelope.ParseFromString(routable.protobuf_message_as_bytes)
            if site.config_error and envelope.WhichOneof("payload") == "filestore":
                return Answer(exception=RuntimeError("a bug"))
            reply.protobuf_message_as_bytes = self.read(site, envelope).SerializeToString()
        return Answer(body=reply.SerializeToString())

    def wifi_answer(self, site: Site, kwargs: Dict[str, Any]) -> Answer:
        if site.wifi == "busy":
            return Answer(status=503)
        if site.wifi == "garbage":
            return Answer(body=b"\xff\xff\xff\xff")
        wrapper = pb.Message()
        wrapper.ParseFromString(kwargs["data"])
        reply = pb.Message()
        reply.message.CopyFrom(self.read(site, wrapper.message))
        return Answer(body=reply.SerializeToString())

    def paths(self, host: str = HOST) -> List[str]:
        return [f"{method} {path}" for method, where, path in self.log if where == host]


def gateway(*, home: Optional[Site] = None, wifi: Optional[Site] = None) -> Gateway:
    return Gateway({HOST: home or Site(), WIFI: wifi or Site()})


def statuses(report: DoctorReport) -> Dict[str, str]:
    return {check.name: check.status.value for check in report.checks}


def assert_read_only_and_sequential(site: Gateway) -> None:
    assert site.max_inflight == 1
    for envelope in site.envelopes:
        assert not is_command(envelope)
        assert envelope.WhichOneof("payload") != "filestore" or envelope.filestore.WhichOneof("message") == (
            "readFileRequest"
        )
    assert {method for method, _, _ in site.log} <= {"GET", "POST"}
    assert all(
        path in ("/api/login/Basic", "/tedapi/v1r", "/tedapi/v1") for method, _, path in site.log if method == "POST"
    )


# ── The recommendation branches ─────────────────────────────────────


async def test_signed_without_login_is_preferred(key: RsaKey) -> None:
    site = gateway()
    report = await diagnose(
        site,
        HOST,
        key=key,
        gw_pwd=GW_PWD,
        wifi_host=WIFI,
        timeout=1.0,  # type: ignore[arg-type]
    )
    assert [check.name for check in report.checks] == ALL
    assert set(statuses(report).values()) == {"ok"}
    assert report.ok and report.din == DIN
    assert report.powerwall_options == {
        "host": HOST,
        "key": True,
        "customer_login": False,
        "din": True,
        "gw_pwd": True,
        "wifi_host": WIFI,
        "wifi_v1r_fallback": True,
    }
    text = report.recommendation
    assert "without the customer login" in text and "wifi_v1r_fallback=True" in text and "follower" in text
    assert "lifetime energy counters" in text and "customer password" in text
    # One request each, one after another, in the order of the checks.
    assert site.paths(HOST) == [
        "GET /api/status",  # reachable
        "POST /api/login/Basic",  # customer_login (the only login)
        "GET /tedapi/din",  # signed_with_login learns the DIN
        "POST /tedapi/v1r",  # ... and reads config.json
        "POST /tedapi/v1r",  # signed_without_login (the DIN learned above)
        "GET /api/meters/aggregates",  # classic_api
        "POST /tedapi/v1r",  # firmware
    ]
    assert site.paths(WIFI) == ["POST /tedapi/v1", "POST /tedapi/v1r"]
    assert report.check("firmware").detail == f"firmware {FIRMWARE}: a Powerwall 3"  # type: ignore[union-attr]
    assert_read_only_and_sequential(site)


async def test_signed_with_login_when_the_gateway_insists_on_it(key: RsaKey) -> None:
    site = gateway(home=Site(needs_login=True))
    report = await diagnose(site, HOST, key=key, password=PASSWORD)  # type: ignore[arg-type]
    assert statuses(report) == {
        "reachable": "ok",
        "customer_login": "ok",
        "signed_with_login": "ok",
        "signed_without_login": "failed",
        "gateway_wifi": "skipped",
        "wifi_failover": "skipped",
        "classic_api": "ok",
        "firmware": "ok",
    }
    refused = report.check("signed_without_login")
    assert refused is not None and refused.error == "CustomerLoginRequiredError"
    assert "insists on the customer login" in refused.detail
    assert report.powerwall_options == {"host": HOST, "key": True, "customer_login": True, "password": True}
    assert report.ok and "with the customer login" in report.recommendation
    assert_read_only_and_sequential(site)


async def test_signed_with_login_uses_gw_pwd_when_no_password_is_given(key: RsaKey) -> None:
    site = gateway(home=Site(needs_login=True))
    report = await diagnose(site, HOST, key=key, gw_pwd=GW_PWD)  # type: ignore[arg-type]
    assert report.powerwall_options == {
        "host": HOST,
        "key": True,
        "customer_login": True,
        "gw_pwd": True,
        "wifi_host": HOST,
    }
    login = report.check("customer_login")
    assert login is not None and "last 5 characters of the gateway Wi-Fi password" in login.detail
    assert GW_PWD not in login.detail and CUSTOMER_FROM_GW not in login.detail
    # gateway_wifi on the host itself: this machine may be on the gateway's own Wi-Fi.
    assert report.check("gateway_wifi").status is CheckStatus.OK  # type: ignore[union-attr]
    assert report.powerwall_options["wifi_host"] == HOST


async def test_the_customer_login_is_the_last_5_characters_of_gw_pwd() -> None:
    site = gateway()
    await diagnose(site, HOST, gw_pwd=GW_PWD)  # type: ignore[arg-type]
    sent = site.sent("POST", f"https://{HOST}/api/login/Basic")
    assert sent["json"]["password"] == CUSTOMER_FROM_GW
    explicit = gateway()
    await diagnose(explicit, HOST, gw_pwd=GW_PWD, password=PASSWORD)  # type: ignore[arg-type]
    assert explicit.sent("POST", f"https://{HOST}/api/login/Basic")["json"]["password"] == PASSWORD


async def test_gateway_wifi_only_is_the_read_only_set_up() -> None:
    site = gateway()
    report = await diagnose(site, WIFI, gw_pwd=GW_PWD)  # type: ignore[arg-type]
    assert statuses(report) == {
        "reachable": "ok",
        "customer_login": "ok",
        "signed_with_login": "skipped",
        "signed_without_login": "skipped",
        "gateway_wifi": "ok",
        "wifi_failover": "skipped",
        "classic_api": "ok",
        "firmware": "ok",
    }
    assert report.powerwall_options == {"host": WIFI, "gw_pwd": True}
    assert "read-only" in report.recommendation and "register a key" in report.recommendation
    assert report.ok
    assert_read_only_and_sequential(site)


async def test_gateway_wifi_with_a_key_that_does_not_work_says_why(key: RsaKey) -> None:
    site = gateway(home=Site(signed="rejected"), wifi=Site(signed="rejected"))
    report = await diagnose(site, HOST, key=key, gw_pwd=GW_PWD, wifi_host=WIFI)  # type: ignore[arg-type]
    assert report.powerwall_options == {"host": WIFI, "gw_pwd": True}
    assert "Changing settings needs a working key" in report.recommendation
    assert "isn't registered" in report.recommendation


async def test_nothing_works_names_the_first_failed_check() -> None:
    site = gateway(home=Site(up=False))
    report = await diagnose(site, HOST)  # type: ignore[arg-type]
    assert not report.ok and report.powerwall_options == {}
    reachable = report.check("reachable")
    assert reachable is not None and reachable.error == "ClientConnectionError"
    assert statuses(report) == {"reachable": "failed", **{name: "skipped" for name in ALL[1:]}}
    assert report.recommendation.startswith("Nothing works yet. Fix this first (reachable)")
    assert site.paths(HOST) == ["GET /api/status"]


async def test_nothing_tried_says_what_is_needed() -> None:
    site = gateway()
    report = await diagnose(site, HOST)  # type: ignore[arg-type]
    assert not report.ok and report.powerwall_options == {}
    assert statuses(report)["reachable"] == "ok"
    assert "give the registered key (key=)" in report.recommendation and "gw_pwd=" in report.recommendation


async def test_a_login_alone_does_not_read_the_gateway() -> None:
    site = gateway()
    report = await diagnose(site, HOST, password=PASSWORD)  # type: ignore[arg-type]
    assert not report.ok and statuses(report)["customer_login"] == "ok"
    assert report.recommendation.startswith("The customer login works, but")


async def test_a_key_with_nothing_to_learn_the_din_from(key: RsaKey) -> None:
    site = gateway()
    report = await diagnose(site, HOST, key=key)  # type: ignore[arg-type]
    assert not report.ok
    assert statuses(report)["signed_without_login"] == "skipped"
    assert "Nothing was tried with the key" in report.recommendation


# ── Each check ──────────────────────────────────────────────────────


async def test_reachable_any_http_answer_counts() -> None:
    report = await diagnose(gateway(home=Site(status_code=404)), HOST)  # type: ignore[arg-type]
    check = report.check("reachable")
    assert check is not None and check.status is CheckStatus.OK and "HTTP 404" in check.detail


async def test_reachable_timeout_is_a_failed_check() -> None:
    class Slow(Gateway):
        def respond(self, method: str, site: Site, path: str, kwargs: Dict[str, Any]) -> Answer:
            return Answer(exception=asyncio.TimeoutError())

    report = await diagnose(Slow({HOST: Site()}), HOST)  # type: ignore[arg-type]
    check = report.check("reachable")
    assert check is not None and check.status is CheckStatus.FAILED and check.error == "TimeoutError"
    assert check.detail.startswith("nothing answered")


@pytest.mark.parametrize(
    ("site", "error", "words"),
    [
        (Site(login=401), "GatewayAuthError", "refused the customer password"),
        (Site(login=429), "GatewayBusyError", "rate limiting"),
        (Site(login=500), "UnexpectedResponseError", "could not be understood"),
    ],
)
async def test_customer_login_failures(site: Site, error: str, words: str) -> None:
    report = await diagnose(gateway(home=site), HOST, password=PASSWORD)  # type: ignore[arg-type]
    check = report.check("customer_login")
    assert check is not None and check.status is CheckStatus.FAILED
    assert (check.error, words in check.detail) == (error, True)
    assert statuses(report)["classic_api"] == "skipped"


async def test_customer_login_with_a_key_is_the_one_signed_transports_login(key: RsaKey) -> None:
    site = gateway(home=Site(login=401))
    report = await diagnose(site, HOST, key=key, password=PASSWORD)  # type: ignore[arg-type]
    check = report.check("customer_login")
    assert check is not None and check.error == "GatewayAuthError"
    assert statuses(report)["signed_with_login"] == "skipped"
    assert report.check("signed_with_login").detail == "needs the customer login to be accepted first"  # type: ignore[union-attr]


async def test_customer_login_connection_error() -> None:
    class Down(Gateway):
        def respond(self, method: str, site: Site, path: str, kwargs: Dict[str, Any]) -> Answer:
            if path == "/api/login/Basic":
                return Answer(exception=asyncio.TimeoutError())
            return super().respond(method, site, path, kwargs)

    report = await diagnose(Down({HOST: Site()}), HOST, password=PASSWORD)  # type: ignore[arg-type]
    check = report.check("customer_login")
    assert check is not None and check.error == "GatewayConnectionError"
    assert "no connection" in check.detail


@pytest.mark.parametrize(
    ("mode", "error", "words"),
    [
        ("rejected", "KeyNotAuthorizedError", "isn't registered on this gateway"),
        ("pending", "KeyPendingVerificationError", "not verified yet"),
        ("busy", "GatewayBusyError", "rate limiting"),
        ("fault", "MessageFaultError", "MESSAGEFAULT_ERROR_TIMEOUT"),
        ("timeout", "GatewayConnectionError", "no connection"),
        ("garbage", "UnexpectedResponseError", "could not be understood"),
        ("denied", "GatewayAuthError", "refused the customer password"),
    ],
)
async def test_signed_failures_are_explained(key: RsaKey, mode: str, error: str, words: str) -> None:
    site = gateway(home=Site(signed=mode))
    report = await diagnose(site, HOST, key=key, password=PASSWORD, din=DIN)  # type: ignore[arg-type]
    for name in ("signed_with_login", "signed_without_login"):
        check = report.check(name)
        assert check is not None and check.status is CheckStatus.FAILED, name
        if name == "signed_with_login" or mode != "denied":
            assert (check.error, words in check.detail) == (error, True), (name, check)
    assert not report.ok and report.powerwall_options == {}
    assert report.recommendation.startswith("Nothing works yet. Fix this first (signed_with_login)")
    assert "registration" in report.recommendation or mode != "rejected"


async def test_key_not_registered_mentions_the_tesla_cloud(key: RsaKey) -> None:
    report = await diagnose(gateway(home=Site(signed="rejected")), HOST, key=key, password=PASSWORD)  # type: ignore[arg-type]
    check = report.check("signed_with_login")
    assert check is not None and "Tesla cloud" in check.detail and "registration" in check.detail


async def test_signed_without_login_denied_means_the_login_is_required(key: RsaKey) -> None:
    report = await diagnose(gateway(home=Site(signed="denied")), HOST, key=key, din=DIN)  # type: ignore[arg-type]
    check = report.check("signed_without_login")
    assert check is not None and check.error == "CustomerLoginRequiredError"
    assert statuses(report)["signed_with_login"] == "skipped"


async def test_signed_without_login_is_skipped_without_a_din(key: RsaKey) -> None:
    site = gateway()
    report = await diagnose(site, HOST, key=key)  # type: ignore[arg-type]
    check = report.check("signed_without_login")
    assert check is not None and check.status is CheckStatus.SKIPPED
    assert "needs the gateway's DIN" in check.detail and "logged-in or Wi-Fi-password" in check.detail
    assert site.paths(HOST) == ["GET /api/status"]


async def test_a_given_din_is_used_without_asking(key: RsaKey) -> None:
    site = gateway()
    report = await diagnose(site, HOST, key=key, din=DIN)  # type: ignore[arg-type]
    assert report.check("signed_without_login").status is CheckStatus.OK  # type: ignore[union-attr]
    assert "GET /tedapi/din" not in site.paths(HOST)
    assert report.din == DIN


async def test_the_din_learned_over_the_wifi_is_used_for_the_failover(key: RsaKey) -> None:
    site = gateway(home=Site(needs_login=True))
    report = await diagnose(site, HOST, key=key, gw_pwd=GW_PWD, wifi_host=WIFI)  # type: ignore[arg-type]
    # The Wi-Fi read learned nothing new (the login did), the failover reuses it.
    assert site.paths(WIFI).count("GET /tedapi/din") == 0
    assert report.check("wifi_failover").status is CheckStatus.OK  # type: ignore[union-attr]


async def test_the_din_is_learned_over_the_wifi_when_nothing_else_knows_it(key: RsaKey) -> None:
    site = gateway(home=Site(up=False))
    report = await diagnose(site, HOST, key=key, gw_pwd=GW_PWD, wifi_host=WIFI)  # type: ignore[arg-type]
    assert statuses(report) == {
        "reachable": "failed",
        "customer_login": "skipped",
        "signed_with_login": "skipped",
        "signed_without_login": "skipped",  # the DIN wasn't known yet
        "gateway_wifi": "ok",
        "wifi_failover": "ok",  # the DIN the Wi-Fi read learned
        "classic_api": "skipped",
        "firmware": "ok",
    }
    assert report.din == DIN and site.paths(WIFI).count("GET /tedapi/din") == 1


async def test_the_key_working_on_the_wifi_address_only_is_recommended_there(key: RsaKey) -> None:
    site = gateway(home=Site(up=False))
    report = await diagnose(site, HOST, key=key, gw_pwd=GW_PWD, wifi_host=WIFI)  # type: ignore[arg-type]
    assert report.ok
    assert report.powerwall_options == {
        "host": WIFI,
        "key": True,
        "customer_login": False,
        "din": True,
        "gw_pwd": True,
        "wifi_host": WIFI,
    }
    assert "only on the Wi-Fi address" in report.recommendation


async def test_the_key_with_login_working_on_the_wifi_address_only(key: RsaKey) -> None:
    site = gateway(home=Site(up=True, signed="rejected"))
    report = await diagnose(site, HOST, key=key, password=PASSWORD, wifi_host=WIFI)  # type: ignore[arg-type]
    assert report.check("wifi_failover").status is CheckStatus.OK  # type: ignore[union-attr]
    assert report.powerwall_options == {"host": WIFI, "key": True, "customer_login": True, "password": True}


@pytest.mark.parametrize(("mode", "error"), [("busy", "GatewayBusyError"), ("garbage", "UnexpectedResponseError")])
async def test_gateway_wifi_failures(mode: str, error: str) -> None:
    site = gateway(wifi=Site(wifi=mode))
    report = await diagnose(site, WIFI, gw_pwd=GW_PWD)  # type: ignore[arg-type]
    check = report.check("gateway_wifi")
    assert check is not None and check.status is CheckStatus.FAILED and check.error == error
    assert not report.ok


async def test_gateway_wifi_wrong_password() -> None:
    class Strict(Gateway):
        def wifi_answer(self, site: Site, kwargs: Dict[str, Any]) -> Answer:
            return Answer(status=401)

    # On the gateway's own Wi-Fi address, or with wifi_host given, the refusal stands alone.
    for arguments in ((WIFI_HOST, {}), (HOST, {"wifi_host": WIFI_HOST})):
        report = await diagnose(Strict({WIFI_HOST: Site(), HOST: Site()}), arguments[0], gw_pwd=GW_PWD, **arguments[1])  # type: ignore[arg-type]
        check = report.check("gateway_wifi")
        assert check is not None and check.error == "GatewayAuthError"
        assert check.detail == "the gateway refused the gateway Wi-Fi password"
    # On another address with no wifi_host given, the Wi-Fi address is suggested.
    report = await diagnose(Strict({HOST: Site()}), HOST, gw_pwd=GW_PWD)  # type: ignore[arg-type]
    check = report.check("gateway_wifi")
    assert check is not None and check.error == "GatewayAuthError"
    assert check.detail.startswith("the gateway refused the gateway Wi-Fi password") and "try wifi_host" in check.detail


async def test_wifi_failover_is_tried_the_way_the_recommended_set_up_uses_it(key: RsaKey) -> None:
    # The home address works without the login, the Wi-Fi address insists on it.
    site = gateway(wifi=Site(needs_login=True))
    report = await diagnose(site, HOST, key=key, gw_pwd=GW_PWD, wifi_host=WIFI)  # type: ignore[arg-type]
    assert report.check("signed_without_login").status is CheckStatus.OK  # type: ignore[union-attr]
    check = report.check("wifi_failover")
    # Recommending customer_login=False with wifi_v1r_fallback=True would promise a failover that can't work.
    assert check is not None and check.error == "CustomerLoginRequiredError"
    assert "POST /api/login/Basic" not in site.paths(WIFI)
    assert report.powerwall_options["customer_login"] is False
    assert "wifi_v1r_fallback" not in report.powerwall_options
    assert "wifi_v1r_fallback" not in report.recommendation


async def test_gateway_wifi_is_skipped_without_a_password_or_when_the_host_is_down() -> None:
    report = await diagnose(gateway(), HOST)  # type: ignore[arg-type]
    check = report.check("gateway_wifi")
    assert check is not None and check.status is CheckStatus.SKIPPED and "gw_pwd=" in check.detail
    down = await diagnose(gateway(home=Site(up=False)), HOST, gw_pwd=GW_PWD)  # type: ignore[arg-type]
    assert down.check("gateway_wifi").detail == "the gateway did not answer at its address"  # type: ignore[union-attr]


async def test_wifi_failover_without_the_login_needs_a_din(key: RsaKey) -> None:
    site = gateway(home=Site(up=False))
    report = await diagnose(site, HOST, key=key, wifi_host=WIFI)  # type: ignore[arg-type]
    check = report.check("wifi_failover")
    assert check is not None and check.status is CheckStatus.SKIPPED and "DIN" in check.detail


async def test_wifi_failover_without_the_login_with_a_din(key: RsaKey) -> None:
    site = gateway(home=Site(up=False))
    report = await diagnose(site, HOST, key=key, wifi_host=WIFI, din=DIN)  # type: ignore[arg-type]
    check = report.check("wifi_failover")
    assert check is not None and check.status is CheckStatus.OK and "without the customer login" in check.detail
    assert report.ok


@pytest.mark.parametrize(
    ("kwargs", "words"),
    [({}, "needs the registered key"), ({"wifi_host": ""}, "Wi-Fi address"), ({"wifi_host": HOST}, "different")],
)
async def test_wifi_failover_is_skipped_without_its_inputs(key: RsaKey, kwargs: Dict[str, str], words: str) -> None:
    given: Dict[str, Any] = {} if not kwargs else {"key": key, **kwargs}
    report = await diagnose(gateway(), HOST, **given)  # type: ignore[arg-type]
    check = report.check("wifi_failover")
    assert check is not None and check.status is CheckStatus.SKIPPED and words in check.detail


async def test_wifi_failover_failure(key: RsaKey) -> None:
    site = gateway(wifi=Site(signed="rejected"))
    report = await diagnose(site, HOST, key=key, password=PASSWORD, wifi_host=WIFI)  # type: ignore[arg-type]
    check = report.check("wifi_failover")
    assert check is not None and check.error == "KeyNotAuthorizedError"
    assert "wifi_v1r_fallback" not in report.powerwall_options


@pytest.mark.parametrize(("mode", "error"), [("not_found", "NotAvailableError"), ("missing", "NotAvailableError")])
async def test_classic_api_failures(mode: str, error: str) -> None:
    site = gateway(home=Site(aggregates=mode))
    report = await diagnose(site, HOST, password=PASSWORD)  # type: ignore[arg-type]
    check = report.check("classic_api")
    assert check is not None and check.status is CheckStatus.FAILED and check.error == error


async def test_classic_api_is_skipped_without_a_login() -> None:
    report = await diagnose(gateway(), HOST)  # type: ignore[arg-type]
    assert report.check("classic_api").detail == "needs the customer login to be accepted first"  # type: ignore[union-attr]


async def test_firmware_failure_keeps_the_model(key: RsaKey) -> None:
    site = gateway(home=Site(system_info="unsupported"))
    report = await diagnose(site, HOST, key=key, password=PASSWORD)  # type: ignore[arg-type]
    check = report.check("firmware")
    assert check is not None and check.status is CheckStatus.FAILED and check.error == "NotSupportedError"
    assert check.detail.endswith("(a Powerwall 3)")
    assert report.ok  # the firmware check doesn't decide it


async def test_firmware_reports_a_site_without_a_powerwall_3(key: RsaKey, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(CONFIG, "battery_blocks", [{"type": "Powerwall2"}, "odd"])
    report = await diagnose(gateway(), HOST, key=key, password=PASSWORD)  # type: ignore[arg-type]
    assert report.check("firmware").detail == f"firmware {FIRMWARE}: no Powerwall 3 listed in config.json"  # type: ignore[union-attr]


async def test_firmware_is_skipped_when_nothing_could_be_read() -> None:
    report = await diagnose(gateway(), HOST)  # type: ignore[arg-type]
    assert report.check("firmware").status is CheckStatus.SKIPPED  # type: ignore[union-attr]


async def test_firmware_is_read_on_the_first_connection_that_worked(key: RsaKey) -> None:
    # The signed connection with login fails; the one without the login reads.
    site = gateway(home=Site(signed="ok"))
    report = await diagnose(site, HOST, key=key, din=DIN)  # type: ignore[arg-type]
    assert report.check("firmware").status is CheckStatus.OK  # type: ignore[union-attr]
    assert site.paths(HOST) == ["GET /api/status", "POST /tedapi/v1r", "POST /tedapi/v1r"]


# ── The report ──────────────────────────────────────────────────────


async def test_the_report_holds_no_secret_and_the_din_only_when_asked(key: RsaKey) -> None:
    site = gateway()
    report = await diagnose(
        site,
        HOST,
        key=key,
        gw_pwd=GW_PWD,
        password=PASSWORD,
        wifi_host=WIFI,  # type: ignore[arg-type]
    )
    plain = json.dumps(report.to_dict())
    for secret in (GW_PWD, PASSWORD, CUSTOMER_FROM_GW, DIN, SERIAL, SITE, "TOKEN", "COOKIE"):
        assert secret not in plain
    assert "din" not in report.to_dict()
    assert report.to_dict(show_din=True)["din"] == DIN
    assert report.to_dict()["ok"] is True
    assert report.to_dict()["checks"][0] == {
        "name": "reachable",
        "status": "ok",
        "detail": "the gateway answers over HTTPS (HTTP 200)",
        "error": "",
    }
    assert report.check("nope") is None


async def test_a_failing_report_holds_no_secret_either(key: RsaKey) -> None:
    site = gateway(home=Site(signed="rejected"))
    report = await diagnose(site, HOST, key=key, gw_pwd=GW_PWD, din=DIN)  # type: ignore[arg-type]
    plain = json.dumps(report.to_dict())
    assert not any(secret in plain for secret in (GW_PWD, CUSTOMER_FROM_GW, DIN, SERIAL, SITE))


async def test_a_bug_is_not_swallowed(key: RsaKey) -> None:
    site = gateway(home=Site(signed="boom"))
    with pytest.raises(RuntimeError, match="a bug"):
        await diagnose(site, HOST, key=key, din=DIN)  # type: ignore[arg-type]


async def test_a_bug_in_the_reachable_check_is_not_swallowed() -> None:
    class Bug(Gateway):
        def respond(self, method: str, site: Site, path: str, kwargs: Dict[str, Any]) -> Answer:
            return Answer(exception=RuntimeError("a bug"))

    with pytest.raises(RuntimeError, match="a bug"):
        await diagnose(Bug({HOST: Site()}), HOST)  # type: ignore[arg-type]


def test_an_unknown_library_error_gets_a_plain_sentence() -> None:
    assert _explain(TedapiError("secret details")) == "the gateway could not be read"


async def test_unusable_arguments() -> None:
    with pytest.raises(ValueError, match="address"):
        await diagnose(gateway(), "")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timeout"):
        await diagnose(gateway(), HOST, timeout=0)  # type: ignore[arg-type]


# ── The options are accepted by Powerwall ───────────────────────────


async def test_every_recommendations_options_build_a_powerwall(key: RsaKey) -> None:
    runs: List[DoctorReport] = [
        await diagnose(
            gateway(),
            HOST,
            key=key,
            gw_pwd=GW_PWD,
            wifi_host=WIFI,
            timeout=1.0,  # type: ignore[arg-type]
        ),
        await diagnose(gateway(home=Site(needs_login=True)), HOST, key=key, password=PASSWORD),  # type: ignore[arg-type]
        await diagnose(gateway(home=Site(needs_login=True)), HOST, key=key, gw_pwd=GW_PWD, wifi_host=WIFI),  # type: ignore[arg-type]
        await diagnose(gateway(), WIFI, gw_pwd=GW_PWD),  # type: ignore[arg-type]
        await diagnose(gateway(), WIFI, gw_pwd=GW_PWD, key=key),  # type: ignore[arg-type]
    ]
    assert len({tuple(sorted(run.powerwall_options)) for run in runs}) >= 4
    dummies: Dict[str, Any] = {"key": key, "password": "CUSTOMER", "gw_pwd": GW_PWD, "din": "DUMMY-DIN"}
    for run in runs:
        assert run.ok
        options = {
            name: dummies.get(name, value) if value is True else value for name, value in run.powerwall_options.items()
        }
        host = options.pop("host")
        Powerwall(FakeSession(), host, **options)  # type: ignore[arg-type]

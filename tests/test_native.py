"""NativeApi against a fake session."""

from __future__ import annotations

import asyncio

import aiohttp
import pytest

from aiopytedapi import native
from aiopytedapi.exceptions import (
    GatewayAuthError,
    GatewayBusyError,
    GatewayConnectionError,
    NotAvailableError,
    UnexpectedResponseError,
)
from aiopytedapi.native import NativeApi

from .fakes import FakeSession

HOST = "192.0.2.10"
LOGIN = f"https://{HOST}/api/login/Basic"
AGGREGATES = f"https://{HOST}/api/meters/aggregates"


def api(http: FakeSession) -> NativeApi:
    return NativeApi(http, HOST, "ABCDE")  # type: ignore[arg-type]


async def test_get_logs_in_once() -> None:
    http = FakeSession()
    http.post(LOGIN, payload={"token": "T1"})
    http.get(AGGREGATES, payload={"site": {}}, repeat=True)
    client = api(http)
    assert await client.get("/api/meters/aggregates") == {"site": {}}
    assert await client.get("/api/meters/aggregates") == {"site": {}}
    assert len(http.requests[("POST", LOGIN)]) == 1
    assert http.sent("POST", LOGIN)["json"]["password"] == "ABCDE"
    assert http.sent("GET", AGGREGATES)["headers"] == {"Authorization": "Bearer T1"}


async def test_adopted_token_is_used_without_a_login() -> None:
    http = FakeSession()
    http.get(AGGREGATES, payload={"site": {}})
    client = api(http)
    client.adopt_token("FROM-SIGNED")
    assert await client.get("/api/meters/aggregates") == {"site": {}}
    assert ("POST", LOGIN) not in http.requests
    assert http.sent("GET", AGGREGATES)["headers"] == {"Authorization": "Bearer FROM-SIGNED"}


async def test_refused_adopted_token_leads_to_one_login() -> None:
    http = FakeSession()
    http.post(LOGIN, payload={"token": "OWN"})
    http.get(AGGREGATES, status=401)
    http.get(AGGREGATES, payload={"a": 1})
    client = api(http)
    client.adopt_token("FROM-SIGNED")
    assert await client.get("/api/meters/aggregates") == {"a": 1}
    assert len(http.requests[("POST", LOGIN)]) == 1
    assert http.sent("GET", AGGREGATES, 1)["headers"]["Authorization"] == "Bearer OWN"


def test_adopt_token_needs_a_token() -> None:
    with pytest.raises(ValueError, match="token"):
        api(FakeSession()).adopt_token("")


async def test_relogin_when_refused_or_expired(monkeypatch: pytest.MonkeyPatch) -> None:
    http = FakeSession()
    http.post(LOGIN, payload={"token": "T1"})
    http.post(LOGIN, payload={"token": "T2"})
    http.post(LOGIN, payload={"token": "T3"})
    http.get(AGGREGATES, status=401)
    http.get(AGGREGATES, payload={"a": 1}, repeat=True)
    client = api(http)
    assert await client.get("/api/meters/aggregates") == {"a": 1}
    assert http.sent("GET", AGGREGATES, 1)["headers"]["Authorization"] == "Bearer T2"
    clock = native.time.monotonic() + native.TOKEN_LIFETIME + 1
    monkeypatch.setattr(native.time, "monotonic", lambda: clock)
    await client.get("/api/meters/aggregates")
    assert http.sent("GET", AGGREGATES, 2)["headers"]["Authorization"] == "Bearer T3"


async def test_refused_twice() -> None:
    http = FakeSession()
    http.post(LOGIN, payload={"token": "T1"}, repeat=True)
    http.get(AGGREGATES, status=403, repeat=True)
    with pytest.raises(GatewayAuthError):
        await api(http).get("/api/meters/aggregates")


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"status": 404}, NotAvailableError),
        ({"body": b"<html>"}, NotAvailableError),
        ({"payload": [1]}, NotAvailableError),
        ({"status": 503}, GatewayBusyError),
        ({"exception": aiohttp.ClientConnectionError()}, GatewayConnectionError),
        ({"exception": asyncio.TimeoutError()}, GatewayConnectionError),
    ],
)
async def test_get_failures(answer: dict, error: type) -> None:  # type: ignore[type-arg]
    http = FakeSession()
    http.post(LOGIN, payload={"token": "T1"})
    http.get(AGGREGATES, **answer)
    with pytest.raises(error):
        await api(http).get("/api/meters/aggregates")


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"status": 401}, GatewayAuthError),
        ({"status": 429}, GatewayBusyError),
        ({"status": 500}, UnexpectedResponseError),
        ({"body": b"nope"}, UnexpectedResponseError),
        ({"payload": {"token": ""}}, UnexpectedResponseError),
        ({"payload": ["x"]}, UnexpectedResponseError),
    ],
)
async def test_login_failures(answer: dict, error: type) -> None:  # type: ignore[type-arg]
    http = FakeSession()
    http.post(LOGIN, **answer)
    with pytest.raises(error):
        await api(http).login()


def test_needs_password() -> None:
    with pytest.raises(ValueError, match="customer password"):
        NativeApi(FakeSession(), HOST, "")  # type: ignore[arg-type]

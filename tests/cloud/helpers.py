"""Helpers for the Tesla cloud tests: an httpx client on a
:class:`httpx.MockTransport` that answers from queues per (method, URL), as
tests/fakes.py's FakeSession does for aiohttp, and records what was sent.
No test reaches Tesla."""

from __future__ import annotations

import base64
import json
import urllib.parse
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

import httpx

from aiopytedapi.cloud import OwnerApi, OwnerToken


@dataclass
class Answer:
    status: int = 200
    body: bytes = b""
    exception: Optional[BaseException] = None
    callback: Optional[Callable[[], Awaitable[Answer]]] = None
    repeat: bool = False


class MockTesla:
    """Queued answers per (method, URL without query); ``client`` is the
    httpx client to pass to the code under test."""

    def __init__(self) -> None:
        self._answers: dict[tuple[str, str], list[Answer]] = defaultdict(list)
        self.requests: dict[tuple[str, str], list[httpx.Request]] = defaultdict(list)
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def add(
        self,
        method: str,
        url: str,
        *,
        status: int = 200,
        body: bytes = b"",
        payload: Any = None,
        exception: Optional[BaseException] = None,
        callback: Optional[Callable[[], Awaitable[Answer]]] = None,
        repeat: bool = False,
    ) -> None:
        if payload is not None:
            body = json.dumps(payload).encode()
        self._answers[(method, url)].append(Answer(status, body, exception, callback, repeat))

    def post(self, url: str, **kwargs: Any) -> None:
        self.add("POST", url, **kwargs)

    def get(self, url: str, **kwargs: Any) -> None:
        self.add("GET", url, **kwargs)

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        key = (request.method, str(request.url).split("?", 1)[0])
        self.requests[key].append(request)
        queue = self._answers[key]
        if not queue:
            raise AssertionError(f"unexpected request: {key[0]} {key[1]}")
        answer = queue[0] if queue[0].repeat else queue.pop(0)
        if answer.callback is not None:
            answer = await answer.callback()
        if answer.exception is not None:
            raise answer.exception
        return httpx.Response(answer.status, content=answer.body)

    def sent(self, method: str, url: str, index: int = 0) -> dict[str, Any]:
        """What a request carried: "headers", "timeout" (httpx's per-phase
        dict), and when present "params", "json" and "data" (a form)."""
        request = self.requests[(method, url)][index]
        sent: dict[str, Any] = {"headers": request.headers, "timeout": request.extensions["timeout"]}
        if request.url.params:
            sent["params"] = dict(request.url.params)
        content_type = request.headers.get("content-type", "")
        if content_type == "application/json":
            sent["json"] = json.loads(request.content)
        elif content_type == "application/x-www-form-urlencoded":
            sent["data"] = dict(urllib.parse.parse_qsl(request.content.decode()))
        return sent


__all__ = ["Answer", "MockTesla"]

OWNER = "https://owner-api.teslamotors.com"
TOKEN_URL = "https://auth.tesla.com/oauth2/v3/token"
PRODUCTS = f"{OWNER}/api/1/products"
SITE_ID = 1234567
OTHER_SITE_ID = 7654321
DIN = "1232100-00-E--TG0123456789AB"
OTHER_DIN = "1232100-00-E--TG9876543210ZZ"

BATTERY = {"energy_site_id": SITE_ID, "resource_type": "battery", "gateway_id": DIN, "site_name": "Home"}
OTHER_BATTERY = {
    "energy_site_id": OTHER_SITE_ID,
    "resource_type": "battery",
    "gateway_id": OTHER_DIN,
    "site_name": "Cabin",
}
SOLAR = {"energy_site_id": 555, "resource_type": "solar", "site_name": "Barn"}
VEHICLE = {"vehicle_id": 99, "display_name": "Car"}


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def jwt(claims: dict[str, Any]) -> str:
    """An unsigned JWT with these claims."""
    return ".".join([b64url(b'{"alg":"none"}'), b64url(json.dumps(claims).encode()), "sig"])


CODE_EXCHANGE_AT = jwt({"aud": ["https://owner-api.teslamotors.com/"], "x-enc": "x"})
REFRESHED_AT = jwt({"aud": "https://auth.tesla.com/"})


def token(access: str = "AT1", refresh: str = "RT1", expires_at: int = 0) -> OwnerToken:
    return OwnerToken(access_token=access, refresh_token=refresh, expires_at=expires_at)


def products(*entries: dict[str, Any]) -> dict[str, Any]:
    return {"response": list(entries)}


def site_url(endpoint: str, site_id: int = SITE_ID) -> str:
    return f"{OWNER}/api/1/energy_sites/{site_id}/{endpoint}"


def make_api(mock_http: MockTesla, tok: OwnerToken | str | None = None, **kwargs: Any) -> OwnerApi:
    return OwnerApi(mock_http.client, token() if tok is None else tok, **kwargs)


def command_ok(message: str = "Updated") -> dict[str, Any]:
    return {"response": {"code": 201, "message": message}}

"""The gateway's classic local API (``/api/...``), with the customer login.

Powerwall 3 firmware still serves a few classic endpoints behind the customer
login, among them ``/api/meters/aggregates`` with the lifetime energy
counters TEDAPI doesn't carry, and ``/api/status`` with the gateway's start
time. :class:`NativeApi` logs in for a session token, reuses it for up to 50
minutes, and logs in again once when the gateway refuses it.

Ported from pypowerwall's TEDAPI native API helpers (MIT, Copyright (c)
Jason A. Cox and contributors; see NOTICE).
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Dict, Optional

import aiohttp

from ._sync import LazyLock
from .exceptions import (
    GatewayAuthError,
    GatewayBusyError,
    GatewayConnectionError,
    NotAvailableError,
    UnexpectedResponseError,
)
from .transport import DEFAULT_TIMEOUT

#: Seconds a customer session token is reused before logging in again.
TOKEN_LIFETIME = 3000.0
_DENIED = (401, 403)
_BUSY = (429, 503)


class NativeApi:
    """GET requests to one gateway's classic ``/api`` endpoints, logged in as
    the customer. ``password`` is the customer password (by default the last
    5 characters of the gateway's Wi-Fi password)."""

    def __init__(
        self, session: aiohttp.ClientSession, host: str, password: str, *, timeout: float = DEFAULT_TIMEOUT
    ) -> None:
        if not password:
            raise ValueError("the classic API needs the customer password")
        self._session = session
        self.host = host
        self._password = password
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._token: Optional[str] = None
        self._token_time = 0.0
        self._lock = LazyLock()

    async def _request(self, method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
        try:
            async with self._session.request(
                method, f"https://{self.host}{path}", ssl=False, timeout=self._timeout, **kwargs
            ) as resp:
                return resp.status, await resp.read()
        except asyncio.TimeoutError as err:
            raise GatewayConnectionError(f"no answer from the gateway within {self._timeout.total} s") from err
        except aiohttp.ClientError as err:
            raise GatewayConnectionError(f"could not reach the gateway: {type(err).__name__}") from err

    async def login(self) -> None:
        """Log in as the customer for a session token."""
        status, body = await self._request(
            "POST",
            "/api/login/Basic",
            json={
                "username": "customer",
                "password": self._password,
                "email": "nobody@nowhere.com",
                "clientInfo": {"timezone": "UTC"},
            },
        )
        if status in _DENIED:
            raise GatewayAuthError("the gateway refused the customer password")
        if status in _BUSY:
            raise GatewayBusyError(f"the gateway is rate limiting requests (HTTP {status})")
        if status != 200:
            raise UnexpectedResponseError(f"customer login failed (HTTP {status})")
        try:
            token = json.loads(body).get("token")
        except (ValueError, AttributeError) as err:
            raise UnexpectedResponseError("the login answer could not be decoded") from err
        if not isinstance(token, str) or not token:
            raise UnexpectedResponseError("the login answer has no token")
        self._token = token
        self._token_time = time.monotonic()

    def adopt_token(self, token: str) -> None:
        """Use a session token another connection to the same gateway just
        got from a customer login, instead of logging in again. The gateway
        refusing it later leads to one login of this object's own."""
        if not token:
            raise ValueError("token must not be empty")
        self._token = token
        self._token_time = time.monotonic()

    def _token_fresh(self) -> bool:
        return self._token is not None and time.monotonic() - self._token_time < TOKEN_LIFETIME

    async def get(self, path: str) -> Dict[str, Any]:
        """GET ``path`` (e.g. ``/api/meters/aggregates``) and return its JSON
        object. Raises NotAvailableError when the gateway doesn't serve it."""
        async with self._lock:
            for attempt in (1, 2):
                if not self._token_fresh():
                    await self.login()
                status, body = await self._request("GET", path, headers={"Authorization": f"Bearer {self._token}"})
                if status in _DENIED and attempt == 1:
                    self._token = None  # stale, or issued by another gateway: log in again once
                    continue
                break
        if status in _BUSY:
            raise GatewayBusyError(f"the gateway is rate limiting requests (HTTP {status})")
        if status in _DENIED:
            raise GatewayAuthError(f"the gateway refused {path} (HTTP {status})")
        if status != 200:
            raise NotAvailableError(f"{path} is not available (HTTP {status})")
        try:
            data = json.loads(body)
        except ValueError as err:
            raise NotAvailableError(f"{path} did not answer with JSON") from err
        if not isinstance(data, dict):
            raise NotAvailableError(f"{path} did not answer with an object")
        return data


__all__ = ["TOKEN_LIFETIME", "NativeApi"]

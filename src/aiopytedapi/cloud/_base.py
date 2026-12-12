"""What the Owner API and the Fleet API clients share: the token, the refresh
lock, the refresh-and-retry on HTTP 401, the mapping of error statuses to
exceptions, and the product list. A backend supplies its name (for messages),
its headers and how its token is refreshed.

Nothing here logs a token, an email, a URL or a site ID.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any, Mapping, Optional

import httpx

from .._sync import LazyLock
from . import _http
from .api import DEFAULT_TIMEOUT, DEFAULT_USER_AGENT, EnergySite, TokenCallback
from .auth import DEFAULT_AUTH_TIMEOUT, OwnerToken
from .exceptions import (
    CloudAuthError,
    CloudBusyError,
    CloudError,
    CloudResponseError,
    CloudTokenRejectedError,
)

_LOGGER = logging.getLogger(__name__)
_BUSY = (429, 503)


class CloudApiBase:
    """Token handling and request plumbing for a cloud backend. Subclasses
    set ``_NAME`` ("Owner API"), and implement :meth:`_headers` and
    :meth:`_refresh_request`."""

    _NAME = "cloud API"

    def __init__(
        self,
        client: httpx.AsyncClient,
        token: OwnerToken | str,
        *,
        base_url: str,
        timeout: float = DEFAULT_TIMEOUT,
        auth_timeout: float = DEFAULT_AUTH_TIMEOUT,
        on_token_update: Optional[TokenCallback] = None,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self._client = client
        self._token = OwnerToken(access_token=token, refresh_token="") if isinstance(token, str) else token
        self.base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._auth_timeout = auth_timeout
        self._on_token_update = on_token_update
        self._user_agent = user_agent
        self._refresh_lock = LazyLock()

    @property
    def token(self) -> OwnerToken:
        """The current token (it changes when it is refreshed)."""
        return self._token

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError  # pragma: no cover - every backend overrides it

    async def _refresh_request(self, refresh_token: str) -> OwnerToken:
        """Ask Tesla for new tokens with ``refresh_token``."""
        raise NotImplementedError  # pragma: no cover - every backend overrides it

    # ── Token refresh ────────────────────────────────────────────────

    async def _refresh(self) -> OwnerToken:
        if not self._token.refresh_token:
            raise CloudAuthError("the access token was refused and there is no refresh token: sign in again")
        token = await self._refresh_request(self._token.refresh_token)
        self._token = token
        _LOGGER.debug("Refreshed the %s access token", self._NAME)
        if self._on_token_update is not None:
            pending = self._on_token_update(token)
            if inspect.isawaitable(pending):
                await pending
        return token

    async def refresh(self) -> OwnerToken:
        """Refresh the access token now and return the new token."""
        async with self._refresh_lock:
            return await self._refresh()

    async def _refresh_unless_changed(self, used: OwnerToken) -> None:
        """Refresh, unless another request already replaced ``used``."""
        async with self._refresh_lock:
            if self._token is used:
                await self._refresh()

    async def refresh_if_expiring(self, within: float) -> bool:
        """Refresh the access token when it expires within ``within`` seconds
        (and can be refreshed), so no request gets HTTP 401 for it first.
        Returns whether it was refreshed."""
        used = self._token
        if not used.refresh_token or not used.expires_within(within):
            return False
        async with self._refresh_lock:
            if self._token is not used:
                return False
            await self._refresh()
        return True

    # ── Requests ─────────────────────────────────────────────────────

    async def _send(
        self, method: str, path: str, params: Mapping[str, str | int] | None, json_body: Any
    ) -> _http.Reply:
        return await _http.request(
            self._client,
            method,
            f"{self.base_url}/{path.lstrip('/')}",
            timeout=self._timeout,
            headers=self._headers(),
            params=params,
            json_body=json_body,
        )

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        json: Any = None,
    ) -> Any:
        """One API call (``path`` relative to the API base, e.g.
        ``api/1/products``); returns the decoded JSON answer (None for an
        empty one).

        A missing access token is refreshed first; an HTTP 401 answer makes
        one refresh and one retry. Raises :class:`CloudAuthError` (401),
        :class:`CloudTokenRejectedError` (403), :class:`CloudBusyError` (429,
        503), :class:`CloudError` for other error statuses (``status`` set)
        and :class:`CloudResponseError` for an answer that isn't JSON."""
        if not self._token.access_token:
            if not self._token.refresh_token:
                raise CloudAuthError(f"no {self._NAME} token: sign in again")
            await self._refresh_unless_changed(self._token)
        used = self._token
        reply = await self._send(method, path, params, json)
        if reply.status == 401 and used.refresh_token:
            _LOGGER.info("The %s refused the access token (HTTP 401): refreshing it and retrying", self._NAME)
            await self._refresh_unless_changed(used)
            reply = await self._send(method, path, params, json)
        return self._check(reply)

    def _check(self, reply: _http.Reply) -> Any:
        status = reply.status
        name = self._NAME
        if status == 401:
            raise CloudAuthError(_http.with_detail(f"{name} rejected the token (HTTP 401)", reply.data), status)
        if status == 403:
            raise CloudTokenRejectedError(_http.with_detail(f"{name} refused the token (HTTP 403)", reply.data), status)
        if status in _BUSY:
            raise CloudBusyError(_http.with_detail(f"{name} is busy (HTTP {status})", reply.data), status)
        if status >= 400:
            raise CloudError(_http.with_detail(f"{name} HTTP {status}", reply.data), status)
        if not reply.json_ok:
            raise CloudResponseError(f"{name} answer could not be decoded (HTTP {status})", status)
        return reply.data

    # ── Products ─────────────────────────────────────────────────────

    async def products(self) -> list[dict[str, Any]]:
        """The account's products (``GET api/1/products``): vehicles, energy
        sites and Wall Connectors."""
        data = await self.request("GET", "api/1/products")
        products = data.get("response") if isinstance(data, dict) else None
        if not isinstance(products, list):
            raise CloudResponseError("the product list has no response list")
        return [product for product in products if isinstance(product, dict)]

    async def energy_sites(self) -> list[EnergySite]:
        """Every product with an energy site ID, in Tesla's order."""
        sites = (EnergySite.from_product(product) for product in await self.products())
        return [site for site in sites if site is not None]

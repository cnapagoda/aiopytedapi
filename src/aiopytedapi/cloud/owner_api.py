"""The Tesla Owner API (owner-api.teslamotors.com): authenticated requests,
with the access token refreshed once when Tesla answers HTTP 401, and the
account's energy sites.

The request handling follows TeslaPy (MIT, Tim Dorssers) as vendored and
patched by pypowerwall (MIT, Jason A. Cox): the same base URL, the same
``X-Tesla-User-Agent`` header, a refresh-and-retry on 401, and Tesla's own
``error`` fields in error messages.

Tokens are data: the client starts from an :class:`OwnerToken` and tells the
caller about each refreshed one through ``on_token_update`` so it can be
saved. Nothing here logs a token, an email, a URL or a site ID.
"""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Optional, Union

import httpx

from .._sync import LazyLock
from . import _http
from .auth import DEFAULT_AUTH_TIMEOUT, SSO_BASE_URL, OwnerToken, refresh_session_token
from .exceptions import (
    CloudAuthError,
    CloudBusyError,
    CloudError,
    CloudResponseError,
    CloudTokenRejectedError,
)

_LOGGER = logging.getLogger(__name__)

OWNER_API_BASE = "https://owner-api.teslamotors.com"
#: The X-Tesla-User-Agent TeslaPy sends.
APP_USER_AGENT = "TeslaApp/4.10.0"
DEFAULT_USER_AGENT = "aiopytedapi"
DEFAULT_TIMEOUT = 10.0
_BUSY = (429, 503)

#: Called with each refreshed token, to save it. It may be a plain function
#: or an async one, which is awaited. Either runs in the event loop: do file
#: I/O in an async one (such as ``save_token_async``).
TokenCallback = Callable[[OwnerToken], Union[Awaitable[None], None]]


@dataclass(frozen=True, repr=False)
class EnergySite:
    """One energy site of the account (an Owner API product with an
    ``energy_site_id``).

    ``din`` is the site's gateway ID ("" when Tesla gives none);
    ``site_name`` is None when the site has no name. ``repr`` hides the IDs."""

    site_id: int
    din: str
    site_name: str | None
    resource_type: str | None

    @property
    def name(self) -> str:
        """The site's name, or its ID when it has none."""
        return self.site_name or str(self.site_id)

    @classmethod
    def from_product(cls, product: Mapping[str, Any]) -> EnergySite | None:
        """The site in a product list entry, or None for a product that is
        not an energy site."""
        raw_id = product.get("energy_site_id")
        if raw_id is None or isinstance(raw_id, bool):
            return None
        try:
            site_id = int(raw_id)
        except (TypeError, ValueError):
            return None
        name = product.get("site_name")
        kind = product.get("resource_type")
        return cls(
            site_id=site_id,
            din=str(product.get("gateway_id") or ""),
            site_name=str(name) if name else None,
            resource_type=str(kind) if kind else None,
        )

    def __repr__(self) -> str:
        return f"EnergySite(resource_type={self.resource_type!r})"


class OwnerApi:
    """Requests to the Owner API with one account's token.

    ``token`` is an :class:`OwnerToken` (or a bare access token string, which
    can't be refreshed). ``sso_base_url`` is where it is refreshed: the
    ``url`` saved with it. ``on_token_update`` is told about every refreshed
    token (an async function is awaited). ``client`` must speak HTTP/2 (see
    :func:`~aiopytedapi.cloud.new_client`); it is the caller's and is never
    closed here.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        token: OwnerToken | str,
        *,
        sso_base_url: str = SSO_BASE_URL,
        base_url: str = OWNER_API_BASE,
        timeout: float = DEFAULT_TIMEOUT,
        auth_timeout: float = DEFAULT_AUTH_TIMEOUT,
        on_token_update: Optional[TokenCallback] = None,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self._client = client
        self._token = OwnerToken(access_token=token, refresh_token="") if isinstance(token, str) else token
        self.sso_base_url = sso_base_url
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

    # ── Token refresh ────────────────────────────────────────────────

    async def _refresh(self) -> OwnerToken:
        if not self._token.refresh_token:
            raise CloudAuthError("the access token was refused and there is no refresh token: sign in again")
        token = await refresh_session_token(
            self._client,
            self._token.refresh_token,
            sso_base_url=self.sso_base_url,
            timeout=self._auth_timeout,
        )
        self._token = token
        _LOGGER.debug("Refreshed the Owner API access token")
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

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token.access_token}",
            "X-Tesla-User-Agent": APP_USER_AGENT,
            "User-Agent": self._user_agent,
        }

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
        """One Owner API call (``path`` relative to the API base, e.g.
        ``api/1/products``); returns the decoded JSON answer (None for an
        empty one).

        A missing access token is refreshed first; an HTTP 401 answer makes
        one refresh and one retry. Raises :class:`CloudAuthError` (401),
        :class:`CloudTokenRejectedError` (403), :class:`CloudBusyError` (429,
        503), :class:`CloudError` for other error statuses (``status`` set)
        and :class:`CloudResponseError` for an answer that isn't JSON."""
        if not self._token.access_token:
            if not self._token.refresh_token:
                raise CloudAuthError("no Owner API token: sign in again")
            await self._refresh_unless_changed(self._token)
        used = self._token
        reply = await self._send(method, path, params, json)
        if reply.status == 401 and used.refresh_token:
            _LOGGER.info("The Owner API refused the access token (HTTP 401): refreshing it and retrying")
            await self._refresh_unless_changed(used)
            reply = await self._send(method, path, params, json)
        return self._check(reply)

    @staticmethod
    def _check(reply: _http.Reply) -> Any:
        status = reply.status
        if status == 401:
            raise CloudAuthError(_http.with_detail("Owner API rejected the token (HTTP 401)", reply.data), status)
        if status == 403:
            raise CloudTokenRejectedError(
                _http.with_detail("Owner API refused the token (HTTP 403)", reply.data), status
            )
        if status in _BUSY:
            raise CloudBusyError(_http.with_detail(f"Owner API is busy (HTTP {status})", reply.data), status)
        if status >= 400:
            raise CloudError(_http.with_detail(f"Owner API HTTP {status}", reply.data), status)
        if not reply.json_ok:
            raise CloudResponseError(f"Owner API answer could not be decoded (HTTP {status})", status)
        return reply.data

    # ── Products ─────────────────────────────────────────────────────

    async def products(self) -> list[dict[str, Any]]:
        """The account's products (``GET api/1/products``, TeslaPy's
        PRODUCT_LIST): vehicles, energy sites and Wall Connectors."""
        data = await self.request("GET", "api/1/products")
        products = data.get("response") if isinstance(data, dict) else None
        if not isinstance(products, list):
            raise CloudResponseError("the product list has no response list")
        return [product for product in products if isinstance(product, dict)]

    async def energy_sites(self) -> list[EnergySite]:
        """Every product with an energy site ID, in Tesla's order."""
        sites = (EnergySite.from_product(product) for product in await self.products())
        return [site for site in sites if site is not None]


__all__ = [
    "APP_USER_AGENT",
    "DEFAULT_TIMEOUT",
    "OWNER_API_BASE",
    "EnergySite",
    "OwnerApi",
    "TokenCallback",
]

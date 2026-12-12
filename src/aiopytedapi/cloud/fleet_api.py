"""Tesla's official Fleet API as a second cloud backend, next to the Owner
API: the same requests, token refresh and error handling, so an
:class:`~aiopytedapi.cloud.site.EnergySiteClient` can use either.

The Fleet API needs the user's own registered developer application (a client
ID, and a client secret for the sign-in's code exchange) and a token with the
energy scopes. Registering the application as a partner account (a domain
with a public key, once, per region) is done by the developer on Tesla's
side and is not handled here.

The region base URLs, scopes, token requests and sign-in link follow
pypowerwall's ``fleetapi`` module (MIT, Jason A. Cox): a form-encoded refresh
and a code exchange that sends the client secret and the region's audience.
The token requests go to ``fleet-auth.prd.vn.cloud.tesla.com``, the host
Tesla's Fleet API documentation requires for them (pypowerwall uses
``auth.tesla.com``); pass ``token_url`` for another one, such as China's. The
Fleet API's sign-in uses no PKCE.

Site reads through :class:`FleetApi` were tried against Tesla with an existing
token; the sign-in link, the code exchange and the refresh were not completed
against Tesla. Nothing here logs a token, a code, the client secret,
a URL or a site ID, and the client secret is not kept after the exchange.
"""

from __future__ import annotations

import secrets
import urllib.parse
from dataclasses import dataclass, field
from typing import Optional

import httpx

from . import _http
from ._base import CloudApiBase
from .api import DEFAULT_TIMEOUT, DEFAULT_USER_AGENT, TokenCallback
from .auth import AUTH_URL_PATH, DEFAULT_AUTH_TIMEOUT, REGION_HOSTS, OwnerToken, _check_token_reply
from .exceptions import CloudAuthError

#: The Fleet API's base URL per region: North America and Asia-Pacific,
#: Europe/Middle East/Africa, and China.
FLEET_API_BASE_URLS = {
    "na": "https://fleet-api.prd.na.vn.cloud.tesla.com",
    "eu": "https://fleet-api.prd.eu.vn.cloud.tesla.com",
    "cn": "https://fleet-api.prd.cn.vn.cloud.tesla.cn",
}
#: Where a refresh token or an authorization code is exchanged for tokens.
FLEET_AUTH_TOKEN_URL = "https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/token"  # noqa: S105 - a URL, not a secret
#: The scopes of a Fleet API token for energy sites.
FLEET_SCOPES = "openid offline_access energy_device_data energy_cmds"


# ── Sign-in ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class FleetLoginRequest:
    """A Fleet API sign-in link. ``state`` checks that the callback belongs to
    this link (pass it to :func:`~aiopytedapi.cloud.auth.parse_callback`).
    There is no PKCE verifier: the code exchange uses the client secret."""

    url: str
    state: str = field(repr=False)


def build_fleet_auth_url(
    client_id: str,
    redirect_uri: str,
    *,
    scopes: str = FLEET_SCOPES,
    region: str = "us",
    state: Optional[str] = None,
) -> FleetLoginRequest:
    """The Tesla sign-in link for a developer application.

    ``redirect_uri`` must be one registered for the application. ``region``
    picks the sign-in host: "us" (auth.tesla.com) or "cn" (auth.tesla.cn); it
    is not the Fleet API region. ``state`` is generated when not given.
    Raises ValueError for an empty client ID or redirect URI, or an unknown
    region."""
    if not client_id:
        raise ValueError("client_id must not be empty")
    if not redirect_uri:
        raise ValueError("redirect_uri must not be empty")
    host = REGION_HOSTS.get(region)
    if host is None:
        raise ValueError(f"unknown sign-in region {region!r}: use one of {', '.join(REGION_HOSTS)}")
    state = state or secrets.token_urlsafe(32)
    params = {
        "client_id": client_id,
        "locale": "en-US",
        "prompt": "login",
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scopes,
        "state": state,
    }
    return FleetLoginRequest(f"{host}{AUTH_URL_PATH}?{urllib.parse.urlencode(params)}", state)


def _require_https(url: str, what: str) -> None:
    if not url.startswith("https://"):
        raise ValueError(f"the {what} must be an https URL")


async def exchange_fleet_code(
    client: httpx.AsyncClient,
    code: str,
    *,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    audience: str,
    scopes: str = FLEET_SCOPES,
    token_url: str = FLEET_AUTH_TOKEN_URL,
    timeout: float = DEFAULT_AUTH_TIMEOUT,
) -> OwnerToken:
    """Swap an authorization code for tokens, as the application: the request
    carries the client secret, which is used for this call only.

    ``audience`` is the Fleet API base URL of the user's region. Codes work
    once. Raises :class:`CloudAuthError` when Tesla refuses the code or
    answers without a refresh token, and ValueError for an empty argument or
    a ``token_url`` that is not https."""
    for name, value in (
        ("code", code),
        ("client_id", client_id),
        ("client_secret", client_secret),
        ("redirect_uri", redirect_uri),
        ("audience", audience),
    ):
        if not value:
            raise ValueError(f"{name} must not be empty")
    _require_https(token_url, "token URL")
    reply = await _http.request(
        client,
        "POST",
        token_url,
        timeout=timeout,
        headers={"Accept": "application/json"},
        form={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "audience": audience,
            "redirect_uri": redirect_uri,
            "scope": scopes,
        },
    )
    data = _check_token_reply(reply, "token exchange")
    if not isinstance(data.get("refresh_token"), str) or not data["refresh_token"]:
        raise CloudAuthError("Tesla's answer to the token exchange has no refresh token")
    if not isinstance(data.get("access_token"), str) or not data["access_token"]:
        raise CloudAuthError("Tesla's answer to the token exchange has no access token")
    return OwnerToken.from_response(data)


async def refresh_fleet_token(
    client: httpx.AsyncClient,
    refresh_token: str,
    *,
    client_id: str,
    token_url: str = FLEET_AUTH_TOKEN_URL,
    timeout: float = DEFAULT_AUTH_TIMEOUT,
) -> OwnerToken:
    """New tokens from a Fleet API refresh token (a form-encoded request with
    the application's client ID, no secret). The refresh token is kept when
    Tesla doesn't send a new one. Raises :class:`CloudAuthError` when Tesla
    refuses it or answers without an access token."""
    reply = await _http.request(
        client,
        "POST",
        token_url,
        timeout=timeout,
        headers={"Accept": "application/json"},
        form={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": refresh_token},
    )
    data = _check_token_reply(reply, "token refresh")
    if not isinstance(data.get("access_token"), str) or not data["access_token"]:
        raise CloudAuthError("Tesla's answer to the token refresh has no access token")
    return OwnerToken.from_response(data, refresh_token=refresh_token)


# ── The API ─────────────────────────────────────────────────────────


class FleetApi(CloudApiBase):
    """Requests to Tesla's Fleet API with one user's token, with the same
    surface and behaviour as :class:`~aiopytedapi.cloud.owner_api.OwnerApi`.

    ``token`` is an :class:`OwnerToken` (or a bare access token string, which
    can't be refreshed) obtained with the developer application ``client_id``.
    ``region`` ("na", "eu" or "cn") picks the base URL; ``base_url`` replaces
    it. The token is refreshed at ``token_url``. ``on_token_update`` is told
    about every refreshed token (an async function is awaited). ``client`` is
    the caller's and is never closed here. The token refresh is not tried
    against Tesla.

    Raises ValueError for an empty ``client_id``, an unknown ``region``
    without ``base_url``, or a non-https ``token_url``."""

    _NAME = "Fleet API"

    def __init__(
        self,
        client: httpx.AsyncClient,
        token: OwnerToken | str,
        *,
        client_id: str,
        region: str = "na",
        base_url: Optional[str] = None,
        token_url: str = FLEET_AUTH_TOKEN_URL,
        timeout: float = DEFAULT_TIMEOUT,
        auth_timeout: float = DEFAULT_AUTH_TIMEOUT,
        on_token_update: Optional[TokenCallback] = None,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        if not client_id:
            raise ValueError("client_id must not be empty")
        if base_url is None:
            if region not in FLEET_API_BASE_URLS:
                raise ValueError(f"unknown Fleet API region {region!r}: use one of {', '.join(FLEET_API_BASE_URLS)}")
            base_url = FLEET_API_BASE_URLS[region]
        _require_https(token_url, "token URL")
        super().__init__(
            client,
            token,
            base_url=base_url,
            timeout=timeout,
            auth_timeout=auth_timeout,
            on_token_update=on_token_update,
            user_agent=user_agent,
        )
        self._client_id = client_id
        self.token_url = token_url

    async def _refresh_request(self, refresh_token: str) -> OwnerToken:
        return await refresh_fleet_token(
            self._client,
            refresh_token,
            client_id=self._client_id,
            token_url=self.token_url,
            timeout=self._auth_timeout,
        )

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token.access_token}", "User-Agent": self._user_agent}


__all__ = [
    "FLEET_API_BASE_URLS",
    "FLEET_AUTH_TOKEN_URL",
    "FLEET_SCOPES",
    "FleetApi",
    "FleetLoginRequest",
    "build_fleet_auth_url",
    "exchange_fleet_code",
    "refresh_fleet_token",
]

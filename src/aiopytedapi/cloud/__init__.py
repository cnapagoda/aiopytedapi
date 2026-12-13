"""The Tesla cloud side: Owner API sign-in, the energy-site client, and
registering a signed-connection key with a Powerwall through Tesla.

Ported to asyncio from pypowerwall (MIT, Jason A. Cox) and the TeslaPy it
vendors (MIT, Tim Dorssers). Every network call goes through an
:class:`httpx.AsyncClient` the caller provides, with a timeout. Tesla
requires HTTP/2 here, so the client must have ``http2=True``: use
:func:`open_client` or :func:`new_client` (HTTP/2, TLS 1.2 at most via :func:`tesla_ssl_context`).
Building a client reads CA certificates: :func:`open_client` does that in a
worker thread, so it is safe on Home Assistant's event loop. This package
needs ``httpx[http2]``; the rest of aiopytedapi does not import it::

    client = await open_client()
    login = build_auth_url()
    # ... the user signs in at login.url and pastes the callback URL ...
    token = await exchange_code(client, parse_callback(pasted, login.state), login.code_verifier)
    api = OwnerApi(client, token, on_token_update=save_somewhere)  # or FleetApi, the official API
    site = EnergySiteClient(api)
    await site.set_storm_watch(True)
    state = await register_key(api, (await site.connect()).site_id, rsa_key)

Tokens are data (:class:`OwnerToken`); :mod:`aiopytedapi.cloud.token_file`
reads and writes pypowerwall's ``.pypowerwall.auth`` and ``.pypowerwall.site``
files. Errors derive from :class:`CloudError`, a
:class:`~aiopytedapi.exceptions.TedapiError`.
"""

from __future__ import annotations

from ._http import new_client, open_client, tesla_ssl_context
from .api import CloudApi, TokenCallback
from .auth import (
    CLIENT_ID,
    REDIRECT_URI,
    SCOPES,
    SSO_BASE_URL,
    LoginRequest,
    OwnerToken,
    build_auth_url,
    email_from_token,
    exchange_code,
    looks_like_code_exchange_token,
    parse_callback,
    refresh_access_token,
    refresh_session_token,
)
from .exceptions import (
    CloudAuthError,
    CloudBusyError,
    CloudCommandError,
    CloudConnectionError,
    CloudError,
    CloudResponseError,
    CloudSiteNotFoundError,
    CloudTokenMissingError,
    CloudTokenRejectedError,
)
from .fleet_api import (
    FLEET_API_BASE_URLS,
    FLEET_AUTH_TOKEN_URL,
    FLEET_SCOPES,
    FleetApi,
    FleetLoginRequest,
    build_fleet_auth_url,
    exchange_fleet_code,
    refresh_fleet_token,
)
from .owner_api import OWNER_API_BASE, EnergySite, OwnerApi
from .registration import (
    KEY_PENDING,
    KEY_REMOVED,
    KEY_TIMEOUT,
    KEY_VERIFIED,
    KeyState,
    check_key_state,
    key_state,
    key_state_name,
    list_authorized_clients,
    register_key,
    wait_for_key_state,
)
from .relay import RELAY_SIGNATURE_LIFETIME, CloudRelayTransport
from .site import (
    GRID_EXPORT_RULES,
    HISTORY_KINDS,
    HISTORY_PERIODS,
    EnergySiteClient,
    SiteHistory,
)
from .token_file import (
    AUTH_FILE,
    SITE_FILE,
    load_token,
    load_token_async,
    read_site_file,
    read_site_file_async,
    read_token_cache,
    remove_token,
    remove_token_async,
    save_token,
    save_token_async,
    write_site_file,
    write_site_file_async,
)

__all__ = [
    "AUTH_FILE",
    "CLIENT_ID",
    "FLEET_API_BASE_URLS",
    "FLEET_AUTH_TOKEN_URL",
    "FLEET_SCOPES",
    "GRID_EXPORT_RULES",
    "HISTORY_KINDS",
    "HISTORY_PERIODS",
    "KEY_PENDING",
    "KEY_REMOVED",
    "KEY_TIMEOUT",
    "KEY_VERIFIED",
    "OWNER_API_BASE",
    "REDIRECT_URI",
    "RELAY_SIGNATURE_LIFETIME",
    "SCOPES",
    "SITE_FILE",
    "SSO_BASE_URL",
    "CloudApi",
    "CloudAuthError",
    "CloudBusyError",
    "CloudCommandError",
    "CloudConnectionError",
    "CloudError",
    "CloudRelayTransport",
    "CloudResponseError",
    "CloudSiteNotFoundError",
    "CloudTokenMissingError",
    "CloudTokenRejectedError",
    "EnergySite",
    "EnergySiteClient",
    "FleetApi",
    "FleetLoginRequest",
    "KeyState",
    "LoginRequest",
    "OwnerApi",
    "OwnerToken",
    "SiteHistory",
    "TokenCallback",
    "build_auth_url",
    "build_fleet_auth_url",
    "check_key_state",
    "email_from_token",
    "exchange_code",
    "exchange_fleet_code",
    "key_state",
    "key_state_name",
    "list_authorized_clients",
    "load_token",
    "load_token_async",
    "looks_like_code_exchange_token",
    "new_client",
    "open_client",
    "parse_callback",
    "read_site_file",
    "read_site_file_async",
    "read_token_cache",
    "refresh_access_token",
    "refresh_fleet_token",
    "refresh_session_token",
    "register_key",
    "remove_token",
    "remove_token_async",
    "save_token",
    "save_token_async",
    "tesla_ssl_context",
    "wait_for_key_state",
    "write_site_file",
    "write_site_file_async",
]

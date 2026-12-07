"""The Tesla cloud side: Owner API sign-in, the energy-site client, and
registering a signed-connection key with a Powerwall through Tesla.

Ported to asyncio from pypowerwall (MIT, Jason A. Cox) and the TeslaPy it
vendors (MIT, Tim Dorssers). Every network call goes through an
:class:`httpx.AsyncClient` the caller provides, with a timeout. Tesla
requires HTTP/2 here, so the client must have ``http2=True``: use
:func:`new_client` (HTTP/2, TLS 1.2 at most via :func:`tesla_ssl_context`).
Building a client reads CA certificates, so in Home Assistant make it in an
executor. This package needs ``httpx[http2]``; the rest of aiopytedapi does
not import it::

    client = new_client()
    login = build_auth_url()
    # ... the user signs in at login.url and pastes the callback URL ...
    token = await exchange_code(client, parse_callback(pasted, login.state), login.code_verifier)
    api = OwnerApi(client, token, on_token_update=save_somewhere)
    site = EnergySiteClient(api)
    await site.set_storm_watch(True)
    state = await register_key(api, (await site.connect()).site_id, rsa_key)

Tokens are data (:class:`OwnerToken`); :mod:`aiopytedapi.cloud.token_file`
reads and writes pypowerwall's ``.pypowerwall.auth`` and ``.pypowerwall.site``
files. Errors derive from :class:`CloudError`, a
:class:`~aiopytedapi.exceptions.TedapiError`.
"""

from __future__ import annotations

from ._http import new_client, tesla_ssl_context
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
from .site import GRID_EXPORT_RULES, EnergySiteClient
from .token_file import (
    AUTH_FILE,
    SITE_FILE,
    load_token,
    read_site_file,
    read_token_cache,
    remove_token,
    save_token,
    write_site_file,
)

__all__ = [
    "AUTH_FILE",
    "CLIENT_ID",
    "GRID_EXPORT_RULES",
    "KEY_PENDING",
    "KEY_REMOVED",
    "KEY_TIMEOUT",
    "KEY_VERIFIED",
    "OWNER_API_BASE",
    "REDIRECT_URI",
    "SCOPES",
    "SITE_FILE",
    "SSO_BASE_URL",
    "CloudAuthError",
    "CloudBusyError",
    "CloudCommandError",
    "CloudConnectionError",
    "CloudError",
    "CloudResponseError",
    "CloudSiteNotFoundError",
    "CloudTokenMissingError",
    "CloudTokenRejectedError",
    "EnergySite",
    "EnergySiteClient",
    "KeyState",
    "LoginRequest",
    "OwnerApi",
    "OwnerToken",
    "build_auth_url",
    "check_key_state",
    "email_from_token",
    "exchange_code",
    "key_state",
    "key_state_name",
    "list_authorized_clients",
    "load_token",
    "looks_like_code_exchange_token",
    "new_client",
    "parse_callback",
    "read_site_file",
    "read_token_cache",
    "refresh_access_token",
    "refresh_session_token",
    "register_key",
    "remove_token",
    "save_token",
    "tesla_ssl_context",
    "wait_for_key_state",
    "write_site_file",
]

"""Tesla account sign-in for the Owner API: OAuth 2.0 authorization code
with PKCE, the code exchange, token refresh, and the account email from the
ID token.

The same client (``ownerapi``), scopes, redirect URI and token endpoints as
pypowerwall's ``tesla_auth`` module (MIT, Jason A. Cox), which follows Adrian
Kumpf's tesla_auth. The refresh that renews a running session follows TeslaPy
(MIT, Tim Dorssers), as vendored by pypowerwall.

Sign-in is two steps:

    login = build_auth_url()
    # The user opens login.url, signs in, and pastes the tesla://auth/callback
    # URL the sign-in ends on.
    code = parse_callback(pasted, login.state)
    async with await open_client() as client:  # HTTP/2, TLS 1.2 at most
        token = await exchange_code(client, code, login.code_verifier)

Tokens are data: :class:`OwnerToken` is returned and accepted, and the
caller decides where to keep it (:mod:`aiopytedapi.cloud.token_file` reads
and writes pypowerwall's token file). Nothing here logs a token, a code or an
email address.

Tesla's Owner API is known to be picky about how a token was made: tokens
from a sign-in in an ordinary browser (rather than an app-style PKCE sign-in)
and tokens minted over some TLS 1.3 handshakes get HTTP 403 from it.
Tesla requires HTTP/2 for these endpoints: pass an :class:`httpx.AsyncClient`
made by :func:`~aiopytedapi.cloud.new_client` (or one with ``http2=True`` and
:func:`~aiopytedapi.cloud.tesla_ssl_context`).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import secrets
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Mapping

import httpx

from . import _http
from .exceptions import CloudAuthError, CloudBusyError, CloudError, CloudResponseError

_LOGGER = logging.getLogger(__name__)

CLIENT_ID = "ownerapi"
AUTH_URL_PATH = "/oauth2/v3/authorize"
TOKEN_URL_PATH = "/oauth2/v3/token"  # noqa: S105 - a URL path, not a secret
REDIRECT_URI = "tesla://auth/callback"
#: The Owner API needs no energy scopes; it only accepts access tokens from a
#: code exchange (or a refresh of a session that started with one).
SCOPES = "openid email offline_access"
REGION_HOSTS = {
    "us": "https://auth.tesla.com",
    "cn": "https://auth.tesla.cn",
}
#: The SSO base URL pypowerwall stores with a token (``url`` in the token file).
SSO_BASE_URL = "https://auth.tesla.com/"
#: Access token lifetime assumed when Tesla's answer doesn't give one (8 h).
DEFAULT_EXPIRES_IN = 28800
DEFAULT_AUTH_TIMEOUT = 30.0
_BUSY = (429, 503)


# ── Tokens ──────────────────────────────────────────────────────────


def _jwt_claims(token: str) -> dict[str, Any]:
    """The claims of a JWT, unverified (never trusted for anything but
    display and heuristics)."""
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    padded = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(padded))
    except (binascii.Error, ValueError):
        return {}
    return claims if isinstance(claims, dict) else {}


def email_from_token(id_token: str) -> str:
    """The account email in an ID token (``email``, or ``data.email``), or
    "" when it has none. No network."""
    if not isinstance(id_token, str):
        return ""
    claims = _jwt_claims(id_token)
    email = claims.get("email")
    if not email:
        data = claims.get("data")
        email = data.get("email") if isinstance(data, dict) else None
    return email if isinstance(email, str) else ""


def looks_like_code_exchange_token(access_token: str) -> bool:
    """Whether an access token carries the marks pypowerwall associates with
    tokens the Owner API accepts: an ``x-enc`` claim and an ``owner-api``
    audience. A refreshed token without them is likely to get HTTP 403. A
    heuristic only, used for a log hint."""
    claims = _jwt_claims(access_token)
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    return "x-enc" in claims and any("owner-api" in str(a) for a in audiences)


def _int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return default
    return default


@dataclass(frozen=True)
class OwnerToken:
    """Owner API tokens. ``repr`` never shows the tokens themselves.

    ``expires_at`` is the access token's expiry (Unix time); 0 when unknown
    or when there is no access token."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: int = 0
    expires_in: int = DEFAULT_EXPIRES_IN
    token_type: str = "Bearer"  # noqa: S105 - the token type, not a secret
    id_token: str | None = field(default=None, repr=False)

    @classmethod
    def from_response(
        cls, data: Mapping[str, Any], *, refresh_token: str | None = None, now: float | None = None
    ) -> OwnerToken:
        """From Tesla's token endpoint answer. ``refresh_token`` is kept when
        the answer has none (a refresh may not rotate it)."""
        access = data.get("access_token")
        access = access if isinstance(access, str) else ""
        refresh = data.get("refresh_token")
        refresh = refresh if isinstance(refresh, str) and refresh else (refresh_token or "")
        expires_in = _int(data.get("expires_in"), DEFAULT_EXPIRES_IN)
        moment = time.time() if now is None else now
        id_token = data.get("id_token")
        token_type = data.get("token_type")
        return cls(
            access_token=access,
            refresh_token=refresh,
            expires_at=int(moment) + expires_in if access else 0,
            expires_in=expires_in,
            token_type=token_type if isinstance(token_type, str) and token_type else "Bearer",
            id_token=id_token if isinstance(id_token, str) and id_token else None,
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OwnerToken:
        """From the ``sso`` part of a pypowerwall/TeslaPy token file entry
        (or :meth:`to_dict`). Raises ValueError if it is not a mapping."""
        if not isinstance(data, Mapping):
            raise ValueError("a saved token must be a JSON object")
        access = data.get("access_token")
        refresh = data.get("refresh_token")
        id_token = data.get("id_token")
        token_type = data.get("token_type")
        return cls(
            access_token=access if isinstance(access, str) else "",
            refresh_token=refresh if isinstance(refresh, str) else "",
            expires_at=_int(data.get("expires_at"), 0),
            expires_in=_int(data.get("expires_in"), DEFAULT_EXPIRES_IN),
            token_type=token_type if isinstance(token_type, str) and token_type else "Bearer",
            id_token=id_token if isinstance(id_token, str) and id_token else None,
        )

    def to_dict(self) -> dict[str, Any]:
        """The ``sso`` object pypowerwall's ``save_token`` writes."""
        data: dict[str, Any] = {
            "token_type": self.token_type,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "expires_in": self.expires_in,
        }
        if self.id_token:
            data["id_token"] = self.id_token
        return data

    @property
    def email(self) -> str:
        """The account email from the ID token, or ""."""
        return email_from_token(self.id_token or "")

    def expires_within(self, seconds: float, *, now: float | None = None) -> bool:
        """Whether the access token is missing or expires within ``seconds``.
        A token with an unknown expiry (0) is assumed valid until Tesla says
        otherwise."""
        if not self.access_token:
            return True
        if self.expires_at <= 0:
            return False
        return self.expires_at - (time.time() if now is None else now) <= seconds


# ── Sign-in URL and callback ────────────────────────────────────────


@dataclass(frozen=True)
class LoginRequest:
    """A sign-in link and the secrets needed to finish it. Keep
    ``code_verifier`` private; ``state`` checks the callback belongs to this
    link."""

    url: str
    code_verifier: str = field(repr=False)
    state: str = field(repr=False)


def pkce_pair() -> tuple[str, str]:
    """A new PKCE (code_verifier, code_challenge): the verifier is 32 random
    bytes, URL-safe base64 without padding; the challenge its SHA-256, same
    encoding (S256)."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def build_auth_url(region: str = "us", *, extra_params: Mapping[str, str] | None = None) -> LoginRequest:
    """The Tesla sign-in link (pypowerwall's ``_build_auth_url``).

    ``region`` is "us" (auth.tesla.com, the default and fallback) or "cn"
    (auth.tesla.cn). ``extra_params`` are added to the query (and replace
    standard ones of the same name), for example ``{"locale": "en", "prompt":
    "login"}`` to always show Tesla's sign-in form."""
    host = REGION_HOSTS.get(region, REGION_HOSTS["us"])
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    params = {
        "client_id": CLIENT_ID,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPES,
        "state": state,
    }
    for name, value in (extra_params or {}).items():
        params.pop(name, None)
        params[name] = value
    return LoginRequest(f"{host}{AUTH_URL_PATH}?{urllib.parse.urlencode(params)}", verifier, state)


def parse_callback(text: str, expected_state: str | None = None) -> str:
    """The authorization code from the URL a sign-in ends on
    (``tesla://auth/callback?code=...&state=...``), or from a bare code.

    Raises :class:`CloudAuthError` when there is no code, when the sign-in was
    cancelled (``error=login_cancelled``), or when the URL's ``state`` is not
    ``expected_state`` (a callback from another sign-in attempt). A URL
    without a state is accepted: the code is still bound to this attempt's
    PKCE verifier."""
    text = text.strip()
    if "code=" not in text and "error=" not in text:
        if text and " " not in text and "/" not in text and "?" not in text:
            return text
        raise CloudAuthError("no authorization code in the pasted text")
    query = urllib.parse.urlparse(text).query or text.split("?", 1)[-1]
    params = urllib.parse.parse_qs(query)
    if (params.get("error") or [""])[0] == "login_cancelled":
        raise CloudAuthError("the sign-in was cancelled")
    code = (params.get("code") or [""])[0]
    state = (params.get("state") or [""])[0]
    if not code:
        raise CloudAuthError("no authorization code in the pasted URL")
    if expected_state and state and state != expected_state:
        raise CloudAuthError("the URL is from a different sign-in attempt (state mismatch)")
    return code


# ── Token endpoint ──────────────────────────────────────────────────


def _check_token_reply(reply: _http.Reply, what: str) -> dict[str, Any]:
    if reply.status in _BUSY:
        raise CloudBusyError(
            _http.with_detail(f"{what}: Tesla is busy (HTTP {reply.status})", reply.data), reply.status
        )
    if 400 <= reply.status < 500:
        raise CloudAuthError(_http.with_detail(f"{what} refused (HTTP {reply.status})", reply.data), reply.status)
    if reply.status >= 500:
        raise CloudError(_http.with_detail(f"{what} failed (HTTP {reply.status})", reply.data), reply.status)
    if reply.status != 200:
        raise CloudResponseError(f"{what}: unexpected HTTP {reply.status}", reply.status)
    if not reply.json_ok or not isinstance(reply.data, dict):
        raise CloudResponseError(f"{what}: Tesla's answer could not be decoded", reply.status)
    return reply.data


def _token_url(region: str) -> str:
    return f"{REGION_HOSTS.get(region, REGION_HOSTS['us'])}{TOKEN_URL_PATH}"


async def exchange_code(
    client: httpx.AsyncClient,
    code: str,
    code_verifier: str,
    *,
    region: str = "us",
    timeout: float = DEFAULT_AUTH_TIMEOUT,
) -> OwnerToken:
    """Swap an authorization code for tokens (pypowerwall's
    ``_exchange_code``). Codes work once. Raises :class:`CloudAuthError` when
    Tesla refuses the code or answers without a refresh token."""
    reply = await _http.request(
        client,
        "POST",
        _token_url(region),
        timeout=timeout,
        json_body={
            "grant_type": "authorization_code",
            "client_id": CLIENT_ID,
            "code": code,
            "code_verifier": code_verifier,
            "redirect_uri": REDIRECT_URI,
        },
    )
    data = _check_token_reply(reply, "token exchange")
    if not isinstance(data.get("refresh_token"), str) or not data["refresh_token"]:
        raise CloudAuthError("Tesla's answer to the token exchange has no refresh token")
    return OwnerToken.from_response(data)


async def refresh_access_token(
    client: httpx.AsyncClient,
    refresh_token: str,
    *,
    region: str = "us",
    timeout: float = DEFAULT_AUTH_TIMEOUT,
) -> OwnerToken:
    """New tokens from a refresh token (pypowerwall's
    ``_refresh_access_token``: a JSON body). The refresh token is kept when
    Tesla doesn't send a new one. Raises :class:`CloudAuthError` when Tesla
    refuses it or answers without an access token."""
    refresh_token = refresh_token.strip()
    reply = await _http.request(
        client,
        "POST",
        _token_url(region),
        timeout=timeout,
        json_body={"grant_type": "refresh_token", "client_id": CLIENT_ID, "refresh_token": refresh_token},
    )
    return _refreshed(_check_token_reply(reply, "token refresh"), refresh_token)


def _refreshed(data: dict[str, Any], refresh_token: str) -> OwnerToken:
    if not isinstance(data.get("access_token"), str) or not data["access_token"]:
        raise CloudAuthError("Tesla's answer to the token refresh has no access token")
    token = OwnerToken.from_response(data, refresh_token=refresh_token)
    if not looks_like_code_exchange_token(token.access_token):
        _LOGGER.debug("The refreshed access token lacks the owner-api audience or x-enc claim: it may get HTTP 403")
    return token


async def refresh_session_token(
    client: httpx.AsyncClient,
    refresh_token: str,
    *,
    sso_base_url: str = SSO_BASE_URL,
    timeout: float = DEFAULT_AUTH_TIMEOUT,
) -> OwnerToken:
    """New tokens for a running Owner API session, the way TeslaPy refreshes
    (pypowerwall's cloud mode): a form-encoded refresh at the token endpoint
    of ``sso_base_url`` (the ``url`` saved with the token)."""
    if not sso_base_url.startswith("https://"):
        raise ValueError("the SSO base URL must be an https URL")
    reply = await _http.request(
        client,
        "POST",
        urllib.parse.urljoin(sso_base_url, TOKEN_URL_PATH.lstrip("/")),
        timeout=timeout,
        headers={"Accept": "application/json"},
        form={"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": CLIENT_ID},
    )
    return _refreshed(_check_token_reply(reply, "token refresh"), refresh_token)


__all__ = [
    "AUTH_URL_PATH",
    "CLIENT_ID",
    "DEFAULT_EXPIRES_IN",
    "REDIRECT_URI",
    "REGION_HOSTS",
    "SCOPES",
    "SSO_BASE_URL",
    "TOKEN_URL_PATH",
    "LoginRequest",
    "OwnerToken",
    "build_auth_url",
    "email_from_token",
    "exchange_code",
    "looks_like_code_exchange_token",
    "parse_callback",
    "pkce_pair",
    "refresh_access_token",
    "refresh_session_token",
]

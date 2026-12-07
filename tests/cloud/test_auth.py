"""Sign-in: the PKCE link, the callback, tokens and the token endpoint."""

from __future__ import annotations

import base64
import hashlib
import logging
import ssl
import threading
import urllib.parse

import httpx
import pytest

from aiopytedapi.cloud import (
    CLIENT_ID,
    REDIRECT_URI,
    SCOPES,
    CloudAuthError,
    CloudBusyError,
    CloudConnectionError,
    CloudError,
    CloudResponseError,
    OwnerToken,
    build_auth_url,
    email_from_token,
    exchange_code,
    looks_like_code_exchange_token,
    new_client,
    open_client,
    parse_callback,
    refresh_access_token,
    refresh_session_token,
    tesla_ssl_context,
)
from aiopytedapi.cloud._http import decode_body, error_detail
from aiopytedapi.cloud.auth import pkce_pair
from aiopytedapi.exceptions import TedapiError

from .helpers import CODE_EXCHANGE_AT, REFRESHED_AT, TOKEN_URL, MockTesla, b64url, jwt

# ── Sign-in link ────────────────────────────────────────────────────


def _query(url: str) -> dict[str, str]:
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def test_build_auth_url() -> None:
    login = build_auth_url()
    assert login.url.startswith("https://auth.tesla.com/oauth2/v3/authorize?")
    params = _query(login.url)
    assert params == {
        "client_id": CLIENT_ID,
        "code_challenge": b64url(hashlib.sha256(login.code_verifier.encode()).digest()),
        "code_challenge_method": "S256",
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPES,
        "state": login.state,
    }
    assert CLIENT_ID == "ownerapi"
    assert SCOPES == "openid email offline_access"
    assert REDIRECT_URI == "tesla://auth/callback"
    assert len(base64.urlsafe_b64decode(login.code_verifier + "=")) == 32
    assert login.code_verifier not in repr(login)
    assert build_auth_url().state != login.state


def test_build_auth_url_region_and_extras() -> None:
    assert build_auth_url("cn").url.startswith("https://auth.tesla.cn/oauth2/v3/authorize?")
    assert build_auth_url("eu").url.startswith("https://auth.tesla.com/")
    login = build_auth_url(extra_params={"locale": "en", "prompt": "login", "scope": "openid"})
    params = _query(login.url)
    assert params["locale"] == "en"
    assert params["prompt"] == "login"
    assert params["scope"] == "openid"
    assert params["client_id"] == CLIENT_ID


def test_pkce_pair() -> None:
    verifier, challenge = pkce_pair()
    assert "=" not in verifier and "=" not in challenge
    assert challenge == b64url(hashlib.sha256(verifier.encode()).digest())


# ── Callback ────────────────────────────────────────────────────────


def test_parse_callback() -> None:
    assert parse_callback("tesla://auth/callback?code=ABC&state=S1&issuer=x", "S1") == "ABC"
    assert parse_callback("  tesla://auth/callback?code=ABC  ", "S1") == "ABC"  # no state: accepted
    assert parse_callback("code=ABC&state=S1", "S1") == "ABC"
    assert parse_callback("tesla://auth/callback?code=ABC&state=other") == "ABC"  # nothing to check against
    assert parse_callback("NA_0123456789abcdef") == "NA_0123456789abcdef"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("tesla://auth/callback?code=ABC&state=OTHER", "different sign-in"),
        ("tesla://auth/callback?error=login_cancelled", "cancelled"),
        ("tesla://auth/callback?error=access_denied", "no authorization code"),
        ("tesla://auth/callback?code=&state=S1", "no authorization code"),
        ("", "no authorization code"),
        ("not a code", "no authorization code"),
        ("https://auth.tesla.com/void", "no authorization code"),
    ],
)
def test_parse_callback_refused(text: str, message: str) -> None:
    with pytest.raises(CloudAuthError, match=message):
        parse_callback(text, "S1")


# ── ID token and access token claims ────────────────────────────────


def test_email_from_token() -> None:
    assert email_from_token(jwt({"email": "a@example.com"})) == "a@example.com"
    assert email_from_token(jwt({"data": {"email": "b@example.com"}})) == "b@example.com"
    assert email_from_token(jwt({"data": "x"})) == ""
    assert email_from_token(jwt({"email": 5})) == ""
    assert email_from_token("") == ""
    assert email_from_token("onlyonepart") == ""
    assert email_from_token("a.!!!notbase64!!!.c") == ""
    assert email_from_token(f"a.{b64url(b'[1, 2]')}.c") == ""
    assert email_from_token(f"a.{b64url(b'not json')}.c") == ""
    assert email_from_token(None) == ""


def test_looks_like_code_exchange_token() -> None:
    assert looks_like_code_exchange_token(CODE_EXCHANGE_AT)
    assert looks_like_code_exchange_token(jwt({"aud": "https://owner-api.teslamotors.com/", "x-enc": 1}))
    assert not looks_like_code_exchange_token(REFRESHED_AT)
    assert not looks_like_code_exchange_token(jwt({"aud": ["owner-api"]}))
    assert not looks_like_code_exchange_token("opaque")


# ── OwnerToken ──────────────────────────────────────────────────────


def test_token_from_response() -> None:
    id_token = jwt({"email": "a@example.com"})
    tok = OwnerToken.from_response(
        {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600, "token_type": "bearer", "id_token": id_token},
        now=1000.7,
    )
    assert (tok.access_token, tok.refresh_token, tok.expires_at, tok.expires_in) == ("AT", "RT", 4600, 3600)
    assert tok.token_type == "bearer"
    assert tok.email == "a@example.com"
    assert tok.to_dict() == {
        "token_type": "bearer",
        "access_token": "AT",
        "refresh_token": "RT",
        "expires_at": 4600,
        "expires_in": 3600,
        "id_token": id_token,
    }
    for secret in ("'AT'", "'RT'", id_token):
        assert secret not in repr(tok)


def test_token_from_response_defaults() -> None:
    tok = OwnerToken.from_response({"refresh_token": "", "expires_in": True}, refresh_token="OLD", now=0)
    assert tok.access_token == ""
    assert tok.refresh_token == "OLD"
    assert tok.expires_at == 0  # no access token: no expiry, as pypowerwall saves it
    assert tok.expires_in == 28800
    assert tok.token_type == "Bearer"
    assert tok.id_token is None
    assert tok.email == ""
    assert "id_token" not in tok.to_dict()
    assert OwnerToken.from_response({"access_token": 5}).access_token == ""


@pytest.mark.parametrize(("raw", "expected"), [("120", 120), ("12.5", 12), ("x", 28800), (None, 28800), (90.9, 90)])
def test_token_expires_in_values(raw: object, expected: int) -> None:
    assert OwnerToken.from_response({"access_token": "A", "expires_in": raw}, now=0).expires_in == expected


def test_token_from_dict() -> None:
    tok = OwnerToken.from_dict(
        {"access_token": "A", "refresh_token": "R", "expires_at": 1700000000.5, "expires_in": 28800, "x": 1}
    )
    assert (tok.access_token, tok.refresh_token, tok.expires_at) == ("A", "R", 1700000000)
    assert OwnerToken.from_dict(tok.to_dict()) == tok
    empty = OwnerToken.from_dict({"access_token": None, "token_type": "", "id_token": ""})
    assert (empty.access_token, empty.refresh_token, empty.token_type, empty.id_token) == ("", "", "Bearer", None)
    with pytest.raises(ValueError, match="JSON object"):
        OwnerToken.from_dict(["not", "a", "dict"])


def test_token_expires_within() -> None:
    assert OwnerToken("", "R").expires_within(0)
    assert not OwnerToken("A", "R", expires_at=0).expires_within(10**9)
    tok = OwnerToken("A", "R", expires_at=1000)
    assert tok.expires_within(100, now=950)
    assert not tok.expires_within(10, now=950)
    assert tok.expires_within(0)  # long expired by the clock


# ── Token endpoint ──────────────────────────────────────────────────


async def test_exchange_code(mock_http: MockTesla) -> None:
    mock_http.post(
        TOKEN_URL,
        payload={"access_token": CODE_EXCHANGE_AT, "refresh_token": "RT", "expires_in": 28800, "id_token": "x.y"},
    )
    tok = await exchange_code(mock_http.client, "CODE", "VERIFIER")
    assert tok.access_token == CODE_EXCHANGE_AT
    assert tok.refresh_token == "RT"
    sent = mock_http.sent("POST", TOKEN_URL)
    assert sent["json"] == {
        "grant_type": "authorization_code",
        "client_id": "ownerapi",
        "code": "CODE",
        "code_verifier": "VERIFIER",
        "redirect_uri": "tesla://auth/callback",
    }
    assert sent["timeout"]["read"] == 30


async def test_exchange_code_region_and_timeout(mock_http: MockTesla) -> None:
    mock_http.post("https://auth.tesla.cn/oauth2/v3/token", payload={"access_token": "A", "refresh_token": "R"})
    await exchange_code(mock_http.client, "C", "V", region="cn", timeout=5)
    sent = mock_http.sent("POST", "https://auth.tesla.cn/oauth2/v3/token")
    assert sent["timeout"] == {"connect": 5, "read": 5, "write": 5, "pool": 5}


@pytest.mark.parametrize(
    ("status", "body", "error", "match"),
    [
        (400, b'{"error": "invalid_grant", "error_description": "bad code"}', CloudAuthError, "invalid_grant bad code"),
        (401, b"", CloudAuthError, "HTTP 401"),
        (403, b"<html>", CloudAuthError, "HTTP 403"),
        (429, b"", CloudBusyError, "busy"),
        (503, b"", CloudBusyError, "busy"),
        (500, b'{"error": "boom"}', CloudError, "boom"),
        (302, b"", CloudResponseError, "unexpected HTTP 302"),
        (200, b"<html>", CloudResponseError, "decoded"),
        (200, b"[1]", CloudResponseError, "decoded"),
        (200, b'{"access_token": "A"}', CloudAuthError, "no refresh token"),
    ],
)
async def test_exchange_code_refused(
    mock_http: MockTesla, status: int, body: bytes, error: type[Exception], match: str
) -> None:
    mock_http.post(TOKEN_URL, status=status, body=body)
    with pytest.raises(error, match=match) as info:
        await exchange_code(mock_http.client, "C", "V")
    assert isinstance(info.value, TedapiError)


async def test_exchange_code_unreachable(mock_http: MockTesla) -> None:
    mock_http.post(TOKEN_URL, exception=httpx.ReadTimeout("https://auth.tesla.com/secret"))
    with pytest.raises(CloudConnectionError, match=r"no answer from Tesla within 30\.0 s") as info:
        await exchange_code(mock_http.client, "C", "V")
    assert "secret" not in str(info.value)
    mock_http.post(TOKEN_URL, exception=httpx.ConnectError("https://auth.tesla.com/secret"))
    with pytest.raises(CloudConnectionError, match="ConnectError") as info:
        await exchange_code(mock_http.client, "C", "V")
    assert "secret" not in str(info.value)
    mock_http.post(TOKEN_URL, exception=httpx.RemoteProtocolError("h2 stream reset"))
    with pytest.raises(CloudConnectionError, match="RemoteProtocolError"):
        await exchange_code(mock_http.client, "C", "V")


async def test_refresh_access_token(mock_http: MockTesla, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    mock_http.post(TOKEN_URL, payload={"access_token": REFRESHED_AT, "expires_in": 100})
    tok = await refresh_access_token(mock_http.client, "  RT  ")
    assert tok.access_token == REFRESHED_AT
    assert tok.refresh_token == "RT"  # kept: Tesla sent none
    assert mock_http.sent("POST", TOKEN_URL)["json"] == {
        "grant_type": "refresh_token",
        "client_id": "ownerapi",
        "refresh_token": "RT",
    }
    assert "may get HTTP 403" in caplog.text
    assert "RT" not in caplog.text.replace("HTTP", "")

    caplog.clear()
    mock_http.post(TOKEN_URL, payload={"access_token": CODE_EXCHANGE_AT, "refresh_token": "RT2"})
    tok = await refresh_access_token(mock_http.client, "RT")
    assert tok.refresh_token == "RT2"
    assert "may get HTTP 403" not in caplog.text


async def test_refresh_access_token_without_access_token(mock_http: MockTesla) -> None:
    mock_http.post(TOKEN_URL, payload={"refresh_token": "RT2"})
    with pytest.raises(CloudAuthError, match="no access token"):
        await refresh_access_token(mock_http.client, "RT")


async def test_refresh_session_token(mock_http: MockTesla) -> None:
    mock_http.post("https://auth.tesla.cn/oauth2/v3/token", payload={"access_token": "A2", "refresh_token": "R2"})
    tok = await refresh_session_token(mock_http.client, "R1", sso_base_url="https://auth.tesla.cn")
    assert (tok.access_token, tok.refresh_token) == ("A2", "R2")
    sent = mock_http.sent("POST", "https://auth.tesla.cn/oauth2/v3/token")
    assert sent["data"] == {"grant_type": "refresh_token", "refresh_token": "R1", "client_id": "ownerapi"}
    assert "json" not in sent
    assert sent["headers"]["accept"] == "application/json"
    with pytest.raises(ValueError, match="https"):
        await refresh_session_token(mock_http.client, "R1", sso_base_url="http://evil.example/")


# ── HTTP helpers ────────────────────────────────────────────────────


def test_tesla_ssl_context() -> None:
    ctx = tesla_ssl_context()
    assert ctx is tesla_ssl_context()
    assert ctx.maximum_version == ssl.TLSVersion.TLSv1_2
    assert ctx.verify_mode == ssl.CERT_REQUIRED


async def test_new_client() -> None:
    client = new_client()
    try:
        assert isinstance(client, httpx.AsyncClient)
        pool = client._transport._pool  # type: ignore[attr-defined]
        assert pool._http2 is True
        assert pool._ssl_context is tesla_ssl_context()
        assert pool._ssl_context.maximum_version == ssl.TLSVersion.TLSv1_2
        assert client.timeout.read == 30
    finally:
        await client.aclose()
    own = ssl.create_default_context()
    client = new_client(timeout=5, verify=own)
    try:
        assert client._transport._pool._ssl_context is own  # type: ignore[attr-defined]
        assert client._transport._pool._http2 is True  # type: ignore[attr-defined]
        assert client.timeout.connect == 5
    finally:
        await client.aclose()


async def test_open_client_builds_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    built_in: list[int] = []
    real = httpx.AsyncClient

    def recording(**kwargs: object) -> httpx.AsyncClient:
        built_in.append(threading.get_ident())
        return real(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "AsyncClient", recording)
    client = await open_client(timeout=7)
    try:
        assert built_in and built_in[0] != threading.get_ident()
        assert client._transport._pool._ssl_context is tesla_ssl_context()  # type: ignore[attr-defined]
        assert client._transport._pool._http2 is True  # type: ignore[attr-defined]
        assert client.timeout.read == 7
    finally:
        await client.aclose()


def test_new_client_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: seen.update(kwargs) or "client")
    assert new_client() == "client"
    assert seen == {"http2": True, "verify": tesla_ssl_context(), "timeout": 30.0}
    new_client(verify=False)
    assert seen["verify"] is False


def test_decode_body_and_error_detail() -> None:
    assert decode_body(b"  ") == (None, True)
    assert decode_body(b"\xff\xfe") == (None, False)
    assert decode_body(b'{"a": 1}') == ({"a": 1}, True)
    assert error_detail(["x"]) == ""
    assert error_detail({"error": "e" * 300}) == "e" * 100
    assert error_detail({"error": "", "error_description": " d "}) == "d"

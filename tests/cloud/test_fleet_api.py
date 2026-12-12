"""The Fleet API backend: constructor checks, headers, the 401 refresh and
retry, error statuses, the sign-in link and the code exchange, and the
energy-site client running on it."""

from __future__ import annotations

import asyncio
import logging
import time
import urllib.parse
from typing import Any

import pytest

from aiopytedapi.cloud import (
    FLEET_API_BASE_URLS,
    FLEET_AUTH_TOKEN_URL,
    FLEET_SCOPES,
    CloudApi,
    CloudAuthError,
    CloudBusyError,
    CloudError,
    CloudResponseError,
    CloudTokenRejectedError,
    EnergySiteClient,
    FleetApi,
    OwnerApi,
    OwnerToken,
    build_fleet_auth_url,
    exchange_fleet_code,
    parse_callback,
    refresh_fleet_token,
)

from .helpers import BATTERY, DIN, SITE_ID, SOLAR, VEHICLE, Answer, MockTesla, command_ok, make_api, products, token

NA = FLEET_API_BASE_URLS["na"]
PRODUCTS = f"{NA}/api/1/products"
CLIENT_ID = "my-client-id"
SECRET = "super-secret-value"


def make_fleet(mock_http: MockTesla, tok: OwnerToken | str | None = None, **kwargs: Any) -> FleetApi:
    kwargs.setdefault("client_id", CLIENT_ID)
    return FleetApi(mock_http.client, token() if tok is None else tok, **kwargs)


def test_constants() -> None:
    assert set(FLEET_API_BASE_URLS) == {"na", "eu", "cn"}
    # The host Tesla's Fleet API documentation requires for token requests.
    assert FLEET_AUTH_TOKEN_URL == "https://fleet-auth.prd.vn.cloud.tesla.com/oauth2/v3/token"
    assert FLEET_SCOPES == "openid offline_access energy_device_data energy_cmds"


async def test_constructor_checks(mock_http: MockTesla) -> None:
    with pytest.raises(ValueError, match="client_id"):
        make_fleet(mock_http, client_id="")
    with pytest.raises(ValueError, match="region"):
        make_fleet(mock_http, region="mars")
    with pytest.raises(ValueError, match="https"):
        make_fleet(mock_http, token_url="http://auth.example/token")
    # An unknown region is fine with an explicit base URL.
    assert make_fleet(mock_http, region="mars", base_url="https://fleet.example/").base_url == "https://fleet.example"


@pytest.mark.parametrize("region", ["na", "eu", "cn"])
async def test_base_url_per_region(mock_http: MockTesla, region: str) -> None:
    url = f"{FLEET_API_BASE_URLS[region]}/api/1/products"
    mock_http.get(url, payload=products(BATTERY))
    assert await make_fleet(mock_http, region=region).products() == [BATTERY]
    assert mock_http.requests[("GET", url)]


async def test_base_url_override_wins(mock_http: MockTesla) -> None:
    mock_http.get("https://fleet.example/api/1/x", body=b"")
    api = make_fleet(mock_http, region="eu", base_url="https://fleet.example/")
    assert await api.request("GET", "/api/1/x") is None
    assert not mock_http.requests[("GET", f"{FLEET_API_BASE_URLS['eu']}/api/1/x")]


async def test_headers_and_body(mock_http: MockTesla) -> None:
    url = f"{NA}/api/1/energy_sites/1/thing"
    mock_http.post(url, payload={"response": {"ok": True}})
    api = make_fleet(mock_http, user_agent="test-agent", timeout=7)
    assert await api.request("POST", "api/1/energy_sites/1/thing", params={"a": 1}, json={"b": 2}) == {
        "response": {"ok": True}
    }
    sent = mock_http.sent("POST", url)
    assert sent["headers"]["Authorization"] == "Bearer AT1"
    assert sent["headers"]["User-Agent"] == "test-agent"
    assert "X-Tesla-User-Agent" not in sent["headers"]
    assert sent["params"] == {"a": "1"}
    assert sent["json"] == {"b": 2}
    assert sent["timeout"]["read"] == 7


async def test_both_backends_satisfy_cloud_api(mock_http: MockTesla) -> None:
    apis: list[CloudApi] = [make_fleet(mock_http), make_api(mock_http)]  # mypy checks the protocol
    assert [type(api) for api in apis] == [FleetApi, OwnerApi]


async def test_401_refreshes_and_retries(mock_http: MockTesla) -> None:
    saved: list[OwnerToken] = []
    mock_http.get(PRODUCTS, status=401)
    mock_http.get(PRODUCTS, payload=products(BATTERY))
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT2", "expires_in": 60})
    api = make_fleet(mock_http, on_token_update=saved.append)
    assert await api.products() == [BATTERY]
    assert mock_http.sent("GET", PRODUCTS, 0)["headers"]["Authorization"] == "Bearer AT1"
    assert mock_http.sent("GET", PRODUCTS, 1)["headers"]["Authorization"] == "Bearer AT2"
    assert len(mock_http.requests[("POST", FLEET_AUTH_TOKEN_URL)]) == 1
    assert mock_http.sent("POST", FLEET_AUTH_TOKEN_URL)["data"] == {
        "grant_type": "refresh_token",
        "client_id": CLIENT_ID,
        "refresh_token": "RT1",
    }
    assert api.token.access_token == "AT2"
    assert api.token.refresh_token == "RT1"  # the answer had no new one
    assert saved == [api.token]


async def test_refresh_answer_with_new_refresh_token(mock_http: MockTesla) -> None:
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT2", "refresh_token": "RT2"})
    api = make_fleet(mock_http)
    assert (await api.refresh()).refresh_token == "RT2"
    assert api.token.refresh_token == "RT2"


async def test_custom_token_url(mock_http: MockTesla) -> None:
    mock_http.post("https://auth.tesla.cn/oauth2/v3/token", payload={"access_token": "AT2"})
    api = make_fleet(mock_http, token_url="https://auth.tesla.cn/oauth2/v3/token", auth_timeout=5)
    assert (await api.refresh()).access_token == "AT2"
    assert mock_http.sent("POST", "https://auth.tesla.cn/oauth2/v3/token")["timeout"]["read"] == 5


async def test_async_token_callback_is_awaited(mock_http: MockTesla) -> None:
    saved: list[OwnerToken] = []

    async def save(tok: OwnerToken) -> None:
        await asyncio.sleep(0)
        saved.append(tok)

    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT2"})
    api = make_fleet(mock_http, on_token_update=save)
    assert saved == [await api.refresh()]


async def test_401_twice(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, status=401, payload={"error": "invalid_token"})
    mock_http.get(PRODUCTS, status=401)
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT2"})
    with pytest.raises(CloudAuthError, match="Fleet API rejected the token") as info:
        await make_fleet(mock_http).products()
    assert info.value.status == 401
    assert len(mock_http.requests[("POST", FLEET_AUTH_TOKEN_URL)]) == 1


async def test_401_refresh_refused(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, status=401)
    mock_http.post(FLEET_AUTH_TOKEN_URL, status=400, payload={"error": "invalid_grant"})
    with pytest.raises(CloudAuthError, match="invalid_grant"):
        await make_fleet(mock_http).products()


async def test_refresh_answer_without_access_token(mock_http: MockTesla) -> None:
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"refresh_token": "RT2"})
    with pytest.raises(CloudAuthError, match="no access token"):
        await make_fleet(mock_http).refresh()


async def test_401_without_refresh_token(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, status=401)
    api = make_fleet(mock_http, "BARE")
    with pytest.raises(CloudAuthError, match="Fleet API rejected"):
        await api.products()
    assert not mock_http.requests[("POST", FLEET_AUTH_TOKEN_URL)]
    assert mock_http.sent("GET", PRODUCTS)["headers"]["Authorization"] == "Bearer BARE"
    with pytest.raises(CloudAuthError, match="no refresh token"):
        await api.refresh()
    assert not mock_http.requests[("POST", FLEET_AUTH_TOKEN_URL)]


async def test_missing_access_token_is_refreshed_first(mock_http: MockTesla) -> None:
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT2"})
    mock_http.get(PRODUCTS, payload=products())
    assert await make_fleet(mock_http, token(access="")).products() == []
    assert mock_http.sent("GET", PRODUCTS)["headers"]["Authorization"] == "Bearer AT2"


async def test_no_token_at_all(mock_http: MockTesla) -> None:
    with pytest.raises(CloudAuthError, match="no Fleet API token"):
        await make_fleet(mock_http, token(access="", refresh="")).products()
    assert not mock_http.requests[("POST", FLEET_AUTH_TOKEN_URL)]


@pytest.mark.parametrize(
    ("status", "body", "error", "text"),
    [
        (403, b'{"error": "forbidden"}', CloudTokenRejectedError, "Fleet API refused the token (HTTP 403): forbidden"),
        (429, b"", CloudBusyError, "Fleet API is busy (HTTP 429)"),
        (503, b"", CloudBusyError, "Fleet API is busy (HTTP 503)"),
        (404, b"", CloudError, "Fleet API HTTP 404"),
        (500, b"oops", CloudError, "Fleet API HTTP 500"),
        (200, b"<html>", CloudResponseError, "Fleet API answer could not be decoded (HTTP 200)"),
    ],
)
async def test_error_statuses(
    mock_http: MockTesla, status: int, body: bytes, error: type[CloudError], text: str
) -> None:
    mock_http.get(PRODUCTS, status=status, body=body)
    with pytest.raises(error) as info:
        await make_fleet(mock_http).products()
    assert info.value.status == status
    assert str(info.value) == text
    assert "Owner" not in str(info.value)


async def test_403_is_an_auth_error(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, status=403)
    with pytest.raises(CloudAuthError):
        await make_fleet(mock_http).products()


async def test_refresh_if_expiring(mock_http: MockTesla) -> None:
    api = make_fleet(mock_http, token(expires_at=int(time.time()) + 3600))
    assert not await api.refresh_if_expiring(60)
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT2", "expires_in": 28800})
    assert await api.refresh_if_expiring(7200)
    assert api.token.access_token == "AT2"
    assert not await make_fleet(mock_http, token(refresh="", expires_at=1)).refresh_if_expiring(60)


async def test_refresh_if_expiring_after_another_refresh(mock_http: MockTesla) -> None:
    api = make_fleet(mock_http, token(expires_at=1))
    other = token(access="AT9", expires_at=1)
    async with api._refresh_lock:
        task = asyncio.ensure_future(api.refresh_if_expiring(60))
        await asyncio.sleep(0)
        api._token = other
    assert not await task
    assert api.token is other
    assert not mock_http.requests[("POST", FLEET_AUTH_TOKEN_URL)]


async def test_concurrent_401s_refresh_once(mock_http: MockTesla) -> None:
    arrived = asyncio.Event()
    waiting = [0]

    async def both_arrive() -> Answer:
        # Hold each 401 until both requests are in flight with the old token.
        waiting[0] += 1
        if waiting[0] == 2:
            arrived.set()
        await arrived.wait()
        return Answer(401)

    mock_http.get(PRODUCTS, callback=both_arrive)
    mock_http.get(PRODUCTS, callback=both_arrive)
    mock_http.get(PRODUCTS, payload=products(BATTERY))
    mock_http.get(PRODUCTS, payload=products(BATTERY))
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT2"})
    api = make_fleet(mock_http)
    assert await asyncio.gather(api.products(), api.products()) == [[BATTERY], [BATTERY]]
    assert len(mock_http.requests[("POST", FLEET_AUTH_TOKEN_URL)]) == 1
    assert mock_http.sent("GET", PRODUCTS, 2)["headers"]["Authorization"] == "Bearer AT2"
    assert mock_http.sent("GET", PRODUCTS, 3)["headers"]["Authorization"] == "Bearer AT2"


async def test_products_and_energy_sites(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, payload={"response": [VEHICLE, "junk", BATTERY, SOLAR]})
    api = make_fleet(mock_http)
    assert await api.products() == [VEHICLE, BATTERY, SOLAR]
    mock_http.get(PRODUCTS, payload={"response": [VEHICLE, BATTERY, SOLAR]})
    sites = await api.energy_sites()
    assert [(s.site_id, s.din) for s in sites] == [(SITE_ID, DIN), (555, "")]
    mock_http.get(PRODUCTS, payload={"response": None})
    with pytest.raises(CloudResponseError):
        await api.products()


# ── Sign-in ─────────────────────────────────────────────────────────


def test_auth_url() -> None:
    login = build_fleet_auth_url(CLIENT_ID, "https://example.com/access", state="STATE1")
    parts = urllib.parse.urlparse(login.url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://auth.tesla.com/oauth2/v3/authorize"
    query = dict(urllib.parse.parse_qsl(parts.query))
    assert query == {
        "client_id": CLIENT_ID,
        "locale": "en-US",
        "prompt": "login",
        "redirect_uri": "https://example.com/access",
        "response_type": "code",
        "scope": FLEET_SCOPES,
        "state": "STATE1",
    }
    assert login.state == "STATE1"


def test_auth_url_defaults_and_checks() -> None:
    first = build_fleet_auth_url(CLIENT_ID, "https://e.example/a", scopes="openid", region="cn")
    second = build_fleet_auth_url(CLIENT_ID, "https://e.example/a")
    assert first.url.startswith("https://auth.tesla.cn/oauth2/v3/authorize?")
    assert "scope=openid&" in first.url
    assert first.state != second.state
    assert len(first.state) >= 32
    assert f"state={first.state}" in first.url
    with pytest.raises(ValueError, match="client_id"):
        build_fleet_auth_url("", "https://e.example/a")
    with pytest.raises(ValueError, match="redirect_uri"):
        build_fleet_auth_url(CLIENT_ID, "")
    with pytest.raises(ValueError, match="region"):
        build_fleet_auth_url(CLIENT_ID, "https://e.example/a", region="mars")


def test_callback_parses_with_the_state() -> None:
    login = build_fleet_auth_url(CLIENT_ID, "https://e.example/a")
    assert parse_callback(f"https://e.example/a?code=CODE1&state={login.state}", login.state) == "CODE1"
    with pytest.raises(CloudAuthError, match="state"):
        parse_callback("https://e.example/a?code=CODE1&state=other", login.state)


async def _exchange(mock_http: MockTesla, **kwargs: Any) -> OwnerToken:
    params: dict[str, Any] = {
        "client_id": CLIENT_ID,
        "client_secret": SECRET,
        "redirect_uri": "https://e.example/a",
        "audience": NA,
    }
    params.update(kwargs)
    return await exchange_fleet_code(mock_http.client, "CODE1", **params)


async def test_exchange_code(mock_http: MockTesla, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    mock_http.post(
        FLEET_AUTH_TOKEN_URL,
        payload={"access_token": "AT9", "refresh_token": "RT9", "expires_in": 100, "id_token": "ID"},
    )
    tok = await _exchange(mock_http, timeout=3)
    assert (tok.access_token, tok.refresh_token, tok.expires_in) == ("AT9", "RT9", 100)
    sent = mock_http.sent("POST", FLEET_AUTH_TOKEN_URL)
    assert sent["data"] == {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "client_secret": SECRET,
        "code": "CODE1",
        "audience": NA,
        "redirect_uri": "https://e.example/a",
        "scope": FLEET_SCOPES,
    }
    assert sent["timeout"]["read"] == 3
    assert SECRET not in caplog.text
    assert "CODE1" not in caplog.text
    assert SECRET not in repr(tok)
    assert all(SECRET not in str(value) for value in vars(tok).values())


async def test_exchange_code_secret_is_not_kept(mock_http: MockTesla, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT9", "refresh_token": "RT9"})
    tok = await _exchange(mock_http)
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT10"})
    api = make_fleet(mock_http, tok)
    await api.refresh()
    assert "client_secret" not in mock_http.sent("POST", FLEET_AUTH_TOKEN_URL, 1)["data"]
    assert all(SECRET not in str(value) for value in vars(api).values())
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    ("status", "payload", "error"),
    [
        (400, {"error": "invalid_grant"}, CloudAuthError),
        (429, {}, CloudBusyError),
        (500, {}, CloudError),
        (200, {"access_token": "AT9"}, CloudAuthError),
        (200, {"refresh_token": "RT9"}, CloudAuthError),
    ],
)
async def test_exchange_errors(
    mock_http: MockTesla, status: int, payload: dict[str, Any], error: type[CloudError]
) -> None:
    mock_http.post(FLEET_AUTH_TOKEN_URL, status=status, payload=payload or None, body=b"")
    with pytest.raises(error) as info:
        await _exchange(mock_http)
    assert SECRET not in str(info.value)


async def test_exchange_arguments(mock_http: MockTesla) -> None:
    for name in ("client_id", "client_secret", "redirect_uri", "audience"):
        with pytest.raises(ValueError, match=name):
            await _exchange(mock_http, **{name: ""})
    with pytest.raises(ValueError, match="code"):
        await exchange_fleet_code(
            mock_http.client, "", client_id=CLIENT_ID, client_secret=SECRET, redirect_uri="r", audience=NA
        )
    with pytest.raises(ValueError, match="https"):
        await _exchange(mock_http, token_url="http://auth.example/token")
    assert not mock_http.requests[("POST", FLEET_AUTH_TOKEN_URL)]


async def test_refresh_fleet_token_keeps_the_refresh_token(mock_http: MockTesla) -> None:
    mock_http.post(FLEET_AUTH_TOKEN_URL, payload={"access_token": "AT2"})
    tok = await refresh_fleet_token(mock_http.client, "RT1", client_id=CLIENT_ID)
    assert (tok.access_token, tok.refresh_token) == ("AT2", "RT1")


# ── EnergySiteClient on the Fleet API ───────────────────────────────


async def test_energy_site_client_on_fleet_and_owner(mock_http: MockTesla) -> None:
    owner = "https://owner-api.teslamotors.com"
    for base in (NA, owner):
        mock_http.get(f"{base}/api/1/products", payload=products(BATTERY))
        mock_http.get(
            f"{base}/api/1/energy_sites/{SITE_ID}/site_info", payload={"response": {"backup_reserve_percent": 20}}
        )
        mock_http.post(f"{base}/api/1/energy_sites/{SITE_ID}/backup", payload=command_ok())
    clients = {NA: EnergySiteClient(make_fleet(mock_http)), owner: EnergySiteClient(make_api(mock_http))}
    for base, site in clients.items():
        assert (await site.get_site_info()) == {"backup_reserve_percent": 20}
        assert (await site.set_reserve(30))["code"] == 201
        info = mock_http.sent("GET", f"{base}/api/1/energy_sites/{SITE_ID}/site_info")
        backup = mock_http.sent("POST", f"{base}/api/1/energy_sites/{SITE_ID}/backup")
        assert info["params"] == {"language": "en"}
        assert backup["json"] == {"backup_reserve_percent": 30}
        assert backup["headers"]["Authorization"] == "Bearer AT1"
    assert "X-Tesla-User-Agent" in mock_http.sent("POST", f"{owner}/api/1/energy_sites/{SITE_ID}/backup")["headers"]
    assert "X-Tesla-User-Agent" not in mock_http.sent("POST", f"{NA}/api/1/energy_sites/{SITE_ID}/backup")["headers"]

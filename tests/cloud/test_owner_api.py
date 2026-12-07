"""Owner API requests: headers, the 401 refresh-and-retry, error statuses,
and the account's energy sites."""

from __future__ import annotations

import asyncio
import time

import pytest

from aiopytedapi.cloud import (
    CloudAuthError,
    CloudBusyError,
    CloudError,
    CloudResponseError,
    CloudTokenRejectedError,
    EnergySite,
    OwnerToken,
)

from .helpers import (
    BATTERY,
    DIN,
    PRODUCTS,
    SITE_ID,
    SOLAR,
    TOKEN_URL,
    VEHICLE,
    MockTesla,
    make_api,
    products,
    token,
)


async def test_request_headers_and_body(mock_http: MockTesla) -> None:
    url = "https://owner-api.teslamotors.com/api/1/energy_sites/1/thing"
    mock_http.post(url, payload={"response": {"ok": True}})
    api = make_api(mock_http, user_agent="test-agent", timeout=7)
    result = await api.request("POST", "/api/1/energy_sites/1/thing", params={"a": 1}, json={"b": 2})
    assert result == {"response": {"ok": True}}
    sent = mock_http.sent("POST", url)
    headers = sent["headers"]
    assert headers["Authorization"] == "Bearer AT1"
    assert headers["X-Tesla-User-Agent"] == "TeslaApp/4.10.0"
    assert headers["User-Agent"] == "test-agent"
    assert sent["params"] == {"a": "1"}
    assert sent["json"] == {"b": 2}
    assert sent["timeout"]["read"] == 7


async def test_request_base_url_and_empty_answer(mock_http: MockTesla) -> None:
    mock_http.get("https://fleet.example/api/1/x", body=b"")
    api = make_api(mock_http, base_url="https://fleet.example/")
    assert await api.request("GET", "api/1/x") is None
    assert "params" not in mock_http.sent("GET", "https://fleet.example/api/1/x")


async def test_401_refreshes_and_retries(mock_http: MockTesla) -> None:
    saved: list[OwnerToken] = []
    mock_http.get(PRODUCTS, status=401)
    mock_http.get(PRODUCTS, payload=products(BATTERY))
    mock_http.post(TOKEN_URL, payload={"access_token": "AT2", "expires_in": 60})
    api = make_api(mock_http, on_token_update=saved.append)
    assert await api.products() == [BATTERY]
    assert mock_http.sent("GET", PRODUCTS, 0)["headers"]["Authorization"] == "Bearer AT1"
    assert mock_http.sent("GET", PRODUCTS, 1)["headers"]["Authorization"] == "Bearer AT2"
    assert mock_http.sent("POST", TOKEN_URL)["data"]["refresh_token"] == "RT1"
    assert api.token.access_token == "AT2"
    assert api.token.refresh_token == "RT1"
    assert saved == [api.token]


async def test_async_token_callback_is_awaited(mock_http: MockTesla) -> None:
    saved: list[OwnerToken] = []

    async def save(token: OwnerToken) -> None:
        await asyncio.sleep(0)
        saved.append(token)

    mock_http.post(TOKEN_URL, payload={"access_token": "AT2", "expires_in": 60})
    api = make_api(mock_http, on_token_update=save)
    token = await api.refresh()
    assert saved == [token]


async def test_401_twice(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, status=401, payload={"error": "invalid_token"})
    mock_http.get(PRODUCTS, status=401)
    mock_http.post(TOKEN_URL, payload={"access_token": "AT2"})
    with pytest.raises(CloudAuthError, match="HTTP 401") as info:
        await make_api(mock_http).products()
    assert info.value.status == 401


async def test_401_refresh_refused(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, status=401)
    mock_http.post(TOKEN_URL, status=400, payload={"error": "invalid_grant"})
    with pytest.raises(CloudAuthError, match="invalid_grant"):
        await make_api(mock_http).products()


async def test_401_without_refresh_token(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, status=401)
    api = make_api(mock_http, "BARE_ACCESS_TOKEN")
    with pytest.raises(CloudAuthError):
        await api.products()
    assert mock_http.sent("GET", PRODUCTS)["headers"]["Authorization"] == "Bearer BARE_ACCESS_TOKEN"
    with pytest.raises(CloudAuthError, match="no refresh token"):
        await api.refresh()


async def test_missing_access_token_is_refreshed_first(mock_http: MockTesla) -> None:
    mock_http.post(TOKEN_URL, payload={"access_token": "AT2"})
    mock_http.get(PRODUCTS, payload=products())
    api = make_api(mock_http, token(access=""))
    assert await api.products() == []
    assert mock_http.sent("GET", PRODUCTS)["headers"]["Authorization"] == "Bearer AT2"


async def test_no_token_at_all(mock_http: MockTesla) -> None:
    with pytest.raises(CloudAuthError, match="sign in"):
        await make_api(mock_http, token(access="", refresh="")).products()


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (403, b'{"error": "forbidden"}', CloudTokenRejectedError),
        (429, b"", CloudBusyError),
        (503, b"", CloudBusyError),
        (404, b"", CloudError),
        (500, b"oops", CloudError),
        (200, b"<html>", CloudResponseError),
    ],
)
async def test_error_statuses(mock_http: MockTesla, status: int, body: bytes, error: type[CloudError]) -> None:
    mock_http.get(PRODUCTS, status=status, body=body)
    with pytest.raises(error) as info:
        await make_api(mock_http).products()
    assert info.value.status == status
    assert str(SITE_ID) not in str(info.value)


async def test_403_is_an_auth_error(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, status=403)
    with pytest.raises(CloudAuthError, match="refused the token"):
        await make_api(mock_http).products()


async def test_refresh_if_expiring(mock_http: MockTesla) -> None:
    now = time.time()
    api = make_api(mock_http, token(expires_at=int(now) + 3600))
    assert not await api.refresh_if_expiring(60)
    mock_http.post(TOKEN_URL, payload={"access_token": "AT2", "expires_in": 28800})
    assert await api.refresh_if_expiring(7200)
    assert api.token.access_token == "AT2"
    assert not await make_api(mock_http, token(refresh="", expires_at=1)).refresh_if_expiring(60)


async def test_refresh_if_expiring_after_another_refresh(mock_http: MockTesla) -> None:
    api = make_api(mock_http, token(expires_at=1))
    other = token(access="AT9", expires_at=1)
    async with api._refresh_lock:
        task = asyncio.ensure_future(api.refresh_if_expiring(60))
        await asyncio.sleep(0)
        api._token = other
    assert not await task
    assert api.token is other


async def test_concurrent_401_refreshes_once(mock_http: MockTesla) -> None:
    api = make_api(mock_http)
    used = api.token
    replaced = token(access="AT9")
    async with api._refresh_lock:
        task = asyncio.ensure_future(api._refresh_unless_changed(used))
        await asyncio.sleep(0)
        api._token = replaced
    await task
    assert api.token is replaced
    assert not mock_http.requests[("POST", TOKEN_URL)]


async def test_refresh_uses_saved_sso_url(mock_http: MockTesla) -> None:
    mock_http.post("https://auth.tesla.cn/oauth2/v3/token", payload={"access_token": "AT2"})
    api = make_api(mock_http, sso_base_url="https://auth.tesla.cn/")
    assert (await api.refresh()).access_token == "AT2"


async def test_products(mock_http: MockTesla) -> None:
    mock_http.get(PRODUCTS, payload={"response": [VEHICLE, "junk", BATTERY]})
    assert await make_api(mock_http).products() == [VEHICLE, BATTERY]
    mock_http.get(PRODUCTS, payload={"response": None})
    with pytest.raises(CloudResponseError):
        await make_api(mock_http).products()
    mock_http.get(PRODUCTS, payload=["not", "a", "dict"])
    with pytest.raises(CloudResponseError):
        await make_api(mock_http).products()


async def test_energy_sites(mock_http: MockTesla) -> None:
    unnamed = {"energy_site_id": "42", "resource_type": "battery"}
    mock_http.get(
        PRODUCTS,
        payload=products(
            VEHICLE,
            BATTERY,
            SOLAR,
            unnamed,
            {"energy_site_id": True},
            {"energy_site_id": "abc"},
            {"energy_site_id": None},
        ),
    )
    sites = await make_api(mock_http).energy_sites()
    assert [s.site_id for s in sites] == [SITE_ID, 555, 42]
    home, barn, bare = sites
    assert (home.din, home.name, home.resource_type) == (DIN, "Home", "battery")
    assert (barn.din, barn.name) == ("", "Barn")
    assert (bare.site_name, bare.name) == (None, "42")
    assert str(SITE_ID) not in repr(home)
    assert DIN not in repr(home)
    assert EnergySite.from_product({"energy_site_id": [1]}) is None

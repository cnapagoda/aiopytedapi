"""Registering a signed-connection key through Tesla's cloud."""

from __future__ import annotations

import base64
from typing import Any

import pytest

from aiopytedapi import RsaKey
from aiopytedapi.cloud import (
    KEY_PENDING,
    KEY_REMOVED,
    KEY_TIMEOUT,
    KEY_VERIFIED,
    CloudTokenRejectedError,
    KeyState,
    check_key_state,
    key_state,
    key_state_name,
    list_authorized_clients,
    register_key,
    wait_for_key_state,
)

from .helpers import SITE_ID, MockTesla, make_api, site_url

COMMAND = site_url("command")


def add_answer(state: Any, *, snake: bool = False) -> dict[str, Any]:
    if snake:
        return {
            "response": {
                "message": {
                    "payload": {
                        "authorization": {"message": {"add_authorized_client_response": {"client": {"state": state}}}}
                    }
                }
            }
        }
    return {
        "response": {
            "message": {
                "Payload": {"Authorization": {"Message": {"AddAuthorizedClientResponse": {"Client": {"State": state}}}}}
            }
        }
    }


def list_answer(*clients: dict[str, Any], snake: bool = True) -> dict[str, Any]:
    if snake:
        message = {"list_authorized_clients_response": {"clients": list(clients)}}
        return {"response": {"message": {"payload": {"authorization": {"message": message}}}}}
    message = {"ListAuthorizedClientsResponse": {"Clients": list(clients)}}
    return {"response": {"message": {"Payload": {"Authorization": {"Message": message}}}}}


def b64(der: bytes) -> str:
    return base64.b64encode(der).decode()


def test_key_states() -> None:
    assert (KEY_PENDING, KEY_TIMEOUT, KEY_VERIFIED, KEY_REMOVED) == (1, 2, 3, 4)
    assert key_state_name(3) == "VERIFIED"
    assert key_state_name(KeyState.PENDING_VERIFICATION_TIMEOUT) == "PENDING_VERIFICATION_TIMEOUT"
    assert key_state_name(9) == "UNKNOWN"
    assert key_state_name(None) == "UNKNOWN"


def test_check_key_state_add() -> None:
    assert check_key_state(add_answer(1)) == 1
    assert check_key_state(add_answer("3", snake=True), b"any key") == 3
    assert check_key_state(add_answer(None)) is None
    assert check_key_state(add_answer("PENDING")) is None
    assert check_key_state(add_answer(True)) is None
    no_client = {
        "response": {"message": {"payload": {"authorization": {"message": {"add_authorized_client_response": {}}}}}}
    }
    assert check_key_state(no_client) is None


def test_check_key_state_list() -> None:
    mine, theirs = b"\x30\x01mine", b"\x30\x01theirs"
    answer = list_answer(
        "junk",
        {"public_key": b64(theirs), "state": 3},
        {"state": 3},  # no key: never this key
        {"public_key": b64(mine), "state": 1},
    )
    assert check_key_state(answer, mine) == 1
    assert check_key_state(answer) == 3  # without a key: the first client with a state
    assert check_key_state(answer, b"\x30\x01other") is None
    pascal = list_answer({"PublicKey": b64(mine), "State": 2}, snake=False)
    assert check_key_state(pascal, mine) == 2
    # A key listed in a form that doesn't decode is compared as text.
    assert check_key_state(list_answer({"public_key": "!!", "state": 4}), mine) is None
    assert check_key_state(list_answer({"public_key": 12, "state": 4}), mine) is None
    assert check_key_state(list_answer({"public_key": "abc", "state": 4}), mine) is None  # bad padding


@pytest.mark.parametrize(
    "answer",
    [
        None,
        [],
        {},
        {"response": None},
        {"response": {"message": {"payload": {"authorization": {"message": "x"}}}}},
        {"response": {"message": {"payload": {"authorization": {"message": {"other": 1}}}}}},
        {"response": {"message": {"payload": {"authorization": {"message": {"add_authorized_client_response": []}}}}}},
        list_answer({"state": None}),
        {
            "response": {
                "message": {
                    "payload": {"authorization": {"message": {"list_authorized_clients_response": {"clients": "x"}}}}
                }
            }
        },
        {"response": {"message": {"payload": {"authorization": {"message": {"list_authorized_clients_response": 1}}}}}},
    ],
)
def test_check_key_state_none(answer: Any) -> None:
    assert check_key_state(answer) is None


async def test_register_key(mock_http: MockTesla, key: RsaKey) -> None:
    mock_http.post(COMMAND, payload=add_answer(1))
    api = make_api(mock_http)
    assert await register_key(api, SITE_ID, key, description="Home Assistant") == 1
    assert mock_http.sent("POST", COMMAND)["json"] == {
        "command_properties": {
            "message": {
                "authorization": {
                    "add_authorized_client_request": {
                        "key_type": 1,
                        "public_key": b64(key.public_key_der),
                        "authorized_client_type": 1,
                        "description": "Home Assistant",
                    }
                }
            },
            "identifier_type": 1,
        },
        "command_type": "grpc_command",
    }


async def test_register_key_default_description(mock_http: MockTesla, key: RsaKey) -> None:
    mock_http.post(COMMAND, payload={"response": {"result": True}})
    assert await register_key(make_api(mock_http), SITE_ID, key.public_key_der) is None
    request = mock_http.sent("POST", COMMAND)["json"]["command_properties"]["message"]["authorization"]
    assert request["add_authorized_client_request"]["description"] == "Powerwall LAN Client"


async def test_register_key_refused(mock_http: MockTesla, key: RsaKey) -> None:
    mock_http.post(COMMAND, status=403)
    with pytest.raises(CloudTokenRejectedError):
        await register_key(make_api(mock_http), SITE_ID, key)


async def test_register_key_bad_key(mock_http: MockTesla) -> None:
    with pytest.raises(ValueError, match="public key"):
        await register_key(make_api(mock_http), SITE_ID, b"not a key")


async def test_key_state(mock_http: MockTesla, key: RsaKey) -> None:
    answer = list_answer({"public_key": b64(key.public_key_der), "state": 3})
    mock_http.post(COMMAND, payload=answer)
    assert await key_state(make_api(mock_http), SITE_ID, key) == KEY_VERIFIED
    body = mock_http.sent("POST", COMMAND)["json"]
    assert body["command_properties"]["message"] == {"authorization": {"list_authorized_clients_request": {}}}
    mock_http.post(COMMAND, payload=answer)
    assert await list_authorized_clients(make_api(mock_http), SITE_ID) == answer


async def test_wait_for_key_state(mock_http: MockTesla, key: RsaKey) -> None:
    pending = list_answer({"public_key": b64(key.public_key_der), "state": 1})
    verified = list_answer({"public_key": b64(key.public_key_der), "state": 3})
    mock_http.post(COMMAND, payload=pending)
    mock_http.post(COMMAND, payload=list_answer())
    mock_http.post(COMMAND, payload=verified)
    assert await wait_for_key_state(make_api(mock_http), SITE_ID, key, timeout=10, delay=0) == KEY_VERIFIED
    assert len(mock_http.requests[("POST", COMMAND)]) == 3


async def test_wait_for_key_state_gives_up(mock_http: MockTesla, key: RsaKey) -> None:
    mock_http.post(COMMAND, payload=list_answer({"public_key": b64(key.public_key_der), "state": 1}))
    assert await wait_for_key_state(make_api(mock_http), SITE_ID, key, timeout=5, delay=10) == KEY_PENDING
    assert len(mock_http.requests[("POST", COMMAND)]) == 1


@pytest.mark.parametrize("final", [2, 4])
async def test_wait_for_key_state_stops_on_final(mock_http: MockTesla, key: RsaKey, final: int) -> None:
    mock_http.post(COMMAND, payload=list_answer({"public_key": b64(key.public_key_der), "state": final}))
    assert await wait_for_key_state(make_api(mock_http), SITE_ID, key, timeout=100, delay=50) == final

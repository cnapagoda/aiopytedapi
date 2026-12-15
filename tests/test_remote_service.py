"""Remote Service Access: reading the window from the device controller, and
opening or closing it with a signed command."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

import pytest

from aiopytedapi import GatewayRejectedError, RemoteServiceAccess, SignedConnectionRequired, TedapiClient
from aiopytedapi._proto import tedapi_pb2 as pb
from aiopytedapi.client import REMOTE_SERVICE_MAX_SECONDS
from aiopytedapi.keys import RsaKey
from aiopytedapi.transport import is_command

from .conftest import FakeTransport, error_answer
from .fakes import FakeSession
from .test_powerwall import CONFIG, STATUS, StubClient, make

GRANT = {"isEnabled": True, "expiryTime": "2027-01-13T21:44:41+10:30", "sessionId": "SESSION-1"}


def controller(grant: Any) -> Dict[str, Any]:
    return {"system": {"supportMode": {"remoteService": grant}}}


def window_answer(begins: datetime | None, expires: datetime | None) -> pb.MessageEnvelope:
    answer = pb.MessageEnvelope()
    response = answer.authorization.configure_remote_service_response
    response.SetInParent()
    if begins is not None:
        response.begin_time.FromDatetime(begins)
    if expires is not None:
        response.expiry_time.FromDatetime(expires)
    return answer


def query_answer(data: Dict[str, Any]) -> pb.MessageEnvelope:
    answer = pb.MessageEnvelope()
    answer.graphql.query_response.status = 1
    answer.graphql.query_response.data = json.dumps(data)
    return answer


# ── The model ───────────────────────────────────────────────────────


def test_from_device_controller() -> None:
    access = RemoteServiceAccess.from_device_controller(controller(GRANT))
    assert access is not None
    assert access.enabled is True
    assert access.expires == datetime(2027, 1, 13, 11, 14, 41, tzinfo=timezone.utc)
    assert access.session_id == "SESSION-1"
    assert "SESSION-1" not in repr(access)
    assert access.to_dict() == {"enabled": True, "expires": access.expires.isoformat(), "begins": None}


@pytest.mark.parametrize(
    "payload",
    [None, {}, {"system": None}, {"system": {"supportMode": {}}}, controller(None), controller("on")],
)
def test_not_reported(payload: Any) -> None:
    assert RemoteServiceAccess.from_device_controller(payload) is None


def test_odd_values() -> None:
    access = RemoteServiceAccess.from_device_controller(
        controller({"isEnabled": "yes", "expiryTime": "soon", "sessionId": 5})
    )
    assert access == RemoteServiceAccess(enabled=None, expires=None)


# ── Opening and closing ─────────────────────────────────────────────


async def test_open(caplog: pytest.LogCaptureFixture) -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0)
    transport = FakeTransport(window_answer(now, now + timedelta(minutes=30)))
    with caplog.at_level(logging.WARNING):
        access = await TedapiClient(transport).open_remote_service_access()
    request = transport.sent[0]
    assert request.deliveryChannel == pb.DELIVERY_CHANNEL_HERMES_COMMAND
    assert request.sender.authorizedClient == pb.AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP
    assert request.authorization.configure_remote_service_request.duration_seconds == 1800
    assert is_command(request)  # a read-only cloud relay refuses it
    assert access.enabled is True
    assert access.begins == now
    assert access.expires == now + timedelta(minutes=30)
    assert "Remote Service Access opened for 1800 s" in caplog.text


async def test_open_for_a_day() -> None:
    transport = FakeTransport(window_answer(None, None))
    access = await TedapiClient(transport).open_remote_service_access(86400)
    assert transport.sent[0].authorization.configure_remote_service_request.duration_seconds == 86400
    assert access == RemoteServiceAccess(enabled=False, expires=None, begins=None)


async def test_close(caplog: pytest.LogCaptureFixture) -> None:
    past = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=1)
    transport = FakeTransport(window_answer(past, past))
    with caplog.at_level(logging.WARNING):
        access = await TedapiClient(transport).close_remote_service_access()
    assert transport.sent[0].authorization.configure_remote_service_request.duration_seconds == 0
    assert access.enabled is False
    assert "Remote Service Access closed" in caplog.text


@pytest.mark.parametrize("duration", [59, REMOTE_SERVICE_MAX_SECONDS + 1, True, 1800.0, "1800"])
async def test_open_checks_the_duration_before_io(duration: Any) -> None:
    transport = FakeTransport()
    with pytest.raises(ValueError, match="duration_seconds"):
        await TedapiClient(transport).open_remote_service_access(duration)
    assert transport.sent == []


async def test_needs_the_signed_connection() -> None:
    client = TedapiClient(FakeTransport(signed=False))
    with pytest.raises(SignedConnectionRequired):
        await client.open_remote_service_access()
    with pytest.raises(SignedConnectionRequired):
        await client.close_remote_service_access()


async def test_gateway_refusal() -> None:
    client = TedapiClient(FakeTransport(error_answer(7, "operation not granted")))
    with pytest.raises(GatewayRejectedError) as err:
        await client.open_remote_service_access()
    assert err.value.code == 7


async def test_client_reads_the_window() -> None:
    transport = FakeTransport(query_answer(controller(GRANT)))
    access = await TedapiClient(transport).get_remote_service_access()
    assert access is not None and access.enabled is True


# ── Powerwall ───────────────────────────────────────────────────────


class RemoteServiceStub(StubClient):
    async def open_remote_service_access(self, duration_seconds: int) -> RemoteServiceAccess:
        self._check("open_remote_service")
        self.commands.append(("open_remote_service", duration_seconds))
        return RemoteServiceAccess(enabled=True, expires=None)

    async def close_remote_service_access(self) -> RemoteServiceAccess:
        self._check("close_remote_service")
        self.commands.append("close_remote_service")
        return RemoteServiceAccess(enabled=False, expires=None)


async def test_powerwall(mock_http: FakeSession, key: RsaKey) -> None:
    stub = RemoteServiceStub(CONFIG, STATUS, device_controller={**STATUS, **controller(GRANT)})
    pw = make(mock_http, key, stub)
    access = await pw.remote_service_access()
    assert access is not None and access.enabled is True
    assert (await pw.open_remote_service_access()).enabled is True
    assert (await pw.close_remote_service_access()).enabled is False
    assert stub.commands == [("open_remote_service", 1800), "close_remote_service"]
    # Each command drops the cached device controller: the next read asks again
    reads = stub.calls["device_controller"]
    await pw.remote_service_access()
    assert stub.calls["device_controller"] == reads + 1

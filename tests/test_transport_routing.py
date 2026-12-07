"""Follower routing: a query to a follower Powerwall goes over the Gateway
Wi-Fi on the follower's path, as pypowerwall 0.25.0 sends it; the signed
connection refuses it."""

from __future__ import annotations

import gzip
import hashlib

import pytest

from aiopytedapi import NotRoutableError, RsaKey, SignedTransport, TedapiClient, WifiTransport
from aiopytedapi._proto import tedapi_pb2 as pb

from .conftest import DIN, HOST
from .fakes import FakeSession

FOLLOWER = "FOLLOWER_DIN"
FOLLOWER_URL = f"https://192.168.91.1/tedapi/device/{FOLLOWER}/v1"
# sha256 of the full Message pypowerwall 0.25.0 posts for a follower's
# components (sender TEST_DIN, recipient FOLLOWER_DIN, tail 2).
PYPOWERWALL_FOLLOWER_DIGEST = "6c8d0fcf1b92494301e982dd1b9807289e6eeb07a9e6f694d3093fe56084f1bd"


def wifi_answer(data: str) -> bytes:
    message = pb.Message()
    message.message.graphql.query_response.data = data
    message.tail.value = 2
    return gzip.compress(message.SerializeToString())


async def test_follower_query_over_wifi(mock_http: FakeSession) -> None:
    mock_http.post(FOLLOWER_URL, body=wifi_answer('{"components": {}}'))
    client = TedapiClient(WifiTransport(mock_http, "PASSWORD"), din=DIN)  # type: ignore[arg-type]
    assert await client.get_components(FOLLOWER) == {"components": {}}
    sent = mock_http.sent("POST", FOLLOWER_URL)["data"]
    assert hashlib.sha256(sent).hexdigest() == PYPOWERWALL_FOLLOWER_DIGEST


async def test_signed_connection_refuses_followers(mock_http: FakeSession, key: RsaKey) -> None:
    transport = SignedTransport(mock_http, HOST, key)  # type: ignore[arg-type]
    with pytest.raises(NotRoutableError):
        await transport.send(pb.MessageEnvelope(), DIN, device=FOLLOWER)
    assert not transport.routes_followers
    assert WifiTransport(mock_http, "PASSWORD").routes_followers  # type: ignore[arg-type]


async def test_signed_connection_routes_to_the_leader(mock_http: FakeSession, key: RsaKey) -> None:
    # A site with several Powerwalls: pypowerwall asks the leader's own
    # Powerwall as a routed request (sender and recipient the leader).
    answer = pb.RoutableMessage()
    reply = pb.MessageEnvelope()
    reply.graphql.query_response.data = "{}"
    answer.protobuf_message_as_bytes = reply.SerializeToString()
    mock_http.post(f"https://{HOST}/tedapi/v1r", body=answer.SerializeToString())
    request = pb.MessageEnvelope()
    request.recipient.din = DIN
    await SignedTransport(mock_http, HOST, key).send(request, DIN, device=DIN)  # type: ignore[arg-type]
    sent = pb.RoutableMessage()
    sent.ParseFromString(mock_http.sent("POST", f"https://{HOST}/tedapi/v1r")["data"])
    envelope = pb.MessageEnvelope()
    envelope.ParseFromString(sent.protobuf_message_as_bytes)
    assert (envelope.sender.din, envelope.recipient.din) == (DIN, DIN)
    assert not request.HasField("sender")  # the caller's envelope is left alone

"""The gateway through Tesla's cloud relay (``device_command``)."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from aiopytedapi import (
    GatewayBusyError,
    GatewayConnectionError,
    KeyNotAuthorizedError,
    KeyPendingVerificationError,
    NotRoutableError,
    RsaKey,
    SignedConnectionRequired,
    TedapiClient,
    UnexpectedResponseError,
)
from aiopytedapi._proto import tedapi_pb2 as pb
from aiopytedapi.cloud import (
    RELAY_SIGNATURE_LIFETIME,
    CloudAuthError,
    CloudError,
    CloudRelayTransport,
    CloudSiteNotFoundError,
)
from aiopytedapi.transport import signature_payload

from .helpers import BATTERY, DIN, OTHER_BATTERY, OWNER, SITE_ID, MockTesla, make_api, site_url

RELAY = site_url("device_command")
PRODUCTS = f"{OWNER}/api/1/products"


def read_request() -> pb.MessageEnvelope:
    envelope = pb.MessageEnvelope()
    envelope.deliveryChannel = pb.DELIVERY_CHANNEL_HERMES_COMMAND
    envelope.filestore.readFileRequest.domain = pb.FILE_STORE_API_DOMAIN_CONFIG_JSON
    envelope.filestore.readFileRequest.name = "config.json"
    return envelope


def command_request() -> pb.MessageEnvelope:
    envelope = pb.MessageEnvelope()
    envelope.deliveryChannel = pb.DELIVERY_CHANNEL_HERMES_COMMAND
    envelope.teg.cancel_manual_backup_event_request.SetInParent()
    return envelope


def config_envelope(config: dict[str, Any]) -> pb.MessageEnvelope:
    envelope = pb.MessageEnvelope()
    envelope.filestore.readFileResponse.file.blob = json.dumps(config).encode()
    envelope.filestore.readFileResponse.hash = b"HASH"
    return envelope


def relayed(inner: bytes) -> dict[str, Any]:
    return {"response": {"message_envelope_as_bytes": base64.b64encode(inner).decode(), "request_id": "r"}}


def transport(mock_http: MockTesla, key: RsaKey, **kwargs: Any) -> CloudRelayTransport:
    return CloudRelayTransport(make_api(mock_http), SITE_ID, key, **kwargs)


async def test_read_is_signed_and_relayed(mock_http: MockTesla, key: RsaKey) -> None:
    mock_http.post(RELAY, payload=relayed(config_envelope({"vin": "x"}).SerializeToString()))
    relay = transport(mock_http, key)
    request = read_request()

    answer = await relay.send(request, DIN)

    assert json.loads(answer.filestore.readFileResponse.file.blob) == {"vin": "x"}
    data = mock_http.sent("POST", RELAY)["json"]["data"]
    assert data["identifier_type"] == 1
    assert data["target_id"] == DIN
    assert set(data) == {"identifier_type", "routable_message", "target_id"}
    routable = pb.RoutableMessage()
    routable.ParseFromString(base64.b64decode(data["routable_message"]))
    assert routable.to_destination.domain == pb.DOMAIN_ENERGY_DEVICE
    assert routable.protobuf_message_as_bytes == request.SerializeToString()
    assert routable.signature_data.signer_identity.public_key == key.public_key_der
    expires_at = routable.signature_data.rsa_data.expires_at
    signed = signature_payload(DIN, expires_at, routable.protobuf_message_as_bytes)
    assert routable.signature_data.rsa_data.signature == key.sign(signed)
    assert relay.signed and not relay.routes_followers
    assert relay.public_key_der == key.public_key_der
    assert RELAY_SIGNATURE_LIFETIME == 30


async def test_signature_lifetime(mock_http: MockTesla, key: RsaKey, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aiopytedapi.transport.time.time", lambda: 1000.2)
    mock_http.post(RELAY, payload=relayed(config_envelope({}).SerializeToString()), repeat=True)

    await transport(mock_http, key).send(read_request(), DIN)
    await transport(mock_http, key, signature_lifetime=5).send(read_request(), DIN)

    expiries = []
    for index in range(2):
        routable = pb.RoutableMessage()
        routable.ParseFromString(
            base64.b64decode(mock_http.sent("POST", RELAY, index)["json"]["data"]["routable_message"])
        )
        expiries.append(routable.signature_data.rsa_data.expires_at)
    assert expiries == [1031, 1006]
    with pytest.raises(ValueError, match="signature_lifetime"):
        transport(mock_http, key, signature_lifetime=0)


async def test_client_reads_config_with_the_din_from_the_products(mock_http: MockTesla, key: RsaKey) -> None:
    mock_http.get(PRODUCTS, payload={"response": [OTHER_BATTERY, {"vin": "car"}, BATTERY]})
    mock_http.post(RELAY, payload=relayed(config_envelope({"default_real_mode": "backup"}).SerializeToString()))
    client = TedapiClient(transport(mock_http, key))

    assert await client.connect() == DIN
    assert await client.get_config() == {"default_real_mode": "backup"}
    assert mock_http.sent("POST", RELAY)["json"]["data"]["target_id"] == DIN


async def test_din_lookup_failures(mock_http: MockTesla, key: RsaKey) -> None:
    mock_http.get(PRODUCTS, payload={"response": [OTHER_BATTERY]})
    with pytest.raises(CloudSiteNotFoundError):
        await transport(mock_http, key).get_din()
    mock_http.get(PRODUCTS, payload={"response": [{**BATTERY, "gateway_id": None}]})
    with pytest.raises(UnexpectedResponseError, match="no gateway DIN"):
        await transport(mock_http, key).get_din()


async def test_commands_are_refused_unless_allowed(mock_http: MockTesla, key: RsaKey) -> None:
    with pytest.raises(SignedConnectionRequired, match="allow_commands"):
        await transport(mock_http, key).send(command_request(), DIN)
    assert not mock_http.requests

    reply = pb.MessageEnvelope()
    reply.teg.cancel_manual_backup_event_response.SetInParent()
    mock_http.post(RELAY, payload=relayed(reply.SerializeToString()))
    answer = await transport(mock_http, key, allow_commands=True).send(command_request(), DIN)
    assert answer.teg.HasField("cancel_manual_backup_event_response")
    assert len(mock_http.requests[("POST", RELAY)]) == 1


async def test_followers_are_not_routable(mock_http: MockTesla, key: RsaKey) -> None:
    with pytest.raises(NotRoutableError):
        await transport(mock_http, key).send(read_request(), DIN, device="1707000-11-J--TG1")
    assert not mock_http.requests
    mock_http.post(RELAY, payload=relayed(config_envelope({}).SerializeToString()))
    await transport(mock_http, key).send(read_request(), DIN, device=DIN)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (408, GatewayConnectionError),
        (429, GatewayBusyError),
        (503, GatewayBusyError),
        (403, CloudAuthError),
        (400, CloudError),
    ],
)
async def test_http_errors(mock_http: MockTesla, key: RsaKey, status: int, error: type[Exception]) -> None:
    mock_http.post(RELAY, status=status, payload={"error": "nope"})
    with pytest.raises(error):
        await transport(mock_http, key).send(read_request(), DIN)
    assert len(mock_http.requests[("POST", RELAY)]) == 1


async def test_tesla_unreachable(mock_http: MockTesla, key: RsaKey) -> None:
    mock_http.post(RELAY, exception=httpx.ConnectError("down"))
    with pytest.raises(GatewayConnectionError):
        await transport(mock_http, key).send(read_request(), DIN)


@pytest.mark.parametrize(
    "payload",
    [None, [], {"response": None}, {"response": {}}, {"response": {"message_envelope_as_bytes": 5}}],
)
async def test_answer_without_a_gateway_message(mock_http: MockTesla, key: RsaKey, payload: Any) -> None:
    mock_http.post(RELAY, body=json.dumps(payload).encode())
    with pytest.raises(UnexpectedResponseError, match="no gateway message"):
        await transport(mock_http, key).send(read_request(), DIN)


async def test_bad_gateway_messages(mock_http: MockTesla, key: RsaKey) -> None:
    relay = transport(mock_http, key)
    mock_http.post(RELAY, payload={"response": {"message_envelope_as_bytes": "not base64!"}})
    with pytest.raises(UnexpectedResponseError, match="base64"):
        await relay.send(read_request(), DIN)
    mock_http.post(RELAY, payload=relayed(b""))
    with pytest.raises(KeyNotAuthorizedError) as caught:
        await relay.send(read_request(), DIN)
    assert not isinstance(caught.value, KeyPendingVerificationError)
    mock_http.post(RELAY, payload=relayed(b"Authorization not verified"))
    with pytest.raises(KeyPendingVerificationError):
        await relay.send(read_request(), DIN)
    mock_http.post(RELAY, payload=relayed(b"\xff\xff\xff"))
    with pytest.raises(UnexpectedResponseError, match="could not be decoded"):
        await relay.send(read_request(), DIN)

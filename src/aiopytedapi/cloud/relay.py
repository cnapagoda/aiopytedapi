"""The gateway through Tesla's cloud: a :class:`~aiopytedapi.transport.Transport`
that posts the signed message of the signed connection to Tesla
(``POST api/1/energy_sites/{id}/device_command``), which passes it to the
gateway and returns the gateway's answer. The gateway needs no address on
your network for it, only its own connection to Tesla.

It needs a key the gateway has verified (see
:func:`~aiopytedapi.cloud.registration.register_key`) and a cloud backend with
a token for the site: an :class:`~aiopytedapi.cloud.owner_api.OwnerApi` or a
:class:`~aiopytedapi.cloud.fleet_api.FleetApi`. Tesla does not document the
endpoint. On the Fleet API a request may be charged to your developer
application like any other.

Tried against Tesla on a Powerwall 3 (firmware 26.42.2): reads through the
Fleet API and the Owner API (config.json, the status and component queries,
system info, backup events, the network status, the authorized clients), and
through the Fleet API a config.json write and a cancel max backup command.
Dispatch, max backup and off-grid commands were not tried. Commands are
refused here unless ``allow_commands`` is set.

Nothing here logs a token, a key, the DIN or a site ID.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from typing import Any, Optional

from google.protobuf.message import DecodeError

from .._proto import tedapi_pb2 as pb
from ..exceptions import (
    GatewayBusyError,
    GatewayConnectionError,
    KeyNotAuthorizedError,
    KeyPendingVerificationError,
    NotRoutableError,
    SignedConnectionRequired,
    UnexpectedResponseError,
)
from ..keys import RsaKey
from ..transport import RequestGate, Transport, is_command, signed_message
from .api import CloudApi, EnergySite
from .exceptions import CloudBusyError, CloudConnectionError, CloudError, CloudSiteNotFoundError

_LOGGER = logging.getLogger(__name__)

#: How long a relayed signature stays valid (seconds): longer than on the
#: local network, for the trip through Tesla.
RELAY_SIGNATURE_LIFETIME = 30
#: Tesla's ``identifier_type`` for a gateway DIN.
_IDENTIFIER_DIN = 1
#: Tesla's status when the gateway did not answer it in time.
_NO_ANSWER = 408
_NOT_VERIFIED = b"authorization not verified"


class CloudRelayTransport(Transport):
    """Signed requests to a gateway, carried by Tesla's cloud.

    ``api`` is the cloud backend, ``site_id`` the energy site and ``key`` the
    RSA key registered with the gateway. Pass the result to
    :class:`~aiopytedapi.client.TedapiClient`; without ``din=`` there, the DIN
    is taken from the account's product list.

    Only requests that read are sent unless ``allow_commands`` is True: a
    command raises :class:`~aiopytedapi.exceptions.SignedConnectionRequired`.
    A request is never sent twice. Follower Powerwalls can't be addressed.

    A gateway Tesla can't reach raises
    :class:`~aiopytedapi.exceptions.GatewayConnectionError`, Tesla being busy
    :class:`~aiopytedapi.exceptions.GatewayBusyError`; a refused token and
    other cloud failures raise the backend's
    :class:`~aiopytedapi.cloud.exceptions.CloudError`."""

    signed = True

    def __init__(
        self,
        api: CloudApi,
        site_id: int,
        key: RsaKey,
        *,
        allow_commands: bool = False,
        signature_lifetime: int = RELAY_SIGNATURE_LIFETIME,
    ) -> None:
        if signature_lifetime < 1:
            raise ValueError("signature_lifetime must be at least 1 second")
        # No session and no gateway address: Tesla's cloud is the route.
        self.host = "cloud"
        self._gate = RequestGate()
        self._api = api
        self._site_id = int(site_id)
        self.key = key
        self.allow_commands = allow_commands
        self._lifetime = signature_lifetime

    @property
    def public_key_der(self) -> bytes:
        return self.key.public_key_der

    async def get_din(self) -> str:
        """The DIN of the site's gateway, from the account's product list."""
        for product in await self._api.products():
            site = EnergySite.from_product(product)
            if site is not None and site.site_id == self._site_id:
                if not site.din:
                    raise UnexpectedResponseError("Tesla's product list has no gateway DIN for the site")
                return site.din
        raise CloudSiteNotFoundError("the Tesla account has no such energy site")

    async def send(self, envelope: pb.MessageEnvelope, din: str, *, device: Optional[str] = None) -> pb.MessageEnvelope:
        if device is not None and device != din:
            raise NotRoutableError("the cloud relay can't reach a follower Powerwall")
        command = is_command(envelope)
        if command and not self.allow_commands:
            raise SignedConnectionRequired(
                "this cloud relay only reads: commands need allow_commands=True, or the signed connection"
            )
        envelope_bytes = envelope.SerializeToString()
        async with self._gate.hold(command):
            # The RSA signature takes a few milliseconds: made in a worker
            # thread, just before sending, so it doesn't expire in the queue.
            message = await asyncio.to_thread(signed_message, self.key, envelope_bytes, din, self._lifetime)
            body = {
                "data": {
                    "identifier_type": _IDENTIFIER_DIN,
                    "routable_message": base64.b64encode(message).decode(),
                    "target_id": din,
                }
            }
            try:
                answer = await self._api.request(
                    "POST", f"api/1/energy_sites/{self._site_id}/device_command", json=body
                )
            except CloudBusyError as err:
                raise GatewayBusyError(str(err)) from err
            except CloudConnectionError as err:
                raise GatewayConnectionError(str(err)) from err
            except CloudError as err:
                if err.status == _NO_ANSWER:
                    raise GatewayConnectionError("the gateway did not answer Tesla's cloud (HTTP 408)") from err
                raise
        return self._parse(answer)

    def _parse(self, answer: Any) -> pb.MessageEnvelope:
        response = answer.get("response") if isinstance(answer, dict) else None
        encoded = response.get("message_envelope_as_bytes") if isinstance(response, dict) else None
        if not isinstance(encoded, str):
            raise UnexpectedResponseError("Tesla's answer has no gateway message")
        try:
            inner = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as err:
            raise UnexpectedResponseError("the gateway message in Tesla's answer is not base64") from err
        if not inner:
            raise KeyNotAuthorizedError("the gateway answered with no data (key not accepted?)", self.key.fingerprint)
        envelope = pb.MessageEnvelope()
        try:
            envelope.ParseFromString(inner)
        except DecodeError as err:
            if _NOT_VERIFIED in inner.lower():
                raise KeyPendingVerificationError(
                    "the key is registered but not verified yet: toggle the Powerwall's On/Off switch",
                    self.key.fingerprint,
                ) from err
            raise UnexpectedResponseError("the gateway's answer could not be decoded") from err
        return envelope


__all__ = ["RELAY_SIGNATURE_LIFETIME", "CloudRelayTransport"]

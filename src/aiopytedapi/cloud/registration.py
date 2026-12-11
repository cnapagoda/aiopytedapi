"""Registering an RSA key with a Powerwall through Tesla's cloud, for the
signed local connection (``/tedapi/v1r``).

The key is sent to the gateway as an ``add_authorized_client_request`` gRPC
command through the energy site's ``command`` endpoint; the gateway then
lists it in ``list_authorized_clients``. It stays pending until someone
toggles the Powerwall's On/Off switch within about 10 minutes; after that
window it times out, and registering the same key again reopens it.

A port of pypowerwall's ``v1r_register`` module (``step4_register_key``,
``_poll_key_state``, ``_check_key_state``; MIT, Jason A. Cox), with the
same request body and the same reading of Tesla's answer. The calls go
through a :class:`~aiopytedapi.cloud.api.CloudApi`, in practice an
:class:`~aiopytedapi.cloud.owner_api.OwnerApi`. A
:class:`~aiopytedapi.cloud.fleet_api.FleetApi` is accepted by the types, but
registering a key through the Fleet API has not been tried against Tesla.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import enum
import logging
import time
from typing import Any

from ..keys import KeyInput, RsaKey, rsa_public_key_der
from .api import CloudApi

_LOGGER = logging.getLogger(__name__)


class KeyState(enum.IntEnum):
    """An authorized client's state, as the gateway reports it."""

    PENDING_VERIFICATION = 1
    #: The verification window closed; the key can't become verified unless
    #: it is registered again.
    PENDING_VERIFICATION_TIMEOUT = 2
    VERIFIED = 3
    REMOVED = 4


KEY_PENDING = KeyState.PENDING_VERIFICATION
KEY_TIMEOUT = KeyState.PENDING_VERIFICATION_TIMEOUT
KEY_VERIFIED = KeyState.VERIFIED
KEY_REMOVED = KeyState.REMOVED
#: States that polling can't change.
FINAL_STATES = frozenset({KEY_TIMEOUT, KEY_VERIFIED, KEY_REMOVED})
#: The description pypowerwall registers keys under.
DEFAULT_DESCRIPTION = "Powerwall LAN Client"
#: How long pypowerwall watches for VERIFIED after the On/Off switch toggle,
#: and how often it asks.
POST_PROOF_POLL_SECONDS = 120.0
POST_PROOF_POLL_DELAY = 10.0


def key_state_name(state: int | None) -> str:
    """The name of a key state ("UNKNOWN" for anything else)."""
    try:
        return KeyState(state).name if state is not None else "UNKNOWN"
    except ValueError:
        return "UNKNOWN"


def _state(client: dict[str, Any]) -> int | None:
    state = client.get("state") or client.get("State")
    if state is None or isinstance(state, bool):
        return None
    try:
        return int(state)
    except (TypeError, ValueError):
        return None


def _same_key(client: dict[str, Any], public_der: bytes) -> bool:
    listed = client.get("public_key") or client.get("PublicKey") or ""
    if not listed or not isinstance(listed, str):
        return False
    try:
        return base64.b64decode(listed) == public_der
    except (binascii.Error, ValueError):
        return listed == base64.b64encode(public_der).decode()


def _dig(node: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def check_key_state(response: Any, public_key_der: bytes | None = None) -> int | None:
    """The key state in Tesla's answer to an add or list command, or None
    when it has none (pypowerwall's ``_check_key_state``).

    An add answer gives the new client's state. In a list answer, with
    ``public_key_der`` only the client with that key counts (another key, such
    as the Tesla app's, may already be verified); without it, the first client
    with a state. Accepts Tesla's PascalCase and snake_case field names."""
    message = _dig(response, "response", "message", "Payload", "Authorization", "Message")
    if not isinstance(message, dict):
        message = _dig(response, "response", "message", "payload", "authorization", "message")
    if not isinstance(message, dict):
        return None
    for key in ("AddAuthorizedClientResponse", "add_authorized_client_response"):
        added = message.get(key)
        if isinstance(added, dict):
            client = added.get("client") or added.get("Client")
            if isinstance(client, dict):
                state = _state(client)
                if state is not None:
                    return state
    for key in ("ListAuthorizedClientsResponse", "list_authorized_clients_response"):
        listed = message.get(key)
        if not isinstance(listed, dict):
            continue
        clients = listed.get("clients") or listed.get("Clients") or []
        for client in clients if isinstance(clients, list) else []:
            if not isinstance(client, dict):
                continue
            if public_key_der is not None and not _same_key(client, public_key_der):
                continue
            state = _state(client)
            if state is not None:
                return state
    return None


def _grpc_body(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "command_properties": {"message": {"authorization": message}, "identifier_type": 1},
        "command_type": "grpc_command",
    }


async def _command(api: CloudApi, site_id: int, message: dict[str, Any]) -> Any:
    return await api.request("POST", f"api/1/energy_sites/{int(site_id)}/command", json=_grpc_body(message))


async def register_key(
    api: CloudApi, site_id: int, public_key: KeyInput | RsaKey, *, description: str = DEFAULT_DESCRIPTION
) -> int | None:
    """Ask the site's gateway to trust a key; returns the key's state if
    Tesla's answer reports it (3 when the cloud verified it at once).

    ``public_key`` is an :class:`~aiopytedapi.keys.RsaKey`, PKCS#1 DER bytes,
    or a PEM/base64 public key; it is sent as base64 PKCS#1 DER. Registering
    the same key again reopens an expired verification window."""
    public_der = rsa_public_key_der(public_key)
    response = await _command(
        api,
        site_id,
        {
            "add_authorized_client_request": {
                "key_type": 1,
                "public_key": base64.b64encode(public_der).decode(),
                "authorized_client_type": 1,
                "description": description,
            }
        },
    )
    state = check_key_state(response, public_der)
    _LOGGER.debug("Key registration sent; reported state %s", key_state_name(state))
    return state


async def list_authorized_clients(api: CloudApi, site_id: int) -> Any:
    """Tesla's raw answer to ``list_authorized_clients_request`` (the
    gateway's authorized clients and their states)."""
    return await _command(api, site_id, {"list_authorized_clients_request": {}})


async def key_state(api: CloudApi, site_id: int, public_key: KeyInput | RsaKey) -> int | None:
    """This key's state in the gateway's authorized-client list, or None when
    it isn't listed."""
    public_der = rsa_public_key_der(public_key)
    return check_key_state(await list_authorized_clients(api, site_id), public_der)


async def wait_for_key_state(
    api: CloudApi,
    site_id: int,
    public_key: KeyInput | RsaKey,
    *,
    timeout: float = POST_PROOF_POLL_SECONDS,
    delay: float = POST_PROOF_POLL_DELAY,
) -> int | None:
    """Ask for the key's state every ``delay`` seconds until it is final
    (verified, timed out or removed) or ``timeout`` seconds have passed;
    returns the last state seen (pypowerwall's ``_poll_key_state`` with a
    deadline). The first check is made at once."""
    public_der = rsa_public_key_der(public_key)
    deadline = time.monotonic() + timeout
    while True:
        state = await key_state(api, site_id, public_der)
        _LOGGER.debug("Key state: %s", key_state_name(state))
        if state in FINAL_STATES or time.monotonic() + delay > deadline:
            return state
        await asyncio.sleep(delay)


__all__ = [
    "DEFAULT_DESCRIPTION",
    "FINAL_STATES",
    "KEY_PENDING",
    "KEY_REMOVED",
    "KEY_TIMEOUT",
    "KEY_VERIFIED",
    "POST_PROOF_POLL_DELAY",
    "POST_PROOF_POLL_SECONDS",
    "KeyState",
    "check_key_state",
    "key_state",
    "key_state_name",
    "list_authorized_clients",
    "register_key",
    "wait_for_key_state",
]

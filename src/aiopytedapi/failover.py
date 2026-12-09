"""Signed connection with a Wi-Fi failover.

:class:`FailoverTransport` sends signed requests to the gateway's
home-network address and, once that stops answering, to the gateway's own
Wi-Fi address (the same key, signed the same way):

- Closed: requests go over the home network. The third consecutive
  connection failure (no answer, or a timeout) trips the failover. An HTTP
  error from a gateway that answered doesn't count.
- Tripped: requests go over the Wi-Fi. When the retry time comes, one
  request first tries the home network again (log in and fetch the DIN):
  success closes the failover, failure doubles the wait (from 8 minutes,
  up to about 2 hours).
- A command that changes something is sent over the Wi-Fi only after a
  signed read over the Wi-Fi worked in the last 60 seconds: if that read
  fails, nothing was sent.
- If the home network is down when the DIN is first fetched, it starts
  tripped, on the Wi-Fi.
- Without the customer login (``din`` given, connections without a
  password) the gateway's DIN is never requested: the home-network retry is
  a signed read of config.json instead.

Ported from pypowerwall's TEDAPI v1r LAN failover with ``wifi_v1r_fallback``
(MIT, Copyright (c) Jason A. Cox and contributors; see NOTICE).
"""

from __future__ import annotations

import logging
import time
from typing import Optional

from ._proto import tedapi_pb2 as pb
from .exceptions import GatewayConnectionError
from .transport import SignedTransport, Transport, is_command

_LOGGER = logging.getLogger(__name__)

#: Consecutive connection failures that trip the failover.
TRIP_AFTER = 3
#: Seconds a successful read over the Wi-Fi lets commands use it.
READY_SECONDS = 60.0
#: The longest wait before retrying the home network (seconds).
MAX_BACKOFF = 7680.0


def backoff(failures: int) -> float:
    """Seconds before retrying the home network after ``failures``
    consecutive failures: 60 s doubled per failure, at most about 2 hours."""
    return float(min(60 * (2**failures), MAX_BACKOFF))


class FailoverTransport(Transport):
    """A signed connection over the home network (``primary``) that fails
    over to the gateway's Wi-Fi address (``fallback``). Both must sign with
    the same key. ``din`` is the gateway's DIN when the caller knows it
    (needed when the connections have no customer login)."""

    signed = True

    def __init__(self, primary: SignedTransport, fallback: SignedTransport, *, din: Optional[str] = None) -> None:
        if primary.public_key_der != fallback.public_key_der:
            raise ValueError("both connections must sign with the same key")
        self.primary = primary
        self.fallback = fallback
        self.host = primary.host
        self._lan_failed = False
        self._failures = 0
        self._retry_at = 0.0
        self._ready_until = 0.0
        self._last_failure_at = float("-inf")
        self._din: Optional[str] = din

    @property
    def public_key_der(self) -> bytes:
        return self.primary.public_key_der

    @property
    def lan_failed(self) -> bool:
        """True while requests go over the Wi-Fi."""
        return self._lan_failed

    @property
    def active(self) -> SignedTransport:
        """The connection requests use now."""
        return self.fallback if self._lan_failed else self.primary

    # ── State ───────────────────────────────────────────────────────

    def _trip(self, failures: int) -> float:
        self._lan_failed = True
        self._failures = failures
        wait = backoff(failures)
        self._retry_at = time.monotonic() + wait
        return wait

    def _record(self, ok: bool, started: Optional[float] = None) -> None:
        """Count a home-network request's outcome. A failed request that
        ``started`` before the last counted failure was already on its way or
        waiting then: it belongs to the same outage and isn't counted again."""
        if self._lan_failed:
            return  # the retry decides once tripped
        if ok:
            self._failures = 0
            return
        if started is not None and started < self._last_failure_at:
            return
        self._last_failure_at = time.monotonic()
        self._failures += 1
        if self._failures >= TRIP_AFTER:
            wait = self._trip(self._failures)
            _LOGGER.warning(
                "The gateway's home-network address failed %d times in a row: using its Wi-Fi (retrying in %.0f s)",
                self._failures,
                wait,
            )

    def _reset(self) -> None:
        self._lan_failed = False
        self._failures = 0
        self._retry_at = 0.0
        self._ready_until = 0.0

    async def _maybe_recover(self) -> None:
        """Retry the home network once the wait is over (one caller)."""
        if not self._lan_failed or time.monotonic() < self._retry_at:
            return
        # Claim the retry: others keep using the Wi-Fi meanwhile.
        self._retry_at = time.monotonic() + backoff(self._failures + 1)
        try:
            if self._din is not None and not self.primary.customer_login:
                # No login: the DIN endpoint would refuse. A signed read
                # shows as well that the home network answers.
                din = self._din
                await self.primary.send(self._probe(din), din)
            else:
                din = await self.primary.get_din()
        except GatewayConnectionError:
            wait = self._trip(self._failures + 1)
            _LOGGER.info("The gateway's home-network address is still down (retrying in %.0f s)", wait)
            return
        self._din = din
        self._reset()
        _LOGGER.warning("The gateway's home-network address answers again: using it")

    @staticmethod
    def _probe(din: str) -> pb.MessageEnvelope:
        """A signed read of config.json."""
        probe = pb.MessageEnvelope()
        probe.deliveryChannel = pb.DELIVERY_CHANNEL_HERMES_COMMAND
        probe.sender.authorizedClient = pb.AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP
        probe.recipient.din = din
        probe.filestore.readFileRequest.domain = pb.FILE_STORE_API_DOMAIN_CONFIG_JSON
        probe.filestore.readFileRequest.name = "config.json"
        return probe

    async def _ensure_ready(self, din: str) -> None:
        """A signed read over the Wi-Fi, at most every READY_SECONDS, before a
        command goes that way. Raises if it fails: then nothing was sent."""
        if time.monotonic() < self._ready_until:
            return
        self._ready_until = 0.0
        await self.fallback.send(self._probe(din), din)
        self._ready_until = time.monotonic() + READY_SECONDS

    # ── Transport ───────────────────────────────────────────────────

    async def get_din(self) -> str:
        await self._maybe_recover()
        if self._lan_failed:
            return await self.fallback.get_din()
        try:
            din = await self.primary.get_din()
        except GatewayConnectionError:
            if self._din is not None:
                self._record(False)
                raise
            # Down at the first connect: start on the Wi-Fi.
            din = await self.fallback.get_din()
            wait = self._trip(max(self._failures + 1, TRIP_AFTER))
            _LOGGER.warning(
                "The gateway's home-network address doesn't answer: using its Wi-Fi (retrying in %.0f s)", wait
            )
        else:
            self._record(True)
        self._din = din
        return din

    async def send(self, envelope: pb.MessageEnvelope, din: str, *, device: Optional[str] = None) -> pb.MessageEnvelope:
        await self._maybe_recover()
        if self._lan_failed:
            if is_command(envelope):
                await self._ensure_ready(din)
            return await self.fallback.send(envelope, din, device=device)
        started = time.monotonic()
        try:
            answer = await self.primary.send(envelope, din, device=device)
        except GatewayConnectionError:
            self._record(False, started)
            raise
        self._record(True)
        return answer


__all__ = ["READY_SECONDS", "TRIP_AFTER", "FailoverTransport", "backoff", "is_command"]

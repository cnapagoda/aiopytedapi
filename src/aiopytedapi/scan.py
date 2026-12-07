"""Find Tesla Energy Gateways on the local network.

Each address in the network is probed on port 443; an address that answers
is asked for ``/api/status`` (a Powerwall 2 / Powerwall+ gateway or a Tesla
inverter answers with its DIN and firmware version), else for
``/tedapi/din`` (a Powerwall 3 refuses it with a recognisable message).
Nothing is sent but these unauthenticated GET requests.

Ported from pypowerwall's ``scan`` (MIT, Copyright (c) Jason A. Cox and
contributors; see NOTICE), as async code with bounded concurrency.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import socket
from dataclasses import dataclass
from typing import Dict, List, Optional, Union

import aiohttp

_LOGGER = logging.getLogger(__name__)

UNKNOWN = "Unknown"
#: The ``din`` a Powerwall 3 is listed with (it doesn't tell its DIN).
POWERWALL_3 = "Powerwall-3"
#: The ``firmware`` text a Powerwall 3 is listed with.
POWERWALL_3_NOTE = "Cloud and TEDAPI Mode support only - See https://tinyurl.com/pw3support"
_PW3_REFUSAL = "User does not have adequate access rights"
#: The most addresses probed at once.
MAX_CONCURRENCY = 256
#: Seconds allowed for each HTTP request once the port answered.
HTTP_TIMEOUT = 5.0
_FALLBACK_NETWORK = "192.168.1.0/24"


@dataclass(frozen=True)
class FoundGateway:
    """A gateway found by :func:`scan`. A Powerwall 3 doesn't tell its DIN
    or firmware: it's listed with ``din`` "Powerwall-3"."""

    ip: str
    din: str
    firmware: str
    up_time: Optional[str] = None

    @property
    def powerwall_3(self) -> bool:
        return self.din == POWERWALL_3

    def to_dict(self) -> Dict[str, str]:
        """pypowerwall's ``scan(json_output=True)`` entry."""
        entry = {"ip": self.ip, "din": self.din, "firmware": self.firmware}
        if self.up_time is not None:
            entry["up_time"] = self.up_time
        return entry


def local_ip() -> str:
    """This host's address on the network with the default route. No packet
    is sent: connecting a UDP socket only picks the route."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("8.8.8.8", 80))
        return str(sock.getsockname()[0])


def scan_network(network: Union[str, ipaddress.IPv4Network, None] = None) -> ipaddress.IPv4Network:
    """The network to scan: ``network`` (a CIDR, or an address meaning its
    /24), else this host's /24, else 192.168.1.0/24."""
    if isinstance(network, ipaddress.IPv4Network):
        return network
    try:
        cidr = network if network is not None else local_ip()
        if "/" not in cidr:
            cidr += "/24"
        return ipaddress.IPv4Network(cidr, strict=False)
    except (OSError, ValueError):
        if network is not None:
            raise ValueError(f"not an IPv4 network: {network!r}") from None
        return ipaddress.IPv4Network(_FALLBACK_NETWORK)


async def port_open(address: str, port: int = 443, timeout: float = 1.0) -> bool:
    """Whether ``address`` accepts a TCP connection on ``port``."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


async def _get(session: aiohttp.ClientSession, url: str) -> tuple[int, str]:
    timeout = aiohttp.ClientTimeout(total=HTTP_TIMEOUT)
    async with session.request("GET", url, ssl=False, timeout=timeout) as resp:
        return resp.status, (await resp.read()).decode("utf-8", errors="replace")


def _from_status(address: str, body: str) -> Optional[FoundGateway]:
    """The gateway an ``/api/status`` answer describes, if it describes one."""
    data = json.loads(body)
    if not isinstance(data, dict):
        return None
    din = data.get("din", UNKNOWN)
    version = data.get("version", UNKNOWN)
    if din == UNKNOWN and version == UNKNOWN:
        return None
    return FoundGateway(address, str(din), str(version), str(data.get("up_time_seconds", UNKNOWN)))


async def probe(session: aiohttp.ClientSession, address: str, *, timeout: float = 1.0) -> Optional[FoundGateway]:
    """The gateway at ``address``, or None if there isn't one."""
    if not await port_open(address, timeout=timeout):
        return None
    try:
        status, body = await _get(session, f"https://{address}/api/status")
        if status != 404:
            return _from_status(address, body)
        _, body = await _get(session, f"https://{address}/tedapi/din")
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, UnicodeError):
        return None
    return FoundGateway(address, POWERWALL_3, POWERWALL_3_NOTE) if _PW3_REFUSAL in body else None


async def scan(
    session: aiohttp.ClientSession,
    network: Union[str, ipaddress.IPv4Network, None] = None,
    *,
    concurrency: int = 30,
    timeout: float = 1.0,
) -> List[FoundGateway]:
    """Find the gateways on ``network`` (see :func:`scan_network`), in
    address order. ``timeout`` is for each port probe; ``concurrency`` (at
    most 256) is how many addresses are probed at once. A network larger than
    a /24 takes a while."""
    hosts = [str(address) for address in scan_network(network).hosts()]
    limit = asyncio.Semaphore(max(1, min(concurrency, MAX_CONCURRENCY)))

    async def one(address: str) -> Optional[FoundGateway]:
        async with limit:
            return await probe(session, address, timeout=timeout)

    results = await asyncio.gather(*(one(address) for address in hosts))
    found = [gateway for gateway in results if gateway is not None]
    _LOGGER.debug("Scanned %d addresses, found %d gateways", len(hosts), len(found))
    return found


__all__ = ["POWERWALL_3", "FoundGateway", "local_ip", "port_open", "probe", "scan", "scan_network"]

"""The gateway scan against a fake session; the port probe against a local
server."""

from __future__ import annotations

import asyncio
import ipaddress

import aiohttp
import pytest

from aiopytedapi import scan as scan_mod
from aiopytedapi.scan import POWERWALL_3, FoundGateway, port_open, probe, scan, scan_network

from .fakes import FakeSession

STATUS = {
    "din": "1232100-00-E--TG000000000000",
    "start_time": "2024-11-29 17:01:30 +0800",
    "up_time_seconds": "23h48m59s",
    "version": "24.36.2 46990655",
}


@pytest.fixture
def ports_open(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    reachable: set[str] = set()

    async def fake_port_open(address: str, port: int = 443, timeout: float = 1.0) -> bool:
        return address in reachable

    monkeypatch.setattr(scan_mod, "port_open", fake_port_open)
    return reachable


async def test_scan_finds_gateways(ports_open: set[str]) -> None:
    http = FakeSession()
    ports_open.update({"10.0.0.2", "10.0.0.3", "10.0.0.4", "10.0.0.5"})
    http.get("https://10.0.0.2/api/status", payload=STATUS)
    http.get("https://10.0.0.3/api/status", status=404)
    http.get(
        "https://10.0.0.3/tedapi/din",
        status=403,
        body=b'{"code":403,"error":"Unable to GET to resource","message":"User does not have adequate access rights"}',
    )
    http.get("https://10.0.0.4/api/status", status=404)
    http.get("https://10.0.0.4/tedapi/din", status=404, body=b"not found")
    http.get("https://10.0.0.5/api/status", payload={"other": "device"})
    found = await scan(http, "10.0.0.0/29")  # type: ignore[arg-type]
    assert [gateway.to_dict() for gateway in found] == [
        {"ip": "10.0.0.2", "din": STATUS["din"], "firmware": "24.36.2 46990655", "up_time": "23h48m59s"},
        {
            "ip": "10.0.0.3",
            "din": POWERWALL_3,
            "firmware": "Cloud and TEDAPI Mode support only - See https://tinyurl.com/pw3support",
        },
    ]
    assert found[1].powerwall_3 and not found[0].powerwall_3


@pytest.mark.parametrize(
    "answer",
    [
        {"body": b"not json"},
        {"payload": [1, 2]},
        {"exception": aiohttp.ClientConnectionError()},
        {"exception": asyncio.TimeoutError()},
    ],
)
async def test_probe_ignores_bad_answers(ports_open: set[str], answer: dict) -> None:  # type: ignore[type-arg]
    http = FakeSession()
    ports_open.add("10.0.0.9")
    http.get("https://10.0.0.9/api/status", **answer)
    assert await probe(http, "10.0.0.9") is None  # type: ignore[arg-type]
    assert await probe(http, "10.0.0.10") is None  # type: ignore[arg-type]


def test_scan_network(monkeypatch: pytest.MonkeyPatch) -> None:
    assert scan_network("192.0.2.77") == ipaddress.IPv4Network("192.0.2.0/24")
    assert scan_network("10.1.0.0/16").prefixlen == 16
    net = ipaddress.IPv4Network("198.51.100.0/30")
    assert scan_network(net) is net
    with pytest.raises(ValueError, match="not an IPv4 network"):
        scan_network("nonsense")
    monkeypatch.setattr(scan_mod, "local_ip", lambda: "203.0.113.9")
    assert scan_network() == ipaddress.IPv4Network("203.0.113.0/24")

    def no_route() -> str:
        raise OSError("network unreachable")

    monkeypatch.setattr(scan_mod, "local_ip", no_route)
    assert scan_network() == ipaddress.IPv4Network("192.168.1.0/24")


def test_local_ip() -> None:
    try:
        address = scan_mod.local_ip()
    except OSError:
        pytest.skip("no default route in this environment")
    ipaddress.IPv4Address(address)


async def test_port_open() -> None:
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server:
        assert await port_open("127.0.0.1", port)
    assert not await port_open("127.0.0.1", port, timeout=0.5)


def test_found_gateway_without_uptime() -> None:
    entry = FoundGateway("10.0.0.3", POWERWALL_3, "x").to_dict()
    assert entry == {"ip": "10.0.0.3", "din": POWERWALL_3, "firmware": "x"}

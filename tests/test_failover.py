"""FailoverTransport's state machine, with fake signed transports."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

import pytest

from aiopytedapi import failover
from aiopytedapi._proto import tedapi_pb2 as pb
from aiopytedapi.exceptions import GatewayConnectionError, UnexpectedResponseError
from aiopytedapi.failover import FailoverTransport, backoff, is_command

DIN = "TEST_DIN"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(failover.time, "monotonic", fake)
    return fake


class FakeSigned:
    """Answers, or raises what ``fail`` holds."""

    def __init__(self, name: str, key: bytes = b"KEY") -> None:
        self.host = name
        self.public_key_der = key
        self.fail: Optional[BaseException] = None
        self.customer_login = True
        self.sent: list[pb.MessageEnvelope] = []
        self.din_calls = 0

    async def get_din(self) -> str:
        self.din_calls += 1
        if self.fail is not None:
            raise self.fail
        return DIN

    async def send(self, envelope: pb.MessageEnvelope, din: str, *, device: Any = None) -> pb.MessageEnvelope:
        if self.fail is not None:
            raise self.fail
        self.sent.append(envelope)
        return pb.MessageEnvelope()


def read() -> pb.MessageEnvelope:
    envelope = pb.MessageEnvelope()
    envelope.deliveryChannel = pb.DELIVERY_CHANNEL_LOCAL_HTTPS
    envelope.graphql.query_request.format = 2
    return envelope


def command() -> pb.MessageEnvelope:
    envelope = pb.MessageEnvelope()
    envelope.deliveryChannel = pb.DELIVERY_CHANNEL_HERMES_COMMAND
    envelope.teg.cancel_manual_backup_event_request.SetInParent()
    return envelope


def pair() -> tuple[FakeSigned, FakeSigned, FailoverTransport]:
    lan, wifi = FakeSigned("lan"), FakeSigned("wifi")
    return lan, wifi, FailoverTransport(lan, wifi)  # type: ignore[arg-type]


DOWN = GatewayConnectionError("down")


def test_backoff_and_commands() -> None:
    assert [backoff(n) for n in (1, 3, 7, 8, 20)] == [120, 480, 7680, 7680, 7680]
    assert not is_command(read())
    assert is_command(command())
    config_read = pb.MessageEnvelope()
    config_read.deliveryChannel = pb.DELIVERY_CHANNEL_HERMES_COMMAND
    config_read.filestore.readFileRequest.name = "config.json"
    assert not is_command(config_read)
    programs = pb.MessageEnvelope()
    programs.deliveryChannel = pb.DELIVERY_CHANNEL_HERMES_COMMAND
    programs.teg.get_controllable_device_programs_request.SetInParent()
    assert not is_command(programs)
    empty = pb.MessageEnvelope()
    empty.deliveryChannel = pb.DELIVERY_CHANNEL_HERMES_COMMAND
    assert not is_command(empty)


def test_same_key_required() -> None:
    with pytest.raises(ValueError, match="same key"):
        FailoverTransport(FakeSigned("a"), FakeSigned("b", b"OTHER"))  # type: ignore[arg-type]
    _, _, transport = pair()
    assert transport.public_key_der == b"KEY"
    assert transport.signed and transport.host == "lan"


async def test_trips_after_three_connection_failures(clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    lan, wifi, transport = pair()
    assert await transport.get_din() == DIN
    lan.fail = DOWN
    for _ in range(3):
        assert not transport.lan_failed
        with pytest.raises(GatewayConnectionError):
            await transport.send(read(), DIN)
    assert transport.lan_failed and transport.active is wifi
    assert "failed 3 times" in caplog.text
    await transport.send(read(), DIN)
    assert len(wifi.sent) == 1


async def test_http_errors_and_successes_dont_trip(clock: Clock) -> None:
    lan, _, transport = pair()
    lan.fail = DOWN
    for _ in range(2):
        with pytest.raises(GatewayConnectionError):
            await transport.send(read(), DIN)
    lan.fail = None
    await transport.send(read(), DIN)  # resets the count
    lan.fail = UnexpectedResponseError("HTTP 500")
    for _ in range(5):
        with pytest.raises(UnexpectedResponseError):
            await transport.send(read(), DIN)
    lan.fail = DOWN
    for _ in range(2):
        with pytest.raises(GatewayConnectionError):
            await transport.send(read(), DIN)
    assert not transport.lan_failed


async def test_recovery(clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    lan, _wifi, transport = pair()
    await transport.get_din()
    lan.fail = DOWN
    for _ in range(3):
        with pytest.raises(GatewayConnectionError):
            await transport.send(read(), DIN)
    # Before the wait is over the LAN isn't tried.
    clock.now += backoff(3) - 1
    await transport.send(read(), DIN)
    assert lan.din_calls == 1
    # The retry fails: the wait doubles.
    clock.now += 2
    await transport.send(read(), DIN)
    assert lan.din_calls == 2 and transport.lan_failed
    clock.now += backoff(4) - 1
    await transport.get_din()
    assert lan.din_calls == 2
    # The LAN is back.
    lan.fail = None
    clock.now += 2
    await transport.send(read(), DIN)
    assert not transport.lan_failed and len(lan.sent) == 1
    assert "answers again" in caplog.text


async def test_commands_over_wifi_need_a_recent_read(clock: Clock) -> None:
    lan, wifi, transport = pair()
    await transport.get_din()
    lan.fail = DOWN
    for _ in range(3):
        with pytest.raises(GatewayConnectionError):
            await transport.send(read(), DIN)
    await transport.send(command(), DIN)
    probe, sent = wifi.sent
    assert probe.filestore.readFileRequest.name == "config.json"
    assert sent.teg.HasField("cancel_manual_backup_event_request")
    await transport.send(command(), DIN)  # within 60 s: no new probe
    assert len(wifi.sent) == 3
    clock.now += failover.READY_SECONDS
    wifi.fail = DOWN
    with pytest.raises(GatewayConnectionError):
        await transport.send(command(), DIN)
    wifi.fail = None
    assert len(wifi.sent) == 3  # nothing was sent


async def test_cold_start_on_wifi(clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    lan, wifi, transport = pair()
    lan.fail = DOWN
    assert await transport.get_din() == DIN
    assert transport.lan_failed and wifi.din_calls == 1
    assert "doesn't answer" in caplog.text
    # Once the DIN is known, a failed DIN fetch on the LAN is just a failure.
    lan2, _, transport2 = pair()
    await transport2.get_din()
    lan2.fail = DOWN
    with pytest.raises(GatewayConnectionError):
        await transport2.get_din()
    assert not transport2.lan_failed


async def test_tripped_din_comes_from_wifi(clock: Clock) -> None:
    lan, wifi, transport = pair()
    lan.fail = DOWN
    await transport.get_din()
    assert await transport.get_din() == DIN
    assert wifi.din_calls == 2


async def test_requests_caught_in_one_outage_count_once(clock: Clock) -> None:
    lan, _, transport = pair()
    await transport.get_din()
    outage = asyncio.Event()

    async def send(envelope: pb.MessageEnvelope, din: str, *, device: Any = None) -> pb.MessageEnvelope:
        await outage.wait()
        raise DOWN

    lan.send = send  # type: ignore[method-assign]
    # Three requests are on their way (or waiting their turn) when the
    # home network drops.
    tasks = [asyncio.create_task(transport.send(read(), DIN)) for _ in range(3)]
    await asyncio.sleep(0)
    clock.now += 5
    outage.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert all(isinstance(result, GatewayConnectionError) for result in results)
    assert transport._failures == 1 and not transport.lan_failed
    # Requests started after a counted failure count again: two more trip it.
    for _ in range(2):
        clock.now += 5
        with pytest.raises(GatewayConnectionError):
            await transport.send(read(), DIN)
    assert transport.lan_failed


async def test_late_failure_after_trip_is_ignored(clock: Clock) -> None:
    lan, _, transport = pair()
    await transport.get_din()
    lan.fail = DOWN
    for _ in range(3):
        with pytest.raises(GatewayConnectionError):
            await transport.send(read(), DIN)
    retry_at = transport._retry_at
    # A request that was already on its way over the LAN fails late.
    transport._record(False)
    assert transport._retry_at == retry_at and transport._failures == 3


async def test_recovery_without_the_customer_login(clock: Clock, caplog: pytest.LogCaptureFixture) -> None:
    # The DIN endpoint needs the login: the retry is a signed read instead.
    lan, wifi = FakeSigned("lan"), FakeSigned("wifi")
    lan.customer_login = wifi.customer_login = False
    transport = FailoverTransport(lan, wifi, din=DIN)  # type: ignore[arg-type]
    lan.fail = DOWN
    for _ in range(3):
        with pytest.raises(GatewayConnectionError):
            await transport.send(read(), DIN)
    assert transport.lan_failed
    # The retry fails: still on the Wi-Fi, the wait doubles.
    clock.now += backoff(3) + 1
    await transport.send(read(), DIN)
    assert transport.lan_failed and len(wifi.sent) == 1
    # The LAN is back: one signed config read, then the request itself.
    lan.fail = None
    clock.now += backoff(4) + 1
    await transport.send(read(), DIN)
    assert not transport.lan_failed
    assert (lan.din_calls, wifi.din_calls) == (0, 0)
    probe, request = lan.sent
    assert probe.filestore.readFileRequest.name == "config.json" and probe.recipient.din == DIN
    assert request.graphql.query_request.format == 2
    assert "answers again" in caplog.text

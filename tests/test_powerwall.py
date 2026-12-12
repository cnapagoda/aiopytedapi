"""The async Powerwall class (aiopytedapi.powerwall).

The parity tests run the Powerwall 2 capture of tests/fixtures/local_api
through the class and compare with what pypowerwall 0.25.0 answers for it
(pw2_expected.json). The gateway is a stub with the TedapiClient methods the
class calls; the client itself is tested in test_client*.py.
"""

from __future__ import annotations

import asyncio
import copy
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from aiopytedapi import (
    Feature,
    GatewayBusyError,
    GatewayConnectionError,
    RsaKey,
    SignedTransport,
    TedapiError,
    WifiTransport,
)
from aiopytedapi import powerwall as pwmod
from aiopytedapi._proto import tedapi_pb2 as pb
from aiopytedapi.failover import FailoverTransport
from aiopytedapi.models import (
    BackupEvents,
    ConfigChange,
    ConfigValueChange,
    DevicePrograms,
    IslandModeResult,
    SettingsCapture,
)
from aiopytedapi.powerwall import MODE_FULL, MODE_V1R, Powerwall
from aiopytedapi.transport import Transport
from aiopytedapi.vitals import build_pw3_vitals

from .fakes import FakeSession
from .vitals_sites import EXPANSION, FOLLOWER, LEADER, pw3_config, pw3_device_controller, pw3_site_components

FIXTURES = Path(__file__).parent / "fixtures" / "local_api"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


STATUS = load("pw2_device_controller.json")
CONFIG = load("pw2_config.json")
VITALS = load("pw2_vitals.json")
FIRMWARE = load("pw2_firmware.json")
EXPECTED = load("pw2_expected.json")
GATEWAY_DIN = CONFIG["vin"]


class StubInfo:
    def __init__(self, details: Dict[str, Any]) -> None:
        self.details = details

    def to_dict(self) -> Dict[str, Any]:
        return copy.deepcopy(self.details)


class StubClient:
    """The TedapiClient methods Powerwall calls, answering from fixtures."""

    def __init__(
        self,
        config: Dict[str, Any],
        status: Dict[str, Any],
        *,
        device_controller: Optional[Dict[str, Any]] = None,
        components: Optional[Dict[str, Any]] = None,
        firmware: Any = FIRMWARE,
        din: str = GATEWAY_DIN,
    ) -> None:
        self.transport: Any = None
        self.config = copy.deepcopy(config)
        self.status = status
        self.device_controller = status if device_controller is None else device_controller
        self.components = components or {}
        self.firmware = firmware
        self.din: Optional[str] = None
        self._gateway_din = din
        self.calls: Counter[str] = Counter()
        self.component_requests: List[Optional[str]] = []
        self.errors: Dict[str, Exception] = {}
        self.written: List[Dict[str, Any]] = []
        self.commands: List[Any] = []

    def _check(self, name: str) -> None:
        self.calls[name] += 1
        if name in self.errors:
            raise self.errors[name]

    async def connect(self) -> str:
        self._check("connect")
        self.din = self._gateway_din
        return self.din

    async def get_config(self) -> Dict[str, Any]:
        self._check("config")
        return copy.deepcopy(self.config)

    async def get_status(self) -> Dict[str, Any]:
        self._check("status")
        await asyncio.sleep(0)  # let concurrent readers queue up
        return self.status

    async def get_device_controller(self) -> Dict[str, Any]:
        self._check("device_controller")
        return self.device_controller

    async def get_components(self, din: Optional[str] = None) -> Dict[str, Any]:
        self._check("components")
        self.component_requests.append(din)
        if din is None:
            return self.components[self._gateway_din]  # type: ignore[no-any-return]
        if isinstance(self.components.get(din), Exception):
            raise self.components[din]
        return self.components[din]  # type: ignore[no-any-return]

    async def get_system_info(self) -> StubInfo:
        self._check("system_info")
        return StubInfo(self.firmware)

    async def update_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        self._check("update_config")
        self.written.append(dict(updates))
        return {"written": True}

    async def preview_config_update(self, updates: Dict[str, Any]) -> ConfigChange:
        self._check("preview_config_update")
        return ConfigChange(tuple(ConfigValueChange(p, None, v) for p, v in updates.items()), False, False)

    async def apply_config_update(self, updates: Dict[str, Any], **options: Any) -> ConfigChange:
        self._check("apply_config_update")
        self.written.append({"updates": dict(updates), **options})
        return ConfigChange(tuple(ConfigValueChange(p, None, v) for p, v in updates.items()), True, False)

    async def get_backup_events(self) -> BackupEvents:
        self._check("get_backup_events")
        return BackupEvents.from_proto(pb.TEGAPIGetBackupEventsResponse())

    async def get_device_programs(self, device_ids: Any = None) -> DevicePrograms:
        self._check("get_device_programs")
        self.commands.append(("programs", device_ids))
        reply = pb.TEGAPIGetControllableDeviceProgramsResponse()
        reply.inactive_programs.add().key.device_id = "d1"
        return DevicePrograms.from_proto(reply)

    async def schedule_max_backup(self, duration_seconds: int) -> None:
        self._check("schedule_max_backup")
        self.commands.append(("schedule", duration_seconds))

    async def cancel_max_backup(self) -> None:
        self._check("cancel_max_backup")
        self.commands.append("cancel")

    async def go_off_grid(self) -> IslandModeResult:
        self._check("go_off_grid")
        return IslandModeResult(mode=6, force=True, result=1)

    async def request_black_start(self) -> None:
        self._check("request_black_start")

    async def reconnect_grid(self) -> IslandModeResult:
        self._check("reconnect_grid")
        return IslandModeResult(mode=1, force=False, result=1)

    async def dispatch_battery_power(self, power_watts: float, duration_seconds: int) -> None:
        self._check("dispatch")
        self.commands.append(("dispatch", power_watts, duration_seconds))

    async def resume_battery_operation(self) -> None:
        self._check("resume")
        self.commands.append("resume")


class StubNative:
    def __init__(self, answers: Dict[str, Any]) -> None:
        self.answers = answers
        self.requests: List[str] = []

    async def get(self, path: str) -> Any:
        self.requests.append(path)
        await asyncio.sleep(0)
        answer = self.answers.get(path)
        if isinstance(answer, Exception):
            raise answer
        return answer


def make(
    mock_http: FakeSession,
    key: RsaKey,
    client: StubClient,
    *,
    native: Optional[StubNative] = None,
    cache_seconds: float = 5.0,
    **kwargs: Any,
) -> Powerwall:
    kwargs.setdefault("gw_pwd", "ABCDEFGHIJ")
    pw = Powerwall(mock_http, "192.0.2.10", key=key, cache_seconds=cache_seconds, **kwargs)  # type: ignore[arg-type]
    pw.client = client  # type: ignore[assignment]
    pw._native = native or StubNative({})  # type: ignore[assignment]
    return pw


@pytest.fixture
def pw2(mock_http: FakeSession, key: RsaKey) -> Powerwall:
    return make(mock_http, key, StubClient(CONFIG, STATUS))


def no_header(vitals: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    assert vitals is not None
    return {name: block for name, block in vitals.items() if name != "VITALS"}


# ── Connection modes ────────────────────────────────────────────────


def test_signed_mode(mock_http: FakeSession, key: RsaKey) -> None:
    pw = Powerwall(mock_http, "192.0.2.10", key=key, gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
    assert pw.tedapi_mode == MODE_V1R
    assert isinstance(pw.client.transport, SignedTransport)
    assert pw.client.transport._password == "FGHIJ"  # the last 5 characters
    assert pw._native is not None and pw._native._password == "FGHIJ"
    assert pw._follower_transport is None  # no wifi_host
    assert not pw.lan_failed


def test_signed_mode_password_wins(mock_http: FakeSession, key: RsaKey) -> None:
    pw = Powerwall(mock_http, "192.0.2.10", key=key, gw_pwd="ABCDEFGHIJ", password="OWN")  # type: ignore[arg-type]
    assert isinstance(pw.client.transport, SignedTransport)
    assert pw.client.transport._password == "OWN"


def test_signed_mode_needs_a_password(mock_http: FakeSession, key: RsaKey) -> None:
    with pytest.raises(ValueError, match="customer password"):
        Powerwall(mock_http, "192.0.2.10", key=key)  # type: ignore[arg-type]


def test_signed_mode_with_wifi(mock_http: FakeSession, key: RsaKey) -> None:
    pw = Powerwall(
        mock_http,  # type: ignore[arg-type]
        "192.0.2.10",
        key=key,
        gw_pwd="ABCDEFGHIJ",
        wifi_host="192.168.91.1",
        wifi_v1r_fallback=True,
    )
    transport = pw.client.transport
    assert isinstance(transport, FailoverTransport)
    assert (transport.primary.host, transport.fallback.host) == ("192.0.2.10", "192.168.91.1")
    assert pw._native_wifi is not None and pw._native_wifi.host == "192.168.91.1"
    assert isinstance(pw._follower_transport, WifiTransport)
    assert pw._follower_transport.host == "192.168.91.1"
    assert not pw.lan_failed
    transport._lan_failed = True
    assert pw.lan_failed


def test_signed_mode_wifi_host_is_the_host(mock_http: FakeSession, key: RsaKey) -> None:
    # The signed connection already on the Wi-Fi: no failover, followers
    # still read over the Wi-Fi.
    pw = Powerwall(
        mock_http,  # type: ignore[arg-type]
        "192.168.91.1",
        key=key,
        gw_pwd="ABCDEFGHIJ",
        wifi_host="192.168.91.1",
        wifi_v1r_fallback=True,
    )
    assert isinstance(pw.client.transport, SignedTransport)
    assert pw._follower_transport is not None


def test_full_mode(mock_http: FakeSession) -> None:
    pw = Powerwall(mock_http, gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
    assert pw.tedapi_mode == MODE_FULL
    assert isinstance(pw.client.transport, WifiTransport)
    assert pw.client.transport.host == "192.168.91.1"
    assert pw._native is not None and pw._native._password == "FGHIJ"
    assert Powerwall(mock_http, gw_pwd="ABC")._native is None  # type: ignore[arg-type]


def test_signed_mode_without_the_customer_login(mock_http: FakeSession, key: RsaKey) -> None:
    pw = Powerwall(
        mock_http,  # type: ignore[arg-type]
        "192.0.2.10",
        key=key,
        din=GATEWAY_DIN,
        customer_login=False,
        gw_pwd="ABCDEFGHIJ",
        wifi_host="192.168.91.1",
        wifi_v1r_fallback=True,
    )
    assert pw.tedapi_mode == MODE_V1R and not pw.customer_login
    transport = pw.client.transport
    assert isinstance(transport, FailoverTransport)
    # The Wi-Fi password is not used as the customer password, on either address.
    assert transport.primary._password is None and transport.fallback._password is None
    assert not transport.primary.customer_login
    assert transport._din == GATEWAY_DIN
    assert pw._native is None and pw._native_wifi is None
    # It still reads the follower Powerwalls over the Wi-Fi.
    assert isinstance(pw._follower_transport, WifiTransport)
    assert pw.client.din == GATEWAY_DIN


def test_without_the_customer_login_arguments(mock_http: FakeSession, key: RsaKey) -> None:
    with pytest.raises(ValueError, match="DIN"):
        Powerwall(mock_http, "192.0.2.10", key=key, customer_login=False)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="can't be combined"):
        Powerwall(mock_http, "192.0.2.10", key=key, din=GATEWAY_DIN, customer_login=False, password="OWN")  # type: ignore[arg-type]
    # No Wi-Fi password at all is fine.
    pw = Powerwall(mock_http, "192.0.2.10", key=key, din=GATEWAY_DIN, customer_login=False)  # type: ignore[arg-type]
    assert isinstance(pw.client.transport, SignedTransport) and pw._follower_transport is None
    # A DIN with the login: the login stays, the DIN lookup is skipped.
    pw = Powerwall(mock_http, "192.0.2.10", key=key, din=GATEWAY_DIN, gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
    assert pw.client.din == GATEWAY_DIN and pw._native is not None
    # The Gateway Wi-Fi connection: no classic API.
    pw = Powerwall(mock_http, gw_pwd="ABCDEFGHIJ", customer_login=False)  # type: ignore[arg-type]
    assert pw.tedapi_mode == MODE_FULL and pw._native is None


async def test_without_the_customer_login_nothing_logs_in(mock_http: FakeSession, key: RsaKey) -> None:
    pw = Powerwall(mock_http, "192.0.2.10", key=key, din=GATEWAY_DIN, customer_login=False, gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
    # connect() gives the DIN back without a request.
    assert await pw.connect() == GATEWAY_DIN
    assert not mock_http.requests
    stub = StubClient(CONFIG, STATUS)
    stub.din = GATEWAY_DIN
    pw.client = stub  # type: ignore[assignment]
    assert await pw.get_native_status() is None
    assert await pw.get_native_meters_aggregates(force=True) is None
    aggregates = await pw.poll("/api/meters/aggregates")
    for section in aggregates.values():
        assert section["energy_imported"] is None and section["energy_exported"] is None
    assert aggregates["site"]["instant_power"] is not None
    assert (await pw.snapshot(alerts=False)).energy is None
    assert not (await pw.capabilities()).supports(Feature.LIFETIME_COUNTERS)
    assert await pw.level() is not None
    assert await pw.poll("/api/status") is not None
    await pw.set_reserve(20)
    assert stub.written
    assert not mock_http.requests and "connect" not in stub.calls


async def test_connect_with_a_din_and_the_login_still_asks(mock_http: FakeSession, key: RsaKey) -> None:
    pw = make(mock_http, key, StubClient(CONFIG, STATUS), din=GATEWAY_DIN)
    assert await pw.connect() == GATEWAY_DIN
    assert pw.client.calls["connect"] == 1  # type: ignore[attr-defined]


def test_needs_a_credential(mock_http: FakeSession) -> None:
    with pytest.raises(ValueError, match="key"):
        Powerwall(mock_http)  # type: ignore[arg-type]


async def test_connect(pw2: Powerwall) -> None:
    assert await pw2.connect() == GATEWAY_DIN


# ── pypowerwall parity (Powerwall 2 capture) ────────────────────────


@pytest.mark.parametrize(
    "path",
    [
        "/api/meters/aggregates",
        "/api/system_status",
        "/api/system_status/soe",
        "/api/system_status/grid_status",
        "/api/operation",
        "/api/site_info",
        "/api/site_info/site_name",
        "/api/status",
    ],
)
async def test_poll_parity(pw2: Powerwall, path: str) -> None:
    assert await pw2.poll(path) == EXPECTED[path]


async def test_readings_parity(pw2: Powerwall) -> None:
    expected = EXPECTED["powerwall"]
    assert await pw2.level() == expected["level"]
    assert await pw2.level(scale=True) == expected["level_scaled"]
    assert await pw2.power() == expected["power"]
    assert await pw2.grid_status() == expected["grid_status"]
    assert await pw2.grid_status("numeric") == expected["grid_status_numeric"]
    assert await pw2.alerts() == expected["alerts"]
    assert await pw2.get_reserve() == expected["reserve"]
    assert await pw2.get_reserve(scale=False) == expected["reserve_raw"]
    assert await pw2.get_mode() == expected["mode"]
    assert await pw2.get_time_remaining() == expected["time_remaining"]
    assert await pw2.version() == expected["version"]
    assert await pw2.version(int_value=True) == expected["version_int"]
    assert await pw2.get_grid_charging() == expected["grid_charging"]
    assert await pw2.get_grid_export() == expected["grid_export"]
    assert (await pw2.system_status()) == EXPECTED["/api/system_status"]


async def test_vitals_parity(pw2: Powerwall) -> None:
    vitals = await pw2.vitals()
    assert no_header(vitals) == no_header(VITALS)
    assert vitals is not None and vitals["VITALS"]["gateway"] == "192.0.2.10"


async def test_status_values(pw2: Powerwall) -> None:
    assert await pw2.din() == GATEWAY_DIN
    assert await pw2.status("git_hash") == FIRMWARE["system"]["version"]["githash"]
    assert await pw2.status("no such key") is None
    assert await pw2.uptime() is None  # the capture has no SYNC_Uptime
    assert (await pw2.status())["version"] == EXPECTED["/api/status"]["version"]


async def test_status_without_config(mock_http: FakeSession, key: RsaKey) -> None:
    pw = make(mock_http, key, StubClient("not a config", STATUS))  # type: ignore[arg-type]
    assert await pw.status() is None
    assert await pw.status("din") is None


async def test_stub_and_unknown_paths(pw2: Powerwall) -> None:
    assert await pw2.poll("/api/devices/vitals") is None
    assert await pw2.poll("/api/solar_powerwall") == {}
    assert await pw2.poll("/api/meters/readings") == "TIMEOUT!"
    assert await pw2.poll("/api/nothing") == {"ERROR": "Unknown API: /api/nothing"}
    polled, direct = await pw2.poll("/vitals"), await pw2.vitals()
    assert polled.pop("VITALS")["text"] == direct.pop("VITALS")["text"]
    assert polled == direct
    assert await pw2.poll() == EXPECTED["/api/site_info/site_name"]


# ── Caching and cooldown ────────────────────────────────────────────


async def test_answers_are_cached(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    await pw2.power()
    await pw2.level()
    await pw2.grid_status()
    assert client.calls["status"] == 1
    assert client.calls["config"] == 1
    await pw2.level(force=True)
    assert client.calls["status"] == 2


async def test_cache_expires(mock_http: FakeSession, key: RsaKey) -> None:
    client = StubClient(CONFIG, STATUS)
    pw = make(mock_http, key, client, cache_seconds=0)
    await pw.level()
    await pw.level()
    assert client.calls["status"] == 2


async def test_concurrent_reads_share_a_request(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    await asyncio.gather(pw2.level(), pw2.grid_status(), pw2.get_time_remaining())
    assert client.calls["status"] == 1


async def test_busy_gateway_cools_down(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    assert await pw2.level() == EXPECTED["powerwall"]["level"]
    client.errors["status"] = GatewayBusyError("busy")
    with pytest.raises(GatewayBusyError):
        await pw2.level(force=True)
    # The cooldown serves the last answer without asking.
    assert await pw2.level(force=True) == EXPECTED["powerwall"]["level"]
    assert client.calls["status"] == 2
    # Nothing to serve: busy, without asking.
    with pytest.raises(GatewayBusyError, match="slow down"):
        await pw2.get_device_controller()
    assert client.calls["device_controller"] == 0
    pw2._cooldown_until = 0
    del client.errors["status"]
    await pw2.level(force=True)
    assert client.calls["status"] == 3


async def test_errors_propagate(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    client.errors["status"] = GatewayConnectionError("down")
    with pytest.raises(GatewayConnectionError):
        await pw2.power()


# ── Firmware, uptime and the classic API ────────────────────────────


async def test_firmware_unavailable(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    first = await pw2.status("git_hash")
    client.errors["system_info"] = TedapiError("no system info")
    status = await pw2.status(force=True)
    assert status is not None
    assert status["version"] is None
    assert status["git_hash"] == first  # the last hash is kept
    client.errors["system_info"] = GatewayBusyError("busy")
    with pytest.raises(GatewayBusyError):
        await pw2.get_firmware(force=True)


def with_uptime(gateway_time: str, uptime_ms: int) -> Dict[str, Any]:
    """A device controller whose sync board reports its uptime."""
    signals = [{"name": "SYNC_Uptime", "value": uptime_ms, "boolValue": None, "textValue": None}]
    return {
        "esCan": {"bus": {"SYNC": {"packagePartNumber": "1493315-01-F", "packageSerialNumber": "SYNC_SERIAL"}}},
        "components": {"msa": [{"partNumber": "1493315-01-F", "serialNumber": "SYNC_SERIAL", "signals": signals}]},
        "system": {"time": gateway_time},
    }


async def test_uptime_is_kept_per_boot(mock_http: FakeSession, key: RsaKey) -> None:
    controller = with_uptime("2026-09-24T21:28:16-07:00", 3_600_000)
    client = StubClient(CONFIG, STATUS, device_controller=controller)
    pw = make(mock_http, key, client)
    first = await pw.status()
    assert first is not None and first["start_time"] == "2026-09-24 20:28:16 -0700"
    assert first["up_time_seconds"] == "1h0m0s"
    # A second later, read with a second of wobble: the start stays put.
    client.device_controller = with_uptime("2026-09-24T21:28:18-07:00", 3_601_000)
    second = await pw.status(force=True)
    assert second is not None and second["start_time"] == first["start_time"]
    assert pw._uptime is not None


async def test_native_status_without_uptime(mock_http: FakeSession, key: RsaKey) -> None:
    native = StubNative({"/api/status": {"start_time": "2026-01-01 00:00:00 +0000", "up_time_seconds": "5h0m0s"}})
    pw = make(mock_http, key, StubClient(CONFIG, STATUS), native=native)
    status = await pw.status()
    assert status is not None
    assert (status["start_time"], status["up_time_seconds"]) == ("2026-01-01 00:00:00 +0000", "5h0m0s")


async def test_native_counters_are_merged(mock_http: FakeSession, key: RsaKey) -> None:
    sections = {name: {"energy_exported": 1.0, "energy_imported": 2.0} for name in ("site", "battery", "load", "solar")}
    native = StubNative({"/api/meters/aggregates": sections})
    pw = make(mock_http, key, StubClient(CONFIG, STATUS), native=native)
    data = await pw.poll("/api/meters/aggregates")
    assert data["site"]["energy_imported"] == 2.0
    assert data["site"]["disclaimer"].endswith("energy from gateway local API")
    await pw.poll("/api/meters/aggregates")
    assert native.requests == ["/api/meters/aggregates"]  # cached


async def test_concurrent_native_reads_share_a_request(mock_http: FakeSession, key: RsaKey) -> None:
    native = StubNative({"/api/status": {"start_time": "s", "up_time_seconds": "u"}})
    pw = make(mock_http, key, StubClient(CONFIG, STATUS), native=native)
    await asyncio.gather(pw.get_native_status(), pw.get_native_status())
    assert native.requests == ["/api/status"]


async def test_native_failure_backs_off_with_the_last_answer(mock_http: FakeSession, key: RsaKey) -> None:
    good = {name: {"energy_exported": 1.0} for name in ("site", "battery", "load", "solar")}
    native = StubNative({"/api/meters/aggregates": good})
    pw = make(mock_http, key, StubClient(CONFIG, STATUS), native=native, cache_seconds=0)
    assert await pw.get_native_meters_aggregates() == good
    native.answers["/api/meters/aggregates"] = GatewayConnectionError("down")
    assert await pw.get_native_meters_aggregates() == good  # the last good answer
    assert await pw.get_native_meters_aggregates() == good  # backing off: not asked
    assert len(native.requests) == 2
    native.answers["/api/meters/aggregates"] = {"site": {}}  # incomplete
    assert await pw.get_native_meters_aggregates(force=True) == good  # force doesn't end the wait
    assert len(native.requests) == 2
    pw._native_retry.clear()
    assert await pw.get_native_meters_aggregates(force=True) == good
    assert len(native.requests) == 3


async def test_a_forced_read_asks_the_gateway_once_for_each_answer(pw2: Powerwall) -> None:
    client = pw2.client
    await pw2.power(force=True)
    first = dict(client.calls)  # type: ignore[attr-defined]
    assert first and set(first.values()) == {1}
    await pw2.level()  # served from the forced read
    assert dict(client.calls) == first  # type: ignore[attr-defined]
    await pw2.power(force=True)  # a new forced call reads again
    assert set(dict(client.calls).values()) == {2}  # type: ignore[attr-defined]
    await pw2.power(True)
    assert set(dict(client.calls).values()) == {3}  # type: ignore[attr-defined]


async def test_native_unavailable(mock_http: FakeSession) -> None:
    pw = Powerwall(mock_http, gw_pwd="ABC")  # type: ignore[arg-type]
    assert await pw.get_native_status() is None


async def test_native_follows_the_failover(mock_http: FakeSession, key: RsaKey) -> None:
    pw = make(
        mock_http,
        key,
        StubClient(CONFIG, STATUS),
        wifi_host="192.168.91.1",
        wifi_v1r_fallback=True,
    )
    pw.client.transport = FailoverTransport(  # type: ignore[assignment]
        SignedTransport(mock_http, "192.0.2.10", key),  # type: ignore[arg-type]
        SignedTransport(mock_http, "192.168.91.1", key),  # type: ignore[arg-type]
    )
    wifi = StubNative({"/api/status": {"start_time": "s", "up_time_seconds": "u"}})
    pw._native_wifi = wifi  # type: ignore[assignment]
    pw.client.transport._lan_failed = True  # type: ignore[attr-defined]
    assert await pw.get_native_status() == {"start_time": "s", "up_time_seconds": "u"}
    assert wifi.requests == ["/api/status"]


# ── Powerwall 3 ─────────────────────────────────────────────────────


class FollowerTransport(Transport):
    """The Gateway Wi-Fi as a follower sees it: answers a components query
    routed to ``FOLLOWER``, or fails."""

    signed = False
    routes_followers = True

    def __init__(self, answer: Optional[Dict[str, Any]], error: Optional[Exception] = None) -> None:
        self.answer = answer
        self.error = error
        self.requests: List[Optional[str]] = []

    async def get_din(self) -> str:
        return LEADER

    async def send(self, envelope: pb.MessageEnvelope, din: str, *, device: Optional[str] = None) -> pb.MessageEnvelope:
        assert din == LEADER
        self.requests.append(device)
        if self.error is not None:
            raise self.error
        reply = pb.MessageEnvelope()
        reply.graphql.query_response.data = json.dumps(self.answer)
        return reply


def pw3_client(**kwargs: Any) -> StubClient:
    return StubClient(
        pw3_config(),
        pw3_device_controller(),
        components=pw3_site_components(),
        din=LEADER,
        **kwargs,
    )


async def test_pw3_site_over_the_signed_connection(mock_http: FakeSession, key: RsaKey) -> None:
    client = pw3_client()
    pw = make(mock_http, key, client)
    follower = FollowerTransport(pw3_site_components()[FOLLOWER])
    pw._follower_transport = follower  # type: ignore[assignment]
    expected = build_pw3_vitals(pw3_config(), pw3_site_components())
    assert await pw.get_pw3_vitals() == expected
    # The leader is asked through the gateway, the follower over the Wi-Fi.
    assert client.component_requests == [LEADER]
    assert follower.requests == [FOLLOWER]
    vitals = await pw.vitals()
    assert vitals is not None and expected is not None
    assert set(expected) <= set(vitals)
    assert any(EXPANSION.split("--")[1] in name for name in vitals)


async def test_pw3_site_readings(mock_http: FakeSession, key: RsaKey) -> None:
    # No Neurio on this site: the grid section comes from the gateway alone.
    pw = make(mock_http, key, pw3_client())
    assert not (pw3_device_controller().get("neurio") or {}).get("readings")
    power = await pw.power()
    assert power["load"] == 1500
    aggregates = await pw.poll("/api/meters/aggregates")
    assert set(aggregates) >= {"site", "battery", "load", "solar"}


async def test_pw3_follower_without_wifi_is_left_out(mock_http: FakeSession, key: RsaKey) -> None:
    pw = make(mock_http, key, pw3_client())
    assert pw._follower_transport is None
    expected = build_pw3_vitals(pw3_config(), {LEADER: pw3_site_components()[LEADER]})
    assert await pw.get_pw3_vitals() == expected


async def test_pw3_follower_backoff(mock_http: FakeSession, key: RsaKey, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(pwmod.time, "monotonic", lambda: now[0])
    pw = make(mock_http, key, pw3_client(), cache_seconds=0)
    follower = FollowerTransport(None, GatewayConnectionError("no Wi-Fi"))
    pw._follower_transport = follower  # type: ignore[assignment]
    leader_only = build_pw3_vitals(pw3_config(), {LEADER: pw3_site_components()[LEADER]})
    assert await pw.get_pw3_vitals() == leader_only
    assert pw._follower_retry_at == 1000.0 + 120  # 60 s doubled, as pypowerwall
    now[0] += 60
    assert await pw.get_pw3_vitals() == leader_only
    assert len(follower.requests) == 1  # still backing off
    now[0] += 61
    follower.error = None
    follower.answer = pw3_site_components()[FOLLOWER]
    assert await pw.get_pw3_vitals() == build_pw3_vitals(pw3_config(), pw3_site_components())
    assert pw._follower_failures == 0


async def test_pw3_full_mode_routes_followers(mock_http: FakeSession) -> None:
    client = pw3_client()
    pw = Powerwall(mock_http, gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
    pw.client = client  # type: ignore[assignment]
    assert await pw.get_pw3_vitals() == build_pw3_vitals(pw3_config(), pw3_site_components())
    assert client.component_requests == [LEADER, FOLLOWER]


async def test_pw3_single_powerwall(mock_http: FakeSession, key: RsaKey) -> None:
    config = {"vin": LEADER, "battery_blocks": [{"vin": LEADER, "type": "Powerwall3"}]}
    client = StubClient(config, pw3_device_controller(), components=pw3_site_components(), din=LEADER)
    pw = make(mock_http, key, client)
    assert await pw.get_pw3_vitals() == build_pw3_vitals(config, pw3_site_components())
    assert client.component_requests == [None]  # asked directly, as pypowerwall


async def test_pw3_powerwall_errors(mock_http: FakeSession, key: RsaKey) -> None:
    components = pw3_site_components()
    components[LEADER] = TedapiError("no answer")
    client = StubClient(pw3_config(), pw3_device_controller(), components=components, din=LEADER)
    pw = Powerwall(mock_http, gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
    pw.client = client  # type: ignore[assignment]
    expected = build_pw3_vitals(pw3_config(), {FOLLOWER: components[FOLLOWER]})
    assert await pw.get_pw3_vitals() == expected
    components[FOLLOWER] = TedapiError("no answer either")
    assert await pw.get_pw3_vitals(force=True) is None
    components[FOLLOWER] = GatewayBusyError("busy")
    with pytest.raises(GatewayBusyError):
        await pw.get_pw3_vitals(force=True)


async def test_pw3_skips_bad_blocks(mock_http: FakeSession, key: RsaKey) -> None:
    config = pw3_config()
    config["battery_blocks"].extend(["not a block", {"type": "Powerwall3"}])
    client = StubClient(config, pw3_device_controller(), components=pw3_site_components(), din=LEADER)
    pw = make(mock_http, key, client)
    await pw.get_pw3_vitals()
    assert client.component_requests == [LEADER]


async def test_not_a_powerwall3(pw2: Powerwall) -> None:
    assert not await pw2.is_powerwall3()
    assert await pw2.get_pw3_vitals() is None
    assert pw2.client.calls["components"] == 0  # type: ignore[attr-defined]


# ── Settings ────────────────────────────────────────────────────────


async def test_set_reserve(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    await pw2.get_config()
    result = await pw2.set_reserve(20)
    assert client.written == [{"site_info.backup_reserve_percent": 24.0}]
    assert result["set_backup_reserve_percent"]["backup_reserve_percent"] == 24.0
    await pw2.get_config()
    assert client.calls["config"] == 2  # the write dropped the cached config


async def test_set_mode_and_operation(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    result = await pw2.set_mode("backup")
    assert result["set_operation"]["real_mode"] == "backup"
    await pw2.set_operation(level=0, mode="self_consumption")
    assert client.written[-1] == {"site_info.backup_reserve_percent": 5.0, "default_real_mode": "self_consumption"}
    with pytest.raises(ValueError, match="No operation"):
        await pw2.set_operation()


async def test_grid_settings(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    assert await pw2.set_grid_charging(False) is True
    assert await pw2.set_grid_export("pv_only") is True
    assert client.written == [
        {"site_info.disallow_charge_from_grid_with_solar_installed": True},
        {"site_info.customer_preferred_export_rule": "pv_only"},
    ]
    with pytest.raises(ValueError, match="mode"):
        await pw2.set_grid_export("everything")


async def test_write_config_drops_the_cache_on_failure(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    await pw2.get_config()
    client.errors["update_config"] = TedapiError("refused")
    with pytest.raises(TedapiError):
        await pw2.write_config({"site_info.x": 1})
    await pw2.get_config()
    assert client.calls["config"] == 2


async def test_preview_config_reads_the_gateway_not_the_cache(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    await pw2.get_config()
    change = await pw2.preview_config({"site_info.x": 1})
    assert client.calls["preview_config_update"] == 1 and client.calls["config"] == 1
    assert change.written is False and change.values[0].requested == 1
    assert client.written == []


async def test_apply_config_passes_options_and_drops_the_cache(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    await pw2.get_config()
    change = await pw2.apply_config({"site_info.x": 1}, verify=False, skip_unchanged=False)
    assert change.written is True
    assert client.written == [{"updates": {"site_info.x": 1}, "verify": False, "skip_unchanged": False}]
    await pw2.get_config()
    assert client.calls["config"] == 2


async def test_apply_config_drops_the_cache_on_failure(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    await pw2.get_config()
    client.errors["apply_config_update"] = TedapiError("refused")
    with pytest.raises(TedapiError):
        await pw2.apply_config({"site_info.x": 1})
    await pw2.get_config()
    assert client.calls["config"] == 2


# ── Commands ────────────────────────────────────────────────────────


async def test_backup_commands(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    assert await pw2.get_backup_events() == {"manual_backup": None, "backup_events": []}
    assert await pw2.schedule_max_backup(600) is True
    assert await pw2.cancel_max_backup() is True
    assert client.commands == [("schedule", 600), "cancel"]


async def test_grid_commands(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    await pw2.get_status()
    with pytest.raises(ValueError, match="confirm"):
        await pw2.go_off_grid()
    assert client.calls["go_off_grid"] == 0
    assert await pw2.go_off_grid(confirm=True) == IslandModeResult(mode=6, force=True, result=1).to_dict()
    await pw2.get_status()
    assert client.calls["status"] == 2  # the grid state is read again
    assert await pw2.reconnect_grid() == IslandModeResult(mode=1, force=False, result=1).to_dict()
    with pytest.raises(ValueError, match="confirm"):
        await pw2.request_black_start()
    assert client.calls["request_black_start"] == 0
    assert await pw2.request_black_start(confirm=True) is True
    assert client.calls["request_black_start"] == 1
    await pw2.get_status()
    assert client.calls["status"] == 3  # read again after the trigger


async def test_dispatch_commands(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    assert await pw2.dispatch_battery_power(-2000, 300) == {"power_watts": -2000.0, "duration_seconds": 300}
    assert await pw2.resume_battery_operation() == {"resume_battery_operation": True}
    assert client.commands == [("dispatch", -2000, 300), "resume"]


# ── Time-of-use strategy, solar curtailment, capture and override ───


class SettingsClient(StubClient):
    """Applies each update to its config, like a gateway that keeps what it is given."""

    def __init__(self, config: Dict[str, Any], status: Dict[str, Any]) -> None:
        super().__init__(config, status)
        self.apply_errors: List[Optional[Exception]] = []  # one entry per apply call, in order

    async def apply_config_update(self, updates: Dict[str, Any], **options: Any) -> ConfigChange:
        change = await super().apply_config_update(updates, **options)
        if self.apply_errors:
            error = self.apply_errors.pop(0)
            if error is not None:
                raise error
        for path, value in updates.items():
            node = self.config
            *parents, last = path.split(".")
            for key in parents:
                node = node.setdefault(key, {})
            node[last] = value
        return change


SETTINGS_CONFIG = {
    "default_real_mode": "self_consumption",
    "site_info": {
        "backup_reserve_percent": 9.75,
        "disallow_charge_from_grid_with_solar_installed": True,
        "customer_preferred_export_rule": "battery_ok",
    },
    "strategy": {"TOU_mode": "economic"},
}


@pytest.fixture
def pws(mock_http: FakeSession, key: RsaKey) -> Powerwall:
    return make(mock_http, key, SettingsClient(SETTINGS_CONFIG, STATUS))  # type: ignore[arg-type]


def applied(pw: Powerwall) -> List[Dict[str, Any]]:
    client: SettingsClient = pw.client  # type: ignore[assignment]
    return [entry["updates"] for entry in client.written]


async def test_tou_strategy_and_solar_curtailment_getters_use_the_cache(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    assert await pws.get_tou_strategy() == "economic"
    assert await pws.get_solar_curtailment() is False
    assert client.calls["config"] == 1
    client.config["strategy"]["TOU_mode"] = "other"
    client.config["site_info"]["on_grid_solar_curtailment_enabled"] = True
    assert await pws.get_tou_strategy() == "economic"  # cached
    assert await pws.get_tou_strategy(force=True) == "other"
    assert await pws.get_solar_curtailment() is True  # the forced read refreshed the cache
    assert client.calls["config"] == 2
    client.config["site_info"]["on_grid_solar_curtailment_enabled"] = False
    assert await pws.get_solar_curtailment() is True
    assert await pws.get_solar_curtailment(force=True) is False
    assert client.calls["config"] == 3


async def test_set_tou_strategy_and_solar_curtailment(pws: Powerwall) -> None:
    change = await pws.set_tou_strategy(" self_powered ", verify=False)
    assert isinstance(change, ConfigChange) and change.written
    change = await pws.set_solar_curtailment(True)
    assert isinstance(change, ConfigChange)
    assert applied(pws) == [
        {"strategy.TOU_mode": "self_powered"},
        {"site_info.on_grid_solar_curtailment_enabled": True},
    ]
    client: SettingsClient = pws.client  # type: ignore[assignment]
    assert [e["verify"] for e in client.written] == [False, True]


async def test_new_setters_check_input_before_any_request(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    with pytest.raises(ValueError, match="strategy"):
        await pws.set_tou_strategy("  ")
    with pytest.raises(ValueError, match="True or False"):
        await pws.set_solar_curtailment(1)  # type: ignore[arg-type]
    assert client.written == [] and client.calls["apply_config_update"] == 0


async def test_new_setters_need_the_signed_connection_before_any_request(mock_http: FakeSession, key: RsaKey) -> None:
    from aiopytedapi import SignedConnectionRequired, TedapiClient

    from .conftest import FakeTransport

    transport = FakeTransport(signed=False)
    pw = Powerwall(mock_http, "192.0.2.10", key=key, gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
    pw.client = TedapiClient(transport)
    with pytest.raises(SignedConnectionRequired):
        await pw.set_tou_strategy("economic")
    with pytest.raises(SignedConnectionRequired):
        await pw.set_solar_curtailment(True)
    with pytest.raises(SignedConnectionRequired):
        await pw.restore_settings(SettingsCapture({"default_real_mode": "backup"}))
    assert transport.sent == []


async def test_capture_settings_reads_once_uncached_and_holds_none_for_absent(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    await pws.get_config()  # cached
    client.config["default_real_mode"] = "backup"
    capture = await pws.capture_settings()
    assert client.calls["config"] == 2  # one more, not from the cache
    assert dict(capture.values) == {
        "site_info.backup_reserve_percent": 9.75,  # raw
        "default_real_mode": "backup",
        "site_info.disallow_charge_from_grid_with_solar_installed": True,  # raw flag
        "site_info.customer_preferred_export_rule": "battery_ok",
        "strategy.TOU_mode": "economic",
        "site_info.on_grid_solar_curtailment_enabled": None,
    }
    assert set(capture.values) == set(pwmod.config_updates.CAPTURED_PATHS)


async def test_restore_settings_writes_only_values_that_are_set(pws: Powerwall) -> None:
    capture = SettingsCapture({"default_real_mode": "backup", "strategy.TOU_mode": None})
    await pws.restore_settings(capture, verify=False)
    assert applied(pws) == [{"default_real_mode": "backup"}]
    client: SettingsClient = pws.client  # type: ignore[assignment]
    assert client.written[0]["verify"] is False


async def test_restore_settings_with_nothing_to_write_raises(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    with pytest.raises(ValueError, match="no values"):
        await pws.restore_settings(SettingsCapture({"default_real_mode": None}))
    with pytest.raises(ValueError, match="no values"):
        await pws.restore_settings(SettingsCapture({}))
    assert client.calls["apply_config_update"] == 0


async def test_settings_override_applies_and_restores_only_the_overridden_paths(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    updates = {**pwmod.config_updates.mode_updates("backup"), **pwmod.config_updates.grid_export_updates("never")}
    async with pws.settings_override(updates) as capture:
        assert capture.values["default_real_mode"] == "self_consumption"
        assert capture.values["strategy.TOU_mode"] == "economic"  # the whole capture
        assert client.config["default_real_mode"] == "backup"
        assert client.config["site_info"]["customer_preferred_export_rule"] == "never"
    assert applied(pws) == [
        updates,
        {"default_real_mode": "self_consumption", "site_info.customer_preferred_export_rule": "battery_ok"},
    ]
    assert client.config == SETTINGS_CONFIG


async def test_restore_settings_turns_a_flag_that_was_absent_off(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    capture = await pws.capture_settings()
    path = pwmod.config_updates.SOLAR_CURTAILMENT_PATH
    assert capture.values[path] is None  # the gateway holds no such key
    client.config["site_info"]["on_grid_solar_curtailment_enabled"] = True
    await pws.restore_settings(capture)
    assert applied(pws)[-1][path] is False


async def test_settings_override_of_a_flag_that_was_absent_turns_it_off_again(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    updates = pwmod.config_updates.solar_curtailment_updates(True)
    async with pws.settings_override(updates):
        assert client.config["site_info"]["on_grid_solar_curtailment_enabled"] is True
    assert applied(pws) == [updates, pwmod.config_updates.solar_curtailment_updates(False)]


async def test_settings_override_of_a_setting_that_was_absent_warns_and_does_not_raise(
    mock_http: FakeSession, key: RsaKey, caplog: pytest.LogCaptureFixture
) -> None:
    config = copy.deepcopy(SETTINGS_CONFIG)
    del config["strategy"]
    pw = make(mock_http, key, SettingsClient(config, STATUS))  # type: ignore[arg-type]
    updates = pwmod.config_updates.tou_strategy_updates("economic")
    async with pw.settings_override(updates):
        pass
    assert applied(pw) == [updates]  # nothing to put back: the key can't be removed
    assert "can't be removed again: strategy.TOU_mode" in caplog.text
    assert "economic" not in caplog.text


async def test_settings_override_restores_when_the_block_raises(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    with pytest.raises(KeyError, match="boom"):
        async with pws.settings_override(pwmod.config_updates.mode_updates("backup")):
            raise KeyError("boom")
    assert client.config["default_real_mode"] == "self_consumption"
    assert applied(pws)[-1] == {"default_real_mode": "self_consumption"}


async def test_settings_override_block_error_wins_over_a_restore_failure(
    pws: Powerwall, caplog: pytest.LogCaptureFixture
) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    client.apply_errors = [None, TedapiError("secret 9.75 refused")]
    with caplog.at_level("ERROR", logger="aiopytedapi.powerwall"), pytest.raises(KeyError, match="boom"):
        async with pws.settings_override(pwmod.config_updates.reserve_updates(50)):
            raise KeyError("boom")
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1
    assert "site_info.backup_reserve_percent" in errors[0].getMessage()
    assert "TedapiError" in errors[0].getMessage()
    assert "9.75" not in caplog.text and "52.5" not in caplog.text and "secret" not in caplog.text


async def test_settings_override_restore_failure_propagates_without_a_block_error(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    client.apply_errors = [None, TedapiError("restore refused")]
    with pytest.raises(TedapiError, match="restore refused"):
        async with pws.settings_override(pwmod.config_updates.mode_updates("backup")):
            pass


async def test_settings_override_failed_apply_still_restores(pws: Powerwall, caplog: pytest.LogCaptureFixture) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    client.apply_errors = [TedapiError("apply refused")]
    entered = False
    with pytest.raises(TedapiError, match="apply refused"):
        async with pws.settings_override(pwmod.config_updates.mode_updates("backup")):
            entered = True
    assert not entered
    assert applied(pws) == [{"default_real_mode": "backup"}, {"default_real_mode": "self_consumption"}]


async def test_settings_override_failed_apply_and_failed_restore_keep_the_apply_error(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    client.apply_errors = [TedapiError("apply refused"), TedapiError("restore refused")]
    with pytest.raises(TedapiError, match="apply refused"):
        async with pws.settings_override(pwmod.config_updates.mode_updates("backup")):
            pass  # pragma: no cover
    assert len(client.written) == 2


async def test_settings_override_restores_after_cancellation(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    with pytest.raises(asyncio.CancelledError):
        async with pws.settings_override(pwmod.config_updates.mode_updates("backup")):
            raise asyncio.CancelledError
    assert client.config["default_real_mode"] == "self_consumption"
    assert len(client.written) == 2


@pytest.mark.parametrize("updates", [{}, {"vin": "x"}, {"default_real_mode": "backup", "site_info.other": 1}])
async def test_settings_override_rejects_other_paths_before_any_request(
    pws: Powerwall, updates: Dict[str, Any]
) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    with pytest.raises(ValueError, match=r"no settings|not an overridable"):
        async with pws.settings_override(updates):
            pass  # pragma: no cover
    assert client.calls["config"] == 0 and client.calls["apply_config_update"] == 0


async def test_settings_override_passes_verify_on_both_writes(pws: Powerwall) -> None:
    client: SettingsClient = pws.client  # type: ignore[assignment]
    async with pws.settings_override(pwmod.config_updates.mode_updates("backup"), verify=False):
        pass
    assert [e["verify"] for e in client.written] == [False, False]


async def test_device_programs(pw2: Powerwall) -> None:
    client: StubClient = pw2.client  # type: ignore[assignment]
    answer = await pw2.get_device_programs(["d1"])
    assert client.commands == [("programs", ["d1"])]
    assert answer["active"] == []
    assert answer["inactive"][0]["device_id"] == "d1"
    assert answer["inactive"][0]["priority"] == "invalid"

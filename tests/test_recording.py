"""Recording a gateway's answers and replaying them (aiopytedapi.recording)."""

from __future__ import annotations

import base64
import contextlib
import copy
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from aiopytedapi import (
    Exchange,
    Feature,
    GatewayBusyError,
    GatewayConnectionError,
    GatewayRejectedError,
    KeyNotAuthorizedError,
    MessageFaultError,
    NativeApi,
    NotSupportedError,
    Powerwall,
    QueryError,
    Recording,
    RecordingNativeApi,
    RecordingTransport,
    ReplayMissError,
    ReplayNativeApi,
    ReplayTransport,
    RsaKey,
    TedapiClient,
    TedapiError,
    Transport,
)
from aiopytedapi._proto import tedapi_pb2 as pb
from aiopytedapi.diagnostics import Redactor, redact
from aiopytedapi.failover import FailoverTransport
from aiopytedapi.queries import QueryRole, get_query
from aiopytedapi.recording import envelope_from_dict, envelope_to_dict, replayed_error
from aiopytedapi.transport import SignedTransport

from .fakes import FakeSession
from .vitals_sites import FOLLOWER, LEADER, pw3_config, pw3_device_controller, pw3_site_components

FIXTURES = Path(__file__).parent / "fixtures" / "local_api"
CONFIG = json.loads((FIXTURES / "pw2_config.json").read_text(encoding="utf-8"))
STATUS = json.loads((FIXTURES / "pw2_device_controller.json").read_text(encoding="utf-8"))
DIN = CONFIG["vin"]
SSID = "HomeWifiSSID42"
PUBLIC_KEY = b"\x30\x82\x01\x0a\x02\x82\x01\x01PUBLIC-KEY-BYTES\x00\xff"
SYSTEM_SERIAL = "SYSTEMSERIAL9876"
FOLLOWER_DIN = "1707000-11-J--TG12000000002Z"
AGGREGATES = {
    "site": {"energy_exported": 1000.0, "energy_imported": 500.0, "instant_power": 10},
    "battery": {"energy_exported": 300.0, "energy_imported": 320.0, "instant_power": 0},
    "load": {"energy_exported": 0, "energy_imported": 2000.0, "instant_power": 5},
    "solar": {"energy_exported": 1500.0, "energy_imported": 0, "instant_power": 20},
}
NATIVE_STATUS = {"start_time": "2026-01-01 00:00:00 +0000", "up_time_seconds": "3h2m1s", "din": DIN}


def gateway_config() -> Dict[str, Any]:
    config = copy.deepcopy(CONFIG)
    config["wifi"] = {"ssid": SSID}
    return config


class FakeGateway(Transport):
    """Answers the requests of a Powerwall 2 site from the test fixtures."""

    signed = True

    def __init__(self) -> None:
        self.host = "192.0.2.10"
        self.sent: List[pb.MessageEnvelope] = []
        self.devices: List[Optional[str]] = []
        self.din_requests = 0
        self.writes = 0

    async def get_din(self) -> str:
        self.din_requests += 1
        return DIN

    async def send(self, envelope: pb.MessageEnvelope, din: str, *, device: Optional[str] = None) -> pb.MessageEnvelope:
        self.sent.append(copy.deepcopy(envelope))
        self.devices.append(device)
        answer = pb.MessageEnvelope()
        payload = envelope.WhichOneof("payload")
        if payload == "filestore" and envelope.filestore.WhichOneof("message") == "updateFileRequest":
            self.writes += 1
            answer.filestore.updateFileResponse.SetInParent()
        elif payload == "filestore":
            reply = answer.filestore.readFileResponse
            reply.file.blob = json.dumps(gateway_config()).encode()
            reply.hash = b"\x01\x02\x03"
        elif payload == "graphql":
            text = envelope.graphql.query_request.query.text
            if text == get_query(QueryRole.COMPONENTS).text:
                data: Any = {"components": {}}
            else:
                data = STATUS
            answer.graphql.query_response.status = 0
            answer.graphql.query_response.data = json.dumps(data)
        elif payload == "common" and envelope.common.WhichOneof("message") == "get_system_info_request":
            reply = answer.common.get_system_info_response
            reply.din = DIN
            reply.version.text = "26.34.0 7d702867"
            reply.gateway.part_number = "1118431-00-L"
            reply.gateway.serial_number = SYSTEM_SERIAL
        elif payload == "common":
            reply = answer.common.get_networking_status_response
            reply.wifi_config.ssid = SSID
            reply.wifi.mac_address = bytes.fromhex("aabbccddeeff")
            reply.wifi.enabled = True
        elif payload == "teg":
            message = envelope.teg.WhichOneof("message")
            if message == "get_delay_battery_calibration_status_request":
                answer.teg.get_delay_battery_calibration_status_response.SetInParent()
            elif message == "get_controllable_device_programs_request":
                answer.teg.get_controllable_device_programs_response.SetInParent()
            else:
                answer.teg.get_backup_events_response.SetInParent()
        elif payload == "authorization":
            client = answer.authorization.list_authorized_clients_response.clients.add()
            client.public_key = PUBLIC_KEY
            client.description = f"phone of {SSID}"
        else:  # pragma: no cover - a request the tests don't make
            raise AssertionError(f"unexpected request {payload}")
        return answer


class FakeNative(NativeApi):
    def __init__(self, answers: Optional[Dict[str, Any]] = None) -> None:
        self.host = "192.0.2.10"
        self.answers = (
            answers if answers is not None else {"/api/meters/aggregates": AGGREGATES, "/api/status": NATIVE_STATUS}
        )
        self.paths: List[str] = []

    async def get(self, path: str) -> Dict[str, Any]:
        self.paths.append(path)
        answer = self.answers[path]
        if isinstance(answer, Exception):
            raise answer
        return copy.deepcopy(answer)  # type: ignore[no-any-return]


def powerwall(key: RsaKey, *, gateway: Optional[FakeGateway] = None, native: Optional[FakeNative] = None) -> Powerwall:
    pw = Powerwall(FakeSession(), "192.0.2.10", key=key, gw_pwd="ABCDEFGHIJ", cache_seconds=0.0)  # type: ignore[arg-type]
    pw.client = TedapiClient(gateway or FakeGateway())
    pw._native = native or FakeNative()
    return pw


def everything(recording: Recording) -> str:
    """The recording's JSON text, plus every base64 string decoded (the
    config.json blob is base64 in protobuf-JSON)."""
    parts = [json.dumps(recording.to_dict())]

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                parts.append(key)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            with contextlib.suppress(ValueError):
                parts.append(base64.b64decode(value, validate=True).decode("utf-8", "replace"))

    walk(recording.to_dict())
    return "\n".join(parts)


IDENTIFIERS = [
    DIN,
    "GATEWAY_SERIAL",
    "PACKAGE_SERIAL_1",
    "Test Site",
    SSID,
    SYSTEM_SERIAL,
    base64.b64encode(PUBLIC_KEY).decode(),
    base64.b64encode(bytes.fromhex("aabbccddeeff")).decode(),
]


async def record_site(key: RsaKey) -> Recording:
    pw = powerwall(key)
    async with pw.record() as recording:
        await pw.connect()
        await pw.snapshot()
        await pw.client.get_network_status()
        await pw.client.get_authorized_clients()
        await pw.get_backup_events()
    return recording


# ── Round trip ──────────────────────────────────────────────────────


async def test_replay_gives_the_same_snapshot(key: RsaKey) -> None:
    original = powerwall(key)
    async with original.record() as recording:
        expected = (await original.snapshot()).to_dict()
    replayed = (await Powerwall.replay(recording).snapshot()).to_dict()
    assert replayed == expected
    assert replayed["energy"] is not None  # the lifetime counters came through the classic API


async def test_masked_replay_gives_the_same_snapshot(key: RsaKey) -> None:
    original = powerwall(key)
    async with original.record() as recording:
        await original.connect()
        expected = (await original.snapshot()).to_dict()
    masked = recording.masked_copy(DIN)
    loaded = Recording.from_dict(json.loads(json.dumps(masked.to_dict())))
    assert loaded == masked and loaded.masked
    replayed = (await Powerwall.replay(loaded).snapshot()).to_dict()
    assert replayed == expected


async def test_replay_has_the_recordings_connections(key: RsaKey) -> None:
    recording = await record_site(key)
    pw = Powerwall.replay(recording)
    assert pw.tedapi_mode == "v1r" and pw.customer_login and pw.client.transport.signed
    assert await pw.connect() == DIN
    assert pw._follower_transport is None and pw._native_wifi is None and pw._native is not None
    assert isinstance(await pw.get_backup_events(), dict)
    no_native = Recording(mode="full", exchanges=[Exchange("din", "main", response="D")])
    pw = Powerwall.replay(no_native)
    assert pw.tedapi_mode == "full" and not pw.customer_login and pw._native is None
    assert not pw.client.transport.signed and pw.client.transport.routes_followers
    assert Powerwall.replay(Recording()).tedapi_mode == "full"


async def test_replay_capabilities_and_diagnostics_need_no_session(key: RsaKey) -> None:
    pw = powerwall(key)
    async with pw.record() as recording:
        expected = (await pw.capabilities()).to_dict()
    replay = Powerwall.replay(recording)
    assert (await replay.capabilities()).to_dict() == expected
    assert (await replay.diagnostics())["connection"] == "v1r"


# ── Masking ─────────────────────────────────────────────────────────


async def test_masking_hides_every_identifier(key: RsaKey) -> None:
    recording = await record_site(key)
    visible = everything(recording)
    for needle in IDENTIFIERS:
        assert needle in visible, needle  # the unmasked recording has it: the masking did the rest
    masked = recording.masked_copy(DIN)
    assert masked.masked and not recording.masked
    assert recording.exchanges[0].response == DIN  # the original is untouched
    text = everything(masked)
    for needle in IDENTIFIERS:
        assert needle not in text, needle
    assert "REDACTED" in text


async def test_masking_is_consistent_across_exchanges(key: RsaKey) -> None:
    recording = await record_site(key)
    masked = recording.masked_copy()  # the DIN comes from the recorded answer
    placeholder = masked.exchanges[0].response
    # The part number stays, the serial is masked: still a DIN in form.
    part, serial = DIN.split("--")
    assert placeholder.startswith(f"{part}--**REDACTED") and serial not in placeholder
    assert all(e.response == placeholder for e in masked.exchanges if e.kind == "din")
    sent = [e for e in masked.exchanges if e.kind == "send"]
    assert {e.request["recipient"]["din"] for e in sent} == {placeholder}
    config = next(e for e in sent if "filestore" in e.request)
    blob = base64.b64decode(config.response["filestore"]["readFileResponse"]["file"]["blob"])
    assert json.loads(blob)["vin"] == placeholder
    status = next(e for e in sent if "graphql" in e.request)
    # the request still has its signed query text and variables, byte for byte
    original = recording.exchanges[masked.exchanges.index(status)]
    assert status.request["graphql"]["query_request"] == original.request["graphql"]["query_request"]


def test_redactor_keeps_part_numbers_only_when_asked() -> None:
    din = "1707000-11-J--TG12000000001Z"
    data = {"vin": din, "note": f"block TEPOD--{din} of TG12000000001Z", "meter": "1234567-00-E#METER000001"}
    plain = Redactor()
    plain.collect(data)
    assert plain.apply(data)["vin"].startswith("**REDACTED")
    keeping = Redactor(keep_part_numbers=True)
    keeping.collect(data)
    masked = keeping.apply(data)
    serial = masked["vin"].split("--")[1]
    assert masked["vin"] == f"1707000-11-J--{serial}" and serial.startswith("**REDACTED-")
    # The serial has the same placeholder inside a DIN, in a block name and alone.
    assert masked["note"] == f"block TEPOD--1707000-11-J--{serial} of {serial}"
    assert masked["meter"].startswith("1234567-00-E#**REDACTED-")
    assert "TG12000000001Z" not in json.dumps(masked) and "METER000001" not in json.dumps(masked)


def test_the_same_value_gets_the_same_placeholder_in_keys_and_devices() -> None:
    envelope = pb.MessageEnvelope()
    envelope.graphql.query_response.data = json.dumps(
        {f"POD--1081100-10-Q--{'TG12SERIAL99'}": {"serialNumber": "TG12SERIAL99"}}
    )
    recording = Recording(
        mode="full",
        exchanges=[
            Exchange(
                "send",
                "main",
                request=envelope_to_dict(pb.MessageEnvelope()),
                device=FOLLOWER_DIN,
                response=envelope_to_dict(envelope),
            ),
            Exchange("din", "main", response=FOLLOWER_DIN),
            Exchange(
                "native", "native", path="/api/x", response={"vin": FOLLOWER_DIN, "note": "serial TG12000000002Z"}
            ),
            Exchange(
                "native",
                "native",
                path=f"/api/{FOLLOWER_DIN}",
                error={"type": "NotAvailableError", "message": f"{FOLLOWER_DIN} is gone"},
            ),
        ],
    )
    masked = recording.masked_copy()
    placeholder = masked.exchanges[1].response
    assert masked.exchanges[0].device == placeholder
    assert masked.exchanges[2].response == {
        "vin": placeholder,
        "note": f"serial {masked.exchanges[2].response['note'][7:]}",
    }
    assert "TG12000000002Z" not in json.dumps(masked.to_dict())
    assert masked.exchanges[3].path == f"/api/{placeholder}"
    assert masked.exchanges[3].error == {"type": "NotAvailableError", "message": f"{placeholder} is gone"}
    data = json.loads(masked.exchanges[0].response["graphql"]["query_response"]["data"])
    (name,) = data
    assert "TG12SERIAL99" not in name and data[name]["serialNumber"] == name.split("--")[2]


def test_masking_a_masked_recording_changes_nothing() -> None:
    recording = Recording(mode="v1r", exchanges=[Exchange("din", "main", response=DIN)])
    masked = recording.masked_copy()
    again = masked.masked_copy()
    assert again == masked and again is not masked and again.exchanges[0] is not masked.exchanges[0]


def test_masked_json_keeps_its_style() -> None:
    text_compact = json.dumps({"serialNumber": "SERIAL-ONE-123"}, separators=(",", ":"))
    text_spaced = json.dumps({"serialNumber": "SERIAL-ONE-123"})
    for text, marker in ((text_compact, '":"'), (text_spaced, '": "')):
        envelope = pb.MessageEnvelope()
        envelope.graphql.query_response.data = text
        recording = Recording(exchanges=[Exchange("send", "main", request={}, response=envelope_to_dict(envelope))])
        data = recording.masked_copy().exchanges[0].response["graphql"]["query_response"]["data"]
        assert "SERIAL-ONE-123" not in data and marker in data


def test_masking_leaves_values_that_parse_alone() -> None:
    envelope = pb.MessageEnvelope()
    envelope.common.get_networking_status_response.wifi_config.ssid = SSID
    envelope.common.get_networking_status_response.wifi_config.security_type = (
        pb.WIFI_NETWORK_SECURITY_TYPE_WPA2_PERSONAL
    )
    envelope.common.get_networking_status_response.wifi.mac_address = b"\xaa\xbb"
    envelope.common.get_networking_status_response.wifi.enabled = True
    recording = Recording(exchanges=[Exchange("send", "main", request={}, response=envelope_to_dict(envelope))])
    masked = recording.masked_copy()
    reply = envelope_from_dict(masked.exchanges[0].response).common.get_networking_status_response
    assert (
        reply.wifi_config.ssid.startswith("**REDACTED")
        and reply.wifi_config.security_type == pb.WIFI_NETWORK_SECURITY_TYPE_WPA2_PERSONAL
    )
    assert reply.wifi.mac_address.startswith(b"**REDACTED") and reply.wifi.enabled


def test_masking_bytes_that_are_text_and_binary() -> None:
    envelope = pb.MessageEnvelope()
    reply = envelope.filestore.readFileResponse
    reply.file.blob = b"not json, serial 1707000-11-J--TG12000000002Z"
    reply.hash = b"\xff\xfe\x00 not text"
    recording = Recording(exchanges=[Exchange("send", "main", request={}, response=envelope_to_dict(envelope))])
    masked = envelope_from_dict(recording.masked_copy().exchanges[0].response).filestore.readFileResponse
    assert b"TG12000000002Z" not in masked.file.blob and masked.file.blob.startswith(b"not json, serial ")
    assert masked.hash == b"\xff\xfe\x00 not text"


def test_masking_skips_what_is_not_text() -> None:
    envelope = pb.MessageEnvelope()
    envelope.filestore.readFileResponse.file.blob = b"{}"
    reply = envelope_to_dict(envelope)
    reply["filestore"]["readFileResponse"]["file"]["blob"] = "not base64!"
    reply["unknown_field"] = {"a": 1}
    reply["filestore"]["readFileResponse"]["hash"] = ""
    recording = Recording(exchanges=[Exchange("send", "main", request={}, response=reply)])
    masked = recording.masked_copy().exchanges[0].response
    assert masked["filestore"]["readFileResponse"]["file"]["blob"] == "not base64!"
    assert masked["unknown_field"] == {"a": 1}


def test_masking_a_binary_value_under_a_sensitive_name() -> None:
    envelope = pb.MessageEnvelope()
    client = envelope.authorization.list_authorized_clients_response.clients.add()
    client.public_key = PUBLIC_KEY
    client = envelope.authorization.list_authorized_clients_response.clients.add()
    client.public_key = PUBLIC_KEY
    clients = Recording(exchanges=[Exchange("send", "main", request={}, response=envelope_to_dict(envelope))])
    masked = envelope_from_dict(clients.masked_copy().exchanges[0].response)
    first, second = masked.authorization.list_authorized_clients_response.clients
    assert first.public_key == second.public_key and first.public_key.startswith(b"**REDACTED-")


def test_redactor_collects_over_many_documents_then_applies() -> None:
    redactor = Redactor(["SECRET-ONE-1"])
    redactor.collect({"serialNumber": "SERIAL-TWO-2"})
    redactor.add("SECRET-THREE-3", 5)  # type: ignore[arg-type]
    assert redactor.apply({"a": "SECRET-ONE-1 SERIAL-TWO-2"}) == {"a": "**REDACTED-1** **REDACTED-2**"}
    assert redactor.text("SECRET-THREE-3") == "**REDACTED-3**"
    assert redactor.secret("SERIAL-TWO-2") == "**REDACTED-2**"
    with pytest.raises(RuntimeError):
        redactor.add("late")
    with pytest.raises(RuntimeError):
        redactor.collect({"serial": "late"})
    assert redact({"serialNumber": "SERIAL-TWO-2"}) == {"serialNumber": "**REDACTED-1**"}


# ── Replay matching ─────────────────────────────────────────────────


def request(**fields: Any) -> pb.MessageEnvelope:
    envelope = pb.MessageEnvelope()
    envelope.teg.get_backup_events_request.SetInParent()
    envelope.recipient.din = "DIN"
    return envelope


def answer(code: int) -> Dict[str, Any]:
    envelope = pb.MessageEnvelope()
    envelope.common.error_response.status.code = code
    return envelope_to_dict(envelope)


def code_of(envelope: pb.MessageEnvelope) -> int:
    return envelope.common.error_response.status.code  # type: ignore[no-any-return]


async def test_answers_come_in_recorded_order_and_the_last_repeats() -> None:
    asked = envelope_to_dict(request())
    other = pb.MessageEnvelope()
    other.common.get_system_info_request.SetInParent()
    recording = Recording(
        mode="v1r",
        exchanges=[
            Exchange("send", "main", request=asked, response=answer(1)),
            Exchange("send", "main", request=envelope_to_dict(other), response=answer(9)),
            Exchange("send", "main", request=asked, response=answer(2)),
        ],
    )
    transport = ReplayTransport(recording)
    codes = [code_of(await transport.send(request(), "DIN")) for _ in range(4)]
    assert codes == [1, 2, 2, 2]
    assert code_of(await transport.send(other, "DIN")) == 9
    assert code_of(await transport.send(other, "DIN")) == 9
    assert transport.signed and not transport.routes_followers


async def test_different_devices_do_not_mix() -> None:
    asked = envelope_to_dict(request())
    recording = Recording(
        exchanges=[
            Exchange("send", "main", request=asked, device=None, response=answer(1)),
            Exchange("send", "main", request=asked, device="A", response=answer(2)),
            Exchange("send", "main", request=asked, device="B", response=answer(3)),
        ]
    )
    transport = ReplayTransport(recording)
    assert [code_of(await transport.send(request(), "DIN", device=d)) for d in ("B", None, "A")] == [3, 1, 2]
    with pytest.raises(ReplayMissError):
        await transport.send(request(), "DIN", device="C")


async def test_a_miss_names_the_message_type_and_no_values() -> None:
    transport = ReplayTransport(Recording())
    with pytest.raises(ReplayMissError, match=r"^no recorded answer for teg\.get_backup_events_request$") as miss:
        await transport.send(request(), "DIN")
    assert "DIN" not in str(miss.value) and isinstance(miss.value, TedapiError)
    with pytest.raises(ReplayMissError, match="an empty request"):
        await transport.send(pb.MessageEnvelope(), "DIN")
    payload_only = pb.MessageEnvelope()
    payload_only.teg.SetInParent()
    with pytest.raises(ReplayMissError, match=r"no recorded answer for teg$"):
        await transport.send(payload_only, "DIN")
    with pytest.raises(ReplayMissError, match="no recorded DIN"):
        await transport.get_din()


async def test_recorded_errors_replay_as_the_same_class() -> None:
    recording = Recording(
        exchanges=[
            Exchange("din", "main", error={"type": "GatewayBusyError", "message": "slow down"}),
            Exchange("din", "main", response="DIN"),
            Exchange(
                "send",
                "main",
                request=envelope_to_dict(request()),
                error={"type": "NotSupportedError", "message": "gateway returned error 12: no"},
            ),
            Exchange(
                "native",
                "native",
                path="/api/status",
                error={"type": "NotAvailableError", "message": "/api/status is not available (HTTP 404)"},
            ),
        ]
    )
    transport = ReplayTransport(recording)
    with pytest.raises(GatewayBusyError, match=r"^slow down$"):
        await transport.get_din()
    assert await transport.get_din() == "DIN"
    with pytest.raises(NotSupportedError) as rejected:
        await transport.send(request(), "DIN")
    assert str(rejected.value) == "gateway returned error 12: no" and rejected.value.code == 12
    with pytest.raises(TedapiError, match="HTTP 404") as unavailable:
        await ReplayNativeApi(recording).get("/api/status")
    assert type(unavailable.value).__name__ == "NotAvailableError"


def test_error_details_are_rebuilt_and_unknown_names_become_tedapi_error() -> None:
    unknown = replayed_error({"type": "FutureError", "message": "from a newer library"})
    assert type(unknown) is TedapiError and str(unknown) == "from a newer library"
    not_an_error = replayed_error({"type": "RsaKey", "message": "x"})
    assert type(not_an_error) is TedapiError
    key = replayed_error({"type": "KeyPendingVerificationError", "message": "wait"})
    assert isinstance(key, KeyNotAuthorizedError) and key.fingerprint == ""
    fault = replayed_error(
        {"type": "MessageFaultError", "message": "gateway message fault: MESSAGEFAULT_ERROR_TIMEOUT"}
    )
    assert isinstance(fault, MessageFaultError) and fault.fault == "MESSAGEFAULT_ERROR_TIMEOUT"
    rejected = replayed_error({"type": "GatewayRejectedError", "message": "something"})
    assert isinstance(rejected, GatewayRejectedError) and rejected.code == 0 and rejected.message == "something"
    as_recorded = replayed_error({"type": "NotSupportedError", "message": str(GatewayRejectedError(12, "not impl"))})
    assert isinstance(as_recorded, GatewayRejectedError)
    assert (as_recorded.code, as_recorded.message) == (12, "not impl")
    bare = replayed_error({"type": "GatewayRejectedError", "message": str(GatewayRejectedError(7, ""))})
    assert isinstance(bare, GatewayRejectedError) and (bare.code, bare.message) == (7, "")
    query = replayed_error({"type": "QueryError", "message": "refused"})
    assert isinstance(query, QueryError) and query.errors == []


async def test_native_replay_matches_by_path() -> None:
    recording = Recording(
        exchanges=[
            Exchange("native", "native", path="/api/a", response={"n": 1}),
            Exchange("native", "native", path="/api/a", response={"n": 2}),
            Exchange("native", "native_wifi", path="/api/a", response={"n": 3}),
        ]
    )
    api = ReplayNativeApi(recording)
    assert [(await api.get("/api/a"))["n"] for _ in range(3)] == [1, 2, 2]
    assert (await ReplayNativeApi(recording, "native_wifi").get("/api/a"))["n"] == 3
    with pytest.raises(ReplayMissError, match="/api/b"):
        await api.get("/api/b")
    await api.login()
    assert api.host == "replay"


async def test_replay_returns_copies() -> None:
    recording = Recording(exchanges=[Exchange("native", "native", path="/api/a", response={"n": [1]})])
    api = ReplayNativeApi(recording)
    (await api.get("/api/a"))["n"].append(2)
    assert (await api.get("/api/a")) == {"n": [1]}


async def test_a_replayed_write_changes_nothing(key: RsaKey) -> None:
    gateway = FakeGateway()
    pw = powerwall(key, gateway=gateway)
    async with pw.record() as recording:
        written = await pw.client.update_config({"site_info.backup_reserve_percent": 30})
    assert gateway.writes == 1
    replay = Powerwall.replay(recording)
    assert await replay.client.update_config({"site_info.backup_reserve_percent": 30}) == written
    assert gateway.writes == 1
    with pytest.raises(ReplayMissError, match=r"filestore\.updateFileRequest"):
        await replay.client.update_config({"site_info.backup_reserve_percent": 31})


# ── Recording transparency ──────────────────────────────────────────


async def test_the_recording_transport_looks_like_the_transport(key: RsaKey, mock_http: FakeSession) -> None:
    primary = SignedTransport(mock_http, "192.0.2.10", key, password="pw")  # type: ignore[arg-type]
    fallback = SignedTransport(mock_http, "192.168.91.1", key, password="pw")  # type: ignore[arg-type]
    failover = FailoverTransport(primary, fallback, din=DIN)
    wrapped = RecordingTransport(primary, Recording())
    assert wrapped.signed and wrapped.host == "192.0.2.10" and not wrapped.routes_followers
    assert wrapped.public_key_der == key.public_key_der and wrapped.customer_login is True
    assert wrapped.key is key  # anything else is read from the wrapped transport
    assert RecordingTransport(failover, Recording()).customer_login is False
    assert RecordingTransport(failover, Recording()).lan_failed is False
    with pytest.raises(AttributeError):
        RecordingTransport.__new__(RecordingTransport).missing  # noqa: B018
    plain = RecordingTransport(FakeGateway(), Recording())
    assert plain.public_key_der is None and plain.customer_login is False


async def test_while_recording_the_powerwall_sees_the_same_connection(key: RsaKey, mock_http: FakeSession) -> None:
    pw = Powerwall(  # type: ignore[arg-type]
        mock_http, "192.0.2.10", key=key, gw_pwd="ABCDEFGHIJ", wifi_host="192.168.91.1", wifi_v1r_fallback=True
    )
    transport = pw.client.transport
    assert isinstance(transport, FailoverTransport)
    originals = (pw._follower_transport, pw._native, pw._native_wifi)
    assert all(originals)
    assert pw.lan_failed is False
    async with pw.record() as recording:
        assert isinstance(pw.client.transport, RecordingTransport) and pw.client.transport.inner is transport
        assert pw.client.signed_connection and pw.client.current_key == key.public_key_der
        assert isinstance(pw._follower_transport, RecordingTransport)
        assert isinstance(pw._native, RecordingNativeApi) and isinstance(pw._native_wifi, RecordingNativeApi)
        assert pw.lan_failed is False
        transport._lan_failed = True
        assert pw.lan_failed is True
        transport._lan_failed = False
        assert pw._failover() is transport
    assert pw.client.transport is transport and (pw._follower_transport, pw._native, pw._native_wifi) == originals
    assert recording.mode == "v1r" and recording.exchanges == []


async def test_capabilities_know_the_failover_while_recording(key: RsaKey, mock_http: FakeSession) -> None:
    pw = Powerwall(  # type: ignore[arg-type]
        mock_http, "192.0.2.10", key=key, gw_pwd="ABCDEFGHIJ", wifi_host="192.168.91.1", wifi_v1r_fallback=True
    )
    failover = pw.client.transport
    assert isinstance(failover, FailoverTransport)
    gateway = FakeGateway()
    failover.primary.get_din = gateway.get_din  # type: ignore[method-assign]
    failover.primary.send = gateway.send  # type: ignore[method-assign]
    pw._native = FakeNative()
    async with pw.record() as recording:
        capabilities = await pw.capabilities()
    assert Feature.WIFI_FAILOVER in capabilities.features
    assert recording.exchanges


async def test_the_originals_come_back_when_the_block_raises(key: RsaKey) -> None:
    pw = powerwall(key)
    transport, native = pw.client.transport, pw._native

    async def failing_block() -> None:
        async with pw.record():
            await pw.snapshot()
            raise ZeroDivisionError

    with pytest.raises(ZeroDivisionError):
        await failing_block()
    assert pw.client.transport is transport and pw._native is native
    async with pw.record():
        pass  # not "already recording" any more


async def test_recording_cannot_be_nested(key: RsaKey) -> None:
    pw = powerwall(key)
    async with pw.record() as recording:
        with pytest.raises(RuntimeError, match="already recording"):
            async with pw.record():
                pass  # pragma: no cover
        assert isinstance(pw.client.transport, RecordingTransport)
        assert pw.client.transport.recording is recording
    assert not isinstance(pw.client.transport, RecordingTransport)


async def test_the_cache_is_cleared_so_the_block_reaches_the_gateway(key: RsaKey) -> None:
    gateway = FakeGateway()
    pw = powerwall(key, gateway=gateway)
    pw.cache_seconds = 300.0
    await pw.get_config()
    await pw.get_config()
    assert len(gateway.sent) == 1
    pw._native_retry["native_status"] = 1e12
    async with pw.record() as recording:
        await pw.get_config()
    assert len(gateway.sent) == 2 and not pw._native_retry
    assert [e.kind for e in recording.exchanges] == ["din", "send"]  # the known DIN is in the recording


async def test_non_library_errors_propagate_and_are_not_recorded() -> None:
    class Broken(FakeGateway):
        async def get_din(self) -> str:
            raise RuntimeError("bug")

        async def send(
            self, envelope: pb.MessageEnvelope, din: str, *, device: Optional[str] = None
        ) -> pb.MessageEnvelope:
            raise KeyError("bug")

    class BrokenNative(FakeNative):
        async def get(self, path: str) -> Dict[str, Any]:
            raise ValueError("bug")

    recording = Recording()
    transport = RecordingTransport(Broken(), recording)
    with pytest.raises(RuntimeError):
        await transport.get_din()
    with pytest.raises(KeyError):
        await transport.send(request(), "DIN")
    with pytest.raises(ValueError, match="bug"):
        await RecordingNativeApi(BrokenNative(), recording).get("/api/x")
    assert recording.exchanges == []


async def test_library_errors_are_recorded_and_raised() -> None:
    class Failing(FakeGateway):
        async def get_din(self) -> str:
            raise GatewayConnectionError("no answer from the gateway")

        async def send(
            self, envelope: pb.MessageEnvelope, din: str, *, device: Optional[str] = None
        ) -> pb.MessageEnvelope:
            raise MessageFaultError("MESSAGEFAULT_ERROR_TIMEOUT")

    recording = Recording()
    transport = RecordingTransport(Failing(), recording, "follower")
    with pytest.raises(GatewayConnectionError):
        await transport.get_din()
    with pytest.raises(MessageFaultError):
        await transport.send(request(), "DIN", device="D")
    din, send = recording.exchanges
    assert (
        din.error == {"type": "GatewayConnectionError", "message": "no answer from the gateway"}
        and din.channel == "follower"
    )
    assert send.error == {"type": "MessageFaultError", "message": "gateway message fault: MESSAGEFAULT_ERROR_TIMEOUT"}
    assert send.device == "D" and send.request == envelope_to_dict(request())


# ── Native exchanges ────────────────────────────────────────────────


async def test_native_exchanges_are_recorded_and_replayed(key: RsaKey) -> None:
    native = FakeNative({"/api/meters/aggregates": AGGREGATES, "/api/status": TedapiError("nope")})
    pw = powerwall(key, native=native)
    async with pw.record() as recording:
        snapshot = await pw.snapshot()
        await pw.get_native_status(force=True)
    assert snapshot.energy is not None and snapshot.energy.grid_exported == 1000.0
    channels = {(e.channel, e.path): e for e in recording.exchanges if e.kind == "native"}
    assert channels[("native", "/api/meters/aggregates")].response == AGGREGATES
    assert channels[("native", "/api/status")].error == {"type": "TedapiError", "message": "nope"}
    replay = Powerwall.replay(recording)
    assert (await replay.snapshot()).energy == snapshot.energy
    assert await replay.get_native_status() is None
    assert replay.customer_login


async def test_native_on_the_wifi_address_is_its_own_channel(key: RsaKey, mock_http: FakeSession) -> None:
    pw = Powerwall(  # type: ignore[arg-type]
        mock_http, "192.0.2.10", key=key, gw_pwd="ABCDEFGHIJ", wifi_host="192.168.91.1", wifi_v1r_fallback=True
    )
    failover = pw.client.transport
    assert isinstance(failover, FailoverTransport)
    failover._lan_failed = True
    pw._native, pw._native_wifi = FakeNative(), FakeNative({"/api/status": NATIVE_STATUS})
    async with pw.record() as recording:
        assert pw.lan_failed
        assert await pw.get_native_status() == NATIVE_STATUS
    assert [(e.channel, e.path) for e in recording.exchanges] == [("native_wifi", "/api/status")]
    replay = Powerwall.replay(recording)
    assert replay._native is None and replay._native_wifi is not None and replay.customer_login


async def test_follower_exchanges_are_recorded_and_replayed(key: RsaKey) -> None:
    pw = powerwall(key)
    follower = FakeGateway()
    follower.routes_followers = True
    pw._follower_transport = follower
    async with pw.record() as recording:
        assert await pw._follower_components(FOLLOWER_DIN, DIN) == {"components": {}}
    (exchange,) = recording.exchanges
    assert exchange.channel == "follower" and exchange.device == FOLLOWER_DIN
    replay = Powerwall.replay(recording)
    assert isinstance(replay._follower_transport, ReplayTransport)
    assert not replay._follower_transport.signed and replay._follower_transport.routes_followers
    assert await replay._follower_components(FOLLOWER_DIN, DIN) == {"components": {}}


class Pw3Gateway(Transport):
    """A site with a leader and a follower Powerwall 3. The signed connection
    answers for the leader only; the Gateway Wi-Fi also reaches the follower."""

    def __init__(self, *, signed: bool) -> None:
        self.host = "192.0.2.10" if signed else "192.168.91.1"
        self.signed = signed
        self.routes_followers = not signed
        self.devices: List[Optional[str]] = []

    async def get_din(self) -> str:
        return LEADER

    async def send(self, envelope: pb.MessageEnvelope, din: str, *, device: Optional[str] = None) -> pb.MessageEnvelope:
        answer = pb.MessageEnvelope()
        if envelope.WhichOneof("payload") == "filestore":
            answer.filestore.readFileResponse.file.blob = json.dumps(pw3_config()).encode()
            answer.filestore.readFileResponse.hash = b"\x01"
            return answer
        if envelope.graphql.query_request.query.text != get_query(QueryRole.COMPONENTS).text:
            answer.graphql.query_response.data = json.dumps(pw3_device_controller())
            return answer
        self.devices.append(device)
        if device == FOLLOWER and not self.routes_followers:
            raise GatewayConnectionError("the signed connection does not reach a follower")
        answer.graphql.query_response.data = json.dumps(pw3_site_components()[device or LEADER])
        return answer


def pw3_powerwall(key: RsaKey) -> Powerwall:
    pw = Powerwall(FakeSession(), "192.0.2.10", key=key, gw_pwd="ABCDEFGHIJ", cache_seconds=0.0)  # type: ignore[arg-type]
    pw.client = TedapiClient(Pw3Gateway(signed=True))
    pw._follower_transport = Pw3Gateway(signed=False)
    pw._native = None
    return pw


async def test_a_two_powerwall_3_site_replays_with_its_follower(key: RsaKey) -> None:
    original = pw3_powerwall(key)
    async with original.record() as recording:
        await original.connect()
        expected = await original.get_pw3_vitals()
        snapshot = (await original.snapshot()).to_dict()
    assert expected is not None
    assert any(FOLLOWER.split("--")[1] in name for name in expected)  # the follower was read
    assert set(original.client.transport.devices) == {LEADER}  # type: ignore[attr-defined]
    assert set(original._follower_transport.devices) == {FOLLOWER}  # type: ignore[union-attr]
    assert {exchange.channel for exchange in recording.exchanges} == {"main", "follower"}

    replay = Powerwall.replay(Recording.from_dict(json.loads(json.dumps(recording.to_dict()))))
    assert await replay.get_pw3_vitals() == expected
    assert (await replay.snapshot()).to_dict() == snapshot


async def test_a_masked_two_powerwall_3_recording_still_reads_its_follower(key: RsaKey) -> None:
    original = pw3_powerwall(key)
    async with original.record() as recording:
        await original.connect()
        expected = await original.get_pw3_vitals()
    assert expected is not None
    masked = Recording.from_dict(json.loads(json.dumps(recording.masked_copy(LEADER).to_dict())))
    text = everything(masked)
    for din in (LEADER, FOLLOWER):
        assert din not in text and din.split("--")[1] not in text
    vitals = await Powerwall.replay(masked).get_pw3_vitals()
    # The same blocks under masked names (part numbers kept), so the
    # follower's request still found its recorded answer.
    assert vitals is not None and len(vitals) == len(expected)

    def shape(names: Any) -> List[str]:
        return sorted(name.rsplit("--", 1)[0] for name in names)

    assert shape(vitals) == shape(expected)
    follower_part = FOLLOWER.split("--")[0]
    assert sum(name.startswith(f"TEPINV--{follower_part}--**REDACTED") for name in vitals) == 2


# ── The file ────────────────────────────────────────────────────────


def test_from_dict_rejects_wrong_formats_and_shapes() -> None:
    good = Recording(mode="v1r", exchanges=[Exchange("din", "main", response="D")]).to_dict()
    assert Recording.from_dict(good).exchanges[0].response == "D"
    broken: List[Any] = []
    for format_number in (2, 0, "1", True, None):
        broken.append({**good, "format": format_number})
    broken += [
        [],
        "x",
        {**good, "exchanges": {}},
        {**good, "exchanges": ["x"]},
        {**good, "mode": 1},
        {**good, "masked": "no"},
    ]
    broken += [{**good, "library_version": None}]
    for shape in (
        {"kind": "other", "channel": "main", "response": "D"},
        {"kind": "din", "channel": "elsewhere", "response": "D"},
        {"kind": "din", "channel": "main"},
        {"kind": "din", "channel": "main", "error": {"type": "X"}},
        {"kind": "din", "channel": "main", "error": "x"},
        {"kind": "send", "channel": "main", "request": "x", "response": {}},
        {"kind": "send", "channel": "main", "request": {}, "response": {"unknown_field_name": 1}},
        {"kind": "send", "channel": "main", "request": {}, "response": "x"},
        {"kind": "send", "channel": "main", "request": {}, "device": 5, "response": {}},
        {"kind": "send", "channel": "main", "request": {"sender": 5}, "response": {}},
        {"kind": "native", "channel": "native", "response": {}},
        {"kind": "native", "channel": "native", "path": "/p", "response": [1]},
    ):
        broken.append({**good, "exchanges": [shape]})
    for bad in broken:
        with pytest.raises(ValueError, match=r"."):
            Recording.from_dict(bad)
    ok_native = {"kind": "native", "channel": "native", "path": "/p", "response": None}
    assert Recording.from_dict({**good, "exchanges": [ok_native]}).exchanges[0].response is None


def test_save_and_load(tmp_path: Path) -> None:
    recording = Recording(
        mode="v1r",
        exchanges=[
            Exchange("din", "main", response="DIN-é"),
            Exchange("send", "main", request=envelope_to_dict(request()), device="D", response=answer(1)),
            Exchange("native", "native", path="/p", error={"type": "TedapiError", "message": "x"}),
        ],
    )
    path = tmp_path / "recording.json"
    recording.save(path)
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == 1 and "DIN-é" in path.read_text(encoding="utf-8")
    assert Recording.load(path) == recording
    assert Recording.load(str(path)) == recording


async def test_save_and_load_async(tmp_path: Path) -> None:
    recording = Recording(mode="full", exchanges=[Exchange("din", "main", response="DIN")])
    path = tmp_path / "async.json"
    await recording.save_async(path)
    assert await Recording.load_async(path) == recording
    (tmp_path / "bad.json").write_text("{}")
    with pytest.raises(ValueError, match="format"):
        await Recording.load_async(tmp_path / "bad.json")


def test_the_library_version_is_recorded() -> None:
    from aiopytedapi import __version__

    assert Recording().library_version == __version__


async def test_recording_wraps_only_the_connections_that_exist(mock_http: FakeSession) -> None:
    pw = Powerwall(mock_http, gw_pwd="ABC")  # type: ignore[arg-type]
    assert pw._native is None and pw._follower_transport is None
    async with pw.record() as recording:
        assert pw._native is None and pw._native_wifi is None and pw._follower_transport is None
        assert recording.mode == "full"


async def test_the_native_wrapper_logs_in_through_the_wrapped_client() -> None:
    class Login(FakeNative):
        logged_in = False

        async def login(self) -> None:
            self.logged_in = True

    inner = Login()
    wrapped = RecordingNativeApi(inner, Recording())
    await wrapped.login()
    assert inner.logged_in and wrapped.host == inner.host


def test_text_that_only_looks_like_json_is_masked_as_text() -> None:
    envelope = pb.MessageEnvelope()
    envelope.graphql.query_response.data = "{not json 1707000-11-J--TG12000000002Z"
    recording = Recording(exchanges=[Exchange("send", "main", request={}, response=envelope_to_dict(envelope))])
    data = recording.masked_copy().exchanges[0].response["graphql"]["query_response"]["data"]
    assert data.startswith("{not json ") and "TG12000000002Z" not in data


def test_masking_zeroes_numbers_under_identifying_names_and_masks_device_ids() -> None:
    status = pb.MessageEnvelope()
    wifi = status.common.get_networking_status_response.wifi
    wifi.ipv4_config.address = 0xC0A80132
    wifi.ipv4_config.subnet_mask = 0xFFFFFF00
    programs = pb.MessageEnvelope()
    programs.teg.get_controllable_device_programs_response.active_programs.add().key.device_id = "SWITCH-SN-0042"
    asked = pb.MessageEnvelope()
    asked.teg.get_controllable_device_programs_request.device_ids.append("SWITCH-SN-0042")
    recording = Recording(
        mode="v1r",
        exchanges=[
            Exchange("send", "main", request=envelope_to_dict(pb.MessageEnvelope()), response=envelope_to_dict(status)),
            Exchange("send", "main", request=envelope_to_dict(asked), response=envelope_to_dict(programs)),
        ],
    )
    assert "SWITCH-SN-0042" in everything(recording) and str(0xC0A80132) in everything(recording)
    masked = recording.masked_copy()
    text = everything(masked)
    assert "SWITCH-SN-0042" not in text and str(0xC0A80132) not in text
    config = envelope_from_dict(masked.exchanges[0].response).common.get_networking_status_response.wifi.ipv4_config
    assert config.address == 0 and config.subnet_mask == 0xFFFFFF00  # only the identifying number
    # The request and the answer name the device by the same placeholder, so a replay still matches.
    sent = envelope_from_dict(masked.exchanges[1].request).teg.get_controllable_device_programs_request.device_ids[0]
    reply = envelope_from_dict(masked.exchanges[1].response).teg.get_controllable_device_programs_response
    assert sent == reply.active_programs[0].key.device_id != "SWITCH-SN-0042"

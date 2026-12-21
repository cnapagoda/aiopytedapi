"""TedapiClient's live-data queries, system info, backup events, island
mode and battery dispatch, against a fake transport. Request bytes are pinned
to what pypowerwall 0.25.0 sends for the same request."""

from __future__ import annotations

import hashlib
import json
import logging

import pytest

from aiopytedapi import (
    GatewayRejectedError,
    NotRoutableError,
    NotSupportedError,
    QueryError,
    SignedConnectionRequired,
    TedapiClient,
    UnexpectedResponseError,
)
from aiopytedapi._proto import tedapi_pb2 as pb
from aiopytedapi.models import MAX_PRIORITY, BackupEvents, ManualBackupEvent, validate_battery_dispatch
from aiopytedapi.queries import CAPTURES, QUERIES, QueryRole, get_query

from .conftest import DIN, FakeTransport, error_answer

COMMAND_PREFIX = "0802120220011a0a0a08544553545f44494e"

# sha256 of the request envelope (recipient TEST_DIN, V2024_06 captures
# plus extra signals). Full device controller includes the two cell temps
# and ISLAND_GridConnected (the grid status on firmware 27.2.0).
PYPOWERWALL_QUERY_DIGESTS = {
    QueryRole.DEVICE_CONTROLLER_BASIC: "9185bf26c387f0d1f9522fac4c217b541ed6c14850b3b87da33ba0b29c4c7062",
    QueryRole.DEVICE_CONTROLLER_FULL: "1df46230943d670c08a2277b828e783dda117e4bd0bc44af26ebc52da12217b3",
    QueryRole.COMPONENTS: "9fd8e1ff98a628eb16198a5283c0b63f463c32def828d610c76f97e71d1b2aa9",
}


def test_pw2_cell_temperature_signals_are_requested() -> None:
    variables = json.loads(get_query(QueryRole.DEVICE_CONTROLLER_FULL).variables)
    assert "POD_MinCellTemp" in variables["msaSignals"]
    assert "POD_MaxCellTemp" in variables["msaSignals"]


def answer_with(build) -> pb.MessageEnvelope:  # type: ignore[no-untyped-def]
    envelope = pb.MessageEnvelope()
    build(envelope)
    return envelope


def query_answer(data: str, *errors: tuple[int, str]) -> pb.MessageEnvelope:
    envelope = pb.MessageEnvelope()
    response = envelope.graphql.query_response
    response.status = 1
    response.data = data
    for code, message in errors:
        error = response.errors.add()
        error.code = code
        error.message = message
    return envelope


# ── Queries ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("role", list(QueryRole))
async def test_query_request_matches_pypowerwall(role: QueryRole) -> None:
    transport = FakeTransport(query_answer('{"ok": true}'))
    assert await TedapiClient(transport).query(role) == {"ok": True}
    assert hashlib.sha256(transport.sent[0].SerializeToString()).hexdigest() == PYPOWERWALL_QUERY_DIGESTS[role]
    assert transport.devices == [None]


@pytest.mark.parametrize(
    ("method", "role"),
    [
        ("get_status", QueryRole.DEVICE_CONTROLLER_BASIC),
        ("get_device_controller", QueryRole.DEVICE_CONTROLLER_FULL),
        ("get_components", QueryRole.COMPONENTS),
    ],
)
async def test_query_methods(method: str, role: QueryRole) -> None:
    transport = FakeTransport(query_answer('{"control": {}}'), signed=False)
    assert await getattr(TedapiClient(transport), method)() == {"control": {}}
    request = transport.sent[0].graphql.query_request
    assert request.query.text == get_query(role).text
    assert request.signature == get_query(role).signature
    assert request.variables.value == get_query(role).variables


async def test_follower_components_need_a_routing_transport() -> None:
    transport = FakeTransport(query_answer("{}"), routes_followers=True)
    assert await TedapiClient(transport).get_components("FOLLOWER_DIN") == {}
    assert transport.devices == ["FOLLOWER_DIN"]
    # The leader's own DIN is routed too; the signed connection can do that.
    transport = FakeTransport(query_answer("{}"))
    await TedapiClient(transport).get_components(DIN)
    assert transport.devices == [DIN]
    with pytest.raises(NotRoutableError):
        await TedapiClient(FakeTransport()).get_components("FOLLOWER_DIN")


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (query_answer("", (7, "signature invalid")), QueryError),
        (query_answer(""), UnexpectedResponseError),
        (query_answer("not json"), UnexpectedResponseError),
        (query_answer("[1, 2]"), UnexpectedResponseError),
        (answer_with(lambda e: e.common.get_networking_status_response.SetInParent()), UnexpectedResponseError),
        (error_answer(12), NotSupportedError),
    ],
)
async def test_query_failures(answer: pb.MessageEnvelope, error: type) -> None:
    with pytest.raises(error):
        await TedapiClient(FakeTransport(answer)).get_status()


async def test_query_error_details() -> None:
    with pytest.raises(QueryError) as info:
        await TedapiClient(FakeTransport(query_answer("", (7, "a"), (8, "b")))).get_status()
    assert info.value.errors == [(7, "a"), (8, "b")]
    assert "7: a; 8: b" in str(info.value)


async def test_query_data_with_errors_is_kept(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    answer = query_answer('{"a": 1}', (3, "unknown signal"), (5, "no such component"))
    assert await TedapiClient(FakeTransport(answer)).get_status() == {"a": 1}
    # The log says which parts failed, not only how many.
    assert "answered with 2 errors: 3 unknown signal; 5 no such component" in caplog.text


def test_extra_signals_are_appended() -> None:
    full = json.loads(QUERIES[QueryRole.DEVICE_CONTROLLER_FULL].variables)
    captured = json.loads(CAPTURES[QueryRole.DEVICE_CONTROLLER_FULL].variables)
    assert full["msaSignals"][: len(captured["msaSignals"])] == captured["msaSignals"]
    assert "SYNC_Uptime" in full["msaSignals"]
    assert full["msaComp"]["types"][-1] == "TEPOD"
    assert get_query("device_controller_basic") is QUERIES[QueryRole.DEVICE_CONTROLLER_BASIC]
    assert str(QueryRole.COMPONENTS) == "components"


def test_extra_helpers_edge_cases() -> None:
    from aiopytedapi.queries import Query, with_extra_component_types, with_extra_signals

    query = Query("text", b"sig", '{"a": ["x"], "f": 1}')
    assert with_extra_signals(query, {}) is query
    assert with_extra_component_types(query, {}) is query
    assert json.loads(with_extra_signals(query, {"a": ["x", "y"], "b": ["z"]}).variables) == {
        "a": ["x", "y"],
        "b": ["z"],
        "f": 1,
    }
    # A key that isn't a component filter is left alone.
    assert json.loads(with_extra_component_types(query, {"f": ["T"]}).variables)["f"] == 1


# ── System info ─────────────────────────────────────────────────────


def system_info_answer() -> pb.MessageEnvelope:
    def build(envelope: pb.MessageEnvelope) -> None:
        info = envelope.common.get_system_info_response
        info.gateway.part_number = "1232100-00-E"
        info.gateway.serial_number = "SERIAL"
        info.din = DIN
        info.version.text = "25.10.1 a1b2c3d4"
        info.version.githash = b"a1b2c3d4"
        info.device_type = 4
        info.system_update.update_status = 2
        info.installed_firmware_signature = b"\x01\x02"
        radio = info.wireless.device.add()
        radio.company.value = "Murata"
        radio.model.value = "1DX"
        radio.fcc_id.value = "VPYLB1DX"
        radio.ic.value = "772C-LB1DX"

    return answer_with(build)


async def test_system_info() -> None:
    transport = FakeTransport(system_info_answer(), signed=False)
    client = TedapiClient(transport)
    info = await client.get_system_info()
    # pypowerwall's firmware.request bytes: field 4 { field 2: "" }.
    assert transport.sent[0].SerializeToString().hex().endswith("22021200")
    assert info.version == "25.10.1 a1b2c3d4"
    assert info.githash == "a1b2c3d4"
    assert info.wireless[0].company == "Murata"
    assert "SERIAL" not in repr(info)
    details = info.to_dict()["system"]
    assert details["gateway"] == {"partNumber": "1232100-00-E", "serialNumber": "SERIAL"}
    assert details["systemUpdate"] == {"update_status": 2}
    assert details["installedFirmwareSignature"] == "0102"
    assert details["wireless"]["device"][0]["fcc_id"] == "VPYLB1DX"
    transport.answers.append(system_info_answer())
    assert await client.get_firmware_version() == "25.10.1 a1b2c3d4"


async def test_system_info_binary_githash() -> None:
    answer = system_info_answer()
    answer.common.get_system_info_response.version.githash = b"\xff\x00"
    assert (await TedapiClient(FakeTransport(answer)).get_system_info()).githash == "ff00"
    answer.common.get_system_info_response.version.githash = b"a\nb"
    assert (await TedapiClient(FakeTransport(answer)).get_system_info()).githash == "610a62"


# ── Config writes ───────────────────────────────────────────────────


async def test_update_config() -> None:
    from .test_client import config_answer, update_ack

    transport = FakeTransport(config_answer({"site_info": {"a": 1}}), update_ack())
    config = await TedapiClient(transport).update_config({"site_info.b": True})
    assert config == {"site_info": {"a": 1, "b": True}}
    with pytest.raises(ValueError, match="no config"):
        await TedapiClient(FakeTransport()).update_config({})
    with pytest.raises(SignedConnectionRequired):
        await TedapiClient(FakeTransport(signed=False)).update_config({"a": 1})


# ── Backup events ───────────────────────────────────────────────────


def backup_events_answer() -> pb.MessageEnvelope:
    def build(envelope: pb.MessageEnvelope) -> None:
        response = envelope.teg.get_backup_events_response
        info = response.manual_backup_event.scheduling_info
        info.start_time.seconds = 1000
        info.duration_seconds = 7200
        info.priority = MAX_PRIORITY
        event = response.backup_events.add()
        event.id = "storm-1"
        event.name = "Storm Watch"
        event.scheduling_info.start_time.seconds = 2000
        event.scheduling_info.duration_seconds = 3600
        event.scheduling_info.priority = 5

    return answer_with(build)


async def test_backup_events() -> None:
    transport = FakeTransport(backup_events_answer())
    events = await TedapiClient(transport).get_backup_events()
    assert transport.sent[0].SerializeToString().hex() == COMMAND_PREFIX + "2a038a0300"
    assert events.manual_backup == ManualBackupEvent(1000, 7200, MAX_PRIORITY)
    assert events.to_dict(now=1500) == {
        "manual_backup": {
            "start_time": 1000,
            "duration_seconds": 7200,
            "end_time": 8200,
            "active": True,
            "priority": MAX_PRIORITY,
        },
        "backup_events": [
            {"id": "storm-1", "name": "Storm Watch", "start_time": 2000, "duration_seconds": 3600, "priority": 5}
        ],
    }
    assert not events.manual_backup.active(now=9000)
    assert events.manual_backup.active() is False  # long expired


async def test_no_backup_events() -> None:
    answer = answer_with(lambda e: e.teg.get_backup_events_response.SetInParent())
    events = await TedapiClient(FakeTransport(answer)).get_backup_events()
    assert events == BackupEvents(None)
    assert events.to_dict() == {"manual_backup": None, "backup_events": []}
    with pytest.raises(SignedConnectionRequired):
        await TedapiClient(FakeTransport(signed=False)).get_backup_events()


async def test_schedule_max_backup(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    cancel_ack = answer_with(lambda e: e.teg.cancel_manual_backup_event_response.SetInParent())
    schedule_ack = answer_with(lambda e: e.teg.schedule_manual_backup_event_response.SetInParent())
    transport = FakeTransport(cancel_ack, schedule_ack)
    await TedapiClient(transport).schedule_max_backup(30)
    cancel, schedule = transport.sent
    assert cancel.teg.WhichOneof("message") == "cancel_manual_backup_event_request"
    info = schedule.teg.schedule_manual_backup_event_request.scheduling_info
    assert info.duration_seconds == 60  # at least a minute
    assert info.priority == MAX_PRIORITY
    assert info.start_time.seconds > 1_700_000_000
    assert "Scheduled max backup for 60 s" in caplog.text


async def test_schedule_max_backup_after_failed_cancel() -> None:
    schedule_ack = answer_with(lambda e: e.teg.schedule_manual_backup_event_response.SetInParent())
    transport = FakeTransport(error_answer(5, "nothing to cancel"), schedule_ack)
    await TedapiClient(transport).schedule_max_backup()
    assert transport.sent[1].teg.schedule_manual_backup_event_request.scheduling_info.duration_seconds == 7200


async def test_schedule_max_backup_rejected() -> None:
    cancel_ack = answer_with(lambda e: e.teg.cancel_manual_backup_event_response.SetInParent())
    with pytest.raises(GatewayRejectedError):
        await TedapiClient(FakeTransport(cancel_ack, error_answer(5))).schedule_max_backup()
    with pytest.raises(UnexpectedResponseError):
        await TedapiClient(FakeTransport(cancel_ack, cancel_ack)).schedule_max_backup()
    for bad in (True, 1.5, "60"):
        with pytest.raises(ValueError, match="integer"):
            await TedapiClient(FakeTransport()).schedule_max_backup(bad)  # type: ignore[arg-type]
    with pytest.raises(SignedConnectionRequired):
        await TedapiClient(FakeTransport(signed=False)).schedule_max_backup()


async def test_cancel_max_backup() -> None:
    cancel_ack = answer_with(lambda e: e.teg.cancel_manual_backup_event_response.SetInParent())
    transport = FakeTransport(cancel_ack)
    await TedapiClient(transport).cancel_max_backup()
    assert transport.sent[0].teg.WhichOneof("message") == "cancel_manual_backup_event_request"
    with pytest.raises(UnexpectedResponseError):
        await TedapiClient(FakeTransport(backup_events_answer())).cancel_max_backup()


# ── Island mode ─────────────────────────────────────────────────────


def island_answer(result: int | None) -> pb.MessageEnvelope:
    envelope = pb.MessageEnvelope()
    if result is None:
        envelope.teg.SetInParent()
    else:
        envelope.teg.setIslandModeResponse.result = result
    return envelope


async def test_go_off_grid_matches_pypowerwall() -> None:
    transport = FakeTransport(island_answer(1))
    result = await TedapiClient(transport).go_off_grid()
    assert transport.sent[0].SerializeToString() == (
        b"\x08\x02\x12\x02\x20\x01\x1a\x0a\x0a\x08TEST_DIN\x2a\x06\x1a\x04\x08\x06\x10\x01"
    )
    assert result.ok
    assert result.to_dict() == {"mode": 6, "force": True, "result": 1}


async def test_reconnect_grid_matches_pypowerwall(caplog: pytest.LogCaptureFixture) -> None:
    transport = FakeTransport(island_answer(0))
    result = await TedapiClient(transport).reconnect_grid()
    assert transport.sent[0].SerializeToString().endswith(b"\x2a\x04\x1a\x02\x08\x01")
    assert result.to_dict() == {"mode": 1, "force": False, "result": 0}
    assert not result.ok
    assert "answered result 0" in caplog.text


async def test_island_mode_without_result() -> None:
    result = await TedapiClient(FakeTransport(island_answer(None))).go_off_grid()
    assert result.result is None
    with pytest.raises(NotSupportedError):
        await TedapiClient(FakeTransport(error_answer(12))).go_off_grid()
    with pytest.raises(SignedConnectionRequired):
        await TedapiClient(FakeTransport(signed=False)).reconnect_grid()


async def test_request_black_start(caplog: pytest.LogCaptureFixture) -> None:
    answer = pb.MessageEnvelope()
    answer.teg.triggerIslandingBlackStartResponse.SetInParent()
    transport = FakeTransport(answer)
    with caplog.at_level(logging.WARNING):
        await TedapiClient(transport).request_black_start()
    # TEG field 5, an empty message.
    assert transport.sent[0].SerializeToString().hex() == COMMAND_PREFIX + "2a022a00"
    assert "Black start requested" in caplog.text
    # An answer of another shape is not a failure; an error answer is.
    await TedapiClient(FakeTransport(island_answer(None))).request_black_start()
    with pytest.raises(NotSupportedError):
        await TedapiClient(FakeTransport(error_answer(12))).request_black_start()
    with pytest.raises(SignedConnectionRequired):
        await TedapiClient(FakeTransport(signed=False)).request_black_start()


# ── Battery dispatch ────────────────────────────────────────────────

DISPATCH_ACK = bytes.fromhex("2a03b20200")


def dispatch_ack() -> pb.MessageEnvelope:
    envelope = pb.MessageEnvelope()
    envelope.ParseFromString(DISPATCH_ACK)
    return envelope


@pytest.mark.parametrize(
    ("watts", "tail"),
    [(-500, "2a10aa020d120b090000000000407fc0101e"), (5000, "2a10aa020d120b09000000000088b340101e")],
)
async def test_dispatch_matches_pypowerwall(watts: int, tail: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    transport = FakeTransport(dispatch_ack())
    await TedapiClient(transport).dispatch_battery_power(watts, 30)
    assert transport.sent[0].SerializeToString().hex() == COMMAND_PREFIX + tail
    assert ("charge" if watts < 0 else "discharge") in caplog.text


async def test_dispatch_hold_and_resume(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    transport = FakeTransport(dispatch_ack(), dispatch_ack())
    client = TedapiClient(transport)
    await client.dispatch_battery_power(0, 10)
    assert "hold 0 W" in caplog.text
    await client.resume_battery_operation()
    assert transport.sent[1].SerializeToString().hex() == "0802120220011a0a0a08544553545f44494e2a05aa02020a00"


@pytest.mark.parametrize(
    "answer",
    [bytes.fromhex("2a022200"), bytes.fromhex("22170a150a13080c120f6e6f7420696d706c656d656e746564")],
)
async def test_dispatch_not_acknowledged(answer: bytes) -> None:
    envelope = pb.MessageEnvelope()
    envelope.ParseFromString(answer)
    with pytest.raises((UnexpectedResponseError, NotSupportedError)):
        await TedapiClient(FakeTransport(envelope)).dispatch_battery_power(100, 10)
    with pytest.raises((UnexpectedResponseError, NotSupportedError)):
        await TedapiClient(FakeTransport(envelope)).resume_battery_operation()


async def test_dispatch_needs_signed_connection() -> None:
    with pytest.raises(SignedConnectionRequired):
        await TedapiClient(FakeTransport(signed=False)).dispatch_battery_power(100, 10)
    with pytest.raises(SignedConnectionRequired):
        await TedapiClient(FakeTransport(signed=False)).resume_battery_operation()


@pytest.mark.parametrize(
    ("watts", "seconds"),
    [
        (True, 10),
        ("100", 10),
        (float("nan"), 10),
        (float("inf"), 10),
        (10**400, 10),
        (100, 0),
        (100, 86401),
        (100, 1.0),
    ],
)
def test_dispatch_validation(watts: object, seconds: object) -> None:
    with pytest.raises(ValueError, match="must be"):
        validate_battery_dispatch(watts, seconds)  # type: ignore[arg-type]

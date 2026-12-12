"""TedapiClient against a fake transport: the request envelopes it builds
(pinned to the bytes pypowerwall sends, where pypowerwall pins them) and how
it reads the answers."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from aiopytedapi import (
    ConfigChange,
    ConfigValueChange,
    GatewayRejectedError,
    NotSupportedError,
    ProgramBoundary,
    RsaKey,
    SignedConnectionRequired,
    TedapiClient,
    UnexpectedResponseError,
)
from aiopytedapi._proto import tedapi_pb2 as pb

from .conftest import DIN, FakeTransport, error_answer

# The envelope prefix of a signed command to TEST_DIN: deliveryChannel
# HERMES_COMMAND, sender authorizedClient 1, recipient din TEST_DIN.
COMMAND_PREFIX = "0802120220011a0a0a08544553545f44494e"
# A read request: deliveryChannel LOCAL_HTTPS, sender local INSTALLER.
READ_PREFIX = "0801120218011a0a0a08544553545f44494e"


def answer_with(build) -> pb.MessageEnvelope:  # type: ignore[no-untyped-def]
    envelope = pb.MessageEnvelope()
    build(envelope)
    return envelope


def config_answer(config: dict, config_hash: bytes = b"HASH1") -> pb.MessageEnvelope:
    def build(envelope: pb.MessageEnvelope) -> None:
        envelope.filestore.readFileResponse.file.name = "config.json"
        envelope.filestore.readFileResponse.file.blob = json.dumps(config).encode()
        envelope.filestore.readFileResponse.hash = config_hash

    return answer_with(build)


def update_ack() -> pb.MessageEnvelope:
    return answer_with(lambda e: e.filestore.updateFileResponse.SetInParent())


# ── Connection ──────────────────────────────────────────────────────


async def test_connect_fetches_din_once() -> None:
    transport = FakeTransport(answer_with(lambda e: e.common.get_networking_status_response.SetInParent()))
    client = TedapiClient(transport)
    assert client.din is None
    await client.get_network_status()
    assert client.din == DIN
    assert transport.din_requests == 1


async def test_requests_starting_together_fetch_the_din_once() -> None:
    class SlowDin(FakeTransport):
        async def get_din(self) -> str:
            self.din_requests += 1
            await asyncio.sleep(0)
            return DIN

    answers = [answer_with(lambda e: e.common.get_networking_status_response.SetInParent()) for _ in range(3)]
    transport = SlowDin(*answers)
    client = TedapiClient(transport)
    await asyncio.gather(*(client.get_network_status() for _ in range(3)))
    assert transport.din_requests == 1
    # connect() itself asks again: it refreshes the DIN.
    assert await client.connect() == DIN
    assert transport.din_requests == 2


async def test_given_din_skips_lookup() -> None:
    transport = FakeTransport(answer_with(lambda e: e.common.get_networking_status_response.SetInParent()))
    client = TedapiClient(transport, din=DIN)
    await client.get_network_status()
    assert transport.din_requests == 0


def test_factories(session, key: RsaKey) -> None:  # type: ignore[no-untyped-def]
    signed = TedapiClient.signed(session, "192.0.2.10", key, password="ABCDE", din=DIN)
    assert signed.signed_connection and signed.din == DIN
    assert signed.current_key == key.public_key_der
    wifi = TedapiClient.wifi(session, "PASSWORD")
    assert not wifi.signed_connection and wifi.current_key is None
    assert wifi.transport.host == "192.168.91.1"


# ── Network status ──────────────────────────────────────────────────


async def test_network_status_request_and_answer() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        response = envelope.common.get_networking_status_response
        response.wifi_config.ssid = "HomeNet"
        response.wifi_config.security_type = pb.WIFI_NETWORK_SECURITY_TYPE_WPA2_PERSONAL
        response.wifi.enabled = True
        response.wifi.active_route = True
        response.wifi.mac_address = bytes.fromhex("a1b2c3d4e5f6")
        response.wifi.connectivity_status.connected_internet = True
        response.wifi.connectivity_status.rssi.signal_strength_percent.value = 58
        response.wifi.device_state = pb.NETWORK_DEVICE_STATE_READY
        response.eth.enabled = True
        response.eth.ipv4_config.address = 0xC0A80102
        response.eth.ipv4_config.dns.extend([0x08080808, 0])

    transport = FakeTransport(answer_with(build), signed=False)
    status = await TedapiClient(transport).get_network_status()

    assert transport.sent[0].SerializeToString().hex() == READ_PREFIX + "2203b20100"
    assert status.interfaces == ["wifi", "eth"]
    assert status.active == "wifi"
    assert status.wifi is not None and status.wifi.signal_strength_percent == 58
    assert status.wifi.device_state == "NETWORK_DEVICE_STATE_READY"
    assert status.eth is not None and status.eth.ipv4 is not None
    assert status.eth.ipv4.address == "192.168.1.2"
    assert status.eth.ipv4.dns == ("8.8.8.8",)
    assert status.wifi_security_type == "WIFI_NETWORK_SECURITY_TYPE_WPA2_PERSONAL"


async def test_network_status_not_supported() -> None:
    transport = FakeTransport(error_answer(12, "not implemented"))
    with pytest.raises(NotSupportedError) as err:
        await TedapiClient(transport).get_network_status()
    assert err.value.code == 12


async def test_other_error_code() -> None:
    transport = FakeTransport(error_answer(3, "denied"))
    with pytest.raises(GatewayRejectedError) as err:
        await TedapiClient(transport).get_network_status()
    assert not isinstance(err.value, NotSupportedError)
    assert err.value.message == "denied"
    assert "denied" in str(err.value)


async def test_unexpected_answer() -> None:
    transport = FakeTransport(answer_with(lambda e: e.teg.dispatch_battery_power_response.SetInParent()))
    with pytest.raises(UnexpectedResponseError):
        await TedapiClient(transport).get_network_status()


# ── Configuration and site limits ───────────────────────────────────


async def test_config_read_signed_uses_command_envelope() -> None:
    transport = FakeTransport(config_answer({"site_info": {}}))
    assert await TedapiClient(transport).get_config() == {"site_info": {}}
    request = transport.sent[0]
    assert request.SerializeToString().hex().startswith(COMMAND_PREFIX)
    assert request.filestore.readFileRequest.domain == pb.FILE_STORE_API_DOMAIN_CONFIG_JSON
    assert request.filestore.readFileRequest.name == "config.json"


async def test_config_read_wifi_matches_legacy_config_send() -> None:
    # Over Gateway Wi-Fi the request must be wire-identical to the legacy
    # config.send fetch pypowerwall sends (num 1, file "config.json").
    transport = FakeTransport(config_answer({"a": 1}), signed=False)
    await TedapiClient(transport).get_config()
    assert transport.sent[0].SerializeToString().hex() == (READ_PREFIX + "7a110a0f0801120b636f6e6669672e6a736f6e")


@pytest.mark.parametrize("blob", [b"\xff", b"not json", b"[1, 2]"])
async def test_config_undecodable(blob: bytes) -> None:
    answer = config_answer({})
    answer.filestore.readFileResponse.file.blob = blob
    with pytest.raises(UnexpectedResponseError):
        await TedapiClient(FakeTransport(answer)).get_config()


async def test_site_limits_read() -> None:
    config = {"site_info": {"max_site_meter_power_ac": 1000000000, "min_site_meter_power_ac": -5}}
    limits = await TedapiClient(FakeTransport(config_answer(config), signed=False)).get_site_limits()
    assert limits.import_limit_kw is None
    assert limits.export_limit_kw == 5


async def test_set_export_limit_writes_with_hash(caplog: pytest.LogCaptureFixture) -> None:
    config = {"site_info": {"max_site_meter_power_ac": 1000000000, "other": 1}, "vin": "X"}
    transport = FakeTransport(config_answer(config, b"H"), update_ack())
    with caplog.at_level(logging.INFO):
        limits = await TedapiClient(transport).set_export_limit(5)
    assert limits.export_limit_kw == 5 and limits.import_limit_kw is None
    write = transport.sent[1]
    assert write.SerializeToString().hex().startswith(COMMAND_PREFIX)
    request = write.filestore.updateFileRequest
    assert request.hash == b"H"
    assert request.domain == pb.FILE_STORE_API_DOMAIN_CONFIG_JSON
    written = json.loads(request.file.blob)
    assert written == {
        "site_info": {"max_site_meter_power_ac": 1000000000, "other": 1, "min_site_meter_power_ac": -5},
        "vin": "X",
    }
    assert "export limit to 5 kW" in caplog.text
    # routine commands are information, not warnings
    assert {record.levelno for record in caplog.records if record.name.startswith("aiopytedapi")} == {logging.INFO}


async def test_set_import_limit_none_and_missing_site_info() -> None:
    transport = FakeTransport(config_answer({"site_info": "bad"}), update_ack())
    limits = await TedapiClient(transport).set_import_limit(None)
    assert limits.import_limit_kw is None
    written = json.loads(transport.sent[1].filestore.updateFileRequest.file.blob)
    assert written["site_info"] == {"max_site_meter_power_ac": 1000000000}


async def test_set_import_limit_value() -> None:
    transport = FakeTransport(config_answer({}), update_ack())
    limits = await TedapiClient(transport).set_import_limit(7.5)
    assert limits.import_limit_kw == 7.5


async def test_limit_write_needs_signed_connection(caplog: pytest.LogCaptureFixture) -> None:
    transport = FakeTransport(signed=False)
    client = TedapiClient(transport)
    with caplog.at_level(logging.WARNING), pytest.raises(SignedConnectionRequired):
        await client.set_export_limit(5)
    with pytest.raises(SignedConnectionRequired):
        await client.set_import_limit(5)
    assert transport.sent == []
    assert "Setting" not in caplog.text  # nothing is announced that isn't sent


async def test_invalid_limit_before_any_io() -> None:
    transport = FakeTransport()
    with pytest.raises(ValueError, match="kilowatts"):
        await TedapiClient(transport).set_import_limit(-1)
    assert transport.sent == []


async def test_limit_write_not_acknowledged() -> None:
    transport = FakeTransport(config_answer({}), config_answer({}))
    with pytest.raises(UnexpectedResponseError):
        await TedapiClient(transport).set_export_limit(5)


async def test_limit_write_rejected() -> None:
    transport = FakeTransport(config_answer({}), error_answer(5, "hash mismatch"))
    with pytest.raises(GatewayRejectedError, match="hash mismatch"):
        await TedapiClient(transport).set_export_limit(5)


# ── Battery calibration delay ───────────────────────────────────────


async def test_calibration_status_pinned_bytes() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        reply = envelope.teg.get_delay_battery_calibration_status_response
        reply.calibration_delays_left = 2
        reply.calibration_delay_remaining_seconds = 3600
        reply.max_calibration_delays = 3

    transport = FakeTransport(answer_with(build))
    status = await TedapiClient(transport).get_battery_calibration_delay_status()
    # Same bytes as pypowerwall's pinned test (test_v1r_calibration_delay.py).
    assert transport.sent[0].SerializeToString().hex() == COMMAND_PREFIX + "2a03ea0400"
    assert status.to_dict() == {
        "calibration_delays_left": 2,
        "calibration_delay_remaining_seconds": 3600,
        "max_calibration_delays": 3,
    }


async def test_calibration_status_not_implemented() -> None:
    # A Powerwall 3 on firmware 26.34.3 answers this (pypowerwall's capture).
    answer = pb.MessageEnvelope()
    answer.ParseFromString(bytes.fromhex("22170a150a13080c120f6e6f7420696d706c656d656e746564"))
    with pytest.raises(NotSupportedError):
        await TedapiClient(FakeTransport(answer)).get_battery_calibration_delay_status()


async def test_delay_calibration_pinned_bytes(caplog: pytest.LogCaptureFixture) -> None:
    answer = pb.MessageEnvelope()
    answer.ParseFromString(bytes.fromhex("2a03e20400"))  # delay_battery_calibration_response
    transport = FakeTransport(answer)
    with caplog.at_level(logging.INFO):
        await TedapiClient(transport).delay_battery_calibration(24)
    assert transport.sent[0].SerializeToString().hex() == COMMAND_PREFIX + "2a05da04020818"
    assert "24 h" in caplog.text


@pytest.mark.parametrize("hours", [0, -1, 2**32, 1.5, True, "24"])
async def test_delay_calibration_invalid(hours: object) -> None:
    transport = FakeTransport()
    with pytest.raises(ValueError, match="positive integer"):
        await TedapiClient(transport).delay_battery_calibration(hours)  # type: ignore[arg-type]
    assert transport.sent == []


async def test_calibration_needs_signed_connection() -> None:
    client = TedapiClient(FakeTransport(signed=False))
    with pytest.raises(SignedConnectionRequired):
        await client.get_battery_calibration_delay_status()
    with pytest.raises(SignedConnectionRequired):
        await client.delay_battery_calibration(24)


async def test_delay_calibration_wrong_answer() -> None:
    transport = FakeTransport(answer_with(lambda e: e.teg.dispatch_battery_power_response.SetInParent()))
    with pytest.raises(UnexpectedResponseError):
        await TedapiClient(transport).delay_battery_calibration(24)


# ── Registered keys ─────────────────────────────────────────────────


def clients_answer(*keys: bytes) -> pb.MessageEnvelope:
    def build(envelope: pb.MessageEnvelope) -> None:
        response = envelope.authorization.list_authorized_clients_response
        for index, key in enumerate(keys):
            record = response.clients.add()
            record.public_key = key
            record.type = pb.AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP
            record.key_type = pb.AUTHORIZED_KEY_TYPE_RSA
            record.state = pb.AUTHORIZED_STATE_VERIFIED
            record.description = f"client {index}"
        response.enable_line_switch_off = True

    return answer_with(build)


async def test_list_clients(key: RsaKey) -> None:
    transport = FakeTransport(clients_answer(key.public_key_der, b"\x01\x02"), signed=False)
    clients = await TedapiClient(transport).get_authorized_clients()
    assert transport.sent[0].SerializeToString().hex() == READ_PREFIX + "62022a00"
    assert [c.state for c in clients.clients] == ["VERIFIED", "VERIFIED"]
    assert clients.clients[0].fingerprint == key.fingerprint
    assert clients.enable_line_switch_off


async def test_add_client(key: RsaKey, caplog: pytest.LogCaptureFixture) -> None:
    other = RsaKey.generate(2048)

    def build(envelope: pb.MessageEnvelope) -> None:
        record = envelope.authorization.add_authorized_client_response.client
        record.public_key = other.public_key_der
        record.state = pb.AUTHORIZED_STATE_PENDING_VERIFICATION
        record.verification = pb.AUTHORIZED_VERIFICATION_TYPE_HERMES_COMMAND

    transport = FakeTransport(answer_with(build), public_key_der=key.public_key_der)
    with caplog.at_level(logging.WARNING):
        client = await TedapiClient(transport).add_authorized_client(other.private_pem(), "test")
    request = transport.sent[0]
    assert request.SerializeToString().hex().startswith(COMMAND_PREFIX)
    add = request.authorization.add_authorized_client_request
    assert add.public_key == other.public_key_der
    assert add.description == "test"
    assert add.type == pb.AUTHORIZED_CLIENT_TYPE_CUSTOMER_MOBILE_APP
    assert add.key_type == pb.AUTHORIZED_KEY_TYPE_RSA
    assert client.state == "PENDING_VERIFICATION"
    assert client.verification == "HERMES_COMMAND"
    assert other.fingerprint[:16] in caplog.text


async def test_add_client_bad_key_before_io() -> None:
    transport = FakeTransport()
    with pytest.raises(ValueError, match="could not be read"):
        await TedapiClient(transport).add_authorized_client(b"\x00\x01")
    assert transport.sent == []


async def test_key_commands_need_signed_connection(key: RsaKey) -> None:
    client = TedapiClient(FakeTransport(signed=False))
    with pytest.raises(SignedConnectionRequired):
        await client.add_authorized_client(key)
    with pytest.raises(SignedConnectionRequired):
        await client.remove_authorized_client(key)


async def test_remove_client_by_key(key: RsaKey) -> None:
    other = RsaKey.generate(2048)
    ack = answer_with(lambda e: e.authorization.remove_authorized_client_response.SetInParent())
    transport = FakeTransport(ack, public_key_der=key.public_key_der)
    await TedapiClient(transport).remove_authorized_client(other)
    assert transport.sent[0].authorization.remove_authorized_client_request.public_key == other.public_key_der


async def test_remove_client_by_fingerprint_prefix(key: RsaKey) -> None:
    other = RsaKey.generate(2048)
    ack = answer_with(lambda e: e.authorization.remove_authorized_client_response.SetInParent())
    transport = FakeTransport(
        clients_answer(key.public_key_der, other.public_key_der), ack, public_key_der=key.public_key_der
    )
    await TedapiClient(transport).remove_authorized_client(other.fingerprint[:12].upper())
    assert transport.sent[1].authorization.remove_authorized_client_request.public_key == other.public_key_der


async def test_remove_client_prefix_must_match_one(key: RsaKey) -> None:
    transport = FakeTransport(clients_answer(key.public_key_der), public_key_der=key.public_key_der)
    with pytest.raises(ValueError, match="matches 0 clients"):
        await TedapiClient(transport).remove_authorized_client("00000000")


async def test_remove_current_key_refused(key: RsaKey) -> None:
    transport = FakeTransport(public_key_der=key.public_key_der)
    with pytest.raises(ValueError, match="signs with"):
        await TedapiClient(transport).remove_authorized_client(key)
    assert transport.sent == []


async def test_remove_current_key_allowed(key: RsaKey) -> None:
    ack = answer_with(lambda e: e.authorization.remove_authorized_client_response.SetInParent())
    transport = FakeTransport(ack, public_key_der=key.public_key_der)
    await TedapiClient(transport).remove_authorized_client(key, allow_current_key=True)
    assert len(transport.sent) == 1


async def test_remove_client_pinned_bytes(key: RsaKey) -> None:
    ack = answer_with(lambda e: e.authorization.remove_authorized_client_response.SetInParent())
    transport = FakeTransport(ack, public_key_der=key.public_key_der)
    await TedapiClient(transport).remove_authorized_client(b"\x01\x02")
    # Same bytes as pypowerwall's remove_authorized_client builds.
    assert transport.sent[0].SerializeToString().hex() == COMMAND_PREFIX + "62061a040a020102"


# ── Config preview and apply (before / after) ───────────────────────

CONFIG = {"site_info": {"backup_reserve_percent": 20, "ratio": 9.75, "flag": True}, "vin": "X"}


def reads(transport: FakeTransport) -> list[pb.MessageEnvelope]:
    return [e for e in transport.sent if e.filestore.WhichOneof("message") == "readFileRequest"]


def writes(transport: FakeTransport) -> list[pb.MessageEnvelope]:
    return [e for e in transport.sent if e.filestore.WhichOneof("message") == "updateFileRequest"]


async def test_preview_config_reads_once_and_writes_nothing() -> None:
    transport = FakeTransport(config_answer(CONFIG))
    change = await TedapiClient(transport).preview_config_update(
        {"site_info.backup_reserve_percent": 30, "site_info.new": 1, "other.deep.x": 2, "site_info.flag": True}
    )
    assert len(transport.sent) == 1 and len(reads(transport)) == 1
    assert (change.written, change.verified, change.confirmed, change.unconfirmed) == (False, False, None, ())
    assert [(v.path, v.before, v.requested, v.after) for v in change.values] == [
        ("site_info.backup_reserve_percent", 20, 30, None),
        ("site_info.new", None, 1, None),
        ("other.deep.x", None, 2, None),
        ("site_info.flag", True, True, None),
    ]
    assert [v.path for v in change.changed] == [
        "site_info.backup_reserve_percent",
        "site_info.new",
        "other.deep.x",
    ]


async def test_preview_config_works_on_the_wifi_connection() -> None:
    transport = FakeTransport(config_answer(CONFIG), signed=False)
    change = await TedapiClient(transport).preview_config_update({"vin": "Y"})
    assert change.values[0].before == "X"
    assert len(transport.sent) == 1


async def test_config_update_needs_values() -> None:
    transport = FakeTransport()
    client = TedapiClient(transport)
    with pytest.raises(ValueError, match="no config values"):
        await client.preview_config_update({})
    with pytest.raises(ValueError, match="no config values"):
        await client.apply_config_update({})
    assert transport.sent == []


async def test_apply_config_needs_signed_connection_before_any_request() -> None:
    transport = FakeTransport(signed=False)
    with pytest.raises(SignedConnectionRequired):
        await TedapiClient(transport).apply_config_update({"vin": "Y"})
    assert transport.sent == []


async def test_apply_config_nothing_to_change_sends_no_write() -> None:
    transport = FakeTransport(config_answer(CONFIG))
    change = await TedapiClient(transport).apply_config_update(
        {"site_info.backup_reserve_percent": 20, "site_info.ratio": 9.750000001, "site_info.nothing": False}
    )
    assert (change.written, change.verified, change.confirmed, change.changed) == (False, False, None, ())
    assert len(transport.sent) == 1 and writes(transport) == []


async def test_apply_config_skip_unchanged_false_writes_anyway() -> None:
    transport = FakeTransport(config_answer(CONFIG), update_ack(), config_answer(CONFIG))
    change = await TedapiClient(transport).apply_config_update(
        {"site_info.backup_reserve_percent": 20}, skip_unchanged=False
    )
    assert change.written and change.confirmed is True and change.changed == ()
    assert len(writes(transport)) == 1


async def test_apply_config_writes_with_the_hash_of_one_read_and_verifies(
    caplog: pytest.LogCaptureFixture,
) -> None:
    after = {"site_info": {"backup_reserve_percent": 30, "ratio": 9.75, "flag": True, "made": {"x": 1}}, "vin": "X"}
    transport = FakeTransport(config_answer(CONFIG, b"H7"), update_ack(), config_answer(after, b"H8"))
    updates = {"site_info.backup_reserve_percent": 30, "site_info.made.x": 1}
    with caplog.at_level(logging.INFO):
        change = await TedapiClient(transport).apply_config_update(updates)
    kinds = [e.filestore.WhichOneof("message") for e in transport.sent]
    assert kinds == ["readFileRequest", "updateFileRequest", "readFileRequest"]
    assert transport.sent[1].filestore.updateFileRequest.hash == b"H7"
    written = json.loads(transport.sent[1].filestore.updateFileRequest.file.blob)
    assert written["site_info"]["made"] == {"x": 1} and written["site_info"]["backup_reserve_percent"] == 30
    assert (change.written, change.verified, change.confirmed, change.unconfirmed) == (True, True, True, ())
    assert [(v.before, v.requested, v.after) for v in change.values] == [(20, 30, 30), (None, 1, 1)]
    assert "site_info.backup_reserve_percent, site_info.made.x" in caplog.text
    assert "30" not in caplog.text.replace("site_info.backup_reserve_percent", "")


async def test_apply_config_reports_what_the_gateway_did_not_keep() -> None:
    kept = {"site_info": {"backup_reserve_percent": 20, "other": 5}}
    transport = FakeTransport(config_answer(CONFIG), update_ack(), config_answer(kept))
    change = await TedapiClient(transport).apply_config_update(
        {"site_info.backup_reserve_percent": 30, "site_info.other": 5}
    )
    assert change.confirmed is False
    assert change.unconfirmed == ("site_info.backup_reserve_percent",)


async def test_apply_config_without_verify_does_not_read_back() -> None:
    transport = FakeTransport(config_answer(CONFIG), update_ack())
    change = await TedapiClient(transport).apply_config_update({"vin": "Y"}, verify=False)
    assert (change.written, change.verified, change.confirmed, change.unconfirmed) == (True, False, None, ())
    assert change.values[0].after is None
    assert len(transport.sent) == 2


async def test_apply_config_false_flag_dropped_by_the_gateway_is_confirmed() -> None:
    transport = FakeTransport(config_answer(CONFIG), update_ack(), config_answer({"site_info": {}, "vin": "X"}))
    change = await TedapiClient(transport).apply_config_update({"site_info.flag": False})
    assert change.changed[0].before is True
    assert change.confirmed is True


async def test_apply_config_write_failure_propagates() -> None:
    transport = FakeTransport(config_answer(CONFIG), error_answer(5, "hash mismatch"))
    with pytest.raises(GatewayRejectedError):
        await TedapiClient(transport).apply_config_update({"vin": "Y"})
    assert len(transport.sent) == 2


async def test_apply_config_keeps_the_result_when_the_read_back_fails(caplog: pytest.LogCaptureFixture) -> None:
    transport = FakeTransport(config_answer(CONFIG), update_ack(), error_answer(5, "try later"))
    with caplog.at_level(logging.WARNING):
        change = await TedapiClient(transport).apply_config_update({"vin": "Y"})
    # The write was acknowledged: that must not be lost to the failed read.
    assert (change.written, change.verified, change.confirmed) == (True, False, None)
    assert change.values[0].after is None and len(transport.sent) == 3
    assert "could not be read back: GatewayRejectedError" in caplog.text
    assert "try later" not in caplog.text


async def test_apply_config_before_values_are_not_changed_by_the_write() -> None:
    config = {"site_info": {"limits": {"a": 1}}}
    transport = FakeTransport(config_answer(config), update_ack())
    change = await TedapiClient(transport).apply_config_update(
        {"site_info.limits.c": 3, "site_info.limits": {"a": 1, "b": 2}}, verify=False
    )
    assert change.values[1].before == {"a": 1}  # not the object the first update changed


async def test_config_value_comparison() -> None:
    transport = FakeTransport(config_answer(CONFIG))
    change = await TedapiClient(transport).preview_config_update(
        {
            "site_info.ratio": 9.750000001,  # within tolerance
            "site_info.flag": 1,  # a bool never equals a number
            "site_info.backup_reserve_percent": True,
            "site_info.missing": None,
            "site_info.backup_reserve_percent.sub": 1,  # parent is a number
            "vin": "X",
        }
    )
    assert [v.changed for v in change.values] == [False, True, True, False, True, False]
    assert change.values[4].before is None


def test_config_change_to_dict() -> None:
    value = ConfigValueChange("a.b", 1, 2, 3)
    assert value.to_dict() == {"path": "a.b", "before": 1, "requested": 2, "after": 3, "changed": True}
    change = ConfigChange((value, ConfigValueChange("c", None, False, None)), written=True, verified=True)
    assert change.to_dict() == {
        "values": [
            value.to_dict(),
            {"path": "c", "before": None, "requested": False, "after": None, "changed": False},
        ],
        "written": True,
        "verified": True,
        "changed": ["a.b"],
        "unconfirmed": ["a.b"],
        "confirmed": False,
    }


# ── Controllable device programs ────────────────────────────────────


def _program(reply, device_id, priority, contactor, **boundaries):  # type: ignore[no-untyped-def]
    program = reply.active_programs.add() if priority is not None else reply.inactive_programs.add()
    program.key.device_id = device_id
    program.key.priority = priority if priority is not None else 5000
    program.settings.contactor_state = contactor
    for name, values in boundaries.items():
        boundary = getattr(program.schedule, name)
        boundary.SetInParent()
        for field, value in values.items():
            if field == "timestamp":
                boundary.timestamp.seconds = value
            else:
                setattr(boundary, field, value)
    return program


async def test_device_programs_request_ids() -> None:
    transport = FakeTransport(
        answer_with(lambda e: e.teg.get_controllable_device_programs_response.SetInParent()),
        answer_with(lambda e: e.teg.get_controllable_device_programs_response.SetInParent()),
        answer_with(lambda e: e.teg.get_controllable_device_programs_response.SetInParent()),
    )
    client = TedapiClient(transport)
    await client.get_device_programs(["a", "b"])
    await client.get_device_programs()
    await client.get_device_programs([])
    first, second, third = transport.sent
    assert first.WhichOneof("payload") == "teg"
    assert first.teg.WhichOneof("message") == "get_controllable_device_programs_request"
    assert list(first.teg.get_controllable_device_programs_request.device_ids) == ["a", "b"]
    for envelope in (second, third):
        assert envelope.teg.WhichOneof("message") == "get_controllable_device_programs_request"
        assert list(envelope.teg.get_controllable_device_programs_request.device_ids) == []
    assert first.deliveryChannel == pb.DELIVERY_CHANNEL_HERMES_COMMAND


async def test_device_programs_reply() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        reply = envelope.teg.get_controllable_device_programs_response
        _program(reply, "dev1", 20000, 2, start={"static_condition": 1}, expiry={"timestamp": 1700000000})
        _program(reply, "dev2", 12345, 7, end={"islanding_state": 2, "state_of_energy": 1})
        _program(reply, "dev3", None, 1, start={})

    programs = await TedapiClient(FakeTransport(answer_with(build))).get_device_programs()
    assert [p.device_id for p in programs.active] == ["dev1", "dev2"]
    assert [p.device_id for p in programs.inactive] == ["dev3"]
    one, two = programs.active
    assert (one.priority, one.contactor_state) == ("customer_override", "closed")
    assert one.start == ProgramBoundary(static_condition="always")
    assert one.end is None
    assert one.expiry == ProgramBoundary(timestamp=1700000000)
    assert (two.priority, two.contactor_state) == ("unknown_12345", "unknown_7")
    assert two.end == ProgramBoundary(islanding_state="off_grid", state_of_energy="above_backup_reserve")
    assert two.start is None
    # A boundary present but empty is not the same as one left out; a zero
    # timestamp is a value, not an absence.
    assert programs.inactive[0].start == ProgramBoundary()
    assert programs.inactive[0].priority == "customer_default"


async def test_device_programs_empty() -> None:
    answer = answer_with(lambda e: e.teg.get_controllable_device_programs_response.SetInParent())
    programs = await TedapiClient(FakeTransport(answer)).get_device_programs()
    assert programs.active == () and programs.inactive == ()


async def test_device_programs_zero_timestamp() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        reply = envelope.teg.get_controllable_device_programs_response
        program = _program(reply, "d", 5000, 1)
        program.schedule.start.timestamp.SetInParent()

    programs = await TedapiClient(FakeTransport(answer_with(build))).get_device_programs(["d"])
    assert programs.active[0].start == ProgramBoundary(timestamp=0)


async def test_device_programs_to_dict() -> None:
    def build(envelope: pb.MessageEnvelope) -> None:
        reply = envelope.teg.get_controllable_device_programs_response
        _program(reply, "d", 10000, 1, start={"static_condition": 2, "timestamp": 5})

    programs = await TedapiClient(FakeTransport(answer_with(build))).get_device_programs()
    assert programs.to_dict() == {
        "active": [
            {
                "device_id": "d",
                "priority": "customer_automatic",
                "contactor_state": "open",
                "start": {
                    "static_condition": "never",
                    "timestamp": 5,
                    "islanding_state": None,
                    "state_of_energy": None,
                },
                "end": None,
                "expiry": None,
            }
        ],
        "inactive": [],
    }


async def test_device_programs_guards() -> None:
    transport = FakeTransport()
    with pytest.raises(ValueError, match="not a string"):
        await TedapiClient(transport).get_device_programs("abc")  # type: ignore[arg-type]
    assert transport.sent == []
    unsigned = FakeTransport(signed=False)
    with pytest.raises(SignedConnectionRequired):
        await TedapiClient(unsigned).get_device_programs()
    assert unsigned.sent == []


async def test_device_programs_wrong_answer() -> None:
    transport = FakeTransport(answer_with(lambda e: e.teg.dispatch_battery_power_response.SetInParent()))
    with pytest.raises(UnexpectedResponseError):
        await TedapiClient(transport).get_device_programs()


async def test_device_programs_not_implemented() -> None:
    answer = pb.MessageEnvelope()
    answer.ParseFromString(bytes.fromhex("22170a150a13080c120f6e6f7420696d706c656d656e746564"))
    with pytest.raises(NotSupportedError):
        await TedapiClient(FakeTransport(answer)).get_device_programs()

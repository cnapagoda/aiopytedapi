"""The command line (aiopytedapi.cli)."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional

import pytest

from aiopytedapi import (
    GatewayConnectionError,
    MessageFaultError,
    Powerwall,
    Recording,
    RsaKey,
    TedapiClient,
    __version__,
    cli,
)
from aiopytedapi.doctor import Check, CheckStatus, DoctorReport
from aiopytedapi.scan import FoundGateway
from aiopytedapi.transport import WIFI_HOST

from .fakes import FakeSession
from .test_recording import DIN, FakeGateway, FakeNative, everything, powerwall


class Answer:
    def __init__(self, data: Dict[str, Any]) -> None:
        self.data = data

    def to_dict(self) -> Dict[str, Any]:
        return self.data


class StubPowerwall:
    created: ClassVar[List[StubPowerwall]] = []
    error: Optional[Exception] = None

    def __init__(self, session: Any, host: str, **options: Any) -> None:
        self.host = host
        self.options = options
        self.alerts: Optional[bool] = None
        StubPowerwall.created.append(self)

    async def snapshot(self, alerts: bool = True) -> Answer:
        if StubPowerwall.error is not None:
            raise StubPowerwall.error
        self.alerts = alerts
        return Answer({"grid_power": 5.0})

    async def capabilities(self) -> Answer:
        return Answer({"connection": "signed"})

    async def diagnostics(self) -> Dict[str, Any]:
        return {"errors": {}}


@pytest.fixture(autouse=True)
def stub(monkeypatch: pytest.MonkeyPatch) -> None:
    StubPowerwall.created = []
    StubPowerwall.error = None
    monkeypatch.setattr(cli, "Powerwall", StubPowerwall)
    monkeypatch.delenv(cli.ENV_GW_PWD, raising=False)
    monkeypatch.delenv(cli.ENV_PASSWORD, raising=False)


def main(argv: List[str]) -> int:
    """cli.main() in a thread of its own: asyncio.run() there leaves this
    thread's event loop, which pytest-asyncio manages, alone."""
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(cli.main, argv).result()


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> Any:
    assert main(list(argv)) == 0
    return json.loads(capsys.readouterr().out)


def test_snapshot_with_passwords_from_the_environment(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(cli.ENV_GW_PWD, "WIFIPASSWORD")
    monkeypatch.setenv(cli.ENV_PASSWORD, "CUSTOMER")
    assert run(capsys, "snapshot") == {"grid_power": 5.0}
    (pw,) = StubPowerwall.created
    assert pw.host == WIFI_HOST and pw.alerts is True
    assert pw.options == {
        "gw_pwd": "WIFIPASSWORD",
        "key": None,
        "password": "CUSTOMER",
        "wifi_host": "",
        "timeout": 10.0,
    }


def test_signed_connection_options(capsys: pytest.CaptureFixture[str], tmp_path: Path, key: RsaKey) -> None:
    pem = tmp_path / "key.pem"
    pem.write_bytes(key.private_pem())
    argv = ["--host", "192.0.2.10", "--key", str(pem), "--password", "PW", "--gw-pwd", "GW", "--wifi-host", WIFI_HOST]
    assert run(capsys, *argv, "--timeout", "3", "snapshot", "--no-alerts") == {"grid_power": 5.0}
    (pw,) = StubPowerwall.created
    assert pw.host == "192.0.2.10" and pw.alerts is False
    assert pw.options["key"].public_key_der == key.public_key_der
    assert (pw.options["password"], pw.options["gw_pwd"]) == ("PW", "GW")
    assert (pw.options["wifi_host"], pw.options["timeout"]) == (WIFI_HOST, 3.0)


def test_capabilities_and_diagnostics(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(capsys, "--gw-pwd", "GW", "capabilities") == {"connection": "signed"}
    assert run(capsys, "--gw-pwd", "GW", "diagnostics") == {"errors": {}}


def test_scan(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    networks: List[Any] = []

    async def fake_scan(session: Any, network: Any = None) -> List[FoundGateway]:
        networks.append(network)
        return [FoundGateway(ip="192.0.2.10", din="DIN", firmware="26.34.0")]

    monkeypatch.setattr(cli, "scan", fake_scan)
    assert run(capsys, "scan", "192.0.2.0/24")[0]["ip"] == "192.0.2.10"
    run(capsys, "scan")
    assert networks == ["192.0.2.0/24", None]
    assert StubPowerwall.created == []


def test_errors_exit_with_1(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    StubPowerwall.error = GatewayConnectionError("no answer from the gateway")
    assert main(["snapshot"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "aiopytedapi: no answer from the gateway\n"
    assert main(["--key", str(tmp_path / "missing.pem"), "snapshot"]) == 1
    assert "missing.pem" in capsys.readouterr().err
    bad = tmp_path / "bad.pem"
    bad.write_text("not a key")
    assert main(["--key", str(bad), "snapshot"]) == 1
    assert capsys.readouterr().err.startswith("aiopytedapi: ")


def test_real_powerwall_without_credentials_is_an_error(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "Powerwall", Powerwall)
    assert main(["capabilities"]) == 1
    assert "gateway Wi-Fi password" in capsys.readouterr().err


def test_usage(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as no_command:
        main([])
    assert no_command.value.code == 2
    with pytest.raises(SystemExit) as version:
        main(["--version"])
    assert version.value.code == 0
    assert capsys.readouterr().out.strip() == f"aiopytedapi {__version__}"


def test_no_command_changes_anything() -> None:
    choices = cli.build_parser()._subparsers._group_actions[0].choices  # type: ignore[union-attr]
    assert set(choices) == {"scan", "snapshot", "capabilities", "diagnostics", "record", "doctor"}  # type: ignore[arg-type]


def test_python_dash_m_runs_the_same_main() -> None:
    import aiopytedapi.__main__ as entry

    assert entry.main is cli.main


# ── record and --replay ─────────────────────────────────────────────


class FailingTeg(FakeGateway):
    """A gateway whose teg requests fail."""

    async def send(self, envelope: Any, din: str, *, device: Optional[str] = None) -> Any:
        if envelope.WhichOneof("payload") == "teg":
            raise MessageFaultError("MESSAGEFAULT_ERROR_TIMEOUT")
        return await super().send(envelope, din, device=device)


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch, key: RsaKey, tmp_path: Path, gateway: FakeGateway) -> List[str]:
    """The command line builds a Powerwall on a fake gateway; returns the
    connection options."""
    pem = tmp_path / "key.pem"
    pem.write_bytes(key.private_pem())
    monkeypatch.setattr(cli, "Powerwall", lambda session, host, **options: powerwall(key, gateway=gateway))
    return ["--key", str(pem), "--gw-pwd", "ABCDEFGHIJ"]


ALL_READS = {
    "connect",
    "snapshot",
    "capabilities",
    "vitals",
    "pw3_vitals",
    "firmware",
    "battery_inventory",
    "backup_events",
    "calibration_delay",
    "network_status",
    "device_programs",
}


def test_record_writes_a_masked_file_and_a_summary(
    capsys: pytest.CaptureFixture[str], site: List[str], tmp_path: Path, gateway: FakeGateway
) -> None:
    target = tmp_path / "recording.json"
    summary = run(capsys, *site, "record", str(target))
    assert summary["file"] == str(target) and summary["masked"] is True
    assert set(summary["reads"]) == ALL_READS and set(summary["reads"].values()) == {"ok"}
    recording = Recording.load(target)
    assert recording.masked and summary["exchanges"] == len(recording.exchanges) > 5
    assert DIN not in json.dumps(summary) and DIN not in everything(recording)
    assert "GATEWAY_SERIAL" not in everything(recording)
    assert gateway.writes == 0 and gateway.sent
    for sent in gateway.sent:  # only reads went out
        assert sent.WhichOneof("payload") != "filestore" or sent.filestore.WhichOneof("message") == "readFileRequest"


def test_record_prints_no_din(capsys: pytest.CaptureFixture[str], site: List[str], tmp_path: Path) -> None:
    assert main([*site, "record", str(tmp_path / "r.json")]) == 0
    captured = capsys.readouterr()
    assert DIN not in captured.out + captured.err


def test_record_refuses_to_overwrite_unless_forced(
    capsys: pytest.CaptureFixture[str], site: List[str], tmp_path: Path, gateway: FakeGateway
) -> None:
    target = tmp_path / "recording.json"
    target.write_text("keep me")
    assert main([*site, "record", str(target)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "exists" in captured.err and "--force" in captured.err
    assert target.read_text() == "keep me" and not gateway.sent  # the gateway was not asked either
    assert run(capsys, *site, "record", str(target), "--force")["masked"] is True
    assert Recording.load(target).masked


def test_record_unmasked_keeps_the_identifiers(
    capsys: pytest.CaptureFixture[str], site: List[str], tmp_path: Path
) -> None:
    target = tmp_path / "recording.json"
    summary = run(capsys, *site, "record", str(target), "--unmasked")
    assert summary["masked"] is False
    recording = Recording.load(target)
    assert not recording.masked and DIN in everything(recording)


def test_one_failing_read_does_not_stop_the_others(
    capsys: pytest.CaptureFixture[str], site: List[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: RsaKey
) -> None:
    monkeypatch.setattr(cli, "Powerwall", lambda session, host, **options: powerwall(key, gateway=FailingTeg()))
    target = tmp_path / "recording.json"
    summary = run(capsys, *site, "record", str(target))
    reads = summary["reads"]
    assert [name for name, state in reads.items() if state != "ok"] == [
        "backup_events",
        "calibration_delay",
        "device_programs",
    ]
    assert {reads[name] for name in ("backup_events", "calibration_delay", "device_programs")} == {"MessageFaultError"}
    assert reads["snapshot"] == "ok" and reads["network_status"] == "ok"
    errors = [e for e in Recording.load(target).exchanges if e.error]  # the failed reads are recorded too
    assert {e.error["type"] for e in errors} == {"MessageFaultError"} and len(errors) == 3


def test_record_over_the_wifi_connection_reads_no_signed_requests(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def factory(session: Any, host: str, **options: Any) -> Powerwall:
        pw = Powerwall(FakeSession(), gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
        wifi = FakeGateway()
        wifi.signed = False
        pw.client = TedapiClient(wifi)
        pw._native = FakeNative()
        return pw

    monkeypatch.setattr(cli, "Powerwall", factory)
    summary = run(capsys, "--gw-pwd", "ABCDEFGHIJ", "record", str(tmp_path / "r.json"))
    assert set(summary["reads"]) == ALL_READS - {
        "backup_events",
        "calibration_delay",
        "network_status",
        "device_programs",
    }
    assert Recording.load(tmp_path / "r.json").mode == "full"


@pytest.fixture
def recorded(tmp_path: Path, key: RsaKey) -> Path:
    """A recording of the fake site, made with the library."""
    pw = powerwall(key)

    async def record() -> None:
        async with pw.record() as recording:
            await pw.connect()
            await pw.snapshot()
            await pw.capabilities()
        await recording.masked_copy().save_async(tmp_path / "site.json")

    with ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(asyncio.run, record()).result()
    return tmp_path / "site.json"


def test_replay_runs_the_commands_against_a_recording_without_a_session(
    capsys: pytest.CaptureFixture[str], recorded: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_session(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a replay opens no session")

    monkeypatch.setattr(cli, "Powerwall", Powerwall)
    monkeypatch.setattr(cli.aiohttp, "ClientSession", no_session)
    snapshot = run(capsys, "--replay", str(recorded), "snapshot")
    assert snapshot["grid_power"] is not None and "alerts" in snapshot
    assert run(capsys, "--replay", str(recorded), "snapshot", "--no-alerts")["grid_power"] == snapshot["grid_power"]
    assert run(capsys, "--replay", str(recorded), "capabilities")["connection"] == "signed"
    diagnostics = run(capsys, "--replay", str(recorded), "diagnostics")
    assert diagnostics["connection"] == "v1r" and DIN not in json.dumps(diagnostics)


def test_replay_of_a_bad_file_is_an_error(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "Powerwall", Powerwall)
    bad = tmp_path / "bad.json"
    bad.write_text('{"format": 9}')
    assert main(["--replay", str(bad), "snapshot"]) == 1
    assert "format" in capsys.readouterr().err
    assert main(["--replay", str(tmp_path / "missing.json"), "snapshot"]) == 1


def test_replay_that_misses_a_request_is_an_error(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty.json"
    Recording(mode="full").save(empty)
    monkeypatch.setattr(cli, "Powerwall", Powerwall)
    assert main(["--replay", str(empty), "snapshot"]) == 1
    assert "no recorded" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["--host", "192.0.2.10", "snapshot"],
        ["--key", "k.pem", "snapshot"],
        ["--gw-pwd", "x", "snapshot"],
        ["--password", "x", "snapshot"],
        ["--wifi-host", "192.168.91.1", "snapshot"],
        ["scan"],
        ["record", "out.json"],
    ],
)
def test_replay_usage_errors(capsys: pytest.CaptureFixture[str], argv: List[str]) -> None:
    with pytest.raises(SystemExit) as usage:
        main(["--replay", "site.json", *argv])
    assert usage.value.code == 2 and "--replay can't be used with" in capsys.readouterr().err


def test_the_replay_environment_passwords_are_not_options(
    capsys: pytest.CaptureFixture[str], recorded: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "Powerwall", Powerwall)
    monkeypatch.setenv(cli.ENV_GW_PWD, "WIFIPASSWORD")
    assert run(capsys, "--replay", str(recorded), "capabilities")["connection"] == "signed"


# ── doctor and --din ────────────────────────────────────────────────


def report(ok: bool) -> DoctorReport:
    check = Check("gateway_wifi", CheckStatus.OK if ok else CheckStatus.FAILED, "seen")
    return DoctorReport((check,), "Use it.", {"host": "192.0.2.10"} if ok else {}, "DIN-1")


@pytest.fixture
def diagnosed(monkeypatch: pytest.MonkeyPatch) -> List[Dict[str, Any]]:
    calls: List[Dict[str, Any]] = []
    outcome = {"ok": True}

    async def fake_diagnose(session: Any, host: str, **options: Any) -> DoctorReport:
        calls.append({"host": host, **options})
        return report(outcome["ok"])

    monkeypatch.setattr(cli, "diagnose", fake_diagnose)
    calls.append(outcome)  # the first item switches the outcome: see below
    return calls


def test_doctor_prints_the_report_and_exits_0_when_something_works(
    capsys: pytest.CaptureFixture[str], diagnosed: List[Dict[str, Any]]
) -> None:
    answer = run(capsys, "doctor")
    assert answer["ok"] is True and answer["recommendation"] == "Use it."
    assert answer["powerwall_options"] == {"host": "192.0.2.10"}
    assert answer["checks"] == [{"name": "gateway_wifi", "status": "ok", "detail": "seen", "error": ""}]
    assert "din" not in answer and StubPowerwall.created == []


def test_doctor_shows_the_din_only_when_asked(
    capsys: pytest.CaptureFixture[str], diagnosed: List[Dict[str, Any]]
) -> None:
    assert run(capsys, "doctor", "--show-din")["din"] == "DIN-1"


def test_doctor_exits_1_when_nothing_works(capsys: pytest.CaptureFixture[str], diagnosed: List[Dict[str, Any]]) -> None:
    diagnosed[0]["ok"] = False
    assert main(["doctor"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_doctor_gets_the_connection_options(
    capsys: pytest.CaptureFixture[str],
    diagnosed: List[Dict[str, Any]],
    tmp_path: Path,
    key: RsaKey,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pem = tmp_path / "key.pem"
    pem.write_bytes(key.private_pem())
    monkeypatch.setenv(cli.ENV_GW_PWD, "GWPWD")
    monkeypatch.setenv(cli.ENV_PASSWORD, "CUSTOMER")
    argv = ["--host", "192.0.2.10", "--key", str(pem), "--wifi-host", WIFI_HOST, "--din", "DIN-1", "--timeout", "3"]
    run(capsys, *argv, "doctor")
    call = diagnosed[1]
    assert call.pop("key").public_key_der == key.public_key_der
    assert call == {
        "host": "192.0.2.10",
        "gw_pwd": "GWPWD",
        "password": "CUSTOMER",
        "wifi_host": WIFI_HOST,
        "din": "DIN-1",
        "timeout": 3.0,
    }
    run(capsys, "doctor")
    assert diagnosed[2]["host"] == WIFI_HOST and diagnosed[2]["key"] is None


def test_doctor_with_a_missing_key_file_is_an_error(
    capsys: pytest.CaptureFixture[str], diagnosed: List[Dict[str, Any]], tmp_path: Path
) -> None:
    assert main(["--key", str(tmp_path / "missing.pem"), "doctor"]) == 1
    assert "missing.pem" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["doctor"], ["--din", "DIN-1", "snapshot"]])
def test_replay_does_not_combine_with_doctor_or_din(capsys: pytest.CaptureFixture[str], argv: List[str]) -> None:
    with pytest.raises(SystemExit) as usage:
        main(["--replay", "site.json", *argv])
    assert usage.value.code == 2 and "--replay can't be used with" in capsys.readouterr().err


def test_din_with_a_key_and_no_password_runs_without_the_login(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, key: RsaKey
) -> None:
    pem = tmp_path / "key.pem"
    pem.write_bytes(key.private_pem())
    run(capsys, "--key", str(pem), "--din", "DIN-1", "snapshot")
    (pw,) = StubPowerwall.created
    assert (pw.options["din"], pw.options["customer_login"]) == ("DIN-1", False)


def test_din_with_a_password_keeps_the_login(capsys: pytest.CaptureFixture[str], tmp_path: Path, key: RsaKey) -> None:
    pem = tmp_path / "key.pem"
    pem.write_bytes(key.private_pem())
    run(capsys, "--key", str(pem), "--din", "DIN-1", "--password", "PW", "snapshot")
    (pw,) = StubPowerwall.created
    assert (pw.options["din"], pw.options["customer_login"], pw.options["password"]) == ("DIN-1", True, "PW")


def test_din_without_a_key_keeps_the_login(capsys: pytest.CaptureFixture[str]) -> None:
    run(capsys, "--gw-pwd", "GW", "--din", "DIN-1", "snapshot")
    (pw,) = StubPowerwall.created
    assert (pw.options["din"], pw.options["customer_login"]) == ("DIN-1", True)


def test_without_din_the_powerwall_is_built_as_before(capsys: pytest.CaptureFixture[str]) -> None:
    run(capsys, "--gw-pwd", "GW", "snapshot")
    (pw,) = StubPowerwall.created
    assert "din" not in pw.options and "customer_login" not in pw.options

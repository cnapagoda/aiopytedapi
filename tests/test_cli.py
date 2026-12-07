"""The command line (aiopytedapi.cli)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional

import pytest

from aiopytedapi import GatewayConnectionError, Powerwall, RsaKey, __version__, cli
from aiopytedapi.scan import FoundGateway
from aiopytedapi.transport import WIFI_HOST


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
    assert set(choices) == {"scan", "snapshot", "capabilities", "diagnostics"}  # type: ignore[arg-type]


def test_python_dash_m_runs_the_same_main() -> None:
    import aiopytedapi.__main__ as entry

    assert entry.main is cli.main

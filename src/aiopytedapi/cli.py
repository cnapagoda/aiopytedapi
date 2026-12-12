"""``aiopytedapi``: read a Powerwall gateway from the command line.

Every command only reads: nothing here changes a setting or sends a command.
Answers are printed as JSON, so another program can use them::

    aiopytedapi scan 192.168.1.0/24
    aiopytedapi --host 192.168.1.50 --key tedapi_rsa_private.pem snapshot
    aiopytedapi capabilities
    aiopytedapi diagnostics
    aiopytedapi --host 192.168.1.50 --key tedapi_rsa_private.pem --gw-pwd ... doctor

``doctor`` tries each connection set-up once, read-only, and says which one
works and what to pass to ``Powerwall(...)``; it exits 0 when the gateway can
be read, else 1. ``--din`` gives the gateway's DIN: with ``--key`` and no
customer password the signed connection then runs without the customer login.

Two more forms record a gateway's answers to a file (identifying values
masked: read the file before you send it) and run the other commands against
such a file instead of a gateway::

    aiopytedapi --gw-pwd ... record powerwall-recording.json
    aiopytedapi --replay powerwall-recording.json snapshot

Passwords can be given in the environment instead of on the command line,
where other users of the machine could see them: ``AIOPYTEDAPI_GW_PWD`` (the
gateway Wi-Fi password) and ``AIOPYTEDAPI_PASSWORD`` (the customer password).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

import aiohttp

from . import __version__
from .doctor import DoctorReport, diagnose
from .exceptions import TedapiError
from .keys import RsaKey
from .powerwall import MODE_V1R, Powerwall
from .recording import Recording
from .scan import scan
from .transport import DEFAULT_TIMEOUT, WIFI_HOST

ENV_GW_PWD = "AIOPYTEDAPI_GW_PWD"  # noqa: S105 - a variable name
ENV_PASSWORD = "AIOPYTEDAPI_PASSWORD"  # noqa: S105 - a variable name


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aiopytedapi",
        description="Read a Tesla Powerwall gateway over its local TEDAPI. Read-only; answers are JSON.",
    )
    parser.add_argument("--version", action="version", version=f"aiopytedapi {__version__}")
    parser.add_argument("--host", help=f"the gateway's address (default {WIFI_HOST})")
    parser.add_argument("--key", metavar="PEM_FILE", help="the registered RSA private key: use the signed connection")
    parser.add_argument("--gw-pwd", help=f"the gateway Wi-Fi password (or ${ENV_GW_PWD})")
    parser.add_argument("--password", help=f"the customer password, with --key (or ${ENV_PASSWORD})")
    parser.add_argument("--wifi-host", default="", help="the gateway's Wi-Fi address, to read follower Powerwalls")
    parser.add_argument(
        "--din",
        default="",
        help="the gateway's DIN; with --key and no customer password, the signed connection runs without the login",
    )
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds to wait for each answer")
    parser.add_argument(
        "--replay",
        metavar="FILE",
        help="run snapshot, capabilities or diagnostics against a recording instead of a gateway",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    found = commands.add_parser("scan", help="find gateways on a network")
    found.add_argument("network", nargs="?", help="a network such as 192.168.1.0/24 (default: this host's)")
    snapshot = commands.add_parser("snapshot", help="power, battery, grid state, settings and alerts")
    snapshot.add_argument("--no-alerts", action="store_true", help="skip the alerts (a lighter read)")
    commands.add_parser("capabilities", help="what this connection can do")
    commands.add_parser("diagnostics", help="the site's data with identifying values masked")
    doctor = commands.add_parser("doctor", help="find out which connection set-up works (read-only)")
    doctor.add_argument("--show-din", action="store_true", help="include the gateway's DIN in the answer")
    recorded = commands.add_parser("record", help="write the gateway's answers to a file, identifying values masked")
    recorded.add_argument("file", metavar="FILE", help="where to write the recording")
    recorded.add_argument("--unmasked", action="store_true", help="keep identifying values (for your own tests only)")
    recorded.add_argument("--force", action="store_true", help="overwrite FILE if it exists")
    return parser


def _check_usage(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """--replay stands in for the gateway: it takes no connection options and
    doesn't combine with scan, record or doctor (which tests a real connection)."""
    if args.replay is None:
        return
    if args.command in ("scan", "record", "doctor"):
        parser.error(f"--replay can't be used with {args.command}")
    given = [("--host", args.host), ("--key", args.key), ("--gw-pwd", args.gw_pwd)]
    given += [("--password", args.password), ("--wifi-host", args.wifi_host), ("--din", args.din)]
    for option, value in given:
        if value:
            parser.error(f"--replay can't be used with {option}")


def _powerwall(session: aiohttp.ClientSession, args: argparse.Namespace) -> Powerwall:
    key = RsaKey.from_pem(Path(args.key).read_bytes()) if args.key else None
    password = args.password or os.environ.get(ENV_PASSWORD, "")
    options: Dict[str, Any] = {}
    if args.din:
        options["din"] = args.din
        # A key, the DIN and no customer password: no login at all.
        options["customer_login"] = not (key is not None and not password)
    return Powerwall(
        session,
        args.host or WIFI_HOST,
        gw_pwd=args.gw_pwd or os.environ.get(ENV_GW_PWD, ""),
        key=key,
        password=password,
        wifi_host=args.wifi_host,
        timeout=args.timeout,
        **options,
    )


def _doctor(session: aiohttp.ClientSession, args: argparse.Namespace) -> Awaitable[DoctorReport]:
    return diagnose(
        session,
        args.host or WIFI_HOST,
        key=RsaKey.from_pem(Path(args.key).read_bytes()) if args.key else None,
        gw_pwd=args.gw_pwd or os.environ.get(ENV_GW_PWD, ""),
        password=args.password or os.environ.get(ENV_PASSWORD, ""),
        wifi_host=args.wifi_host,
        din=args.din,
        timeout=args.timeout,
    )


async def _record(powerwall: Powerwall, args: argparse.Namespace) -> Dict[str, Any]:
    """Read what a report needs, each read on its own, and write the
    recording. Read-only requests only."""
    path = args.file
    client = powerwall.client
    reads: Dict[str, Callable[[], Awaitable[Any]]] = {
        "connect": powerwall.connect,
        "snapshot": powerwall.snapshot,
        "capabilities": powerwall.capabilities,
        "vitals": powerwall.vitals,
        "pw3_vitals": powerwall.get_pw3_vitals,
        "firmware": powerwall.get_firmware,
        "battery_inventory": client.get_battery_inventory,
    }
    if powerwall.tedapi_mode == MODE_V1R:
        reads["backup_events"] = powerwall.get_backup_events
        reads["calibration_delay"] = client.get_battery_calibration_delay_status
        reads["network_status"] = client.get_network_status
        reads["device_programs"] = powerwall.get_device_programs
    results: Dict[str, str] = {}
    async with powerwall.record() as recording:
        for name, read in reads.items():
            try:
                await read()
            except TedapiError as err:
                results[name] = type(err).__name__
            else:
                results[name] = "ok"
    result = recording if args.unmasked else recording.masked_copy(client.din or "")
    await result.save_async(path)
    return {"file": str(path), "masked": result.masked, "exchanges": len(result.exchanges), "reads": results}


async def _run(args: argparse.Namespace) -> Any:
    if args.replay is not None:
        powerwall = Powerwall.replay(await Recording.load_async(args.replay))
        return await _read(powerwall, args)
    async with aiohttp.ClientSession() as session:
        if args.command == "scan":
            return [gateway.to_dict() for gateway in await scan(session, args.network)]
        if args.command == "doctor":
            return await _doctor(session, args)
        powerwall = _powerwall(session, args)
        if args.command == "record":
            return await _record(powerwall, args)
        return await _read(powerwall, args)


async def _read(powerwall: Powerwall, args: argparse.Namespace) -> Any:
    if args.command == "snapshot":
        return (await powerwall.snapshot(alerts=not args.no_alerts)).to_dict()
    if args.command == "capabilities":
        return (await powerwall.capabilities()).to_dict()
    return await powerwall.diagnostics()


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line. Returns the exit status: 0, or 1 when the
    gateway can't be read (for ``doctor``: when no connection works) or the
    connection options are unusable."""
    parser = build_parser()
    args = parser.parse_args(argv)
    _check_usage(parser, args)
    if args.command == "record" and Path(args.file).exists() and not args.force:
        print(f"aiopytedapi: {args.file} exists (use --force to overwrite it)", file=sys.stderr)
        return 1
    try:
        answer = asyncio.run(_run(args))
    except (TedapiError, OSError, ValueError) as err:
        print(f"aiopytedapi: {err}", file=sys.stderr)
        return 1
    status = 0
    if isinstance(answer, DoctorReport):
        status = 0 if answer.ok else 1
        answer = answer.to_dict(show_din=args.show_din)
    print(json.dumps(answer, indent=2, sort_keys=True))
    return status


__all__: List[str] = ["build_parser", "main"]

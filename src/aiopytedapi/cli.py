"""``aiopytedapi``: read a Powerwall gateway from the command line.

Every command only reads: nothing here changes a setting or sends a command.
Answers are printed as JSON, so another program can use them::

    aiopytedapi scan 192.168.1.0/24
    aiopytedapi --host 192.168.1.50 --key tedapi_rsa_private.pem snapshot
    aiopytedapi capabilities
    aiopytedapi diagnostics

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
from typing import Any, List, Optional, Sequence

import aiohttp

from . import __version__
from .exceptions import TedapiError
from .keys import RsaKey
from .powerwall import Powerwall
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
    parser.add_argument("--host", default=WIFI_HOST, help=f"the gateway's address (default {WIFI_HOST})")
    parser.add_argument("--key", metavar="PEM_FILE", help="the registered RSA private key: use the signed connection")
    parser.add_argument("--gw-pwd", help=f"the gateway Wi-Fi password (or ${ENV_GW_PWD})")
    parser.add_argument("--password", help=f"the customer password, with --key (or ${ENV_PASSWORD})")
    parser.add_argument("--wifi-host", default="", help="the gateway's Wi-Fi address, to read follower Powerwalls")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds to wait for each answer")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    found = commands.add_parser("scan", help="find gateways on a network")
    found.add_argument("network", nargs="?", help="a network such as 192.168.1.0/24 (default: this host's)")
    snapshot = commands.add_parser("snapshot", help="power, battery, grid state, settings and alerts")
    snapshot.add_argument("--no-alerts", action="store_true", help="skip the alerts (a lighter read)")
    commands.add_parser("capabilities", help="what this connection can do")
    commands.add_parser("diagnostics", help="the site's data with identifying values masked")
    return parser


def _powerwall(session: aiohttp.ClientSession, args: argparse.Namespace) -> Powerwall:
    key = RsaKey.from_pem(Path(args.key).read_bytes()) if args.key else None
    return Powerwall(
        session,
        args.host,
        gw_pwd=args.gw_pwd or os.environ.get(ENV_GW_PWD, ""),
        key=key,
        password=args.password or os.environ.get(ENV_PASSWORD, ""),
        wifi_host=args.wifi_host,
        timeout=args.timeout,
    )


async def _run(args: argparse.Namespace) -> Any:
    async with aiohttp.ClientSession() as session:
        if args.command == "scan":
            return [gateway.to_dict() for gateway in await scan(session, args.network)]
        powerwall = _powerwall(session, args)
        if args.command == "snapshot":
            return (await powerwall.snapshot(alerts=not args.no_alerts)).to_dict()
        if args.command == "capabilities":
            return (await powerwall.capabilities()).to_dict()
        return await powerwall.diagnostics()


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line. Returns the exit status: 0, or 1 when the
    gateway can't be read or the connection options are unusable."""
    args = build_parser().parse_args(argv)
    try:
        answer = asyncio.run(_run(args))
    except (TedapiError, OSError, ValueError) as err:
        print(f"aiopytedapi: {err}", file=sys.stderr)
        return 1
    print(json.dumps(answer, indent=2, sort_keys=True))
    return 0


__all__: List[str] = ["build_parser", "main"]

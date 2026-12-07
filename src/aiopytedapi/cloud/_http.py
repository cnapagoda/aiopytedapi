"""One HTTPS request to a Tesla server, through the caller's httpx client.

Tesla requires HTTP/2 for its sign-in and for ``owner-api.teslamotors.com``
``/api/1/*`` (since June 2026; pypowerwall moved to httpx with ``http2=True``
for it), which aiohttp can't speak. Use :func:`new_client` (or an
:class:`httpx.AsyncClient` with ``http2=True`` and :func:`tesla_ssl_context`).

Timeouts and connection errors become :class:`CloudConnectionError`; the body
is decoded as JSON when it is JSON. Nothing here logs a URL, a header or a
body: they carry tokens and site IDs.
"""

from __future__ import annotations

import asyncio
import functools
import json
import ssl
from dataclasses import dataclass
from typing import Any, Mapping

import httpx

from .exceptions import CloudConnectionError

#: Total time a client made by :func:`new_client` allows a request by default
#: (every call here also passes its own timeout).
DEFAULT_CLIENT_TIMEOUT = 30.0


@functools.lru_cache(maxsize=1)
def tesla_ssl_context() -> ssl.SSLContext:
    """The TLS settings for Tesla's sign-in and Owner API: certificates
    verified, TLS 1.2 at most.

    Tesla fingerprints the TLS handshake that mints a token, and tokens minted
    over some TLS 1.3 handshakes are refused by the Owner API with HTTP 403
    (pypowerwall issue #350; the Home Assistant integration that uses this
    library caps TLS at 1.2 for the same reason). TLS 1.2 still negotiates
    HTTP/2. The context is built once and shared; building it reads the
    system's CA certificates (blocking I/O)."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def new_client(
    *, timeout: float = DEFAULT_CLIENT_TIMEOUT, verify: ssl.SSLContext | bool | None = None
) -> httpx.AsyncClient:
    """An :class:`httpx.AsyncClient` for Tesla: HTTP/2, and ``verify``
    defaulting to :func:`tesla_ssl_context` (TLS 1.2 at most).

    Building it reads CA certificates (blocking): from an event loop that
    must not block (Home Assistant), use :func:`open_client` instead. The
    caller owns the client and closes it (``await client.aclose()``)."""
    return httpx.AsyncClient(
        http2=True,
        verify=tesla_ssl_context() if verify is None else verify,
        timeout=timeout,
    )


async def open_client(
    *, timeout: float = DEFAULT_CLIENT_TIMEOUT, verify: ssl.SSLContext | bool | None = None
) -> httpx.AsyncClient:
    """:func:`new_client` without blocking the event loop: the client (and
    the TLS settings, which read the system's CA certificates) is built in a
    worker thread. The caller owns the client and closes it."""
    return await asyncio.to_thread(functools.partial(new_client, timeout=timeout, verify=verify))


@dataclass(frozen=True)
class Reply:
    """Tesla's answer: the HTTP status and the body, decoded from JSON when it
    is JSON (``json_ok``). An empty body decodes to None."""

    status: int
    data: Any
    json_ok: bool


def decode_body(body: bytes) -> tuple[Any, bool]:
    if not body.strip():
        return None, True
    try:
        return json.loads(body), True
    except (UnicodeDecodeError, ValueError):
        return None, False


async def request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    timeout: float,
    headers: Mapping[str, str] | None = None,
    params: Mapping[str, str | int] | None = None,
    json_body: Any = None,
    form: Mapping[str, str] | None = None,
) -> Reply:
    """Send one request and return Tesla's answer, whatever its status."""
    try:
        response = await client.request(
            method,
            url,
            headers=dict(headers) if headers else None,
            params=dict(params) if params else None,
            data=dict(form) if form is not None else None,
            json=json_body if form is None else None,
            timeout=timeout,
        )
    except httpx.TimeoutException as err:
        raise CloudConnectionError(f"no answer from Tesla within {timeout} s") from err
    except httpx.HTTPError as err:
        # The error's text can include the URL, which can hold a site ID.
        raise CloudConnectionError(f"could not reach Tesla: {type(err).__name__}") from err
    data, json_ok = decode_body(response.content)
    return Reply(response.status_code, data, json_ok)


def error_detail(data: Any) -> str:
    """Tesla's own error fields (``error``, ``error_description``), short.
    Only those: the rest of a body can name the account or the site."""
    if not isinstance(data, dict):
        return ""
    parts = [str(data[key]).strip() for key in ("error", "error_description") if data.get(key)]
    return " ".join(parts)[:100]


def with_detail(message: str, data: Any) -> str:
    detail = error_detail(data)
    return f"{message}: {detail}" if detail else message

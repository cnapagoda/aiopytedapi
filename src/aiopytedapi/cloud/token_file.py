"""pypowerwall's saved sign-in files, read and written in the same format so
tokens saved by pypowerwall (or by an application that used it) keep working.

* ``.pypowerwall.auth``: a JSON object, one entry per account email, in
  TeslaPy's cache format (TeslaPy: MIT, Tim Dorssers)::

      {"user@example.com": {"url": "https://auth.tesla.com/",
                            "sso": {"token_type": "Bearer", "access_token": "...",
                                    "refresh_token": "...", "expires_at": 1700000000,
                                    "expires_in": 28800, "id_token": "..."}}}

  written owner-only (0600), as pypowerwall's ``save_token`` does
  (pypowerwall: MIT, Jason A. Cox).
* ``.pypowerwall.site``: the energy site ID as text, which pins cloud mode to
  one site.

These helpers block (file I/O). From async code use the ``*_async`` twins,
which do the same work in a worker thread.
Nothing here logs a token, an email or a site ID.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from typing import Any, Mapping

from .auth import SSO_BASE_URL, OwnerToken
from .exceptions import CloudTokenMissingError

AUTH_FILE = ".pypowerwall.auth"
SITE_FILE = ".pypowerwall.site"


def _write_private(path: str, text: str) -> None:
    """Write ``text`` to ``path`` through a new owner-only file, put in place
    in one step."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_token_cache(path: str) -> dict[str, Any]:
    """The whole token file as a dict (email -> entry). An absent, unreadable
    or malformed file reads as {}."""
    try:
        with open(path, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        return {}
    return cache if isinstance(cache, dict) else {}


def load_token(path: str, email: str | None = None) -> tuple[str, OwnerToken, str]:
    """(email, token, SSO base URL) for an account in the token file.

    Without ``email`` the file's first account is used, as pypowerwall does.
    Raises :class:`CloudTokenMissingError` when the file or the account is
    missing, or the entry has neither an access nor a refresh token."""
    cache = read_token_cache(path)
    if not cache:
        raise CloudTokenMissingError("no saved Tesla sign-in (token file missing or empty)")
    if email is None:
        email = next(iter(cache))
    entry = cache.get(email)
    if not isinstance(entry, dict):
        raise CloudTokenMissingError("no saved Tesla sign-in for this account")
    try:
        token = OwnerToken.from_dict(entry.get("sso") or {})
    except ValueError as err:
        raise CloudTokenMissingError("the saved Tesla sign-in could not be read") from err
    if not token.access_token and not token.refresh_token:
        raise CloudTokenMissingError("the saved Tesla sign-in has no token")
    url = entry.get("url")
    return email, token, url if isinstance(url, str) and url.startswith("https://") else SSO_BASE_URL


def save_token(path: str, email: str, token: OwnerToken | Mapping[str, Any], *, url: str = SSO_BASE_URL) -> None:
    """Save an account's tokens in the token file, keeping the other
    accounts in it. The file is created owner-only.

    ``token`` may also be Tesla's raw token answer (a mapping), as
    pypowerwall's ``save_token`` takes: its expiry is then counted from
    now."""
    if not email:
        raise ValueError("an email is needed to save a token")
    if not isinstance(token, OwnerToken):
        token = OwnerToken.from_response(token)
    cache = read_token_cache(path)
    cache[email] = {"url": url, "sso": token.to_dict()}
    _write_private(path, json.dumps(cache, indent=2))


def remove_token(path: str, email: str) -> bool:
    """Remove an account's tokens from the token file (the file itself once
    no account is left). Returns whether anything was removed."""
    cache = read_token_cache(path)
    if email not in cache:
        return False
    del cache[email]
    if cache:
        _write_private(path, json.dumps(cache, indent=2))
    else:
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
    return True


def read_site_file(path: str) -> int | None:
    """The pinned site ID, or None when the file is absent or holds no
    number (pypowerwall then picks the account's first site)."""
    try:
        with open(path, encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def write_site_file(path: str, site_id: int) -> None:
    """Pin a site ID, replacing the file in one step."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(str(int(site_id)))
    os.replace(tmp, path)


# ── The same, off the event loop ─────────────────────────────────────


async def load_token_async(path: str, email: str | None = None) -> tuple[str, OwnerToken, str]:
    """:func:`load_token` in a worker thread."""
    return await asyncio.to_thread(load_token, path, email)


async def save_token_async(
    path: str, email: str, token: OwnerToken | Mapping[str, Any], *, url: str = SSO_BASE_URL
) -> None:
    """:func:`save_token` in a worker thread."""
    await asyncio.to_thread(lambda: save_token(path, email, token, url=url))


async def remove_token_async(path: str, email: str) -> bool:
    """:func:`remove_token` in a worker thread."""
    return await asyncio.to_thread(remove_token, path, email)


async def read_site_file_async(path: str) -> int | None:
    """:func:`read_site_file` in a worker thread."""
    return await asyncio.to_thread(read_site_file, path)


async def write_site_file_async(path: str, site_id: int) -> None:
    """:func:`write_site_file` in a worker thread."""
    await asyncio.to_thread(write_site_file, path, site_id)


__all__ = [
    "AUTH_FILE",
    "SITE_FILE",
    "load_token",
    "load_token_async",
    "read_site_file",
    "read_site_file_async",
    "read_token_cache",
    "remove_token",
    "remove_token_async",
    "save_token",
    "save_token_async",
    "write_site_file",
    "write_site_file_async",
]

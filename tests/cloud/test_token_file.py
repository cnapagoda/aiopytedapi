"""pypowerwall's token and site files: read, written, kept compatible."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from aiopytedapi.cloud import (
    AUTH_FILE,
    SITE_FILE,
    CloudTokenMissingError,
    OwnerToken,
    load_token,
    load_token_async,
    read_site_file,
    read_site_file_async,
    read_token_cache,
    remove_token,
    remove_token_async,
    save_token,
    save_token_async,
    write_site_file,
    write_site_file_async,
)

from .helpers import token

# What pypowerwall's save_token() writes (v0.25.0).
PYPOWERWALL_FILE = {
    "first@example.com": {
        "url": "https://auth.tesla.com/",
        "sso": {
            "token_type": "Bearer",
            "access_token": "AT_FIRST",
            "refresh_token": "RT_FIRST",
            "expires_at": 1700000000,
            "expires_in": 28800,
            "id_token": "ID",
        },
    },
    # What TeslaPy's cache dumper writes after a refresh (float expiry).
    "second@example.com": {
        "url": "https://auth.tesla.cn/",
        "sso": {
            "access_token": "AT_SECOND",
            "refresh_token": "RT_SECOND",
            "id_token": "ID2",
            "expires_in": 28800,
            "token_type": "Bearer",
            "expires_at": 1700000123.25,
        },
    },
}


def test_names() -> None:
    assert AUTH_FILE == ".pypowerwall.auth"
    assert SITE_FILE == ".pypowerwall.site"


def test_load_pypowerwall_file(tmp_path: Path) -> None:
    path = tmp_path / AUTH_FILE
    path.write_text(json.dumps(PYPOWERWALL_FILE))
    email, tok, url = load_token(str(path))
    assert email == "first@example.com"
    assert (tok.access_token, tok.refresh_token, tok.expires_at, tok.id_token) == (
        "AT_FIRST",
        "RT_FIRST",
        1700000000,
        "ID",
    )
    assert url == "https://auth.tesla.com/"
    email, tok, url = load_token(str(path), "second@example.com")
    assert (email, tok.access_token, tok.expires_at, url) == (
        "second@example.com",
        "AT_SECOND",
        1700000123,
        "https://auth.tesla.cn/",
    )


def test_save_token(tmp_path: Path) -> None:
    path = tmp_path / "folder" / AUTH_FILE
    save_token(str(path), "a@example.com", OwnerToken("A", "R", expires_at=10, expires_in=20, id_token="I"))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert json.loads(path.read_text()) == {
        "a@example.com": {
            "url": "https://auth.tesla.com/",
            "sso": {
                "token_type": "Bearer",
                "access_token": "A",
                "refresh_token": "R",
                "expires_at": 10,
                "expires_in": 20,
                "id_token": "I",
            },
        }
    }
    # Another account is added next to it; the same account is replaced.
    save_token(str(path), "b@example.com", token(), url="https://auth.tesla.cn/")
    save_token(str(path), "a@example.com", OwnerToken("A2", "R2"))
    cache = read_token_cache(str(path))
    assert set(cache) == {"a@example.com", "b@example.com"}
    assert cache["a@example.com"]["sso"]["access_token"] == "A2"
    assert cache["b@example.com"]["url"] == "https://auth.tesla.cn/"
    assert not (tmp_path / "folder" / f"{AUTH_FILE}.tmp").exists()


def test_save_raw_token_answer(tmp_path: Path) -> None:
    path = tmp_path / AUTH_FILE
    save_token(str(path), "a@example.com", {"access_token": "A", "refresh_token": "R", "expires_in": 100})
    sso = read_token_cache(str(path))["a@example.com"]["sso"]
    assert sso["access_token"] == "A"
    assert sso["expires_in"] == 100
    assert sso["expires_at"] > 100


def test_save_needs_email(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="email"):
        save_token(str(tmp_path / AUTH_FILE), "", token())


def test_save_over_a_broken_file(tmp_path: Path) -> None:
    path = tmp_path / AUTH_FILE
    path.write_text("[1, 2]")
    save_token(str(path), "a@example.com", token())
    assert list(read_token_cache(str(path))) == ["a@example.com"]


@pytest.mark.parametrize(
    ("content", "email"),
    [
        (None, None),
        ("not json", None),
        ("{}", None),
        (json.dumps({"a@example.com": {"sso": {"access_token": "A"}}}), "b@example.com"),
        (json.dumps({"a@example.com": "junk"}), None),
        (json.dumps({"a@example.com": {"sso": ["junk"]}}), None),
        (json.dumps({"a@example.com": {"sso": {}}}), None),
        (json.dumps({"a@example.com": {}}), None),
    ],
)
def test_load_missing(tmp_path: Path, content: str | None, email: str | None) -> None:
    path = tmp_path / AUTH_FILE
    if content is not None:
        path.write_text(content)
    with pytest.raises(CloudTokenMissingError):
        load_token(str(path), email)


def test_load_refresh_token_only_and_odd_url(tmp_path: Path) -> None:
    path = tmp_path / AUTH_FILE
    path.write_text(json.dumps({"a@example.com": {"url": "http://evil/", "sso": {"refresh_token": "R"}}}))
    _email, tok, url = load_token(str(path))
    assert (tok.access_token, tok.refresh_token, url) == ("", "R", "https://auth.tesla.com/")


def test_remove_token(tmp_path: Path) -> None:
    path = tmp_path / AUTH_FILE
    path.write_text(json.dumps(PYPOWERWALL_FILE))
    assert not remove_token(str(path), "nobody@example.com")
    assert remove_token(str(path), "first@example.com")
    assert list(read_token_cache(str(path))) == ["second@example.com"]
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert remove_token(str(path), "second@example.com")
    assert not path.exists()


def test_site_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "new" / SITE_FILE
    assert read_site_file(str(path)) is None
    write_site_file(str(path), 1234567)
    assert path.read_text() == "1234567"
    assert read_site_file(str(path)) == 1234567
    path.write_text(" 42\n")
    assert read_site_file(str(path)) == 42
    path.write_text("garbage")
    assert read_site_file(str(path)) is None
    # A bare file name: the current folder, as pypowerwall's default.
    monkeypatch.chdir(tmp_path)
    write_site_file(SITE_FILE, 7)
    assert read_site_file(SITE_FILE) == 7
    save_token(AUTH_FILE, "a@example.com", token())
    assert load_token(AUTH_FILE)[0] == "a@example.com"


async def test_async_twins(tmp_path: Path) -> None:
    auth, site = str(tmp_path / AUTH_FILE), str(tmp_path / SITE_FILE)
    await save_token_async(auth, "user@example.com", token())
    email, loaded, url = await load_token_async(auth)
    assert email == "user@example.com" and url == "https://auth.tesla.com/"
    assert loaded.refresh_token == token().refresh_token
    assert load_token(auth)[0] == email
    assert await remove_token_async(auth, email) is True
    assert await remove_token_async(auth, email) is False
    assert await read_site_file_async(site) is None
    await write_site_file_async(site, 1234567890)
    assert await read_site_file_async(site) == read_site_file(site) == 1234567890

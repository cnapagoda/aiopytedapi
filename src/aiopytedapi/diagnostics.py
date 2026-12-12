"""Masking gateway data before it is logged, shared or attached to a report.

:func:`redact` returns a copy of gateway data (config.json, the status, the
vitals) with what identifies the site or its owner replaced: serial numbers
and DINs, the site name, passwords, tokens, network names and addresses. Each
masked value gets its own placeholder (``**REDACTED-1**``, ...) wherever it
appears, including inside dictionary keys and longer strings, so a dump still
shows which device is which.

Masking works from key names and from the shape of Tesla's device
identifiers. Read a dump before publishing it: a value the gateway reports
under a name not listed here is not masked.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set

REDACTED = "**REDACTED**"

#: A key with one of these words (``serialNumber``, ``device_serial``,
#: ``gw_pwd``) has its value masked.
SENSITIVE_WORDS = frozenset(
    {
        "serial",
        "vin",
        "din",
        "password",
        "pwd",
        "passphrase",
        "token",
        "secret",
        "ssid",
        "bssid",
        "mac",
        "email",
        "phone",
        "company",
        "latitude",
        "longitude",
        "address",
        "eid",
        "iccid",
        "imei",
        "imsi",
    }
)
#: Whole key names (lower case, without separators) that are masked.
SENSITIVE_KEYS = frozenset(
    {
        "sitename",
        "sessionid",
        "siteid",
        "energysiteid",
        "customerid",
        "longformdeviceid",
        "publickey",
        "ipaddress",
        "hostname",
    }
)

_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
#: A part number followed by a serial: ``1234567-00-A--SERIAL`` (a DIN) or
#: ``1234567-00-A#SERIAL``.
_PART_SERIAL = re.compile(r"\d{7}-\d{2}-[A-Z](?:--|#)([A-Za-z0-9_]+)")
_PART_THEN_SERIAL = re.compile(r"(\d{7}-\d{2}-[A-Z](?:--|#))([A-Za-z0-9_]+)")
#: Shorter values are masked where they stand, not searched for elsewhere.
_MIN_SEARCH_LENGTH = 6


def is_sensitive_key(key: Any) -> bool:
    """Whether ``key`` names a value to mask."""
    if not isinstance(key, str):
        return False
    words = [word.lower() for word in _WORDS.findall(key)]
    return "".join(words) in SENSITIVE_KEYS or any(word in SENSITIVE_WORDS for word in words)


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _collect(data: Any, found: List[str]) -> None:
    """The identifying strings in ``data``, in the order met."""
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(key, str):
                _collect(key, found)
                if "--" in key:  # a vitals block: TYPE--part--serial
                    found.append(key.rsplit("--", 1)[1])
            if is_sensitive_key(key):
                found.extend(_strings(value))
            _collect(value, found)
    elif isinstance(data, (list, tuple)):
        for item in data:
            _collect(item, found)
    elif isinstance(data, str):
        found.extend(_PART_SERIAL.findall(data))


class _Masker:
    def __init__(self, secrets: Iterable[str], keep_part_numbers: bool = False) -> None:
        self._placeholders: Dict[str, str] = {}
        for value in secrets:
            if not value or value == "None" or value in self._placeholders:
                continue
            shaped = _PART_THEN_SERIAL.fullmatch(value) if keep_part_numbers else None
            if shaped is None:
                self._placeholders[value] = f"**REDACTED-{len(self._placeholders) + 1}**"
                continue
            # A DIN keeps its part number and its form: only the serial is
            # masked, with the placeholder the serial has everywhere else.
            part, serial = shaped.groups()
            if serial not in self._placeholders:
                self._placeholders[serial] = f"**REDACTED-{len(self._placeholders) + 1}**"
            self._placeholders[value] = part + self._placeholders[serial]
        searchable: Set[str] = {s for s in self._placeholders if len(s) >= _MIN_SEARCH_LENGTH}
        self._search = sorted(searchable, key=len, reverse=True)

    def text(self, value: str) -> str:
        for secret in self._search:
            if secret in value:
                value = value.replace(secret, self._placeholders[secret])
        return value

    def secret(self, value: Any) -> Any:
        """A value found under a sensitive key."""
        if value is None or isinstance(value, bool) or value == "":
            return value
        if isinstance(value, str):
            return self._placeholders.get(value, REDACTED)
        if isinstance(value, dict):
            return {self.key(key): self.secret(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.secret(item) for item in value]
        return REDACTED

    def key(self, key: Any) -> Any:
        return self.text(key) if isinstance(key, str) else key

    def apply(self, data: Any) -> Any:
        if isinstance(data, dict):
            return {
                self.key(key): self.secret(value) if is_sensitive_key(key) else self.apply(value)
                for key, value in data.items()
            }
        if isinstance(data, (list, tuple)):
            return [self.apply(item) for item in data]
        if isinstance(data, str):
            return self.text(data)
        return data


class Redactor:
    """Masks identifying values consistently across several documents.

    :func:`redact` masks one document. To mask many with one set of
    placeholders (so the same value gets the same placeholder in all of them),
    call :meth:`add` and :meth:`collect` for every document first, then
    :meth:`apply` to each. Nothing can be added once masking has started.

    ``keep_part_numbers`` leaves the part number of a DIN in place
    (``1234567-00-A--**REDACTED-1**``): a part number names a product, not a
    device, and readings that are built from a DIN's two halves still work
    on the masked data.
    """

    def __init__(self, secrets: Iterable[str] = (), *, keep_part_numbers: bool = False) -> None:
        self._found: List[str] = [secret for secret in secrets if isinstance(secret, str)]
        self._keep_part_numbers = keep_part_numbers
        self._masker: Optional[_Masker] = None

    def _collecting(self) -> List[str]:
        if self._masker is not None:
            raise RuntimeError("secrets can't be added once masking has started")
        return self._found

    def add(self, *values: str) -> None:
        """More strings to mask wherever they appear."""
        self._collecting().extend(value for value in values if isinstance(value, str))

    def collect(self, data: Any) -> None:
        """Find the identifying strings in ``data`` (see the module text)."""
        _collect(data, self._collecting())

    def _ready(self) -> _Masker:
        if self._masker is None:
            self._masker = _Masker(self._found, self._keep_part_numbers)
        return self._masker

    def apply(self, data: Any) -> Any:
        """A copy of ``data`` with every collected value masked."""
        return self._ready().apply(data)

    def text(self, value: str) -> str:
        """``value`` with the collected values inside it masked."""
        return self._ready().text(value)

    def secret(self, value: Any) -> Any:
        """The placeholder for a value found under a sensitive name."""
        return self._ready().secret(value)


def redact(data: Any, *, secrets: Iterable[str] = ()) -> Any:
    """A copy of ``data`` with identifying values masked (see the module
    text). ``secrets`` are more strings to mask wherever they appear, such as
    the gateway's DIN or a password. ``data`` is not changed; tuples come
    back as lists."""
    redactor = Redactor(secrets)
    redactor.collect(data)
    return redactor.apply(data)

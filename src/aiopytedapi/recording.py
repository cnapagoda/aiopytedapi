"""Record a gateway's answers, and replay them as if they were the gateway.

For a site whose hardware can't be tried here (a Powerwall 2, a Gateway 1, a
Backup Switch): one command, ``aiopytedapi record FILE``, reads what a report
needs and writes the gateway's answers to a file with identifying values
masked. That file can be sent in, and :meth:`Powerwall.replay
<aiopytedapi.Powerwall.replay>` or ``aiopytedapi --replay FILE`` then runs the
library against it as if it were the gateway: in tests, and from the command
line.

**Read the file before publishing it.** Masking works from key names and from
the shape of Tesla's device identifiers (see :mod:`aiopytedapi.diagnostics`).
A value the gateway reports under a name the masker doesn't know is not
masked. A recording made without masking (``masked=False``) holds the site's
DINs, serial numbers, site name, network names and public keys: keep it to
yourself.

What is recorded, at the interface the library uses to talk to a gateway:

* ``din``: a transport's ``get_din()`` call, and the DIN or the error.
* ``send``: a transport's ``send(envelope, din, device=...)`` call: the
  request envelope, the ``device`` routing value, and the answer envelope or
  the error. Envelopes are stored as protobuf-JSON, so a person can read them;
  nothing transport specific (signatures, session tokens, passwords) is in
  them.
* ``native``: one classic API ``GET`` (:class:`~aiopytedapi.NativeApi`): the
  path and the JSON answer, or the error.

Each exchange also names its ``channel``: ``main`` (the Powerwall's
transport), ``follower`` (the follower Wi-Fi transport), ``native`` or
``native_wifi`` (the classic API on the home network or on the Wi-Fi address).
Only the library's own errors (:class:`~aiopytedapi.TedapiError`) are
recorded, as the class name and message; anything else propagates unrecorded.

A replay answers each request with its recorded answers in recorded order, and
repeats the last one when they are used up, so polling a short recording keeps
working. A request with no recorded answer raises
:class:`~aiopytedapi.ReplayMissError`. A replayed write (a config update, a
command) replays its recorded answer like any other request and changes
nothing. A replay never touches the network.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Union

from google.protobuf import descriptor
from google.protobuf.json_format import MessageToDict, ParseDict, ParseError

from . import exceptions
from ._proto import tedapi_pb2 as pb
from .diagnostics import Redactor, is_sensitive_key
from .exceptions import ReplayMissError, TedapiError
from .native import NativeApi
from .transport import Transport

try:
    from ._version import __version__
except ImportError:  # pragma: no cover - only in an unbuilt checkout
    __version__ = "0.0.0"

#: The file format number.
FORMAT = 1

KIND_DIN = "din"
KIND_SEND = "send"
KIND_NATIVE = "native"
CHANNEL_MAIN = "main"
CHANNEL_FOLLOWER = "follower"
CHANNEL_NATIVE = "native"
CHANNEL_NATIVE_WIFI = "native_wifi"

_KINDS = (KIND_DIN, KIND_SEND, KIND_NATIVE)
_CHANNELS = (CHANNEL_MAIN, CHANNEL_FOLLOWER, CHANNEL_NATIVE, CHANNEL_NATIVE_WIFI)
_PathLike = Union[str, Path]


# ── Envelopes as protobuf-JSON ──────────────────────────────────────


def envelope_to_dict(envelope: pb.MessageEnvelope) -> Dict[str, Any]:
    """``envelope`` as protobuf-JSON (the proto field names)."""
    return MessageToDict(envelope, preserving_proto_field_name=True)


def envelope_from_dict(data: Any) -> pb.MessageEnvelope:
    """The envelope for protobuf-JSON ``data``. Raises ValueError when
    ``data`` isn't one."""
    if not isinstance(data, dict):
        raise ValueError("an envelope must be an object")
    try:
        return ParseDict(data, pb.MessageEnvelope())
    except (ParseError, TypeError, AttributeError) as err:
        raise ValueError(f"not a valid envelope: {err}") from err


def _describe(envelope: pb.MessageEnvelope) -> str:
    """The payload and message type of a request (``teg.get_backup_events_request``),
    without any value."""
    payload = envelope.WhichOneof("payload")
    if payload is None:
        return "an empty request"
    message = getattr(envelope, payload).WhichOneof("message")
    return f"{payload}.{message}" if message else payload


# ── Errors ──────────────────────────────────────────────────────────


def _error_entry(err: TedapiError) -> Dict[str, str]:
    return {"type": type(err).__name__, "message": str(err)}


def replayed_error(entry: Dict[str, str]) -> TedapiError:
    """The exception a recorded error stands for: the class named (from
    :mod:`aiopytedapi.exceptions`; ``TedapiError`` when the name is unknown)
    with the recorded message. Details the message carries (the code of a
    rejection, the fault name) are restored; others (a key's fingerprint) are
    not recorded."""
    cls = getattr(exceptions, entry["type"], None)
    if not (isinstance(cls, type) and issubclass(cls, TedapiError)):
        cls = TedapiError
    message = entry["message"]
    err = cls.__new__(cls)
    Exception.__init__(err, message)
    if isinstance(err, exceptions.KeyNotAuthorizedError):
        err.fingerprint = ""
    elif isinstance(err, exceptions.MessageFaultError):
        err.fault = message.rsplit(": ", 1)[-1]
    elif isinstance(err, exceptions.GatewayRejectedError):
        found = re.match(r"gateway returned error (\d+)(?:: (.*))?$", message, re.DOTALL)
        err.code = int(found.group(1)) if found else 0
        err.message = (found.group(2) or "") if found else message
    elif isinstance(err, exceptions.QueryError):
        err.errors = []
    return err


# ── The recording ───────────────────────────────────────────────────


@dataclass
class Exchange:
    """One recorded exchange (see the module text). ``response`` is the DIN
    (``din``), the answer envelope as protobuf-JSON (``send``) or the JSON
    answer (``native``); it is unused when ``error`` is set."""

    kind: str
    channel: str
    request: Optional[Dict[str, Any]] = None
    device: Optional[str] = None
    path: Optional[str] = None
    response: Any = None
    error: Optional[Dict[str, str]] = None

    def key(self) -> str:
        """What a replayed request is matched on."""
        if self.kind == KIND_DIN:
            return KIND_DIN
        if self.kind == KIND_NATIVE:
            return str(self.path)
        return json.dumps([self.request, self.device], sort_keys=True)

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"kind": self.kind, "channel": self.channel}
        if self.kind == KIND_SEND:
            data["request"] = copy.deepcopy(self.request)
            data["device"] = self.device
        if self.kind == KIND_NATIVE:
            data["path"] = self.path
        if self.error is not None:
            data["error"] = dict(self.error)
        else:
            data["response"] = copy.deepcopy(self.response)
        return data

    @classmethod
    def from_dict(cls, data: Any) -> Exchange:
        """Raises ValueError for anything that isn't an exchange."""
        if not isinstance(data, dict):
            raise ValueError("an exchange must be an object")
        kind, channel = data.get("kind"), data.get("channel")
        if kind not in _KINDS or channel not in _CHANNELS:
            raise ValueError("an exchange has an unknown kind or channel")
        error = data.get("error")
        if error is not None and not (
            isinstance(error, dict) and isinstance(error.get("type"), str) and isinstance(error.get("message"), str)
        ):
            raise ValueError("an exchange's error needs a type and a message")
        response = data.get("response")
        exchange = cls(kind, channel, error=None if error is None else dict(error))
        if kind == KIND_SEND:
            exchange.request = data.get("request")
            envelope_from_dict(exchange.request)
            device = data.get("device")
            if device is not None and not isinstance(device, str):
                raise ValueError("an exchange's device must be text")
            exchange.device = device
            if error is None:
                envelope_from_dict(response)
        elif kind == KIND_NATIVE:
            path = data.get("path")
            if not isinstance(path, str):
                raise ValueError("a classic API exchange needs a path")
            exchange.path = path
            if error is None and response is not None and not isinstance(response, dict):
                raise ValueError("a classic API answer must be an object")
        elif error is None and not isinstance(response, str):
            raise ValueError("a DIN exchange needs the DIN")
        if error is None:
            exchange.response = copy.deepcopy(response)
        return exchange


@dataclass
class Recording:
    """A gateway's recorded answers. ``mode`` is the Powerwall's
    ``tedapi_mode`` (``"v1r"`` or ``"full"``), empty when unknown.

    A recording made by :meth:`Powerwall.record <aiopytedapi.Powerwall.record>`
    is not masked: it holds the site's DINs, serial numbers, site name,
    network names and keys. Call :meth:`masked_copy` before sending it
    anywhere, and read the result first."""

    format: int = FORMAT
    library_version: str = __version__
    mode: str = ""
    masked: bool = False
    exchanges: List[Exchange] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": self.format,
            "library_version": self.library_version,
            "mode": self.mode,
            "masked": self.masked,
            "exchanges": [exchange.to_dict() for exchange in self.exchanges],
        }

    @classmethod
    def from_dict(cls, data: Any) -> Recording:
        """Raises ValueError for a wrong format number or a malformed shape."""
        if not isinstance(data, dict):
            raise ValueError("a recording must be an object")
        number = data.get("format")
        if isinstance(number, bool) or number != FORMAT:
            raise ValueError(f"unsupported recording format {number!r} (this library reads format {FORMAT})")
        exchanges = data.get("exchanges")
        version, mode, masked = data.get("library_version"), data.get("mode"), data.get("masked")
        if not (isinstance(version, str) and isinstance(mode, str) and isinstance(masked, bool)):
            raise ValueError("a recording needs library_version, mode and masked")
        if not isinstance(exchanges, list):
            raise ValueError("a recording needs a list of exchanges")
        return cls(FORMAT, version, mode, masked, [Exchange.from_dict(item) for item in exchanges])

    def save(self, path: _PathLike) -> None:
        """Write the recording to ``path`` (JSON, UTF-8). **An unmasked
        recording holds the site's identifiers**: save one only for your own
        tests, and send :meth:`masked_copy` (read first) to anyone else."""
        Path(path).write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: _PathLike) -> Recording:
        """Read a recording saved by :meth:`save`. Raises ValueError when the
        file isn't one."""
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    async def save_async(self, path: _PathLike) -> None:
        """:meth:`save`, with the file work in a worker thread."""
        await asyncio.get_running_loop().run_in_executor(None, self.save, path)

    @classmethod
    async def load_async(cls, path: _PathLike) -> Recording:
        """:meth:`load`, with the file work in a worker thread."""
        return await asyncio.get_running_loop().run_in_executor(None, cls.load, path)

    def masked_copy(self, din: str = "") -> Recording:
        """A copy with identifying values replaced, the same value by the same
        placeholder in the whole recording, so a replay still works: DINs
        (also in routing values), serial numbers, the site name, network
        names, public keys, tokens and addresses. ``din`` is the gateway's DIN
        when it is known (it is also taken from the recorded DIN answers).

        Masking is by key name and by the shape of Tesla's identifiers (see
        :mod:`aiopytedapi.diagnostics`): **read the result before publishing
        it**, a value under a name the masker doesn't know stays. JSON inside
        an envelope (a GraphQL answer, the config.json blob) is masked as
        JSON. A recording that is already masked is copied unchanged."""
        if self.masked:
            return Recording.from_dict(self.to_dict())
        redactor = Redactor([din] if din else [], keep_part_numbers=True)
        for exchange in self.exchanges:
            _collect_secrets(redactor, exchange)
        masked = [_mask_exchange(redactor, exchange) for exchange in self.exchanges]
        return Recording(FORMAT, self.library_version, self.mode, True, masked)


# ── Masking ─────────────────────────────────────────────────────────


def _container(text: str) -> Optional[Any]:
    """The JSON object or array ``text`` holds, else None."""
    if text.lstrip()[:1] not in ("{", "["):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, (dict, list)) else None


def _dump_like(original: str, data: Any) -> str:
    """``data`` as JSON in the style of ``original`` (compact or not)."""
    compact = (",", ":")
    if json.dumps(json.loads(original), separators=compact, ensure_ascii=False) == original:
        return json.dumps(data, separators=compact, ensure_ascii=False)
    return json.dumps(data, ensure_ascii=False)


_TextHandler = Callable[[str, bool], str]

#: Envelope fields that identify a device although their name isn't one
#: :func:`~aiopytedapi.diagnostics.is_sensitive_key` knows.
_IDENTIFYING_FIELDS = frozenset({"device_id", "device_ids"})
_FIELD = descriptor.FieldDescriptor
_NUMBER_TYPES = frozenset(
    {
        _FIELD.TYPE_INT32,
        _FIELD.TYPE_INT64,
        _FIELD.TYPE_UINT32,
        _FIELD.TYPE_UINT64,
        _FIELD.TYPE_SINT32,
        _FIELD.TYPE_SINT64,
        _FIELD.TYPE_FIXED32,
        _FIELD.TYPE_FIXED64,
        _FIELD.TYPE_SFIXED32,
        _FIELD.TYPE_SFIXED64,
    }
)


def _transform(descriptor: Any, data: Dict[str, Any], handler: _TextHandler, sensitive: bool = False) -> Dict[str, Any]:
    """A copy of protobuf-JSON ``data`` of the message ``descriptor`` with each
    text value (string and bytes fields) passed through ``handler(text,
    sensitive)``, where ``sensitive`` says the field or an enclosing one has a
    sensitive name. A number under a sensitive name becomes 0; other numbers,
    enums and booleans are never changed (the copy must still parse)."""
    out: Dict[str, Any] = {}
    for name, item in data.items():
        fld = descriptor.fields_by_name.get(name)
        if fld is None:
            out[name] = copy.deepcopy(item)
            continue
        flagged = sensitive or is_sensitive_key(name) or name in _IDENTIFYING_FIELDS
        if isinstance(item, list):
            out[name] = [_transform_value(fld, one, handler, flagged) for one in item]
        else:
            out[name] = _transform_value(fld, item, handler, flagged)
    return out


def _transform_value(fld: Any, item: Any, handler: _TextHandler, sensitive: bool) -> Any:
    message = fld.message_type
    if isinstance(item, dict):
        return _transform(message, item, handler, sensitive) if message is not None else copy.deepcopy(item)
    if sensitive and fld.type in _NUMBER_TYPES and not isinstance(item, bool):
        # A number under an identifying name (an IP address is a fixed32):
        # zeroed, as text for the 64-bit types protobuf-JSON writes as text.
        return "0" if isinstance(item, str) else 0
    if not isinstance(item, str):
        return item
    if fld.type == fld.TYPE_BYTES:
        return _transform_bytes(item, handler, sensitive)
    if fld.type == fld.TYPE_STRING or (message is not None and message.full_name == "google.protobuf.StringValue"):
        return handler(item, sensitive) if item else item
    return item


def _transform_bytes(item: str, handler: _TextHandler, sensitive: bool) -> str:
    """A bytes field (base64 in protobuf-JSON): its text if it holds text
    (JSON such as config.json, or plain), else the base64 itself when the name
    is sensitive; other binary data (hashes, signatures) is left alone."""
    try:
        raw = base64.b64decode(item, validate=True)
    except (binascii.Error, ValueError):
        return item
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        if not sensitive:
            return item
        text = item
    new = handler(text, sensitive)
    return item if new == text else base64.b64encode(new.encode("utf-8")).decode("ascii")


def _collect_secrets(redactor: Redactor, exchange: Exchange) -> None:
    """The first pass: the identifying values of one exchange."""

    def collect(text: str, sensitive: bool) -> str:
        if sensitive:
            redactor.add(text)
        else:
            redactor.collect(_container(text) or text)
        return text

    descriptor = pb.MessageEnvelope.DESCRIPTOR
    if exchange.kind == KIND_DIN and isinstance(exchange.response, str):
        redactor.add(exchange.response)
        redactor.collect(exchange.response)
    if exchange.device:
        redactor.add(exchange.device)
        redactor.collect(exchange.device)
    if exchange.kind == KIND_SEND:
        _transform(descriptor, exchange.request or {}, collect)
        if exchange.error is None:
            _transform(descriptor, exchange.response, collect)
    elif exchange.kind == KIND_NATIVE:
        redactor.collect(exchange.response)
    if exchange.error is not None:
        redactor.collect(exchange.error["message"])


def _mask_exchange(redactor: Redactor, exchange: Exchange) -> Exchange:
    """The second pass: one exchange with the collected values replaced."""

    def mask(text: str, sensitive: bool) -> str:
        if sensitive:
            return str(redactor.secret(text))
        parsed = _container(text)
        if parsed is None:
            return redactor.text(text)
        masked = redactor.apply(parsed)
        return text if masked == parsed else _dump_like(text, masked)

    descriptor = pb.MessageEnvelope.DESCRIPTOR
    out = Exchange(exchange.kind, exchange.channel)
    if exchange.error is not None:
        out.error = {"type": exchange.error["type"], "message": redactor.text(exchange.error["message"])}
    if exchange.kind == KIND_DIN and exchange.error is None:
        out.response = redactor.secret(exchange.response)
    if exchange.device is not None:
        out.device = redactor.secret(exchange.device)
    if exchange.kind == KIND_SEND:
        out.request = _transform(descriptor, exchange.request or {}, mask)
        if exchange.error is None:
            out.response = _transform(descriptor, exchange.response, mask)
    elif exchange.kind == KIND_NATIVE:
        out.path = redactor.text(str(exchange.path))
        if exchange.error is None:
            out.response = redactor.apply(exchange.response)
    return out


# ── Recording ───────────────────────────────────────────────────────


class RecordingTransport(Transport):
    """Wraps a transport and appends each exchange to a :class:`Recording`.
    It looks like the transport it wraps: ``signed``, ``routes_followers``,
    ``public_key_der``, ``customer_login`` and ``host`` are the wrapped
    transport's, and any other attribute is read from it."""

    def __init__(self, inner: Transport, recording: Recording, channel: str = CHANNEL_MAIN) -> None:
        # The base class holds an HTTP session and a request gate: this
        # wrapper sends nothing itself, so neither is set up.
        self.inner = inner
        self.recording = recording
        self.channel = channel
        self.host = inner.host
        self.signed = inner.signed
        self.routes_followers = inner.routes_followers

    @property
    def public_key_der(self) -> Optional[bytes]:
        return self.inner.public_key_der

    @property
    def customer_login(self) -> bool:
        """True when the wrapped connection logs in with the customer password."""
        return bool(getattr(self.inner, "customer_login", False))

    def __getattr__(self, name: str) -> Any:
        if name == "inner":
            raise AttributeError(name)
        return getattr(self.inner, name)

    async def get_din(self) -> str:
        try:
            din = await self.inner.get_din()
        except TedapiError as err:
            self.recording.exchanges.append(Exchange(KIND_DIN, self.channel, error=_error_entry(err)))
            raise
        self.recording.exchanges.append(Exchange(KIND_DIN, self.channel, response=din))
        return din

    async def send(self, envelope: pb.MessageEnvelope, din: str, *, device: Optional[str] = None) -> pb.MessageEnvelope:
        request = envelope_to_dict(envelope)
        exchange = Exchange(KIND_SEND, self.channel, request=request, device=device)
        try:
            answer = await self.inner.send(envelope, din, device=device)
        except TedapiError as err:
            exchange.error = _error_entry(err)
            self.recording.exchanges.append(exchange)
            raise
        exchange.response = envelope_to_dict(answer)
        self.recording.exchanges.append(exchange)
        return answer


class RecordingNativeApi(NativeApi):
    """Wraps a :class:`~aiopytedapi.NativeApi` and records each ``get()``."""

    def __init__(self, inner: NativeApi, recording: Recording, channel: str = CHANNEL_NATIVE) -> None:
        self.inner = inner
        self.recording = recording
        self.channel = channel
        self.host = inner.host

    async def login(self) -> None:
        await self.inner.login()

    async def get(self, path: str) -> Dict[str, Any]:
        exchange = Exchange(KIND_NATIVE, self.channel, path=path)
        try:
            data = await self.inner.get(path)
        except TedapiError as err:
            exchange.error = _error_entry(err)
            self.recording.exchanges.append(exchange)
            raise
        exchange.response = copy.deepcopy(data)
        self.recording.exchanges.append(exchange)
        return data


# ── Replay ──────────────────────────────────────────────────────────


class _Script:
    """The recorded exchanges of one channel, by request: answered in recorded
    order, the last one repeating."""

    def __init__(self, recording: Recording, channel: str, kinds: Iterable[str]) -> None:
        self._answers: Dict[str, List[Exchange]] = {}
        self._used: Dict[str, int] = {}
        for exchange in recording.exchanges:
            if exchange.channel == channel and exchange.kind in kinds:
                self._answers.setdefault(exchange.key(), []).append(exchange)

    def next(self, key: str) -> Optional[Exchange]:
        answers = self._answers.get(key)
        if not answers:
            return None
        index = self._used.get(key, 0)
        self._used[key] = min(index + 1, len(answers) - 1)
        return answers[index]


class ReplayTransport(Transport):
    """A transport that answers from a :class:`Recording`, for one channel
    (``main`` or ``follower``). ``signed`` is true when the recording's mode is
    ``"v1r"``. Matching, repeating and misses are described in the module text.
    Nothing is sent anywhere, and a replayed write changes nothing."""

    def __init__(self, recording: Recording, channel: str = CHANNEL_MAIN) -> None:
        # No HTTP session or gate: nothing is sent.
        self.host = "replay"
        self.signed = channel == CHANNEL_MAIN and recording.mode == "v1r"
        self.routes_followers = not self.signed
        self._script = _Script(recording, channel, (KIND_DIN, KIND_SEND))

    async def get_din(self) -> str:
        exchange = self._script.next(KIND_DIN)
        if exchange is None:
            raise ReplayMissError("no recorded DIN")
        if exchange.error is not None:
            raise replayed_error(exchange.error)
        return str(exchange.response)

    async def send(self, envelope: pb.MessageEnvelope, din: str, *, device: Optional[str] = None) -> pb.MessageEnvelope:
        key = Exchange(KIND_SEND, "", request=envelope_to_dict(envelope), device=device).key()
        exchange = self._script.next(key)
        if exchange is None:
            raise ReplayMissError(f"no recorded answer for {_describe(envelope)}")
        if exchange.error is not None:
            raise replayed_error(exchange.error)
        return envelope_from_dict(exchange.response)


class ReplayNativeApi(NativeApi):
    """A classic API client that answers ``get()`` from a :class:`Recording`
    (the ``native`` or ``native_wifi`` channel)."""

    def __init__(self, recording: Recording, channel: str = CHANNEL_NATIVE) -> None:
        self.host = "replay"
        self._script = _Script(recording, channel, (KIND_NATIVE,))

    async def login(self) -> None:
        """Nothing to log in to."""

    async def get(self, path: str) -> Dict[str, Any]:
        exchange = self._script.next(path)
        if exchange is None:
            raise ReplayMissError(f"no recorded answer for the classic API request {path}")
        if exchange.error is not None:
            raise replayed_error(exchange.error)
        response: Dict[str, Any] = copy.deepcopy(exchange.response)
        return response


__all__ = [
    "Exchange",
    "Recording",
    "RecordingNativeApi",
    "RecordingTransport",
    "ReplayMissError",
    "ReplayNativeApi",
    "ReplayTransport",
    "envelope_from_dict",
    "envelope_to_dict",
    "replayed_error",
]

"""Change events: what changed between two readings of the site.

:func:`compare_snapshots` compares two :class:`~aiopytedapi.SiteSnapshot`
readings and lists the changes as :class:`SiteEvent`. It is pure (no I/O), for
an application that already polls the gateway itself. :class:`SiteWatcher`
polls a :class:`~aiopytedapi.Powerwall` and delivers the events to listeners
or an async iterator, for scripts.

A value that is unknown on either side (None, an unknown grid state, an empty
firmware version, alerts that weren't read) never makes an event, so a partial
reading can't make a setting seem to change.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, Dict, List, Optional

from ._sync import LazyLock
from .exceptions import TedapiError
from .snapshot import GridState, SiteSnapshot

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .powerwall import Powerwall

_LOGGER = logging.getLogger(__name__)

#: Reserve changes smaller than this (in %) are float noise, not events.
RESERVE_TOLERANCE = 0.05


class EventType(str, Enum):
    """What kind of change an event reports."""

    GRID_STATE_CHANGED = "grid_state_changed"
    ALERT_RAISED = "alert_raised"
    ALERT_CLEARED = "alert_cleared"
    FIRMWARE_CHANGED = "firmware_changed"
    MODE_CHANGED = "mode_changed"
    RESERVE_CHANGED = "reserve_changed"
    GRID_CHARGING_CHANGED = "grid_charging_changed"
    GRID_EXPORT_CHANGED = "grid_export_changed"
    #: The connection moved between the home network and the Wi-Fi failover.
    CONNECTION_PATH_CHANGED = "connection_path_changed"
    GATEWAY_UNREACHABLE = "gateway_unreachable"
    GATEWAY_REACHABLE = "gateway_reachable"


@dataclass(frozen=True)
class SiteEvent:
    """One change. ``before`` is the old value (None where it doesn't apply,
    such as a raised alert), ``after`` the new one; for the alert events it is
    the alert's name."""

    type: EventType
    before: Any
    after: Any

    def to_dict(self) -> Dict[str, Any]:
        """The event as JSON-ready values."""

        def plain(value: Any) -> Any:
            return value.value if isinstance(value, Enum) else value

        return {"type": self.type.value, "before": plain(self.before), "after": plain(self.after)}


def _known(value: Any) -> bool:
    return value is not None and value != ""


def compare_snapshots(before: SiteSnapshot, after: SiteSnapshot) -> List[SiteEvent]:
    """The changes from ``before`` to ``after``, in the order of
    :class:`EventType` (alerts sorted by name). Does no I/O.

    A value that is unknown on either side gives no event. Alert events need
    the alerts to have been read on both sides; the reserve counts as changed
    from 0.05 % up."""
    events: List[SiteEvent] = []

    if GridState.UNKNOWN not in (before.grid_state, after.grid_state) and before.grid_state != after.grid_state:
        events.append(SiteEvent(EventType.GRID_STATE_CHANGED, before.grid_state, after.grid_state))

    if before.alerts is not None and after.alerts is not None:
        old, new = set(before.alerts), set(after.alerts)
        events.extend(SiteEvent(EventType.ALERT_RAISED, None, name) for name in sorted(new - old))
        events.extend(SiteEvent(EventType.ALERT_CLEARED, None, name) for name in sorted(old - new))

    if _known(before.firmware) and _known(after.firmware) and before.firmware != after.firmware:
        events.append(SiteEvent(EventType.FIRMWARE_CHANGED, before.firmware, after.firmware))

    if _known(before.mode) and _known(after.mode) and before.mode != after.mode:
        events.append(SiteEvent(EventType.MODE_CHANGED, before.mode, after.mode))

    if (
        before.reserve is not None
        and after.reserve is not None
        and abs(before.reserve - after.reserve) >= RESERVE_TOLERANCE
    ):
        events.append(SiteEvent(EventType.RESERVE_CHANGED, before.reserve, after.reserve))

    if (
        before.grid_charging is not None
        and after.grid_charging is not None
        and before.grid_charging != after.grid_charging
    ):
        events.append(SiteEvent(EventType.GRID_CHARGING_CHANGED, before.grid_charging, after.grid_charging))

    if _known(before.grid_export) and _known(after.grid_export) and before.grid_export != after.grid_export:
        events.append(SiteEvent(EventType.GRID_EXPORT_CHANGED, before.grid_export, after.grid_export))

    return events


def _path(lan_failed: bool) -> str:
    return "wifi" if lan_failed else "home_network"


class SiteWatcher:
    """Polls a :class:`~aiopytedapi.Powerwall` and reports what changed.

    The first successful poll only sets the baseline. A read that fails with a
    library error, an ``OSError`` or a timeout counts as a failed poll; after
    ``unreachable_after`` in a row one ``GATEWAY_UNREACHABLE`` event is made,
    and the next successful poll makes one ``GATEWAY_REACHABLE`` event,
    followed by the changes that happened during the outage (the baseline is
    kept meanwhile). Any other exception is a bug and propagates.

    ``interval`` (seconds) must be greater than 0 and at least the Powerwall's
    ``cache_seconds``; ``alerts`` says whether the snapshot reads the alerts
    (the vitals); ``unreachable_after`` must be at least 1. ValueError
    otherwise."""

    def __init__(
        self,
        powerwall: Powerwall,
        *,
        interval: float = 10.0,
        alerts: bool = True,
        unreachable_after: int = 3,
    ) -> None:
        if interval <= 0:
            raise ValueError("interval must be greater than 0")
        if interval < powerwall.cache_seconds:
            raise ValueError("interval must be at least the Powerwall's cache_seconds")
        if unreachable_after < 1:
            raise ValueError("unreachable_after must be at least 1")
        self._powerwall = powerwall
        self._interval = interval
        self._alerts = alerts
        self._unreachable_after = unreachable_after
        self._listeners: List[Callable[[SiteEvent], Any]] = []
        self._lock = LazyLock()
        self._snapshot: Optional[SiteSnapshot] = None
        self._reachable: Optional[bool] = None
        self._failures = 0
        self._lan_failed: Optional[bool] = None

    @property
    def last_snapshot(self) -> Optional[SiteSnapshot]:
        """The last successful reading, or None before one."""
        return self._snapshot

    @property
    def reachable(self) -> Optional[bool]:
        """False once the gateway has been unreachable for ``unreachable_after``
        polls in a row, True after a read worked again, None before the first
        outcome."""
        return self._reachable

    def add_listener(self, listener: Callable[[SiteEvent], Any]) -> Callable[[], None]:
        """Call ``listener(event)`` for each event, in the order listeners
        were added. A listener may be a coroutine function (it is awaited). A
        listener that raises is logged and doesn't stop the others. Listeners
        run before :meth:`poll` returns: one that calls :meth:`poll` itself
        would wait forever. Returns a function that removes the listener
        (calling it again does nothing)."""
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    async def poll(self) -> List[SiteEvent]:
        """Read once, compare with the previous reading, deliver the events to
        the listeners and return them. Calls don't overlap: a second call
        waits for the first."""
        async with self._lock:
            events = await self._read()
            for event in events:
                await self._deliver(event)
            return events

    async def _read(self) -> List[SiteEvent]:
        try:
            snapshot = await self._powerwall.snapshot(alerts=self._alerts)
        except (TedapiError, OSError, asyncio.TimeoutError) as err:
            self._failures += 1
            if self._failures == self._unreachable_after:
                self._reachable = False
                return [SiteEvent(EventType.GATEWAY_UNREACHABLE, None, type(err).__name__)]
            return []

        events: List[SiteEvent] = []
        if self._reachable is False:
            events.append(SiteEvent(EventType.GATEWAY_REACHABLE, None, None))
        self._reachable = True
        self._failures = 0
        if self._snapshot is not None:
            events.extend(compare_snapshots(self._snapshot, snapshot))
        lan_failed = bool(self._powerwall.lan_failed)
        if self._lan_failed is not None and lan_failed != self._lan_failed:
            events.append(SiteEvent(EventType.CONNECTION_PATH_CHANGED, _path(self._lan_failed), _path(lan_failed)))
        self._lan_failed = lan_failed
        self._snapshot = snapshot
        return events

    async def _deliver(self, event: SiteEvent) -> None:
        for listener in list(self._listeners):
            try:
                result = listener(event)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                # The event's values are left out of the log on purpose.
                _LOGGER.error("An event listener failed on %s", event.type.value, exc_info=True)

    async def run(self) -> None:
        """Poll every ``interval`` seconds (measured from the end of one poll
        to the start of the next) until cancelled."""
        while True:
            await self.poll()
            await asyncio.sleep(self._interval)

    async def events(self) -> AsyncIterator[SiteEvent]:
        """An async generator that polls like :meth:`run` and yields each
        event. Closing it (``aclose()`` or leaving an ``async for``) removes
        its listener and stops polling."""
        queue: asyncio.Queue[SiteEvent] = asyncio.Queue()
        remove = self.add_listener(queue.put_nowait)
        try:
            while True:
                await self.poll()
                while not queue.empty():
                    yield queue.get_nowait()
                await asyncio.sleep(self._interval)
        finally:
            remove()

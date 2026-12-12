"""compare_snapshots and SiteWatcher (aiopytedapi.events)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from typing import Any, List, Optional

import pytest

from aiopytedapi import (
    EventType,
    GatewayConnectionError,
    GridState,
    SiteEvent,
    SiteSnapshot,
    SiteWatcher,
    compare_snapshots,
)

from .fakes import FakeSession
from .test_powerwall import CONFIG, STATUS, StubClient, make

BASE = SiteSnapshot.from_payloads(STATUS, CONFIG, {}, alerts=["A"], firmware="1.0")


def snap(**changes: Any) -> SiteSnapshot:
    return dataclasses.replace(BASE, **changes)


def types(events: List[SiteEvent]) -> List[EventType]:
    return [event.type for event in events]


# ── compare_snapshots ────────────────────────────────────────────────


def test_base_snapshot_has_known_values() -> None:
    assert BASE.mode and BASE.reserve is not None and BASE.grid_charging is not None
    assert BASE.grid_export and BASE.grid_state is GridState.ON_GRID and BASE.alerts == ("A",)


def test_equal_snapshots_make_no_events() -> None:
    assert compare_snapshots(BASE, snap()) == []


def test_every_event_type() -> None:
    assert compare_snapshots(BASE, snap(grid_state=GridState.OFF_GRID)) == [
        SiteEvent(EventType.GRID_STATE_CHANGED, GridState.ON_GRID, GridState.OFF_GRID)
    ]
    assert compare_snapshots(BASE, snap(alerts=("A", "B"))) == [SiteEvent(EventType.ALERT_RAISED, None, "B")]
    assert compare_snapshots(BASE, snap(alerts=())) == [SiteEvent(EventType.ALERT_CLEARED, None, "A")]
    assert compare_snapshots(BASE, snap(firmware="2.0")) == [SiteEvent(EventType.FIRMWARE_CHANGED, "1.0", "2.0")]
    assert compare_snapshots(BASE, snap(mode="backup")) == [SiteEvent(EventType.MODE_CHANGED, BASE.mode, "backup")]
    assert compare_snapshots(BASE, snap(reserve=50.0)) == [SiteEvent(EventType.RESERVE_CHANGED, BASE.reserve, 50.0)]
    assert compare_snapshots(BASE, snap(grid_charging=not BASE.grid_charging)) == [
        SiteEvent(EventType.GRID_CHARGING_CHANGED, BASE.grid_charging, not BASE.grid_charging)
    ]
    assert compare_snapshots(BASE, snap(grid_export="never")) == [
        SiteEvent(EventType.GRID_EXPORT_CHANGED, BASE.grid_export, "never")
    ]


@pytest.mark.parametrize(
    ("field", "unknown"),
    [
        ("grid_state", GridState.UNKNOWN),
        ("firmware", None),
        ("firmware", ""),
        ("mode", None),
        ("reserve", None),
        ("grid_charging", None),
        ("grid_export", None),
        ("alerts", None),
    ],
)
def test_an_unknown_value_never_makes_an_event(field: str, unknown: Any) -> None:
    other: Any = {
        "grid_state": GridState.OFF_GRID,
        "firmware": "2.0",
        "mode": "backup",
        "reserve": 50.0,
        "grid_charging": not BASE.grid_charging,
        "grid_export": "never",
        "alerts": ("B",),
    }[field]
    assert compare_snapshots(snap(**{field: unknown}), snap(**{field: other})) == []
    assert compare_snapshots(snap(**{field: other}), snap(**{field: unknown})) == []
    assert compare_snapshots(snap(**{field: unknown}), snap(**{field: unknown})) == []


def test_alerts_read_on_one_side_only_make_no_alert_events() -> None:
    assert compare_snapshots(snap(alerts=None), snap(alerts=("A", "B"))) == []
    assert compare_snapshots(snap(alerts=("A", "B")), snap(alerts=None)) == []


def test_all_alerts_cleared_when_read_empty_on_both_sides() -> None:
    events = compare_snapshots(snap(alerts=("B", "A")), snap(alerts=()))
    assert events == [SiteEvent(EventType.ALERT_CLEARED, None, "A"), SiteEvent(EventType.ALERT_CLEARED, None, "B")]


def test_reserve_within_tolerance_makes_no_event() -> None:
    assert compare_snapshots(snap(reserve=20.0), snap(reserve=20.04)) == []
    assert types(compare_snapshots(snap(reserve=20.0), snap(reserve=20.1))) == [EventType.RESERVE_CHANGED]


def test_order_is_deterministic() -> None:
    before = snap(alerts=("A", "C"), firmware="1", mode="x", reserve=10.0, grid_charging=False, grid_export="a")
    after = snap(
        grid_state=GridState.OFF_GRID,
        alerts=("D", "B"),
        firmware="2",
        mode="y",
        reserve=30.0,
        grid_charging=True,
        grid_export="b",
    )
    events = compare_snapshots(before, after)
    assert types(events) == [
        EventType.GRID_STATE_CHANGED,
        EventType.ALERT_RAISED,
        EventType.ALERT_RAISED,
        EventType.ALERT_CLEARED,
        EventType.ALERT_CLEARED,
        EventType.FIRMWARE_CHANGED,
        EventType.MODE_CHANGED,
        EventType.RESERVE_CHANGED,
        EventType.GRID_CHARGING_CHANGED,
        EventType.GRID_EXPORT_CHANGED,
    ]
    assert [e.after for e in events if e.type is EventType.ALERT_RAISED] == ["B", "D"]
    assert [e.after for e in events if e.type is EventType.ALERT_CLEARED] == ["A", "C"]
    assert events == compare_snapshots(before, after)


def test_event_to_dict_is_json_ready() -> None:
    event = SiteEvent(EventType.GRID_STATE_CHANGED, GridState.ON_GRID, GridState.OFF_GRID)
    assert json.loads(json.dumps(event.to_dict())) == {
        "type": "grid_state_changed",
        "before": "on_grid",
        "after": "off_grid",
    }
    assert SiteEvent(EventType.ALERT_RAISED, None, "X").to_dict() == {
        "type": "alert_raised",
        "before": None,
        "after": "X",
    }


# ── SiteWatcher ──────────────────────────────────────────────────────


class FakePowerwall:
    """Answers snapshot() from a script: a SiteSnapshot is returned, an exception raised."""

    def __init__(self, *script: Any, cache_seconds: float = 0.0) -> None:
        self.script = list(script)
        self.cache_seconds = cache_seconds
        self.lan_failed = False
        self.calls: List[bool] = []
        self.gate: Optional[asyncio.Event] = None
        self.three_calls = asyncio.Event()
        self.active = 0
        self.max_active = 0

    async def snapshot(self, alerts: bool = True, force: bool = False) -> SiteSnapshot:
        self.calls.append(alerts)
        if len(self.calls) >= 3:
            self.three_calls.set()
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.gate is not None:
                await self.gate.wait()
            item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
            if isinstance(item, BaseException):
                raise item
            return item  # type: ignore[no-any-return]
        finally:
            self.active -= 1


def watcher(*script: Any, **kwargs: Any) -> tuple[SiteWatcher, FakePowerwall]:
    fake = FakePowerwall(*script, cache_seconds=kwargs.pop("cache_seconds", 0.0))
    return SiteWatcher(fake, **kwargs), fake  # type: ignore[arg-type]


async def test_first_poll_sets_the_baseline_without_events() -> None:
    w, _fake = watcher(BASE, snap(mode="backup"))
    assert (w.reachable, w.last_snapshot) == (None, None)
    assert await w.poll() == []
    assert (w.reachable, w.last_snapshot) == (True, BASE)
    assert [e.type for e in await w.poll()] == [EventType.MODE_CHANGED]
    assert w.last_snapshot == snap(mode="backup")


async def test_poll_passes_the_alerts_option() -> None:
    w, fake = watcher(BASE, alerts=False)
    await w.poll()
    assert fake.calls == [False]


async def test_events_reach_listeners_in_order_and_sync_and_async() -> None:
    w, _ = watcher(BASE, snap(mode="backup", reserve=50.0))
    seen: List[Any] = []

    def sync(event: SiteEvent) -> None:
        seen.append(("sync", event.type))

    async def asynchronous(event: SiteEvent) -> None:
        await asyncio.sleep(0)
        seen.append(("async", event.type))

    w.add_listener(sync)
    w.add_listener(asynchronous)
    await w.poll()
    events = await w.poll()
    assert seen == [
        ("sync", EventType.MODE_CHANGED),
        ("async", EventType.MODE_CHANGED),
        ("sync", EventType.RESERVE_CHANGED),
        ("async", EventType.RESERVE_CHANGED),
    ]
    assert len(events) == 2


async def test_unreachable_only_after_n_failures_and_only_once() -> None:
    err = GatewayConnectionError("secret-host")
    w, _ = watcher(BASE, err, err, err, err, unreachable_after=3)
    await w.poll()
    assert await w.poll() == [] and w.reachable is True
    assert await w.poll() == []
    assert await w.poll() == [SiteEvent(EventType.GATEWAY_UNREACHABLE, None, "GatewayConnectionError")]
    assert w.reachable is False
    assert await w.poll() == []


async def test_a_success_resets_the_failure_count() -> None:
    err = OSError("x")
    w, _ = watcher(BASE, err, err, BASE, err, err, BASE, unreachable_after=3)
    for _ in range(7):
        assert await w.poll() == []
    assert w.reachable is True


async def test_timeout_counts_as_a_failure() -> None:
    w, _ = watcher(asyncio.TimeoutError(), unreachable_after=1)
    assert [e.after for e in await w.poll()] == ["TimeoutError"]


async def test_reachable_then_the_changes_from_during_the_outage() -> None:
    err = GatewayConnectionError("x")
    w, _ = watcher(BASE, err, snap(mode="backup"), unreachable_after=1)
    await w.poll()
    assert types(await w.poll()) == [EventType.GATEWAY_UNREACHABLE]
    assert w.last_snapshot == BASE  # the baseline is kept
    events = await w.poll()
    assert types(events) == [EventType.GATEWAY_REACHABLE, EventType.MODE_CHANGED]
    assert w.reachable is True


async def test_reachable_without_a_baseline_has_no_changes() -> None:
    w, _ = watcher(OSError("x"), BASE, unreachable_after=1)
    assert types(await w.poll()) == [EventType.GATEWAY_UNREACHABLE]
    assert types(await w.poll()) == [EventType.GATEWAY_REACHABLE]


async def test_connection_path_event() -> None:
    w, fake = watcher(BASE)
    await w.poll()
    fake.lan_failed = True
    assert await w.poll() == [SiteEvent(EventType.CONNECTION_PATH_CHANGED, "home_network", "wifi")]
    assert await w.poll() == []
    fake.lan_failed = False
    assert await w.poll() == [SiteEvent(EventType.CONNECTION_PATH_CHANGED, "wifi", "home_network")]


async def test_a_raising_listener_is_logged_without_values_and_does_not_stop_others(
    caplog: pytest.LogCaptureFixture,
) -> None:
    w, _ = watcher(BASE, snap(firmware="SECRET-FW-9"))
    later: List[EventType] = []

    def bad(event: SiteEvent) -> None:
        raise RuntimeError("boom")

    w.add_listener(bad)
    w.add_listener(lambda event: later.append(event.type))
    await w.poll()
    with caplog.at_level(logging.ERROR, logger="aiopytedapi.events"):
        events = await w.poll()
    assert later == [EventType.FIRMWARE_CHANGED] and len(events) == 1
    assert "firmware_changed" in caplog.text
    assert "SECRET-FW-9" not in caplog.text and "1.0" not in caplog.text
    assert "RuntimeError" in caplog.text  # the traceback is there


async def test_a_listener_is_not_allowed_to_swallow_cancellation() -> None:
    w, _ = watcher(BASE, snap(mode="backup"))

    def cancel(event: SiteEvent) -> None:
        raise asyncio.CancelledError

    w.add_listener(cancel)
    await w.poll()
    with pytest.raises(asyncio.CancelledError):
        await w.poll()


async def test_remove_function_works_and_is_idempotent() -> None:
    w, _ = watcher(BASE, snap(mode="backup"))
    seen: List[SiteEvent] = []
    remove = w.add_listener(seen.append)
    remove()
    remove()
    await w.poll()
    await w.poll()
    assert seen == []


async def test_overlapping_polls_are_serialized() -> None:
    w, fake = watcher(BASE)
    fake.gate = asyncio.Event()
    first = asyncio.ensure_future(w.poll())
    second = asyncio.ensure_future(w.poll())
    await asyncio.sleep(0.01)
    assert fake.active == 1
    fake.gate.set()
    await asyncio.gather(first, second)
    assert fake.max_active == 1 and len(fake.calls) == 2


async def test_a_non_library_exception_propagates() -> None:
    w, _ = watcher(ValueError("bug"))
    with pytest.raises(ValueError, match="bug"):
        await w.poll()
    assert w.reachable is None


async def test_run_polls_repeatedly_and_stops_on_cancel() -> None:
    w, fake = watcher(BASE, interval=0.001)
    task = asyncio.ensure_future(w.run())
    await asyncio.wait_for(fake.three_calls.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert task.cancelled()


async def test_run_sleeps_the_interval_between_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    w, fake = watcher(BASE, interval=7.0)
    sleeps: List[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr("aiopytedapi.events.asyncio.sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await w.run()
    assert sleeps == [7.0, 7.0] and len(fake.calls) == 2


async def test_events_yields_and_cleans_up_when_closed() -> None:
    w, fake = watcher(BASE, snap(mode="backup"), interval=0.001)
    before = asyncio.all_tasks()
    stream = w.events()
    first = await stream.__anext__()
    assert first.type is EventType.MODE_CHANGED
    assert len(w._listeners) == 1
    await stream.aclose()  # type: ignore[attr-defined]
    assert w._listeners == []
    calls = len(fake.calls)
    await asyncio.sleep(0.01)
    assert len(fake.calls) == calls  # polling stopped
    assert asyncio.all_tasks() == before


async def test_events_stops_on_break() -> None:
    w, _ = watcher(BASE, snap(mode="backup"), interval=0.001)
    stream = w.events()
    async for event in stream:
        assert event.type is EventType.MODE_CHANGED
        break
    await stream.aclose()  # type: ignore[attr-defined]  # what the event loop does for a dropped generator
    assert w._listeners == []


@pytest.mark.parametrize(
    "kwargs",
    [{"interval": 0}, {"interval": -1.0}, {"interval": 1.0, "cache_seconds": 5.0}, {"unreachable_after": 0}],
)
def test_invalid_inputs(kwargs: Any) -> None:
    cache = kwargs.pop("cache_seconds", 0.0)
    with pytest.raises(ValueError, match=r"interval|unreachable_after"):
        SiteWatcher(FakePowerwall(BASE, cache_seconds=cache), **kwargs)  # type: ignore[arg-type]


def test_interval_equal_to_cache_seconds_is_allowed() -> None:
    SiteWatcher(FakePowerwall(BASE, cache_seconds=5.0), interval=5.0)  # type: ignore[arg-type]


async def test_powerwall_watch(mock_http: FakeSession, key: Any) -> None:
    pw = make(mock_http, key, StubClient(CONFIG, STATUS))
    w = pw.watch(interval=20.0, alerts=False)
    assert isinstance(w, SiteWatcher)
    assert w._interval == 20.0 and w._alerts is False
    with pytest.raises(ValueError, match="cache_seconds"):
        pw.watch(interval=1.0)  # below the default cache_seconds of 5

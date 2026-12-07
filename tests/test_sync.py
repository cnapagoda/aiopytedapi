"""Objects built before the event loop runs (aiopytedapi._sync)."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from aiopytedapi import NativeApi, Powerwall, RsaKey, TedapiClient
from aiopytedapi._sync import LazyLock

from .conftest import DIN, HOST, FakeTransport
from .fakes import FakeSession


def test_objects_built_before_the_loop_work_in_any_loop(mock_http: FakeSession, key: RsaKey) -> None:
    # Python 3.9 ties an asyncio.Lock to the loop current when it is made:
    # nothing here may make one before a request runs.
    client = TedapiClient(FakeTransport())
    Powerwall(mock_http, HOST, key=key, gw_pwd="ABCDEFGHIJ")  # type: ignore[arg-type]
    NativeApi(mock_http, HOST, "FGHIJ")  # type: ignore[arg-type]
    lock = LazyLock()
    assert not lock.locked()

    async def use() -> str:
        async with lock:
            assert lock.locked()
        first, second = await asyncio.gather(client.connect(), client.connect())
        assert first == second
        return first

    def two_loops() -> bool:
        return asyncio.run(use()) == asyncio.run(use()) == DIN

    # In a thread of its own, so this thread's event loop is left alone.
    with ThreadPoolExecutor(max_workers=1) as executor:
        assert executor.submit(two_loops).result()
    assert not lock.locked()

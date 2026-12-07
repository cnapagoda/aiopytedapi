"""Locking helpers."""

from __future__ import annotations

import asyncio
from types import TracebackType
from typing import Optional, Type


class LazyLock:
    """An :class:`asyncio.Lock` made on first use.

    Python 3.9 ties a Lock to the event loop that is current when the Lock is
    made, so an object that makes one in ``__init__`` can't be built before
    the loop that will use it is running. This one is made inside the loop."""

    def __init__(self) -> None:
        self._lock: Optional[asyncio.Lock] = None

    def locked(self) -> bool:
        return self._lock is not None and self._lock.locked()

    async def __aenter__(self) -> None:
        if self._lock is None:
            self._lock = asyncio.Lock()
        await self._lock.acquire()

    async def __aexit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        assert self._lock is not None  # noqa: S101 - entered first
        self._lock.release()

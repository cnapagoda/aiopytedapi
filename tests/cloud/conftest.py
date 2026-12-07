"""Cloud test fixtures: ``mock_http`` here is a :class:`MockTesla` (an httpx
client on a mock transport), not the aiohttp FakeSession of tests/conftest.py."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from .helpers import MockTesla


@pytest.fixture
async def mock_http() -> AsyncIterator[MockTesla]:
    mock = MockTesla()
    yield mock
    await mock.client.aclose()

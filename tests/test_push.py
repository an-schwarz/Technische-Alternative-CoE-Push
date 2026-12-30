"""Test the push updates against a real HTTP server."""

import asyncio
from collections.abc import AsyncGenerator
from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aiohttp import ClientSession, web

from custom_components.ta_coe.push import PushListener

REGULAR = timedelta(minutes=1)
FAST = timedelta(seconds=0.2)


class FakeServer:
    """CoE server with an event stream."""

    def __init__(self) -> None:
        self.connected = asyncio.Event()
        self.stream: web.StreamResponse | None = None
        self.close = asyncio.Event()

    async def handle(self, request: web.Request) -> web.StreamResponse:
        self.close.clear()
        self.stream = web.StreamResponse()
        await self.stream.prepare(request)
        self.connected.set()
        await self.close.wait()
        return self.stream

    async def send(self, can_id: int) -> None:
        await self.stream.write(
            f'event: update\ndata: {{"can_id": {can_id}}}\n\n'.encode()
        )


async def _start(app: web.Application) -> tuple[web.AppRunner, str]:
    runner = web.AppRunner(app, shutdown_timeout=0.1)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    return runner, f"http://127.0.0.1:{runner.addresses[0][1]}"


@pytest.fixture
def coordinator() -> Mock:
    """Return a coordinator that only counts refreshes."""
    return Mock(update_interval=REGULAR, async_refresh=AsyncMock())


@pytest.fixture
async def server(
    socket_enabled: None, coordinator: Mock
) -> AsyncGenerator[FakeServer]:
    """Run a connected listener."""
    fake = FakeServer()
    app = web.Application()
    app.router.add_get("/events", fake.handle)
    runner, url = await _start(app)

    async with ClientSession() as session:
        push = PushListener(session, url, [5], coordinator, FAST)
        tasks = [
            asyncio.create_task(push.listen_loop()),
            asyncio.create_task(push.refresh_loop()),
        ]
        await asyncio.wait_for(fake.connected.wait(), 2)
        await asyncio.sleep(0.3)
        # Initial refresh after connecting
        assert coordinator.async_refresh.await_count == 1
        coordinator.async_refresh.reset_mock()

        yield fake

        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    fake.close.set()
    await runner.cleanup()


async def test_event_refreshes_immediately(
    server: FakeServer, coordinator: Mock
) -> None:
    """Test that an event triggers a refresh without delay."""
    await server.send(5)
    await asyncio.sleep(0.05)
    assert coordinator.async_refresh.await_count == 1
    assert coordinator.update_interval is None


async def test_event_of_other_node_is_ignored(
    server: FakeServer, coordinator: Mock
) -> None:
    """Test that events of not configured CAN-IDs are ignored."""
    await server.send(6)
    await asyncio.sleep(0.05)
    assert coordinator.async_refresh.await_count == 0


async def test_burst_is_throttled_but_not_lost(
    server: FakeServer, coordinator: Mock
) -> None:
    """Test that a burst leads to one immediate and one trailing refresh."""
    for _ in range(10):
        await server.send(5)
        await asyncio.sleep(0.005)
    assert coordinator.async_refresh.await_count == 1
    await asyncio.sleep(0.5)
    assert coordinator.async_refresh.await_count == 2


async def test_event_during_refresh_is_not_lost(
    server: FakeServer, coordinator: Mock
) -> None:
    """Test that an event during a running refresh leads to another one."""
    release = asyncio.Event()
    coordinator.async_refresh.side_effect = release.wait
    await server.send(5)
    await asyncio.sleep(0.05)
    await server.send(5)
    await asyncio.sleep(0.05)
    release.set()
    await asyncio.sleep(0.4)
    assert coordinator.async_refresh.await_count == 2


async def test_reconnect(server: FakeServer, coordinator: Mock) -> None:
    """Test that a closed stream is opened again and values are refreshed."""
    server.connected.clear()
    server.close.set()
    await asyncio.wait_for(server.connected.wait(), 3)
    await asyncio.sleep(0.05)
    assert coordinator.async_refresh.await_count == 1


async def test_fallback_to_fast_polling(
    socket_enabled: None, coordinator: Mock
) -> None:
    """Test that a server without push support is polled quickly."""
    runner, url = await _start(web.Application())
    async with ClientSession() as session:
        push = PushListener(session, url, [5], coordinator, FAST)
        with patch("custom_components.ta_coe.push._LOGGER.warning") as warning:
            task = asyncio.create_task(push.listen_loop())
            await asyncio.sleep(0.2)
            warning.assert_called_once()
        assert coordinator.update_interval == FAST
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    await runner.cleanup()


async def test_failed_refresh_is_repeated(
    server: FakeServer, coordinator: Mock
) -> None:
    """Test that a failed refresh is repeated without a new event."""
    coordinator.last_update_success = False
    with patch("custom_components.ta_coe.push.FAILED_RETRY_SECONDS", 0.1):
        await server.send(5)
        await asyncio.sleep(0.5)
    assert coordinator.async_refresh.await_count == 2


async def test_polling_while_server_is_unreachable(
    socket_enabled: None, coordinator: Mock
) -> None:
    """Test that the regular polling is active without a connection."""
    coordinator.update_interval = REGULAR
    runner, url = await _start(web.Application())
    await runner.cleanup()
    async with ClientSession() as session:
        push = PushListener(session, url, [5], coordinator, FAST)
        coordinator.update_interval = None
        task = asyncio.create_task(push.listen_loop())
        await asyncio.sleep(0.2)
        assert coordinator.update_interval == REGULAR
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_same_cycle_as_events_does_not_add_delay() -> None:
    """Test that the delay does not grow if events come with the minimum interval."""
    interval = 0.1
    refreshes = []

    async def refresh() -> None:
        refreshes.append(asyncio.get_running_loop().time())
        await asyncio.sleep(0.02)

    coordinator = Mock(async_refresh=refresh, last_update_success=True)
    push = PushListener(
        None, "http://x", [5], coordinator, timedelta(seconds=interval)
    )
    task = asyncio.create_task(push.refresh_loop())
    start = asyncio.get_running_loop().time()

    count = 30
    for i in range(count):
        await asyncio.sleep(start + i * interval - asyncio.get_running_loop().time())
        push._handle_data(b'{"can_id": 5}')
    await asyncio.sleep(2 * interval)
    task.cancel()

    assert len(refreshes) == count
    assert max(t - start - i * interval for i, t in enumerate(refreshes)) < 0.05

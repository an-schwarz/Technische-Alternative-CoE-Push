"""Fetch new values as soon as the CoE server reports a CoE message."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterable
from datetime import timedelta
from http import HTTPStatus

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import _LOGGER
from .coordinator import CoEDataUpdateCoordinator

EVENTS_PATH = "/events"

# The server sends a heartbeat every 15 seconds
STREAM_TIMEOUT = ClientTimeout(total=None, sock_connect=10, sock_read=45)

RECONNECT_MIN_SECONDS = 1
RECONNECT_MAX_SECONDS = 30
UNSUPPORTED_RETRY_SECONDS = 300
FAILED_RETRY_SECONDS = 5

# Lateness, as a share of the interval, that does not move the schedule
SCHEDULE_TOLERANCE = 0.1


class PushUnsupportedError(Exception):
    """Raised when the CoE server has no push endpoint."""


class PushListener:
    """Refresh the coordinator on every event of the CoE server.

    Nothing is polled while connected. If the connection can not be
    established, the values are polled with the regular interval. If the server
    does not support events, they are polled with the minimum update interval.
    """

    def __init__(
        self,
        session: ClientSession,
        host: str,
        can_ids: Iterable[int],
        coordinator: CoEDataUpdateCoordinator,
        min_interval: timedelta,
    ) -> None:
        """Initialize."""
        self._session = session
        self._url = f"{host.rstrip('/')}{EVENTS_PATH}"
        self._can_ids = set(can_ids)
        self._coordinator = coordinator
        self._min_interval = min_interval
        self._regular_interval = coordinator.update_interval
        self._new_data = asyncio.Event()

    async def refresh_loop(self) -> None:
        """Refresh immediately on new data, but not faster than allowed.

        An event that arrives during a refresh or the pause afterwards is
        remembered, so the latest value is never lost.
        """
        loop = asyncio.get_running_loop()
        interval = self._min_interval.total_seconds()
        allowed_at = loop.time()

        while True:
            await self._new_data.wait()

            # Count from the planned start, not from the end of the refresh.
            # Otherwise the delay would grow with every event if the TA sends
            # with the same cycle, until a value is skipped.
            now = loop.time()
            if now - allowed_at > interval * SCHEDULE_TOLERANCE:
                allowed_at = now
            allowed_at += interval

            self._new_data.clear()
            await self._coordinator.async_refresh()
            await asyncio.sleep(max(0, allowed_at - loop.time()))

            if not self._coordinator.last_update_success:
                # Without polling nothing else would repeat a failed refresh
                await asyncio.sleep(FAILED_RETRY_SECONDS)
                self._new_data.set()

    async def listen_loop(self) -> None:
        """Keep the event stream open."""
        delay = RECONNECT_MIN_SECONDS

        while True:
            try:
                await self._listen()
            except PushUnsupportedError:
                if self._coordinator.update_interval != self._min_interval:
                    _LOGGER.warning(
                        "The CoE server does not support push notifications. "
                        "Polling every %s seconds instead",
                        self._min_interval.total_seconds(),
                    )
                self._set_poll_interval(self._min_interval)
                await asyncio.sleep(UNSUPPORTED_RETRY_SECONDS)
                continue
            except (ClientError, TimeoutError) as err:
                _LOGGER.debug("Event stream failed: %r", err)
                if self._coordinator.update_interval != self._regular_interval:
                    self._set_poll_interval(self._regular_interval)
            else:
                # The stream was open, so start over with a short delay
                delay = RECONNECT_MIN_SECONDS

            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX_SECONDS)

    def _set_poll_interval(self, interval: timedelta | None) -> None:
        """Change the polling interval and refresh to apply it."""
        self._coordinator.update_interval = interval
        self._new_data.set()

    async def _listen(self) -> None:
        """Handle events until the stream ends."""
        async with self._session.get(self._url, timeout=STREAM_TIMEOUT) as response:
            if response.status == HTTPStatus.NOT_FOUND:
                raise PushUnsupportedError
            response.raise_for_status()

            _LOGGER.info("Connected to the push notifications of the CoE server")
            # Also fetches everything that was missed while disconnected
            self._set_poll_interval(None)

            try:
                async for line in response.content:
                    if line.startswith(b"data:"):
                        self._handle_data(line.removeprefix(b"data:"))
            except (ClientError, TimeoutError) as err:
                _LOGGER.debug("Event stream interrupted: %r", err)

            _LOGGER.info("Push notifications of the CoE server disconnected")

    def _handle_data(self, raw: bytes) -> None:
        """Handle the data of a single event."""
        try:
            can_id = json.loads(raw)["can_id"]
        except (ValueError, KeyError, TypeError):
            _LOGGER.warning("Received invalid event from CoE server: %s", raw)
            return

        if can_id in self._can_ids:
            self._new_data.set()

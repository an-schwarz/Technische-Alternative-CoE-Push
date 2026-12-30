"""CoE server value refresh task."""
import asyncio
from contextlib import suppress

from .const import _LOGGER


class RefreshTask:
    """Handle the refresh of values to the CoE server."""

    def __init__(self, sender):
        """Initialize."""
        self._sender = sender
        self.is_started = False
        self._task = None

    async def start(self):
        """Start the task."""
        _LOGGER.debug("Try to start refresh task")
        if not self.is_started:
            self.is_started = True
            # Start task to call func periodically:
            self._task = asyncio.ensure_future(self._run())

    async def stop(self):
        """Stop the task."""
        _LOGGER.debug("Try to stop refresh task")
        if self.is_started:
            self.is_started = False
            # Stop task and await it stopped:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task

    async def _run(self):
        """Run action."""
        _LOGGER.info("Refresh task started")
        while True:
            await asyncio.sleep(10 * 60)
            if not self._sender.has_entities():
                continue

            # Do not hold back other values any longer for missing entities
            self._sender.stop_waiting()
            try:
                await self._sender.update()
            except Exception as err:  # ruff: ignore[blind-except]
                # The task must survive, e.g. when the add-on is restarting
                _LOGGER.warning("Could not resend the values to the server: %s", err)

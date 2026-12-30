"""CoE client that knows which channels the server has really received."""

from __future__ import annotations

from typing import Any

from ta_cmi import ChannelMode, CoE, CoEChannel


class CoEClient(CoE):
    """Keep the last value of channels the server has not received yet.

    After a restart the server learns the channels one by one and fills gaps
    with zeros. These must not be reported as real values.
    """

    # The original server does not mark placeholders
    _marks_placeholders = False

    def _extract_channels(
        self,
        can_id: int,
        mode: ChannelMode,
        raw_channels: list[dict[str, Any]],
    ) -> dict[int, CoEChannel]:
        """Extract the channels and replace placeholders."""
        previous = self.get_channels(can_id, mode)
        channels = super()._extract_channels(can_id, mode, raw_channels)

        for index, raw in enumerate(raw_channels, start=1):
            if raw.get("received", True):
                continue
            channels.pop(index, None)
            if index in previous:
                channels[index] = previous[index]

        # Channels behind the last one received so far are not in the list
        if any("received" in raw for raw in raw_channels):
            self._marks_placeholders = True

        if self._marks_placeholders:
            for index, channel in previous.items():
                if index > len(raw_channels):
                    channels[index] = channel

        return channels

"""CoE state sender to send values V1."""

from typing import Any

from ta_cmi import CoE, CoEChannel
from ta_cmi.const import UNITS_EN, ChannelMode

from custom_components.ta_coe.const import (
    CONF_ANALOG_ENTITIES,
    CONF_DIGITAL_ENTITIES,
    _LOGGER,
)
from custom_components.ta_coe.state_sender import AnalogValue, StateSender

# Number of digital and of analog channels in CoE V1
CHANNEL_COUNT = 32
DIGITAL_PER_PAGE = 16
ANALOG_PER_PAGE = 4


class StateSenderV1(StateSender):
    """Handle the transfer to the CoE server V1.

    V1 always transfers whole pages. While waiting, a page is held back until all
    of its entities have a value: the TA would take a placeholder for a real 0.
    """

    MAX_SLOT = CHANNEL_COUNT

    def __init__(self, coe: CoE, entity_config: dict[str, Any]):
        """Initialize."""
        super().__init__(coe, entity_config)

        self._init_digital_states()
        self._init_analog_states()

        self._waiting = False
        # Slots whose entities had no value so far
        self._missing_digital = set(self._digital_states)
        self._missing_analog = set(self._analog_states)

    def _init_digital_states(self) -> None:
        """Create an empty digital states dict."""
        for config in self._entity_config.get(CONF_DIGITAL_ENTITIES, []):
            if self._is_domain_digital(config.entity_id):
                for index in self._indexes_from_id[config.entity_id]:
                    self._digital_states[index] = False

    def _init_analog_states(self) -> None:
        """Create an empty analog states dict."""
        for config in self._entity_config.get(CONF_ANALOG_ENTITIES, []):
            if not self._is_domain_digital(config.entity_id):
                for index in self._indexes_from_id[config.entity_id]:
                    self._analog_states[index] = AnalogValue(0, "0")

    def start_waiting(self) -> None:
        """Hold back pages that contain entities without a value so far."""
        self._waiting = True

    def stop_waiting(self) -> None:
        """Send pages even if entities have no value."""
        if self._waiting and (self._missing_analog or self._missing_digital):
            _LOGGER.warning(
                "Entities without a value are now sent as 0 or off: %s",
                ", ".join(
                    config.entity_id
                    for key, missing in (
                        (CONF_ANALOG_ENTITIES, self._missing_analog),
                        (CONF_DIGITAL_ENTITIES, self._missing_digital),
                    )
                    for config in self._entity_config.get(key, [])
                    if str(config.id - 1) in missing
                ),
            )
        self._waiting = False

    def update_digital_manuel(self, entity_id: str, state: bool):
        """Update a digital state without sending update."""
        super().update_digital_manuel(entity_id, state)
        self._missing_digital.difference_update(self._indexes_from_id[entity_id])

    def update_analog_manuel(self, entity_id: str, state: float, unit: str):
        """Update analog state without sending update."""
        super().update_analog_manuel(entity_id, state, unit)
        self._missing_analog.difference_update(self._indexes_from_id[entity_id])

    def _is_held_back(self, missing: set[str], page: int, page_size: int) -> bool:
        """Check if a page (counted from 0) still waits for values."""
        return self._waiting and any(int(i) // page_size == page for i in missing)

    def _pages_of(self, entity_id: str, page_size: int) -> list[int]:
        """Return the pages (counted from 0) that contain an entity."""
        return sorted({int(i) // page_size for i in self._indexes_from_id[entity_id]})

    @staticmethod
    def _convert_unit_to_id(unit: str) -> str:
        """Convert the unit to an id."""
        unit_id: str = "0"
        for key, value in UNITS_EN.items():
            if unit == value:
                unit_id = key
                break

        if unit_id == "1":
            unit_id = "46"

        return unit_id

    def _build_digital_page(self):
        """Build the digital pages. Slots without an entity are sent as off."""
        return [
            CoEChannel(
                ChannelMode.DIGITAL, i, self._digital_states.get(str(i), False), ""
            )
            for i in range(CHANNEL_COUNT)
        ]

    async def _send_digital_page(self, page: int) -> None:
        """Send a digital page (counted from 0)."""
        if self._is_held_back(self._missing_digital, page, DIGITAL_PER_PAGE):
            _LOGGER.debug("Digital page %s waits for missing values", page)
            return

        first = page * DIGITAL_PER_PAGE
        channels = self._build_digital_page()[first : first + DIGITAL_PER_PAGE]
        await self._coe.send_digital_values(channels, page == 1)

    async def update_digital(self, entity_id: str, state: bool):
        """Update a digital state with sending update."""
        self.update_digital_manuel(entity_id, state)

        _LOGGER.debug(f"Send digital update to server: {entity_id}")

        for page in self._pages_of(entity_id, DIGITAL_PER_PAGE):
            await self._send_digital_page(page)

    def _build_analog_page(self) -> list[CoEChannel]:
        """Build the analog pages. Slots without an entity are sent as 0."""
        empty = AnalogValue(0, "0")
        states = [self._analog_states.get(str(i), empty) for i in range(CHANNEL_COUNT)]

        return [
            CoEChannel(
                ChannelMode.ANALOG, i, state.value, self._convert_unit_to_id(state.unit)
            )
            for i, state in enumerate(states)
        ]

    async def _send_analog_page(self, page: int) -> None:
        """Send an analog page (counted from 0)."""
        if self._is_held_back(self._missing_analog, page, ANALOG_PER_PAGE):
            _LOGGER.debug("Analog page %s waits for missing values", page + 1)
            return

        first = page * ANALOG_PER_PAGE
        channels = self._build_analog_page()[first : first + ANALOG_PER_PAGE]
        await self._coe.send_analog_values(channels, page + 1)

    async def update_analog(self, entity_id: str, state: float, unit: str):
        """Update an analog state with sending update."""
        self.update_analog_manuel(entity_id, state, unit)

        _LOGGER.debug(f"Send analog update to server: {entity_id}")

        for page in self._pages_of(entity_id, ANALOG_PER_PAGE):
            await self._send_analog_page(page)

    async def update(self):
        """Send all values to the server."""
        _LOGGER.debug(f"Send all {self.entity_count()} values to server")

        for page in range(CHANNEL_COUNT // ANALOG_PER_PAGE):
            await self._send_analog_page(page)

        for page in range(CHANNEL_COUNT // DIGITAL_PER_PAGE):
            await self._send_digital_page(page)

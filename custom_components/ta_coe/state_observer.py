"""CoE state observer to track state changes."""

import math

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, STATE_ON
from homeassistant.core import Event, HomeAssistant, State
from homeassistant.helpers.event import async_track_state_change_event
from ta_cmi import CoE

from .const import (
    ANALOG_DOMAINS,
    CONF_ANALOG_ENTITIES,
    CONF_DIGITAL_ENTITIES,
    DIGITAL_DOMAINS,
    TYPE_BINARY,
    TYPE_SENSOR,
    _LOGGER,
    ConfEntityToSend,
)
from .state_sender import StateSender


class StateObserver:
    """Handle state updates for configured entities."""

    def __init__(
        self,
        hass: HomeAssistant,
        coe: CoE,
        sender: StateSender,
        entity_config: dict[str, list[ConfEntityToSend]],
    ):
        """Initialize."""
        self._hass = hass
        self._coe = coe
        self._sender = sender
        self._entity_dict = entity_config
        self._entity_list = [
            x.entity_id
            for x in entity_config.get(CONF_ANALOG_ENTITIES, [])
            + entity_config.get(CONF_DIGITAL_ENTITIES, [])
        ]

        # Last sent values: digital as bool, analog as (value, unit)
        self._states = {TYPE_BINARY: {}, TYPE_SENSOR: {}}
        # Entities whose missing number was already logged
        self._not_numeric: set[str] = set()

        self._unsubscribe = async_track_state_change_event(
            self._hass, self._entity_list, self._update_listener
        )

    def unload(self) -> None:
        """Remove the state change listener."""
        self._unsubscribe()

    @staticmethod
    def _is_state_valid(state: str) -> bool:
        """Check if a state is valid."""
        return state not in ["unavailable", "unknown"]

    def _parse_state(self, state: State) -> tuple[float, str] | bool | None:
        """Return (value, unit) or the digital value. None if it can not be sent."""
        if not self._is_state_valid(state.state):
            return None

        if state.domain in DIGITAL_DOMAINS:
            return state.state == STATE_ON

        if state.domain not in ANALOG_DOMAINS:
            return None

        try:
            value = float(state.state)
        except ValueError:
            value = math.nan

        if not math.isfinite(value):
            if state.entity_id not in self._not_numeric:
                self._not_numeric.add(state.entity_id)
                _LOGGER.warning(
                    "%s is not sent to the CoE server: '%s' is not a number",
                    state.entity_id,
                    state.state,
                )
            return None

        self._not_numeric.discard(state.entity_id)
        return value, str(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT, ""))

    async def get_all_states(self) -> None:
        """Get all states from entities."""
        _LOGGER.debug("Update all states")

        for entity_id in self._entity_list:
            state = self._hass.states.get(entity_id)
            parsed = None if state is None else self._parse_state(state)

            if parsed is None:
                continue

            if isinstance(parsed, bool):
                self._states[TYPE_BINARY][entity_id] = parsed
                self._sender.update_digital_manuel(entity_id, parsed)
            else:
                self._states[TYPE_SENSOR][entity_id] = parsed
                self._sender.update_analog_manuel(entity_id, *parsed)

        await self._sender.update()

    async def _update_listener(self, event: Event) -> None:
        """Handle state updates."""
        new_state: State | None = event.data.get("new_state", None)
        parsed = None if new_state is None else self._parse_state(new_state)

        if parsed is None:
            return

        entity_id = new_state.entity_id
        states = self._states[TYPE_BINARY if isinstance(parsed, bool) else TYPE_SENSOR]

        # The event is also fired if only other attributes have changed
        if states.get(entity_id) == parsed:
            return

        _LOGGER.debug(f"Handle new state {entity_id}: {new_state.state}")

        states[entity_id] = parsed

        try:
            if isinstance(parsed, bool):
                await self._sender.update_digital(entity_id, parsed)
            else:
                await self._sender.update_analog(entity_id, *parsed)
        except Exception as err:  # ruff: ignore[blind-except]
            # Let the next event send the value, even if it is the same
            states.pop(entity_id, None)
            _LOGGER.warning("Could not send %s to the server: %s", entity_id, err)

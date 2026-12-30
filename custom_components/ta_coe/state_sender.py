"""CoE state sender base."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from ta_cmi import CoE

from custom_components.ta_coe.const import (
    CONF_ANALOG_ENTITIES,
    CONF_DIGITAL_ENTITIES,
    DIGITAL_DOMAINS,
    _LOGGER,
    ConfEntityToSend,
)


@dataclass
class AnalogValue:
    value: float
    unit: str


class StateSender(ABC):
    """Base class to handle the transfer to the CoE server."""

    # Highest slot the CoE version can transfer
    MAX_SLOT: int | None = None

    def __init__(self, coe: CoE, entity_config: dict[str, list[ConfEntityToSend]]):
        """Initialize."""
        self._coe = coe

        self._entity_config = entity_config
        # An entity can be used in several slots
        self._indexes_from_id: dict[str, list[str]] = {}

        self._digital_states: dict[str, bool] = {}
        self._analog_states: dict[str, AnalogValue] = {}

        self._init_generate_id_mapping()

    def _init_generate_id_mapping(self) -> None:
        """Create the entity index mapping."""

        for entity in [
            *self._entity_config.get(CONF_ANALOG_ENTITIES, []),
            *self._entity_config.get(CONF_DIGITAL_ENTITIES, []),
        ]:
            indexes = self._indexes_from_id.setdefault(entity.entity_id, [])

            if self.MAX_SLOT is not None and entity.id > self.MAX_SLOT:
                _LOGGER.warning(
                    "%s is not sent: slot %s is above the limit of %s slots",
                    entity.entity_id,
                    entity.id,
                    self.MAX_SLOT,
                )
                continue

            index = str(entity.id - 1)
            if index not in indexes:
                indexes.append(index)

    @staticmethod
    def _is_domain_digital(entity_id: str) -> bool:
        """Check if an entity domain is digital."""
        domain = entity_id[0 : entity_id.find(".")]
        return domain in DIGITAL_DOMAINS

    def has_entities(self) -> bool:
        """Check if the sender has entities in the entity_list"""
        return (
            len(self._entity_config[CONF_ANALOG_ENTITIES]) > 0
            or len(self._entity_config[CONF_DIGITAL_ENTITIES]) > 0
        )

    def entity_count(self) -> int:
        """Return the number of entities"""
        return len(self._entity_config.get(CONF_ANALOG_ENTITIES, [])) + len(
            self._entity_config.get(CONF_DIGITAL_ENTITIES, [])
        )

    def start_waiting(self) -> None:  # noqa: B027
        """Hold back messages that contain entities without a value so far."""

    def stop_waiting(self) -> None:  # noqa: B027
        """Send messages even if entities have no value."""

    def update_digital_manuel(self, entity_id: str, state: bool):
        """Update a digital state without sending update."""
        _LOGGER.debug(f"Update digital value without update {entity_id}: {state}")
        for index in self._indexes_from_id[entity_id]:
            self._digital_states[index] = state

    @abstractmethod
    async def update_digital(self, entity_id: str, state: bool) -> None:
        """Update a digital state with sending update."""
        raise NotImplementedError("Method update_digital is not implemented")

    def update_analog_manuel(self, entity_id: str, state: float, unit: str):
        """Update analog state without sending update."""
        _LOGGER.debug(f"Update analog value without update {entity_id}: {state} {unit}")
        for index in self._indexes_from_id[entity_id]:
            self._analog_states[index] = AnalogValue(state, unit)

    @abstractmethod
    async def update_analog(self, entity_id: str, state: float, unit: str) -> None:
        """Update an analog state with sending update."""
        raise NotImplementedError("Method update_analog is not implemented")

    @abstractmethod
    async def update(self) -> None:
        """Send all values to the server."""
        raise NotImplementedError("Method update is not implemented")

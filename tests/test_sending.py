"""Test sending through the whole integration, from HA states to the CoE client."""

import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from ta_cmi import ApiError, CoEServerConfig

from custom_components.ta_coe.const import (
    CONF_ANALOG_ENTITIES,
    CONF_CAN_IDS,
    CONF_DIGITAL_ENTITIES,
    CONF_ENTITIES_TO_SEND,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)
from custom_components.ta_coe.refresh_task import RefreshTask
from tests.const import (
    COEAPI_PACKAGE,
    COE_CHECK_SERVER_VERSION_PACKAGE,
    COE_VERSION_CHECK_PACKAGE,
)


class Sent:
    """Records what the CoE client is asked to send."""

    def __init__(self) -> None:
        self.analog: list[tuple[int, list[float]]] = []
        self.digital: list[tuple[bool, list[bool]]] = []
        self.v2: list[list[tuple[int, float]]] = []
        self.error: Exception | None = None

    def clear(self) -> None:
        self.analog.clear()
        self.digital.clear()
        self.v2.clear()

    async def send_analog(self, channels, page) -> None:
        if self.error:
            raise self.error
        self.analog.append((page, [x.value for x in channels]))

    async def send_digital(self, channels, second_page) -> None:
        self.digital.append((second_page, [x.value for x in channels]))

    async def send_v2(self, channels) -> None:
        if self.error:
            raise self.error
        self.v2.append([(x.index, x.value) for x in channels])


@pytest.fixture
def sent(socket_enabled: None):
    """Patch the CoE client."""
    sent = Sent()
    data = {"digital": [], "analog": [], "last_update_unix": 1.0}
    with (
        patch(COEAPI_PACKAGE, return_value=data),
        patch(COE_VERSION_CHECK_PACKAGE, return_value=None),
        patch("ta_cmi.CoE.send_analog_values", side_effect=sent.send_analog),
        patch("ta_cmi.CoE.send_digital_values", side_effect=sent.send_digital),
        patch("ta_cmi.CoE.send_analog_values_v2", side_effect=sent.send_v2),
        patch("ta_cmi.CoE.send_digital_values_v2", side_effect=sent.send_v2),
        patch("custom_components.ta_coe.async_register_panel", AsyncMock()),
    ):
        yield sent


async def _setup(
    hass: HomeAssistant,
    version: int,
    analog: dict[int, str] | None = None,
    digital: dict[int, str] | None = None,
) -> MockConfigEntry:
    def config(entities: dict[int, str] | None) -> list[dict]:
        return [{"id": i, "entity_id": x} for i, x in (entities or {}).items()]

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        minor_version=2,
        data={
            CONF_HOST: "http://localhost",
            CONF_CAN_IDS: [1],
            CONF_ENTITIES_TO_SEND: {
                CONF_ANALOG_ENTITIES: config(analog),
                CONF_DIGITAL_ENTITIES: config(digital),
            },
        },
    )
    entry.add_to_hass(hass)
    with patch(
        COE_CHECK_SERVER_VERSION_PACKAGE,
        return_value=CoEServerConfig(coe_version=version),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


async def _set(hass: HomeAssistant, entity_id: str, state: str, **attributes) -> None:
    hass.states.async_set(entity_id, state, attributes)
    await hass.async_block_till_done()


async def test_v1_waits_for_missing_entities(hass: HomeAssistant, sent: Sent) -> None:
    """Test that no 0 is sent for entities that are not available yet."""
    await _set(hass, "sensor.a", "20")
    entry = await _setup(
        hass,
        1,
        {1: "sensor.a", 2: "sensor.late", 5: "sensor.a"},
        {1: "binary_sensor.late"},
    )

    assert [page for page, _ in sent.analog] == [2, 3, 4, 5, 6, 7, 8]
    assert [second for second, _ in sent.digital] == [True]

    sent.clear()
    await _set(hass, "sensor.late", "unavailable")
    assert sent.analog == []

    await _set(hass, "sensor.late", "30")
    assert sent.analog == [(1, [20, 30, 0, 0])]

    await _set(hass, "binary_sensor.late", "on")
    assert sent.digital == [(False, [True] + [False] * 15)]

    await hass.config_entries.async_unload(entry.entry_id)


async def test_v1_missing_entity_does_not_block_forever(
    hass: HomeAssistant, sent: Sent, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that the refresh task sends pages with missing entities."""
    await _set(hass, "sensor.a", "20")
    entry = await _setup(hass, 1, {1: "sensor.a", 2: "sensor.gone"})
    sent.clear()

    await _run_refresh_task(RefreshTask(entry_data(hass, entry)["task"]._sender))

    assert (1, [20, 0, 0, 0]) in sent.analog
    assert "now sent as 0 or off: sensor.gone" in caplog.text

    await hass.config_entries.async_unload(entry.entry_id)


def entry_data(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    """Return the stored objects of an entry."""
    return hass.data[DOMAIN][entry.entry_id]


async def _run_refresh_task(task: RefreshTask) -> None:
    """Run a refresh task with short pauses."""
    real_sleep = asyncio.sleep
    with patch(
        "custom_components.ta_coe.refresh_task.asyncio.sleep",
        lambda _: real_sleep(0.01),
    ):
        await task.start()
        await real_sleep(0.05)
        await task.stop()


async def test_refresh_task_survives_errors() -> None:
    """Test that a failed refresh neither ends the task nor breaks stop."""
    sender = Mock(update=AsyncMock(side_effect=ApiError("offline")))

    await _run_refresh_task(RefreshTask(sender))

    assert sender.update.await_count > 1


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("state", ["heating", "nan", "inf"])
async def test_text_state_does_not_block_setup(
    hass: HomeAssistant,
    sent: Sent,
    caplog: pytest.LogCaptureFixture,
    version: int,
    state: str,
) -> None:
    """Test that a state without a number is skipped and logged once."""
    await _set(hass, "sensor.a", state)
    entry = await _setup(hass, version, {1: "sensor.a"})

    await _set(hass, "sensor.a", state, x=1)
    assert caplog.text.count("is not a number") == 1

    sent.clear()
    await _set(hass, "sensor.a", "5")
    assert sent.analog == [(1, [5, 0, 0, 0])] or sent.v2 == [[(1, 5)]]

    await hass.config_entries.async_unload(entry.entry_id)


async def test_unchanged_values_are_not_sent(hass: HomeAssistant, sent: Sent) -> None:
    """Test that only new values and units are sent."""
    await _set(hass, "sensor.a", "20")
    await _set(hass, "binary_sensor.b", "on")
    entry = await _setup(hass, 2, {1: "sensor.a"}, {1: "binary_sensor.b"})
    sent.clear()

    await _set(hass, "sensor.a", "20", x=1)
    await _set(hass, "sensor.a", "20.0", x=2)
    await _set(hass, "binary_sensor.b", "on", x=1)
    assert sent.v2 == []

    await _set(hass, "sensor.a", "20", unit_of_measurement="°C")
    await _set(hass, "sensor.a", "21", unit_of_measurement="°C")
    assert sent.v2 == [[(1, 20)], [(1, 21)]]

    await hass.config_entries.async_unload(entry.entry_id)


async def test_failed_value_is_sent_again(hass: HomeAssistant, sent: Sent) -> None:
    """Test that a value is not treated as sent after an error."""
    await _set(hass, "sensor.a", "20")
    entry = await _setup(hass, 2, {1: "sensor.a"})
    sent.clear()

    sent.error = ApiError("offline")
    await _set(hass, "sensor.a", "21")
    sent.error = None
    await _set(hass, "sensor.a", "21", x=1)
    assert sent.v2 == [[(1, 21)]]

    await hass.config_entries.async_unload(entry.entry_id)


async def test_on_is_compared_by_value(hass: HomeAssistant, sent: Sent) -> None:
    """Test a state string that is not the constant of HA, e.g. from the API."""
    entry = await _setup(hass, 2, digital={1: "binary_sensor.b"})
    await _set(hass, "binary_sensor.b", str(b"on", "ascii"))
    assert sent.v2 == [[(1, True)]]
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("version", [1, 2])
async def test_entity_in_several_slots(
    hass: HomeAssistant, sent: Sent, version: int
) -> None:
    """Test that every slot of an entity gets its value."""
    await _set(hass, "sensor.a", "20")
    entry = await _setup(hass, version, {1: "sensor.a", 2: "sensor.a", 9: "sensor.a"})
    sent.clear()

    await _set(hass, "sensor.a", "21")
    if version == 1:
        assert sent.analog == [(1, [21, 21, 0, 0]), (3, [21, 0, 0, 0])]
    else:
        assert sent.v2 == [[(1, 21), (2, 21), (9, 21)]]

    await hass.config_entries.async_unload(entry.entry_id)


async def test_v1_warns_about_slots_above_the_limit(
    hass: HomeAssistant, sent: Sent, caplog: pytest.LogCaptureFixture
) -> None:
    """Test that a slot V1 can not transfer is logged."""
    await _set(hass, "sensor.a", "20")
    entry = await _setup(hass, 1, {33: "sensor.a"})
    assert "sensor.a is not sent: slot 33" in caplog.text

    await _set(hass, "sensor.a", "21")
    assert all(not any(values) for _, values in sent.analog)

    await hass.config_entries.async_unload(entry.entry_id)


async def test_options_reload_only_once(hass: HomeAssistant, sent: Sent) -> None:
    """Test that saved options are applied with a single reload."""
    entry = await _setup(hass, 2)

    with patch.object(hass.config_entries, "async_reload") as reload_mock:
        hass.config_entries.async_update_entry(
            entry, options={**entry.data, CONF_SCAN_INTERVAL: 5}
        )
        await hass.async_block_till_done()

    reload_mock.assert_called_once_with(entry.entry_id)
    assert entry.data[CONF_SCAN_INTERVAL] == 5
    assert not entry.options

    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("unit", "state"), [(43, "on"), (44, "yes")])
async def test_analog_channel_with_text(
    hass: HomeAssistant, sent: Sent, unit: int, state: str
) -> None:
    """Test that analog On/Off and No/Yes channels become entities."""
    data = {
        "digital": [],
        "analog": [{"value": 1, "unit": unit}],
        "last_update_unix": 1.0,
    }
    with patch(COEAPI_PACKAGE, return_value=data):
        entry = await _setup(hass, 2)

    assert hass.states.get("sensor.coe_analog_can1_1").state == state
    await hass.config_entries.async_unload(entry.entry_id)

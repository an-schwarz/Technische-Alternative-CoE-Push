"""Test the handling of channels the server has not received yet."""

from ta_cmi import ChannelMode

from custom_components.ta_coe.client import CoEClient


def _raw(value: float, unit: int = 1, received: bool = True) -> dict:
    return {"value": value, "unit": unit, "received": received}


def _update(client: CoEClient, raw: list[dict]) -> dict[int, float]:
    channels = client._extract_channels(5, ChannelMode.ANALOG, raw)
    client._channels[5] = {ChannelMode.ANALOG: channels}
    return {index: channel.value for index, channel in channels.items()}


def test_values_are_kept_after_server_restart() -> None:
    """Test that placeholders and missing channels keep the last value."""
    client = CoEClient("http://localhost")
    assert _update(client, [_raw(10), _raw(20), _raw(30)]) == {1: 10, 2: 20, 3: 30}
    # Only channel 2 was received since the restart
    assert _update(client, [_raw(0, 0, False), _raw(21)]) == {1: 10, 2: 21, 3: 30}
    assert _update(client, []) == {1: 10, 2: 21, 3: 30}
    # A received zero is a real value
    assert _update(client, [_raw(0), _raw(21), _raw(31)]) == {1: 0, 2: 21, 3: 31}


def test_unknown_placeholder_is_not_a_channel() -> None:
    """Test that a channel without any value is not reported."""
    client = CoEClient("http://localhost")
    assert _update(client, [_raw(0, 0, False), _raw(21)]) == {2: 21}


def test_original_server() -> None:
    """Test that answers without the received flag work as before."""
    client = CoEClient("http://localhost")
    raw = [{"value": 0, "unit": 0}, {"value": 21, "unit": 1}]
    assert _update(client, raw) == {2: 21}

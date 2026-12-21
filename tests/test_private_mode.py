"""Test the experimental climate mode mapping against the release baseline."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.components.climate.const import HVACMode

from custom_components.schluter.climate import SchluterThermostat


@pytest.mark.parametrize(
    ("regulation_mode", "expected"),
    [(1, HVACMode.AUTO), (2, HVACMode.HEAT), (3, HVACMode.HEAT), (0, HVACMode.OFF)],
)
def test_climate_mode(regulation_mode: int, expected: HVACMode) -> None:
    """Report mode 3 as heating-capable while preserving other mappings."""
    entity = object.__new__(SchluterThermostat)
    entity.coordinator = MagicMock()
    entity.coordinator.data = {
        "synthetic": SimpleNamespace(regulation_mode=regulation_mode)
    }
    entity._attr_unique_id = "synthetic"
    assert entity.hvac_mode == expected


async def test_off_is_not_offered_or_sent() -> None:
    """Reject Off because the API mode used previously keeps heating active."""
    from homeassistant.exceptions import ServiceValidationError

    entity = object.__new__(SchluterThermostat)
    entity._api = MagicMock()
    assert HVACMode.OFF not in entity.hvac_modes
    with pytest.raises(ServiceValidationError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    entity._api.async_set_regulation_mode.assert_not_called()


@pytest.mark.parametrize(
    ("mode", "expected_cloud_mode"), [(HVACMode.AUTO, 1), (HVACMode.HEAT, 2)]
)
async def test_supported_mode_commands(
    mode: HVACMode, expected_cloud_mode: int
) -> None:
    """Keep the existing schedule and manual cloud commands."""
    from unittest.mock import AsyncMock

    entity = object.__new__(SchluterThermostat)
    entity._attr_hvac_mode = None
    entity._attr_unique_id = "synthetic"
    entity._name = "synthetic"
    entity._api = MagicMock()
    entity._api.async_set_regulation_mode = AsyncMock()
    entity.coordinator = MagicMock()
    entity.coordinator.data = {"synthetic": SimpleNamespace(serial_number="synthetic")}
    entity.coordinator.async_request_refresh = AsyncMock()
    await entity.async_set_hvac_mode(mode)
    assert (
        entity._api.async_set_regulation_mode.await_args.args[-1] == expected_cloud_mode
    )
    entity.coordinator.async_request_refresh.assert_awaited_once()

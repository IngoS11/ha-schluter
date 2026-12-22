"""Support for Schluter DITRA-HEAT-E-WIFI thermostats."""

from __future__ import annotations

import logging

from aiohttp.client_exceptions import ClientConnectorError
from aioschluter import (
    ApiError,
    InvalidSessionIdError,
    InvalidUserPasswordError,
    SchluterApi,
    Thermostat,
)
from aioschluter.const import (
    REGULATION_MODE_SCHEDULE,
)

from homeassistant.components.climate import ClimateEntity
from homeassistant.components.climate.const import (
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import SchluterData
from .const import DOMAIN, PRESET_MANUAL, PRESET_SCHEDULE
from .entity import SchluterEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Schluter thermostat entities."""
    data: SchluterData = hass.data[DOMAIN][config_entry.entry_id]
    async_add_entities(
        SchluterThermostat(data.api, data.coordinator, thermostat_id)
        for thermostat_id in data.coordinator.data
    )


class SchluterThermostat(SchluterEntity, ClimateEntity):
    """Representation of a Schluter thermostat."""

    _attr_hvac_modes = [HVACMode.HEAT]
    _attr_preset_modes = [PRESET_MANUAL, PRESET_SCHEDULE]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
    )
    _enable_turn_on_off_backwards_compatibility: bool = False

    coordinator: DataUpdateCoordinator[dict[str, Thermostat]]

    def __init__(
        self,
        api: SchluterApi,
        coordinator: DataUpdateCoordinator[dict[str, Thermostat]],
        thermostat_id: str,
    ) -> None:
        """Initialize a Schluter thermostat entity."""
        super().__init__(coordinator, thermostat_id)
        self._api = api
        # Keep the ID used by the released integration so existing entities
        # remain attached to their registry entries after an update.
        self._attr_unique_id = thermostat_id

    @property
    def hvac_mode(self) -> HVACMode:
        """Return the supported HVAC mode."""
        return HVACMode.HEAT

    @property
    def native_temperature_unit(self) -> str:
        """Return the temperature unit used by the API."""
        return UnitOfTemperature.CELSIUS

    @property
    def native_current_temperature(self) -> float:
        """Return the current temperature."""
        return self.thermostat.temperature

    @property
    def hvac_action(self) -> HVACAction:
        """Return the current HVAC action."""
        if self.thermostat.is_heating:
            return HVACAction.HEATING
        return HVACAction.IDLE

    @property
    def native_target_temperature(self) -> float:
        """Return the target temperature."""
        return self.thermostat.set_point_temp

    @property
    def min_temp(self) -> float:
        """Return the minimum target temperature."""
        return self.thermostat.min_temp

    @property
    def max_temp(self) -> float:
        """Return the maximum target temperature."""
        return self.thermostat.max_temp

    @property
    def preset_mode(self) -> str:
        """Return the active preset mode."""
        regulation_mode = self.thermostat.regulation_mode
        if regulation_mode == REGULATION_MODE_SCHEDULE:
            return PRESET_SCHEDULE
        return PRESET_MANUAL

    async def async_set_hvac_mode(self, _hvac_mode: HVACMode) -> None:
        """Keep the supported HVAC mode fixed to heat."""

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set the climate preset mode."""
        if preset_mode == PRESET_SCHEDULE:
            await self._async_set_regulation_mode(REGULATION_MODE_SCHEDULE)
            return

        # aioschluter's temperature setter sends RegulationMode=3, which is
        # permanent Manual mode. RegulationMode=2 is only a temporary override.
        await self._async_set_temperature(self.thermostat.set_point_temp)

    async def _async_set_regulation_mode(self, regulation_mode: int) -> None:
        """Set regulation mode through the Schluter API."""
        session_id = self.coordinator.session_id
        if session_id is None:
            await self.coordinator.async_request_refresh()
            session_id = self.coordinator.session_id

        if session_id is None:
            raise UpdateFailed("No active session ID")

        _LOGGER.debug(
            "Setting regulation mode of thermostat %s to %s",
            self.thermostat.name,
            regulation_mode,
        )

        try:
            success = await self._api.async_set_regulation_mode(
                session_id,
                self.serial_number,
                regulation_mode,
            )
            if not success:
                raise UpdateFailed("Schluter rejected the regulation mode change")
            await self.coordinator.async_request_refresh()
        except (InvalidUserPasswordError, InvalidSessionIdError) as err:
            raise ConfigEntryAuthFailed from err
        except (ApiError, ClientConnectorError) as err:
            raise UpdateFailed(err) from err

    async def async_set_temperature(self, **kwargs: float) -> None:
        """Set a new target temperature."""
        target_temp = kwargs.get(ATTR_TEMPERATURE)
        if target_temp is None:
            return

        await self._async_set_temperature(target_temp)

    async def _async_set_temperature(self, target_temp: float) -> None:
        """Set the target temperature and use permanent Manual mode."""

        session_id = self.coordinator.session_id
        if session_id is None:
            await self.coordinator.async_request_refresh()
            session_id = self.coordinator.session_id

        if session_id is None:
            raise UpdateFailed("No active session ID")

        _LOGGER.debug("Setting thermostat temperature to %s", target_temp)

        try:
            success = await self._api.async_set_temperature(
                session_id,
                self.serial_number,
                target_temp,
            )
            if not success:
                raise UpdateFailed("Schluter rejected the temperature change")
            await self.coordinator.async_request_refresh()
        except (InvalidUserPasswordError, InvalidSessionIdError) as err:
            raise ConfigEntryAuthFailed from err
        except (ApiError, ClientConnectorError) as err:
            raise UpdateFailed(err) from err

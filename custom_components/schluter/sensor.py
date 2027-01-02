"""Sensor platform for the Schluter integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from aioschluter import Thermostat

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SchluterData, SchluterEnergyTotals, SchluterEnergyUsageCoordinator
from .const import (
    CONF_ENABLE_ENERGY_SENSOR,
    CONF_ENABLE_PRICE_SENSOR,
    DEFAULT_ENABLE_ENERGY_SENSOR,
    DEFAULT_ENABLE_PRICE_SENSOR,
    DOMAIN,
    ZERO_WATTS,
)
from .entity import SchluterEntity


type SensorValueFn = Callable[[Thermostat], float]
type EnergyPeriod = Literal["today", "last_7_days", "last_30_days"]


@dataclass(frozen=True, kw_only=True)
class SchluterSensorDescription(SensorEntityDescription):
    """Describes Schluter sensor entities."""

    suffix: str
    unique_id_suffix: str
    value_fn: SensorValueFn | None = None
    energy_period: EnergyPeriod | None = None


SENSOR_DESCRIPTIONS: tuple[SchluterSensorDescription, ...] = (
    SchluterSensorDescription(
        key="temperature",
        suffix="Current Temperature",
        unique_id_suffix="-temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda thermostat: thermostat.temperature,
    ),
    SchluterSensorDescription(
        key="target_temperature",
        suffix="Target Temperature",
        unique_id_suffix="-target-temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda thermostat: thermostat.set_point_temp,
    ),
    SchluterSensorDescription(
        key="power",
        suffix="Power",
        unique_id_suffix="-power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda thermostat: (
            thermostat.load_measured_watt if thermostat.is_heating else ZERO_WATTS
        ),
    ),
    SchluterSensorDescription(
        key="price",
        suffix="Price",
        unique_id_suffix="-monetary",
        native_unit_of_measurement="$/kWh",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda thermostat: thermostat.kwh_charge,
    ),
    SchluterSensorDescription(
        key="energy_today",
        suffix="Energy Used Today",
        unique_id_suffix="-energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        energy_period="today",
    ),
    SchluterSensorDescription(
        key="energy_last_7_days",
        suffix="Energy Used Last 7 Days",
        unique_id_suffix="-energy-last-7-days",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        energy_period="last_7_days",
    ),
    SchluterSensorDescription(
        key="energy_last_30_days",
        suffix="Energy Used Last 30 Days",
        unique_id_suffix="-energy-last-30-days",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        energy_period="last_30_days",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Schluter sensors for a config entry."""
    data: SchluterData = hass.data[DOMAIN][config_entry.entry_id]

    enable_energy_sensor = config_entry.options.get(
        CONF_ENABLE_ENERGY_SENSOR,
        DEFAULT_ENABLE_ENERGY_SENSOR,
    )
    enable_price_sensor = config_entry.options.get(
        CONF_ENABLE_PRICE_SENSOR,
        DEFAULT_ENABLE_PRICE_SENSOR,
    )

    entities: list[SchluterSensor] = []
    energy_coordinator = data.energy_coordinator
    for thermostat_id in data.coordinator.data:
        for description in SENSOR_DESCRIPTIONS:
            if description.energy_period is not None and not enable_energy_sensor:
                continue
            if description.key == "price" and not enable_price_sensor:
                continue
            if description.energy_period is not None and energy_coordinator is None:
                continue
            entities.append(
                SchluterSensor(
                    data.coordinator,
                    thermostat_id,
                    description,
                    energy_coordinator,
                )
            )

    async_add_entities(entities)


class SchluterSensor(SchluterEntity, SensorEntity):
    """Representation of a Schluter sensor."""

    entity_description: SchluterSensorDescription

    def __init__(
        self,
        coordinator: Any,
        thermostat_id: str,
        description: SchluterSensorDescription,
        energy_coordinator: SchluterEnergyUsageCoordinator | None,
    ) -> None:
        """Initialize the Schluter sensor."""
        super().__init__(coordinator, thermostat_id)
        self.entity_description = description
        self._attr_name = f"{self.thermostat.name} {description.suffix}"
        # Preserve the legacy IDs, which were based on thermostat name and
        # sensor type, so updates reuse existing Home Assistant entities.
        self._attr_unique_id = f"{self.thermostat.name}{description.unique_id_suffix}"
        self._energy_coordinator = energy_coordinator

    async def async_added_to_hass(self) -> None:
        """Handle entity added to hass."""
        await super().async_added_to_hass()

        if self._is_energy_sensor and self._energy_coordinator is not None:
            self.async_on_remove(
                self._energy_coordinator.async_add_listener(
                    self._handle_energy_coordinator_update
                )
            )

    @property
    def available(self) -> bool:
        """Return whether the required coordinator data is available."""
        if not super().available:
            return False
        if not self._is_energy_sensor:
            return True
        return (
            self._energy_coordinator is not None
            and self._energy_coordinator.last_update_success
            and self._energy_totals is not None
        )

    @property
    def _is_energy_sensor(self) -> bool:
        """Return True when this sensor is the energy sensor."""
        return self.entity_description.energy_period is not None

    @property
    def _energy_totals(self) -> SchluterEnergyTotals | None:
        """Return energy totals for this thermostat."""
        if self._energy_coordinator is None:
            return None
        return self._energy_coordinator.data.get(self._thermostat_id)

    @property
    def native_value(self) -> float | None:
        """Return the sensor value."""
        if self._is_energy_sensor:
            if (
                totals := self._energy_totals
            ) is None or self.entity_description.energy_period is None:
                return None
            return getattr(totals, self.entity_description.energy_period)

        value_fn = self.entity_description.value_fn
        if value_fn is None:
            return None

        return value_fn(self.thermostat)

    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.async_write_ha_state()

    def _handle_energy_coordinator_update(self) -> None:
        """Handle updated energy usage data."""
        self.async_write_ha_state()

"""The Schluter integration."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, timedelta
import logging
import math
from typing import Any

from aiohttp.client_exceptions import ClientConnectorError
from aioschluter import (
    ApiError,
    InvalidSessionIdError,
    InvalidUserPasswordError,
    SchluterApi,
    Thermostat,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.core_config import Config
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ENABLE_ENERGY_SENSOR,
    DEFAULT_ENABLE_ENERGY_SENSOR,
    DOMAIN,
    ENERGY_UPDATE_INTERVAL,
    HEATING_STARTED_EVENT,
    HEATING_STOPPED_EVENT,
    PLATFORMS,
)

_LOGGER = logging.getLogger(__name__)


type SchluterConfigEntry = ConfigEntry["SchluterData"]


@dataclass(frozen=True)
class SchluterEnergyTotals:
    """Energy totals for rolling periods returned by the Schluter API."""

    today: float
    last_7_days: float
    last_30_days: float


async def async_setup(hass: HomeAssistant, config: Config) -> bool:
    """Set up the Schluter integration."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SchluterConfigEntry) -> bool:
    """Set up Schluter from a config entry."""
    if entry.title != "Schluter Systems":
        hass.config_entries.async_update_entry(entry, title="Schluter Systems")

    username: str = entry.data[CONF_USERNAME]
    password: str = entry.data[CONF_PASSWORD]

    websession = async_get_clientsession(hass)
    api = SchluterApi(websession)

    coordinator = SchluterDataUpdateCoordinator(hass, api, username, password)
    await coordinator.async_config_entry_first_refresh()

    energy_coordinator: SchluterEnergyUsageCoordinator | None = None
    if entry.options.get(
        CONF_ENABLE_ENERGY_SENSOR,
        DEFAULT_ENABLE_ENERGY_SENSOR,
    ):
        energy_coordinator = SchluterEnergyUsageCoordinator(
            hass,
            api,
            coordinator,
        )
        await energy_coordinator.async_refresh()

    runtime_data = SchluterData(
        api=api,
        coordinator=coordinator,
        energy_coordinator=energy_coordinator,
    )
    entry.runtime_data = runtime_data
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = runtime_data

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(update_listener))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: SchluterConfigEntry) -> bool:
    """Unload a Schluter config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok


async def update_listener(hass: HomeAssistant, entry: SchluterConfigEntry) -> None:
    """Reload the entry when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)


class SchluterDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Thermostat]]):
    """Coordinate Schluter thermostat data updates."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: SchluterApi,
        username: str,
        password: str,
    ) -> None:
        """Initialize the coordinator."""
        self._username = username
        self._password = password
        self._api = api
        self._sessionid: str | None = None
        self._last_heating_state: dict[str, bool] = {}
        self._pending_heating_events: dict[str, str] = {}

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=1),
        )

    @property
    def session_id(self) -> str | None:
        """Return the active Schluter session ID."""
        return self._sessionid

    def pop_heating_event(self, thermostat_id: str) -> str | None:
        """Return and remove a pending heating transition event."""
        return self._pending_heating_events.pop(thermostat_id, None)

    def async_set_updated_data(self, data: dict[str, Thermostat]) -> None:
        """Set coordinator data and keep transition tracking consistent."""
        self._capture_heating_transitions(data)
        super().async_set_updated_data(data)

    async def _async_create_session(self, reason: str) -> str:
        """Create a Schluter cloud session and log why it was requested."""
        _LOGGER.debug("Creating cloud session: %s", reason)
        session_id = await self._api.async_get_sessionid(
            self._username,
            self._password,
        )
        _LOGGER.debug("Cloud session created: %s", reason)
        return session_id

    async def _async_update_data(self) -> dict[str, Thermostat]:
        """Fetch thermostat data from the API."""
        try:
            async with asyncio.timeout(10):
                if self._sessionid is None:
                    self._sessionid = await self._async_create_session(
                        "no active session"
                    )

                session_timestamp = self._api.sessionid_timestamp
                if session_timestamp is None:
                    self._sessionid = await self._async_create_session(
                        "session creation time unavailable"
                    )
                else:
                    expiration_timestamp = dt_util.as_utc(
                        session_timestamp + timedelta(days=1)
                    )
                    if expiration_timestamp <= dt_util.utcnow():
                        self._sessionid = await self._async_create_session(
                            "24-hour session lifetime elapsed"
                        )

                thermostats = await self._api.async_get_current_thermostats(
                    self._sessionid
                )
                self._log_thermostat_updates(thermostats)
                self._capture_heating_transitions(thermostats)
                return thermostats

        except InvalidSessionIdError:
            _LOGGER.debug("The cloud rejected the active session; attempting login")
            try:
                self._sessionid = await self._async_create_session(
                    "server rejected active session"
                )
                _LOGGER.debug(
                    "Cloud login succeeded after session rejection; "
                    "retrying thermostat request"
                )
                thermostats = await self._api.async_get_current_thermostats(
                    self._sessionid
                )
                self._log_thermostat_updates(thermostats)
                self._capture_heating_transitions(thermostats)
                _LOGGER.debug("Thermostat request succeeded after session renewal")
                return thermostats

            except InvalidSessionIdError as err:
                _LOGGER.debug(
                    "The cloud rejected the thermostat request after session renewal"
                )
                raise UpdateFailed("Cloud rejected the renewed session") from err

            except InvalidUserPasswordError as err:
                raise ConfigEntryAuthFailed from err

            except (ApiError, ClientConnectorError) as err:
                raise UpdateFailed(err) from err

        except InvalidUserPasswordError as err:
            raise ConfigEntryAuthFailed from err

        except (ApiError, ClientConnectorError) as err:
            raise UpdateFailed(err) from err

    @staticmethod
    def _log_thermostat_updates(thermostats: dict[str, Thermostat]) -> None:
        """Log the values returned by each thermostat at debug level."""
        for thermostat in thermostats.values():
            _LOGGER.debug(
                "Thermostat update for %s: temperature=%s °C, target=%s °C, "
                "regulation_mode=%s, heating=%s, online=%s",
                thermostat.name,
                thermostat.temperature,
                thermostat.set_point_temp,
                thermostat.regulation_mode,
                thermostat.is_heating,
                thermostat.is_online,
            )

    def _capture_heating_transitions(self, thermostats: dict[str, Thermostat]) -> None:
        """Track heating transitions for event entities."""
        for thermostat_id, thermostat in thermostats.items():
            is_heating = thermostat.is_heating
            if thermostat_id in self._last_heating_state:
                previous = self._last_heating_state[thermostat_id]
                if is_heating != previous:
                    self._pending_heating_events[thermostat_id] = (
                        HEATING_STARTED_EVENT if is_heating else HEATING_STOPPED_EVENT
                    )
            self._last_heating_state[thermostat_id] = is_heating


class SchluterEnergyUsageCoordinator(
    DataUpdateCoordinator[dict[str, SchluterEnergyTotals | None]]
):
    """Coordinate energy usage updates separately from thermostat polling."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: SchluterApi,
        thermostat_coordinator: SchluterDataUpdateCoordinator,
    ) -> None:
        """Initialize the energy usage coordinator."""
        self._api = api
        self._thermostat_coordinator = thermostat_coordinator
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_energy_usage",
            update_interval=ENERGY_UPDATE_INTERVAL,
        )

    async def _async_update_data(self) -> dict[str, SchluterEnergyTotals | None]:
        """Fetch the API's current, 7-day, and 30-day totals."""
        thermostats = self._thermostat_coordinator.data
        session_id = self._thermostat_coordinator.session_id
        if not thermostats or session_id is None:
            raise UpdateFailed("Thermostat data is not available for energy usage")

        day = dt_util.now().date()
        try:
            async with asyncio.timeout(10):
                return await self._async_fetch_energy_usage(
                    session_id,
                    thermostats,
                    day,
                )
        except InvalidSessionIdError:
            await self._thermostat_coordinator.async_request_refresh()
            session_id = self._thermostat_coordinator.session_id
            if session_id is None:
                raise UpdateFailed("Unable to renew the cloud session for energy usage")

            try:
                async with asyncio.timeout(10):
                    return await self._async_fetch_energy_usage(
                        session_id,
                        thermostats,
                        day,
                    )
            except InvalidSessionIdError as err:
                raise UpdateFailed(
                    "Cloud rejected energy usage after session renewal"
                ) from err
            except (ApiError, ClientConnectorError, TimeoutError) as err:
                raise UpdateFailed(err) from err

        except (ApiError, ClientConnectorError, TimeoutError) as err:
            raise UpdateFailed(err) from err

    async def _async_fetch_energy_usage(
        self,
        session_id: str,
        thermostats: dict[str, Thermostat],
        day: date,
    ) -> dict[str, SchluterEnergyTotals | None]:
        """Fetch and total the API's current, 7-day, and 30-day periods."""
        thermostat_ids = list(thermostats)
        records_by_thermostat = await asyncio.gather(
            *(
                self._api.async_get_energy_usage(
                    session_id,
                    thermostats[thermostat_id].serial_number,
                    day,
                    history_days=29,
                )
                for thermostat_id in thermostat_ids
            )
        )
        energy_usage: dict[str, SchluterEnergyTotals | None] = {}
        for thermostat_id, records in zip(
            thermostat_ids,
            records_by_thermostat,
            strict=True,
        ):
            totals = self._energy_totals(records)
            energy_usage[thermostat_id] = totals
            _LOGGER.debug(
                "Energy usage update for %s: today=%s kWh, last 7 days=%s kWh, "
                "last 30 days=%s kWh",
                thermostats[thermostat_id].name,
                totals.today if totals is not None else None,
                totals.last_7_days if totals is not None else None,
                totals.last_30_days if totals is not None else None,
            )

        return energy_usage

    @staticmethod
    def _energy_totals(
        records: list[dict[str, Any]],
    ) -> SchluterEnergyTotals | None:
        """Sum daily hourly usage into current, 7-day, and 30-day totals."""
        if not records:
            return None

        daily_totals = [
            SchluterEnergyUsageCoordinator._daily_energy_total(record)
            for record in records[:30]
        ]
        return SchluterEnergyTotals(
            today=daily_totals[0],
            last_7_days=math.fsum(daily_totals[:7]),
            last_30_days=math.fsum(daily_totals),
        )

    @staticmethod
    def _daily_energy_total(record: dict[str, Any]) -> float:
        """Sum hourly kWh values returned for one day."""
        hourly_usage = record.get("Usage")
        if not isinstance(hourly_usage, list):
            raise UpdateFailed("Energy usage response has no hourly usage list")

        values: list[float] = []
        for hour in hourly_usage:
            if not isinstance(hour, dict) or "EnergyKWattHour" not in hour:
                raise UpdateFailed("Energy usage response has an invalid hourly record")

            value = hour["EnergyKWattHour"]
            if value is None:
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise UpdateFailed("Energy usage response has an invalid energy value")
            values.append(float(value))

        return math.fsum(values)


@dataclass
class SchluterData:
    """Runtime data for Schluter integration."""

    api: SchluterApi
    coordinator: SchluterDataUpdateCoordinator
    energy_coordinator: SchluterEnergyUsageCoordinator | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

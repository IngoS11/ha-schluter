"""Test Schluter integration behavior."""

from __future__ import annotations

from datetime import UTC, datetime
import logging
from types import SimpleNamespace

import pytest

from aioschluter.const import REGULATION_MODE_SCHEDULE
from homeassistant.components.climate.const import HVACMode
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.schluter.const import (
    CONF_ENABLE_ENERGY_SENSOR,
    CONF_ENABLE_HEATING_EVENT,
    CONF_ENABLE_ONLINE_STATUS_SENSOR,
    CONF_ENABLE_PRICE_SENSOR,
    PRESET_SCHEDULE,
)
from custom_components.schluter.diagnostics import async_get_config_entry_diagnostics


async def test_existing_entities_keep_legacy_unique_ids(
    hass, setup_integration
) -> None:
    """Test existing climate and sensor IDs stay stable across updates."""
    registry = er.async_get(hass)
    schluter_entries = er.async_entries_for_config_entry(
        registry, setup_integration.entry_id
    )

    unique_ids = {entry.unique_id for entry in schluter_entries}
    assert {
        "thermostat_1",
        "Living Room-temperature",
        "Living Room-target-temperature",
        "Living Room-power",
        "Living Room-monetary",
        "Living Room-energy",
        "Living Room-energy-last-7-days",
        "Living Room-energy-last-30-days",
    } <= unique_ids


async def test_options_disable_optional_entities(hass, patch_schluter_api) -> None:
    """Test options flow toggles optional entity creation."""
    from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
    from pytest_homeassistant.common import MockConfigEntry

    mock_config_entry = MockConfigEntry(
        domain="schluter",
        data={CONF_USERNAME: "test_user", CONF_PASSWORD: "test_pass"},
        options={
            CONF_ENABLE_ONLINE_STATUS_SENSOR: False,
            CONF_ENABLE_ENERGY_SENSOR: False,
            CONF_ENABLE_PRICE_SENSOR: False,
            CONF_ENABLE_HEATING_EVENT: False,
        },
        unique_id="test_user",
    )
    mock_config_entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.living_room_energy") is None
    assert patch_schluter_api.energy_usage_requests == 0
    assert hass.states.get("sensor.living_room_price") is None
    assert hass.states.get("binary_sensor.living_room_online_status") is None
    assert hass.states.get("event.living_room_heating_event") is None


async def test_climate_preset_mode(hass, setup_integration, thermostat_payload) -> None:
    """Test climate preset mode support and API mapping."""
    registry = er.async_get(hass)
    climate_entries = [
        entry
        for entry in er.async_entries_for_config_entry(
            registry, setup_integration.entry_id
        )
        if entry.domain == "climate"
    ]
    climate_entity_id = climate_entries[0].entity_id
    climate_state = hass.states.get(climate_entity_id)
    assert climate_state is not None
    assert climate_state.attributes["hvac_modes"] == [HVACMode.HEAT]
    assert climate_state.attributes["preset_modes"] == ["manual", "schedule"]

    await hass.services.async_call(
        "climate",
        "set_preset_mode",
        {"entity_id": climate_entity_id, "preset_mode": PRESET_SCHEDULE},
        blocking=True,
    )

    assert (
        thermostat_payload["thermostat_1"].regulation_mode == REGULATION_MODE_SCHEDULE
    )


async def test_coordinator_recovers_after_expired_session(
    setup_integration, patch_schluter_api
) -> None:
    """Test one rejected session triggers login and recovers on retry."""
    coordinator = setup_integration.runtime_data.coordinator
    expired_session = coordinator.session_id
    assert expired_session is not None
    patch_schluter_api.rejected_session_ids.add(expired_session)

    data = await coordinator._async_update_data()

    assert patch_schluter_api.login_count == 2
    assert coordinator.session_id == "test_user-session-2"
    assert "thermostat_1" in data


async def test_coordinator_surfaces_rejected_replacement_session(
    setup_integration, patch_schluter_api, caplog
) -> None:
    """Test a rejected replacement session is logged without session IDs."""
    coordinator = setup_integration.runtime_data.coordinator
    patch_schluter_api.reject_all_sessions = True

    with caplog.at_level(logging.DEBUG, logger="custom_components.schluter"):
        with pytest.raises(UpdateFailed, match="Cloud rejected the renewed session"):
            await coordinator._async_update_data()

    assert patch_schluter_api.login_count == 2
    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "cloud rejected the active session" in messages.lower()
    assert "cloud login succeeded after session rejection" in messages.lower()
    assert "rejected the thermostat request after session renewal" in messages.lower()
    assert "test_user-session" not in messages


async def test_energy_sensor_uses_api_usage(
    hass, setup_integration, patch_schluter_api
) -> None:
    """Test energy sensor reports the API's hourly usage total."""
    patch_schluter_api.energy_usage_records = [
        {
            "Usage": [
                {"EnergyKWattHour": 0.25},
                {"EnergyKWattHour": 0.12},
                {"EnergyKWattHour": None},
            ]
        },
        {"Usage": [{"EnergyKWattHour": 0.1}]},
        {"Usage": [{"EnergyKWattHour": 0.2}]},
    ]
    await setup_integration.runtime_data.coordinator._async_update_data()
    assert patch_schluter_api.energy_usage_requests == 1

    await setup_integration.runtime_data.energy_coordinator.async_refresh()
    await hass.async_block_till_done()

    energy_state = hass.states.get("sensor.living_room_energy_used_today")
    assert energy_state is not None
    assert float(energy_state.state) == pytest.approx(0.37)
    last_7_days = hass.states.get("sensor.living_room_energy_used_last_7_days")
    assert last_7_days is not None
    assert float(last_7_days.state) == pytest.approx(0.67)
    last_30_days = hass.states.get("sensor.living_room_energy_used_last_30_days")
    assert last_30_days is not None
    assert float(last_30_days.state) == pytest.approx(0.67)
    assert patch_schluter_api.energy_usage_requests == 2
    assert patch_schluter_api.last_energy_history_days == 29


async def test_energy_coordinator_renews_rejected_session(
    hass, setup_integration, patch_schluter_api
) -> None:
    """Test the energy endpoint can recover after rejecting a session."""
    coordinator = setup_integration.runtime_data.coordinator
    energy_coordinator = setup_integration.runtime_data.energy_coordinator
    expired_session = coordinator.session_id
    assert expired_session is not None
    patch_schluter_api.rejected_session_ids.add(expired_session)

    await energy_coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.session_id == "test_user-session-2"
    assert energy_coordinator.last_update_success
    assert energy_coordinator.data["thermostat_1"].today == pytest.approx(0.37)


async def test_heating_event_entity(
    hass, setup_integration, thermostat_payload
) -> None:
    """Test heating transition event entity emits event types."""
    coordinator = setup_integration.runtime_data.coordinator

    first = SimpleNamespace(**vars(coordinator.data["thermostat_1"]))
    first.is_heating = True
    coordinator.async_set_updated_data({"thermostat_1": first})
    await hass.async_block_till_done()

    event_state = hass.states.get("event.living_room_heating_event")
    assert event_state is not None
    assert event_state.attributes.get("event_type") == "heating_started"

    second = SimpleNamespace(**vars(first))
    second.is_heating = False
    coordinator.async_set_updated_data({"thermostat_1": second})
    await hass.async_block_till_done()

    event_state = hass.states.get("event.living_room_heating_event")
    assert event_state is not None
    assert event_state.attributes.get("event_type") == "heating_stopped"


async def test_diagnostics_redacts_sensitive_data(hass, setup_integration) -> None:
    """Test diagnostics output redacts sensitive values."""
    diagnostics = await async_get_config_entry_diagnostics(hass, setup_integration)

    assert diagnostics["entry"]["data"]["password"] == "**REDACTED**"
    assert "test_pass" not in str(diagnostics)


async def test_coordinator_handles_non_expired_naive_session_timestamp(
    hass, setup_integration, monkeypatch
) -> None:
    """Test coordinator refresh works with non-expired naive session timestamp."""
    coordinator = setup_integration.runtime_data.coordinator
    coordinator._sessionid = "existing-session"
    coordinator._api.sessionid_timestamp = datetime(2026, 1, 31, 0, 0, 1)

    now = datetime(2026, 2, 1, 0, 0, 0, tzinfo=UTC)
    monkeypatch.setattr("custom_components.schluter.dt_util.utcnow", lambda: now)

    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert coordinator.session_id == "existing-session"


async def test_coordinator_renews_expired_naive_session_timestamp(
    hass, setup_integration, monkeypatch
) -> None:
    """Test coordinator renews an expired naive session timestamp."""
    coordinator = setup_integration.runtime_data.coordinator
    coordinator._sessionid = "stale-session"
    coordinator._api.sessionid_timestamp = datetime(2026, 1, 30, 0, 0, 0)

    now = datetime(2026, 2, 1, 0, 0, 0, tzinfo=UTC)
    monkeypatch.setattr("custom_components.schluter.dt_util.utcnow", lambda: now)

    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert coordinator.session_id == "test_user-session-2"

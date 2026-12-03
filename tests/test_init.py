"""Setup, unload and options reload of the integration."""

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er

from custom_components.kulutusvaikutus.const import (
    CONF_UPDATE_INTERVAL,
    DOMAIN,
)
from custom_components.kulutusvaikutus.coordinator import KulutusvaikutusRuntimeData
from custom_components.kulutusvaikutus.prices import SAHKOTIN_URL
from tests.conftest import MOCK_OPTIONS
from tests.test_coordinator import set_meter

SENSOR_KEYS = [
    f"{value}_{period}"
    for value in ("consumption_effect", "weighted_average_price")
    for period in ("current_month", "7d", "30d")
] + ["cheap_electricity_ratio"]


def object_id(entity_id: str | None) -> str:
    """The part of the entity id after the platform; fails loudly if the entity is missing."""
    assert entity_id is not None
    return entity_id.split(".")[1]


async def test_setup_and_unload(hass, mock_entry, aioclient_mock) -> None:
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    set_meter(hass, "energy")
    mock_entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    assert isinstance(mock_entry.runtime_data, KulutusvaikutusRuntimeData)
    assert mock_entry.runtime_data.coordinator.period_ids == [
        "current_month",
        "7d",
        "30d",
    ]
    registry = er.async_get(hass)
    entity_ids = [
        registry.async_get_entity_id("sensor", DOMAIN, f"{mock_entry.entry_id}-{key}")
        for key in SENSOR_KEYS
    ]
    cheap_id = registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{mock_entry.entry_id}-cheap_electricity"
    )
    assert cheap_id is not None
    # English object ids, grouped under the device name; unknown until a row was sampled
    assert sorted(
        object_id(entity_id).removeprefix("kulutusvaikutus_")
        for entity_id in [*entity_ids, cheap_id]
    ) == sorted(
        [
            f"{value}_{label}"
            for value in ("consumption_effect", "weighted_average_price")
            for label in ("current_month", "last_7_days", "last_30_days")
        ]
        + ["cheap_electricity_ratio", "cheap_electricity"]
    )
    assert hass.states.get(cheap_id).state == "unknown"
    assert hass.states.get(entity_ids[0]).state == "unknown"

    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.NOT_LOADED
    # HA keeps a restored, unavailable state for the registry entries until a reload
    assert hass.states.get(cheap_id).state == "unavailable"


async def test_options_change_reloads_with_new_interval(
    hass, mock_entry, aioclient_mock
) -> None:
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    set_meter(hass, "energy")
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    before = mock_entry.runtime_data.coordinator

    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, CONF_UPDATE_INTERVAL: "30"}
    )
    await hass.async_block_till_done()

    after = mock_entry.runtime_data.coordinator
    assert after is not before
    assert after.update_interval == timedelta(minutes=30)


async def test_setup_waits_for_a_usable_consumption_sensor(
    hass, mock_entry, aioclient_mock
) -> None:
    """Neither a missing sensor nor one of another kind is accepted; each attempt reports not ready."""
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    mock_entry.add_to_hass(hass)

    assert not await hass.config_entries.async_setup(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY
    assert (
        mock_entry.reason
        == "Waiting for sensor.meter to be an energy (kWh) or power (W, kW) sensor"
    )

    await hass.config_entries.async_remove(mock_entry.entry_id)
    set_meter(hass, "other")
    mock_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY

    await hass.config_entries.async_remove(mock_entry.entry_id)
    set_meter(hass, "energy")
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    assert mock_entry.state is ConfigEntryState.LOADED

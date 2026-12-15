"""Setup, unload and options reload of the integration."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.kulutusvaikutus import async_migrate_entry
from custom_components.kulutusvaikutus.const import (
    CONF_CONSUMPTION_ENTITY_ID,
    CONF_SPOT_ENTITY_ID,
    CONF_SPOT_SOURCE,
    CONF_UPDATE_TRIGGER,
    DOMAIN,
    LEGACY_CONF_UPDATE_INTERVAL,
    LEGACY_INTERVAL_TRIGGER,
    SPOT_SOURCE_SAHKOTIN,
    SPOT_SOURCE_SENSOR,
    Resolution,
)
from custom_components.kulutusvaikutus.coordinator import (
    KulutusvaikutusRuntimeData,
    sums_store,
)
from custom_components.kulutusvaikutus.prices import (
    DATA_PRICE_SOURCES,
    SAHKOTIN_URL,
    async_remove_unused_price_cache,
    price_store,
)
from tests.conftest import MOCK_OPTIONS
from tests.test_coordinator import set_meter

SENSOR_KEYS = [
    f"{value}_{period}"
    for value in ("consumption_effect", "weighted_average_price")
    for period in ("current_month", "current_day", "7d", "30d")
]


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
        "current_day",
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
            for label in (
                "current_month",
                "current_day",
                "last_7_days",
                "last_30_days",
            )
        ]
        + ["cheap_electricity"]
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
        mock_entry, options={**MOCK_OPTIONS, CONF_UPDATE_TRIGGER: "1kwh"}
    )
    await hass.async_block_till_done()

    after = mock_entry.runtime_data.coordinator
    assert after is not before
    assert after._trigger == 1.0  # the new trigger is in force after the reload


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
        == "Waiting for sensor.meter to be an energy (kWh, Wh or MWh) sensor"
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


async def test_an_old_entry_gets_the_value_trigger(hass, aioclient_mock) -> None:
    """A version-1 entry (poll interval) is migrated to 1 kWh and still loads."""
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    set_meter(hass, "energy")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Kulutusvaikutus",
        version=1,
        data={
            CONF_SPOT_SOURCE: SPOT_SOURCE_SAHKOTIN,
            CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
        },
        options={**MOCK_OPTIONS, LEGACY_CONF_UPDATE_INTERVAL: "15"},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 2
    assert entry.options[CONF_UPDATE_TRIGGER] == LEGACY_INTERVAL_TRIGGER
    assert LEGACY_CONF_UPDATE_INTERVAL not in entry.options
    assert entry.state is ConfigEntryState.LOADED


async def test_a_current_entry_is_not_migrated_again(hass, mock_entry) -> None:
    mock_entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, mock_entry)
    assert dict(mock_entry.options) == MOCK_OPTIONS


async def test_removing_the_entry_deletes_its_stored_day_sums(
    hass, mock_entry, aioclient_mock
) -> None:
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    set_meter(hass, "energy")
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = mock_entry.runtime_data.coordinator
    await coordinator.async_flush()
    store = sums_store(hass, mock_entry.entry_id)
    assert await store.async_load() is not None

    assert await hass.config_entries.async_remove(mock_entry.entry_id)

    # A fresh store, as after a restart, finds nothing; the one already loaded keeps its copy.
    assert await sums_store(hass, mock_entry.entry_id).async_load() is None


async def test_removing_the_last_entry_deletes_the_shared_price_cache(
    hass, mock_entry, aioclient_mock
) -> None:
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    set_meter(hass, "energy")
    mock_entry.add_to_hass(hass)
    await price_store(hass, Resolution("hourly"), True).async_save(
        {"prices": [["2026-12-15T00:00:00.000Z", 0.045]]}
    )
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()

    assert await price_store(hass, Resolution("hourly"), True).async_load() is not None
    assert (Resolution("hourly"), True) in hass.data[DATA_PRICE_SOURCES]

    assert await hass.config_entries.async_remove(mock_entry.entry_id)

    assert await price_store(hass, Resolution("hourly"), True).async_load() is None
    assert not hass.data[DATA_PRICE_SOURCES]


async def test_a_sensor_source_entry_removes_no_price_cache(
    hass, mock_entry, aioclient_mock
) -> None:
    """The sensor source shares no cache; removing such an entry leaves the sahkotin cache alone."""
    set_meter(hass, "energy")
    await price_store(hass, Resolution("hourly"), True).async_save({"prices": []})
    sensor_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Kulutusvaikutus",
        data={
            CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR,
            CONF_SPOT_ENTITY_ID: "sensor.spot",
            CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
        },
        options=MOCK_OPTIONS,
        version=2,
    )
    sensor_entry.add_to_hass(hass)

    await async_remove_unused_price_cache(hass, sensor_entry)

    assert await price_store(hass, Resolution("hourly"), True).async_load() is not None


async def test_removing_one_of_two_entries_keeps_the_shared_price_cache(
    hass, mock_entry, aioclient_mock
) -> None:
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    set_meter(hass, "energy")
    mock_entry.add_to_hass(hass)
    second = MockConfigEntry(
        domain=DOMAIN,
        title="Kulutusvaikutus",
        data={
            CONF_SPOT_SOURCE: SPOT_SOURCE_SAHKOTIN,
            CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
        },
        options=MOCK_OPTIONS,
        version=2,
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    # Setting the component up loads every entry of the domain, `second` included.
    assert second.state is ConfigEntryState.LOADED

    await price_store(hass, Resolution("hourly"), True).async_save(
        {"prices": [["2026-12-15T00:00:00.000Z", 0.045]]}
    )

    assert await hass.config_entries.async_remove(mock_entry.entry_id)

    assert await price_store(hass, Resolution("hourly"), True).async_load() is not None
    assert (Resolution("hourly"), True) in hass.data[DATA_PRICE_SOURCES]

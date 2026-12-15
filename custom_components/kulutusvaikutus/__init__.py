"""The Kulutusvaikutus integration."""

import logging

from homeassistant.config_entries import ConfigEntryNotReady
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import (
    CONF_CONSUMPTION_ENTITY_ID,
    CONF_UPDATE_TRIGGER,
    LEGACY_CONF_UPDATE_INTERVAL,
    LEGACY_INTERVAL_TRIGGER,
)
from .coordinator import (
    ConsumptionTracker,
    KulutusvaikutusConfigEntry,
    KulutusvaikutusCoordinator,
    KulutusvaikutusRuntimeData,
    sums_store,
)
from .prices import async_remove_unused_price_cache

PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: KulutusvaikutusConfigEntry
) -> bool:
    """Set up the coordinator and forward the entry to the entity platforms."""
    coordinator = KulutusvaikutusCoordinator(hass, entry)
    _require_usable_sensors(hass, entry)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = KulutusvaikutusRuntimeData(coordinator)
    await coordinator.async_start()
    entry.async_on_unload(coordinator.async_stop)
    entry.async_on_unload(coordinator.async_flush)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_on_options_change))
    return True


def _require_usable_sensors(
    hass: HomeAssistant, entry: KulutusvaikutusConfigEntry
) -> None:
    """Report the entry as not ready until the consumption sensor is an energy sensor."""
    entity_id = str(entry.data[CONF_CONSUMPTION_ENTITY_ID])
    kind = ConsumptionTracker(hass, entity_id).kind
    if kind is None:
        raise ConfigEntryNotReady(
            f"Waiting for {entity_id} to be an energy (kWh, Wh or MWh) sensor"
        )


async def async_migrate_entry(
    hass: HomeAssistant, entry: KulutusvaikutusConfigEntry
) -> bool:
    """Replace the removed poll interval with the value trigger (issue #7)."""
    if entry.version >= 2:
        return True
    options = dict(entry.options)
    options.pop(LEGACY_CONF_UPDATE_INTERVAL, None)
    options[CONF_UPDATE_TRIGGER] = LEGACY_INTERVAL_TRIGGER
    hass.config_entries.async_update_entry(entry, options=options, version=2)
    _LOGGER.info(
        "Migrated %s: update_interval -> update_trigger=%s",
        entry.title,
        LEGACY_INTERVAL_TRIGGER,
    )
    return True


async def _async_reload_on_options_change(
    hass: HomeAssistant, entry: KulutusvaikutusConfigEntry
) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: KulutusvaikutusConfigEntry
) -> bool:
    """Unload the entity platforms."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant, entry: KulutusvaikutusConfigEntry
) -> None:
    """Drop the stored day sums with the entry, and the shared price cache with its last user."""
    await sums_store(hass, entry.entry_id).async_remove()
    await async_remove_unused_price_cache(hass, entry)

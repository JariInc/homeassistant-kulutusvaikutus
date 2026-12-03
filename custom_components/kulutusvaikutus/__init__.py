"""The Kulutusvaikutus integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import (
    KulutusvaikutusConfigEntry,
    KulutusvaikutusCoordinator,
    KulutusvaikutusRuntimeData,
)

PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR)


async def async_setup_entry(
    hass: HomeAssistant, entry: KulutusvaikutusConfigEntry
) -> bool:
    """Set up the coordinator and forward the entry to the entity platforms."""
    coordinator = KulutusvaikutusCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = KulutusvaikutusRuntimeData(coordinator)
    await coordinator.async_start()
    entry.async_on_unload(coordinator.async_stop)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_on_options_change))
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

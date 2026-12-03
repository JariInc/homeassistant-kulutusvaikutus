"""Cheap-electricity boolean for the tracking period."""

from typing import Any, override

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import KulutusvaikutusConfigEntry, KulutusvaikutusCoordinator
from .sensor import _common_attributes, _device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KulutusvaikutusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the cheap-electricity binary sensor."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities([KulutusvaikutusCheapBinarySensor(coordinator)])


class KulutusvaikutusCheapBinarySensor(
    CoordinatorEntity[KulutusvaikutusCoordinator], BinarySensorEntity
):
    """True while the current spot price is below the tracking period's weighted average."""

    _attr_has_entity_name = True
    _attr_translation_key = "cheap_electricity"
    _attr_icon = "mdi:flash"

    def __init__(self, coordinator: KulutusvaikutusCoordinator) -> None:
        """Track the tracking period's cheap boolean."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}-cheap_electricity"
        self._attr_device_info = _device_info(coordinator.entry)

    @property
    @override
    def is_on(self) -> bool | None:
        """Unknown until a price was sampled."""
        return self.coordinator.data.cheap

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """What the boolean is computed from."""
        data = self.coordinator.data
        tracking = data.periods.get(data.tracking_period)
        return {
            "current_price": data.current_price,
            "weighted_average": None if tracking is None else tracking.weighted_average,
            "tracking_period": data.tracking_period,
            **_common_attributes(data),
        }

"""Sensors for every billing period and the cheap-electricity ratio.

Consumption effect and weighted average price per billing period, plus the
cheap-electricity ratio for the tracking period.
"""

from collections.abc import Callable
from typing import Any, override

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .calculation import month_key
from .const import DOMAIN, PERIOD_CURRENT_MONTH, PERIOD_DAYS
from .coordinator import (
    KulutusvaikutusConfigEntry,
    KulutusvaikutusCoordinator,
    KulutusvaikutusData,
    PeriodResult,
)

_UNIT = "€/kWh"
_SENSOR_KINDS = ("consumption_effect", "weighted_average_price")
# The periods a user may turn off; the current day and month are always shown.
_OPTIONAL_KEYS = {
    f"{kind}_{period}" for kind in _SENSOR_KINDS for period in PERIOD_DAYS
}


def _device_info(entry: KulutusvaikutusConfigEntry) -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name="Kulutusvaikutus")


def previous_month_attributes(previous: PeriodResult | None) -> dict[str, Any]:
    """The archived figures of the month before the current one, ready to compare with the bill."""
    if previous is None:
        return {"previous_month": None}
    return {
        "previous_month": month_key(previous.start)
        if previous.start is not None
        else None,
        "previous_month_effect": previous.effect,
        "previous_month_weighted_average_price": previous.weighted_average,
        "previous_month_kwh": previous.kwh,
    }


def _common_attributes(data: KulutusvaikutusData) -> dict[str, Any]:
    return {
        "resolution": data.resolution.value,
        "vat_included": data.vat,
        "price_source": data.price_source,
        "last_update": data.updated.isoformat(),
    }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KulutusvaikutusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the period sensors and the cheap-electricity ratio."""
    coordinator = entry.runtime_data.coordinator
    _async_sync_disabled(hass, entry, coordinator.period_ids)
    async_add_entities(
        [
            KulutusvaikutusPeriodSensor(
                coordinator,
                period,
                f"consumption_effect_{period}",
                lambda result: result.effect,
            )
            for period in coordinator.period_ids
        ]
        + [
            KulutusvaikutusPeriodSensor(
                coordinator,
                period,
                f"weighted_average_price_{period}",
                lambda result: result.weighted_average,
            )
            for period in coordinator.period_ids
        ]
        + [KulutusvaikutusCheapRatioSensor(coordinator)]
    )


def _async_sync_disabled(
    hass: HomeAssistant, entry: KulutusvaikutusConfigEntry, periods: list[str]
) -> None:
    """Disable the sensors of periods the user turned off, and re-enable the ones they turned on.

    An entity the user disabled stays disabled: only entries this integration disabled are
    re-enabled, so the period selection never overrides a manual choice.
    """
    selected = {f"{kind}_{period}" for kind in _SENSOR_KINDS for period in periods}
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        key = entity.unique_id.removeprefix(f"{entry.entry_id}-")
        if key not in _OPTIONAL_KEYS:
            continue
        if key in selected:
            if entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION:
                registry.async_update_entity(entity.entity_id, disabled_by=None)
        elif entity.disabled_by is None:
            registry.async_update_entity(
                entity.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION
            )


class KulutusvaikutusPeriodSensor(
    CoordinatorEntity[KulutusvaikutusCoordinator], SensorEntity
):
    """Consumption effect or weighted average price of one billing period."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = _UNIT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4  # a hundredth of a cent per kWh
    _attr_icon = "mdi:calculator-variant"

    def __init__(
        self,
        coordinator: KulutusvaikutusCoordinator,
        period: str,
        key: str,
        value: Callable[[PeriodResult], float | None],
    ) -> None:
        """Describe one value of one period."""
        super().__init__(coordinator)
        self._period = period
        self._value = value
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.entry.entry_id}-{key}"
        self._attr_device_info = _device_info(coordinator.entry)

    @property
    @override
    def native_value(self) -> StateType:
        """The period's effect or weighted average, unknown until it has data."""
        return self._value(self.coordinator.data.periods[self._period])

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Period bounds, consumption and the source settings."""
        result = self.coordinator.data.periods[self._period]
        attributes = {
            "period_start": result.start.isoformat()
            if result.start is not None
            else None,
            "period_end": result.end.isoformat() if result.end is not None else None,
            "period_kwh": result.kwh,
            "intervals": result.intervals,
            **_common_attributes(self.coordinator.data),
        }
        if self._period == PERIOD_CURRENT_MONTH:
            attributes.update(
                previous_month_attributes(self.coordinator.data.previous_month)
            )
        return attributes


class KulutusvaikutusCheapRatioSensor(
    CoordinatorEntity[KulutusvaikutusCoordinator], SensorEntity
):
    """How far the current price is below the tracking period's weighted average (0 to 1)."""

    _attr_has_entity_name = True
    _attr_translation_key = "cheap_electricity_ratio"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 3
    _attr_icon = "mdi:scale-balance"

    def __init__(self, coordinator: KulutusvaikutusCoordinator) -> None:
        """Track the tracking period's cheap ratio."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}-cheap_electricity_ratio"
        self._attr_device_info = _device_info(coordinator.entry)

    @property
    @override
    def native_value(self) -> StateType:
        """0 to 1, unknown until a price was sampled."""
        return self.coordinator.data.cheap_ratio

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """What the ratio is computed from."""
        data = self.coordinator.data
        return {
            "current_price": data.current_price,
            "weighted_average": self._tracking_weighted_average(data),
            **_common_attributes(data),
        }

    @staticmethod
    def _tracking_weighted_average(data: KulutusvaikutusData) -> float | None:
        result = data.periods.get(data.tracking_period)
        return None if result is None else result.weighted_average

"""Entities render the coordinator's results."""

from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.kulutusvaikutus.calculation import PriceRow
from tests.test_coordinator import T0, hourly_rows, refresh_with


async def entity_ids(hass, entry) -> dict[str, str]:
    """Object id -> entity id for every entity of the entry."""
    registry = er.async_get(hass)
    found = {
        entity.unique_id.removeprefix(f"{entry.entry_id}-"): entity.entity_id
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert len(found) == 8
    return found


async def test_period_sensors_follow_the_sampled_rows(
    hass, mock_entry, monkeypatch
) -> None:
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    ids = await entity_ids(hass, mock_entry)

    # three cheap hours of 1 kWh, then an expensive hour without consumption
    rows = [*hourly_rows(3, 0.10), PriceRow(T0.replace(hour=3), 0.50, 0.0)]
    await refresh_with(mock_entry.runtime_data.coordinator, monkeypatch, rows)
    await hass.async_block_till_done()

    effect = hass.states.get(ids["consumption_effect_current_month"])
    weighted = hass.states.get(ids["weighted_average_price_current_month"])
    assert float(effect.state) == pytest.approx(0.10)  # 0.20 - 0.10
    assert float(weighted.state) == pytest.approx(0.10)
    assert effect.attributes["unit_of_measurement"] == "€/kWh"
    expected_attributes = {
        "period_start": T0.isoformat(),
        "period_end": T0.replace(hour=3).isoformat(),
        "period_kwh": 3.0,
        "intervals": 4,
        "resolution": "hourly",
        "vat_included": True,
        "price_source": "sahkotin",
    }
    assert {
        key: effect.attributes[key] for key in expected_attributes
    } == expected_attributes
    assert "last_update" in effect.attributes
    assert float(hass.states.get(ids["consumption_effect_7d"]).state) == pytest.approx(
        0.10
    )
    assert float(
        hass.states.get(ids["weighted_average_price_30d"]).state
    ) == pytest.approx(0.10)
    assert ids["consumption_effect_current_month"].endswith(
        "consumption_effect_current_month"
    )


async def test_cheap_sensors_describe_the_tracking_period(
    hass, mock_entry, monkeypatch
) -> None:
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    ids = await entity_ids(hass, mock_entry)

    # one expensive hour, then cheap ones: the latest price is far below the month's average
    rows = [PriceRow(T0, 1.0, 1.0), *hourly_rows(3, 0.10, T0.replace(hour=1))]
    await refresh_with(mock_entry.runtime_data.coordinator, monkeypatch, rows)
    await hass.async_block_till_done()

    ratio = hass.states.get(ids["cheap_electricity_ratio"])
    cheap = hass.states.get(ids["cheap_electricity"])
    average = 1.3 / 4
    assert float(ratio.state) == pytest.approx((average - 0.10) / average)
    assert cheap.state == "on"
    common = {
        "current_price": 0.10,
        "weighted_average": average,
        "resolution": "hourly",
        "vat_included": True,
        "price_source": "sahkotin",
    }
    assert {key: ratio.attributes[key] for key in common} == pytest.approx(common)
    assert "last_update" in ratio.attributes
    assert {key: cheap.attributes[key] for key in common} == pytest.approx(common)
    assert cheap.attributes["tracking_period"] == "current_month"


async def test_entities_unavailable_when_sampling_fails(
    hass, mock_entry, monkeypatch
) -> None:
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    ids = await entity_ids(hass, mock_entry)

    async def sample() -> PriceRow | None:
        raise RuntimeError("price source down")

    monkeypatch.setattr(mock_entry.runtime_data.coordinator, "_async_sample", sample)
    await mock_entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(ids["cheap_electricity_ratio"]).state == "unavailable"
    assert (
        hass.states.get(ids["consumption_effect_current_month"]).state == "unavailable"
    )
    assert hass.states.get(ids["cheap_electricity"]).state == "unavailable"

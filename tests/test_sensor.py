"""Entities render the coordinator's results."""

from datetime import timedelta

from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest

from custom_components.kulutusvaikutus.coordinator import KulutusvaikutusCoordinator
from custom_components.kulutusvaikutus.prices import SAHKOTIN_URL
from tests.test_coordinator import HOUR, poll, set_meter

# Recent whole hours: the client trims prices older than 60 days.
T0 = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(hours=3)
PRICES = [  # EUR/MWh: 0.10 then 0.50 EUR/kWh
    {
        "date": T0.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "value": 100,
    },
    {
        "date": (T0 + HOUR).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "value": 500,
    },
]


async def setup_entry(
    hass, mock_entry, aioclient_mock, prices=None
) -> tuple[KulutusvaikutusCoordinator, dict[str, str]]:
    """The entry set up with sahkotin.fi serving `prices` (EUR/MWh); the consumption meter exists."""
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": prices or PRICES})
    set_meter(hass, "energy")
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    ids = {
        entity.unique_id.removeprefix(f"{mock_entry.entry_id}-"): entity.entity_id
        for entity in er.async_entries_for_config_entry(registry, mock_entry.entry_id)
    }
    assert len(ids) == 8
    return mock_entry.runtime_data.coordinator, ids


async def test_sensors_stay_unknown_until_an_interval_was_finalized(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    coordinator, ids = await setup_entry(hass, mock_entry, aioclient_mock)

    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)

    assert hass.states.get(ids["consumption_effect_current_month"]).state == "unknown"
    assert hass.states.get(ids["cheap_electricity"]).state == "unknown"


async def test_period_sensors_follow_the_finalized_intervals(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    coordinator, ids = await setup_entry(hass, mock_entry, aioclient_mock)

    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)
    await poll(
        coordinator, monkeypatch, T0 + HOUR + HOUR / 60, 1
    )  # 1 kWh in the cheap hour
    await poll(
        coordinator, monkeypatch, T0 + 2 * HOUR + HOUR / 60, 1
    )  # nothing in the expensive hour
    await hass.async_block_till_done()

    effect = hass.states.get(ids["consumption_effect_current_month"])
    weighted = hass.states.get(ids["weighted_average_price_current_month"])
    assert float(effect.state) == pytest.approx(0.20)  # (0.10 + 0.50) / 2 - 0.10
    assert float(weighted.state) == pytest.approx(0.10)
    assert effect.attributes["unit_of_measurement"] == "€/kWh"
    assert {
        key: effect.attributes[key]
        for key in (
            "period_start",
            "period_end",
            "period_kwh",
            "intervals",
            "resolution",
            "vat_included",
            "price_source",
        )
    } == {
        "period_start": T0.isoformat(),
        "period_end": (T0 + HOUR).isoformat(),
        "period_kwh": 1.0,
        "intervals": 2,
        "resolution": "hourly",
        "vat_included": True,
        "price_source": "sahkotin",
    }
    assert effect.attributes["last_update"]
    assert float(hass.states.get(ids["consumption_effect_7d"]).state) == pytest.approx(
        0.20
    )
    assert float(
        hass.states.get(ids["weighted_average_price_30d"]).state
    ) == pytest.approx(0.10)


async def test_cheap_sensors_describe_the_tracking_period(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    coordinator, ids = await setup_entry(hass, mock_entry, aioclient_mock)

    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)
    await poll(
        coordinator, monkeypatch, T0 + HOUR + HOUR / 60, 1
    )  # the latest price, 0.50, is above the average
    await hass.async_block_till_done()

    cheap = hass.states.get(ids["cheap_electricity"])
    ratio = hass.states.get(ids["cheap_electricity_ratio"])
    assert cheap.state == "off"
    assert float(ratio.state) == 0.0
    common = {
        "current_price": 0.10,
        "weighted_average": 0.10,
        "resolution": "hourly",
        "vat_included": True,
        "price_source": "sahkotin",
    }
    assert {key: cheap.attributes[key] for key in common} == common
    assert cheap.attributes["tracking_period"] == "current_month"
    assert {key: ratio.attributes[key] for key in common} == common


async def test_entities_unavailable_when_the_source_fails(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    coordinator, ids = await setup_entry(hass, mock_entry, aioclient_mock)

    async def sample(now):
        raise RuntimeError("price source down")

    monkeypatch.setattr(coordinator._source, "async_sample", sample)
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert (
        hass.states.get(ids["consumption_effect_current_month"]).state == "unavailable"
    )
    assert hass.states.get(ids["cheap_electricity"]).state == "unavailable"

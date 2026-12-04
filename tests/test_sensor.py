"""Entities render the coordinator's results."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_component import DATA_INSTANCES
from homeassistant.util import dt as dt_util
import pytest

from custom_components.kulutusvaikutus.const import CONF_ADDITIONAL_PERIODS
from custom_components.kulutusvaikutus.coordinator import KulutusvaikutusCoordinator
from custom_components.kulutusvaikutus.prices import SAHKOTIN_URL
from tests.conftest import MOCK_OPTIONS
from tests.test_coordinator import HOUR, poll, set_meter

HELSINKI = ZoneInfo("Europe/Helsinki")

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
    assert len(ids) == 10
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
    assert float(effect.state) == pytest.approx(
        -0.20
    )  # 0.10 - (0.10 + 0.50) / 2, a credit
    assert float(weighted.state) == pytest.approx(0.10)
    assert effect.attributes[ATTR_UNIT_OF_MEASUREMENT] == "€/kWh"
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
        "period_start": datetime.combine(
            T0.date(), datetime.min.time(), HELSINKI
        ).isoformat(),
        "period_end": (T0 + HOUR).isoformat(),
        "period_kwh": 1.0,
        "intervals": 2,
        "resolution": "hourly",
        "vat_included": True,
        "price_source": "sahkotin",
    }
    assert effect.attributes["last_update"]
    assert float(hass.states.get(ids["consumption_effect_7d"]).state) == pytest.approx(
        -0.20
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
        "current_price": 0.50,  # the interval being sampled right now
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


async def test_previous_month_figures_appear_after_a_rollover(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    """The current-month sensors carry the archived figures of the month that just ended."""
    helsinki = dt_util.now(HELSINKI)
    first_of_month = helsinki.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    boundary = first_of_month.astimezone(UTC)
    prices = [
        {
            "date": (boundary + HOUR * offset)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "value": value,
        }
        for offset, value in ((-1, 100), (0, 200), (1, 300))
    ]
    coordinator, ids = await setup_entry(hass, mock_entry, aioclient_mock, prices)

    await poll(coordinator, monkeypatch, boundary - HOUR + timedelta(minutes=1), 0)
    await poll(
        coordinator, monkeypatch, boundary + timedelta(minutes=2), 1
    )  # 1 kWh in the old month's last hour
    await poll(coordinator, monkeypatch, boundary + HOUR + timedelta(minutes=2), 1)

    effect = hass.states.get(ids["consumption_effect_current_month"])
    weighted = hass.states.get(ids["weighted_average_price_current_month"])
    assert effect.attributes["previous_month"] == (
        first_of_month - timedelta(days=1)
    ).strftime("%Y-%m")
    assert (
        effect.attributes["previous_month_effect"] == 0.0
    )  # one interval: simple and weighted averages coincide
    assert effect.attributes["previous_month_kwh"] == 1.0
    assert weighted.attributes[
        "previous_month_weighted_average_price"
    ] == pytest.approx(0.1)
    assert (
        hass.states.get(ids["consumption_effect_7d"]).attributes.get("previous_month")
        is None
    )


async def test_previous_month_attributes_are_null_before_a_rollover(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    coordinator, ids = await setup_entry(hass, mock_entry, aioclient_mock)
    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)

    assert (
        hass.states.get(ids["consumption_effect_current_month"]).attributes[
            "previous_month"
        ]
        is None
    )


async def test_display_precision_fits_the_number(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    """€/kWh sensors show a hundredth of a cent, the 0 to 1 ratio three decimals; the states keep full precision."""
    coordinator, ids = await setup_entry(hass, mock_entry, aioclient_mock)
    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + HOUR / 60, 1)
    await hass.async_block_till_done()
    component = hass.data[DATA_INSTANCES]["sensor"]

    effect = component.get_entity(ids["consumption_effect_current_month"])
    weighted = component.get_entity(ids["weighted_average_price_current_month"])
    ratio = component.get_entity(ids["cheap_electricity_ratio"])
    assert effect is not None and weighted is not None and ratio is not None
    assert effect.suggested_display_precision == 4
    assert weighted.suggested_display_precision == 4
    assert ratio.suggested_display_precision == 3
    assert hass.states.get(ids["cheap_electricity_ratio"]).state == str(
        coordinator.data.cheap_ratio
    )  # displayed rounded, stored as computed


async def test_an_unchecked_period_is_disabled_and_re_enabled(
    hass, mock_entry, aioclient_mock
) -> None:
    """The sensors of a period follow the selection: unchecking disables them, checking brings them back."""
    _, ids = await setup_entry(hass, mock_entry, aioclient_mock)
    registry = er.async_get(hass)

    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, CONF_ADDITIONAL_PERIODS: ["30d"]}
    )
    await hass.async_block_till_done()

    for key in ("consumption_effect_7d", "weighted_average_price_7d"):
        entity = registry.async_get(ids[key])
        assert entity is not None
        assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION

    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, CONF_ADDITIONAL_PERIODS: ["7d", "30d"]}
    )
    await hass.async_block_till_done()

    for key in ("consumption_effect_7d", "weighted_average_price_7d"):
        entity = registry.async_get(ids[key])
        assert entity is not None
        assert entity.disabled_by is None
        assert hass.states.get(ids[key]) is not None


async def test_a_period_disabled_by_the_user_stays_disabled(
    hass, mock_entry, aioclient_mock
) -> None:
    """The period selection never overrides a choice the user made in the registry UI."""
    _, ids = await setup_entry(hass, mock_entry, aioclient_mock)
    registry = er.async_get(hass)
    registry.async_update_entity(
        ids["consumption_effect_7d"], disabled_by=er.RegistryEntryDisabler.USER
    )

    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, CONF_ADDITIONAL_PERIODS: ["30d"]}
    )
    await (
        hass.async_block_till_done()
    )  # the period is unchecked, the entity stays the user's

    hass.config_entries.async_update_entry(mock_entry, options=dict(MOCK_OPTIONS))
    await hass.async_block_till_done()  # checked again, still the user's choice

    entity = registry.async_get(ids["consumption_effect_7d"])
    assert entity is not None
    assert entity.disabled_by is er.RegistryEntryDisabler.USER


async def test_prices_can_be_shown_in_cents(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    """The price unit option scales every price on the entities, states and attributes alike."""
    _, ids = await setup_entry(hass, mock_entry, aioclient_mock)
    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, "price_unit": "cent"}
    )
    await hass.async_block_till_done()  # the options flow reloads the entry
    coordinator = mock_entry.runtime_data.coordinator

    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + HOUR / 60, 1)
    await hass.async_block_till_done()

    data = coordinator.data
    month = data.periods["current_month"]
    cheap = hass.states.get(ids["cheap_electricity"])
    effect = hass.states.get(ids["consumption_effect_current_month"])
    weighted = hass.states.get(ids["weighted_average_price_current_month"])
    ratio = hass.states.get(ids["cheap_electricity_ratio"])
    assert float(effect.state) == pytest.approx(month.effect * 100)
    assert effect.attributes["unit_of_measurement"] == "c/kWh"
    assert float(weighted.state) == pytest.approx(month.weighted_average * 100)
    assert weighted.attributes["price_unit"] == "c/kWh"
    assert cheap.attributes["current_price"] == pytest.approx(data.current_price * 100)
    assert cheap.attributes["weighted_average"] == pytest.approx(
        month.weighted_average * 100
    )
    assert ratio.attributes["current_price"] == pytest.approx(data.current_price * 100)
    assert ratio.attributes["weighted_average"] == pytest.approx(
        month.weighted_average * 100
    )

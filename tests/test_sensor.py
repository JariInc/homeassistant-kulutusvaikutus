"""Entities render the coordinator's results."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_component import DATA_INSTANCES
from homeassistant.util import dt as dt_util
import pytest

from custom_components.kulutusvaikutus.const import (
    CONF_ADDITIONAL_PERIODS,
    CONF_BASE_PRICE,
    CONF_EFFECTIVE_PRICE,
    CONF_PRICE_UNIT,
    DOMAIN,
)
from custom_components.kulutusvaikutus.coordinator import KulutusvaikutusCoordinator
from custom_components.kulutusvaikutus.prices import SAHKOTIN_URL
from tests.conftest import MOCK_OPTIONS
from tests.test_coordinator import HOUR, FakeSource, poll, set_meter

HELSINKI = ZoneInfo("Europe/Helsinki")


def anchor(now: datetime) -> datetime:
    """A recent whole hour of the current Helsinki month, as a UTC instant."""
    # A run just after midnight on the 1st would step into the previous month; 04:00 local keeps
    # the UTC and Helsinki dates equal too, which the period_start assertions rely on.
    local = now.astimezone(HELSINKI)
    month_start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    recent = (local - timedelta(hours=3)).replace(minute=0, second=0, microsecond=0)
    return max(recent, month_start + timedelta(hours=4)).astimezone(UTC)


# Recent whole hours: the client trims prices older than 60 days.
T0 = anchor(dt_util.utcnow())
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
    assert len(ids) == 9 + bool(mock_entry.options.get(CONF_EFFECTIVE_PRICE))
    return mock_entry.runtime_data.coordinator, ids


def test_the_anchor_stays_inside_the_current_month() -> None:
    """A suite start just past midnight on the 1st may not anchor the rows in the previous month."""
    after_midnight = anchor(datetime(2026, 12, 1, 0, 30, tzinfo=HELSINKI))
    mid_month = anchor(datetime(2026, 12, 15, 12, tzinfo=UTC))

    assert after_midnight == datetime(2026, 12, 1, 2, tzinfo=UTC)
    assert after_midnight.astimezone(HELSINKI).month == 12
    assert mid_month == datetime(2026, 12, 15, 9, tzinfo=UTC)  # three hours back
    assert mid_month.date() == mid_month.astimezone(HELSINKI).date()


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
        "period_end": (T0 + 2 * HOUR).isoformat(),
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
    assert cheap.state == "off"
    common = {
        "current_price": 0.50,  # the interval being sampled right now
        "weighted_average": 0.10,
        "resolution": "hourly",
        "vat_included": True,
        "price_source": "sahkotin",
    }
    assert {key: cheap.attributes[key] for key in common} == common
    assert cheap.attributes["tracking_period"] == "current_month"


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
    """€/kWh sensors show a hundredth of a cent; the states keep full precision."""
    coordinator, ids = await setup_entry(hass, mock_entry, aioclient_mock)
    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + HOUR / 60, 1)
    await hass.async_block_till_done()
    component = hass.data[DATA_INSTANCES]["sensor"]

    effect = component.get_entity(ids["consumption_effect_current_month"])
    weighted = component.get_entity(ids["weighted_average_price_current_month"])
    assert effect is not None and weighted is not None
    assert effect.suggested_display_precision == 4
    assert weighted.suggested_display_precision == 4
    assert hass.states.get(ids["consumption_effect_current_month"]).state == str(
        coordinator.data.periods["current_month"].effect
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
    assert float(effect.state) == pytest.approx(month.effect * 100)
    assert effect.attributes["unit_of_measurement"] == "c/kWh"
    assert float(weighted.state) == pytest.approx(month.weighted_average * 100)
    assert weighted.attributes["price_unit"] == "c/kWh"
    assert cheap.attributes["current_price"] == pytest.approx(data.current_price * 100)
    assert cheap.attributes["weighted_average"] == pytest.approx(
        month.weighted_average * 100
    )


async def test_effective_price_adds_the_base_price_to_the_effect(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    """Opt-in: the month's effective price is the contract's base price plus the effect."""
    await setup_entry(hass, mock_entry, aioclient_mock)
    hass.config_entries.async_update_entry(
        mock_entry,
        options={
            **MOCK_OPTIONS,
            CONF_EFFECTIVE_PRICE: True,
            CONF_BASE_PRICE: 7.99,
        },
    )
    await hass.async_block_till_done()  # the options flow reloads the entry
    coordinator = mock_entry.runtime_data.coordinator
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{mock_entry.entry_id}-effective_price_current_month"
    )
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "unknown"  # no finalized interval yet

    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + HOUR / 60, 1)
    await hass.async_block_till_done()

    month = coordinator.data.periods["current_month"]
    assert month.effect is not None
    state = hass.states.get(entity_id)
    assert float(state.state) == pytest.approx(0.0799 + month.effect)
    assert state.attributes["base_price"] == pytest.approx(0.0799)  # display unit
    assert state.attributes[ATTR_UNIT_OF_MEASUREMENT] == "€/kWh"


async def test_the_month_archives_stay_off_the_effective_price_sensor(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    """The derived sensor leaves the archive rows to the two real month sensors."""
    await setup_entry(hass, mock_entry, aioclient_mock)
    hass.config_entries.async_update_entry(
        mock_entry,
        options={**MOCK_OPTIONS, CONF_EFFECTIVE_PRICE: True, CONF_BASE_PRICE: 7.99},
    )
    await hass.async_block_till_done()  # the options flow reloads the entry
    coordinator = mock_entry.runtime_data.coordinator
    ids = {
        entity.unique_id.removeprefix(f"{mock_entry.entry_id}-"): entity.entity_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), mock_entry.entry_id
        )
    }

    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + HOUR / 60, 1)
    await hass.async_block_till_done()

    effective = hass.states.get(ids["effective_price_current_month"]).attributes
    assert "monthly" not in effective
    assert "previous_month" not in effective
    for key in (
        "consumption_effect_current_month",
        "weighted_average_price_current_month",
    ):
        attributes = hass.states.get(ids[key]).attributes
        assert "monthly" in attributes
        assert "previous_month" in attributes


async def test_effective_price_follows_the_price_unit(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    """The sensor is shown in the entry's price unit; the base price keeps its cents."""
    await setup_entry(hass, mock_entry, aioclient_mock)
    hass.config_entries.async_update_entry(
        mock_entry,
        options={
            **MOCK_OPTIONS,
            CONF_PRICE_UNIT: "cent",
            CONF_EFFECTIVE_PRICE: True,
            CONF_BASE_PRICE: 7.99,
        },
    )
    await hass.async_block_till_done()
    coordinator = mock_entry.runtime_data.coordinator

    await poll(coordinator, monkeypatch, T0 + HOUR / 60, 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + HOUR / 60, 1)
    await hass.async_block_till_done()

    month = coordinator.data.periods["current_month"]
    assert month.effect is not None
    ids = {
        entity.unique_id.removeprefix(f"{mock_entry.entry_id}-"): entity.entity_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), mock_entry.entry_id
        )
    }
    state = hass.states.get(ids["effective_price_current_month"])
    assert float(state.state) == pytest.approx((0.0799 + month.effect) * 100)
    assert state.attributes["base_price"] == pytest.approx(7.99)
    assert state.attributes[ATTR_UNIT_OF_MEASUREMENT] == "c/kWh"


def _registry_entry(hass, entity_id: str) -> er.RegistryEntry:
    """The entity's registry entry, fetched afresh so it shows the latest disabled_by."""
    entity = er.async_get(hass).async_get(entity_id)
    assert entity is not None
    return entity


async def test_the_effective_price_is_disabled_with_the_option(
    hass, mock_entry, aioclient_mock
) -> None:
    """Turning the opt-in off disables the sensor in the registry instead of leaving it unavailable."""
    await setup_entry(hass, mock_entry, aioclient_mock)
    registry = er.async_get(hass)
    unique_id = f"{mock_entry.entry_id}-effective_price_current_month"

    hass.config_entries.async_update_entry(
        mock_entry,
        options={**MOCK_OPTIONS, CONF_EFFECTIVE_PRICE: True, CONF_BASE_PRICE: 7.99},
    )
    await hass.async_block_till_done()
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
    assert entity_id is not None
    assert _registry_entry(hass, entity_id).disabled_by is None

    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, CONF_BASE_PRICE: 7.99}
    )
    await hass.async_block_till_done()
    assert (
        _registry_entry(hass, entity_id).disabled_by
        is er.RegistryEntryDisabler.INTEGRATION
    )

    hass.config_entries.async_update_entry(
        mock_entry,
        options={**MOCK_OPTIONS, CONF_EFFECTIVE_PRICE: True, CONF_BASE_PRICE: 7.99},
    )
    await hass.async_block_till_done()
    assert _registry_entry(hass, entity_id).disabled_by is None
    assert hass.states.get(entity_id).state != "unavailable"


async def test_an_effective_price_disabled_by_the_user_stays_disabled(
    hass, mock_entry, aioclient_mock
) -> None:
    """The option never overrides a choice the user made in the registry UI."""
    await setup_entry(hass, mock_entry, aioclient_mock)
    enabled = {
        **MOCK_OPTIONS,
        CONF_EFFECTIVE_PRICE: True,
        CONF_BASE_PRICE: 7.99,
    }
    hass.config_entries.async_update_entry(mock_entry, options=enabled)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{mock_entry.entry_id}-effective_price_current_month"
    )
    assert entity_id is not None
    registry.async_update_entity(entity_id, disabled_by=er.RegistryEntryDisabler.USER)

    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, CONF_BASE_PRICE: 7.99}
    )
    await hass.async_block_till_done()  # the option is off, the entity stays the user's

    hass.config_entries.async_update_entry(mock_entry, options=enabled)
    await hass.async_block_till_done()  # on again, still the user's choice

    assert _registry_entry(hass, entity_id).disabled_by is er.RegistryEntryDisabler.USER


async def test_effective_price_without_a_base_price_is_not_created(
    hass, mock_entry, aioclient_mock
) -> None:
    """The toggle alone is not enough: without a base price there is nothing to add."""
    await setup_entry(hass, mock_entry, aioclient_mock)
    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, CONF_EFFECTIVE_PRICE: True}
    )
    await hass.async_block_till_done()

    assert (
        er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{mock_entry.entry_id}-effective_price_current_month"
        )
        is None
    )


async def test_the_month_sensors_carry_the_monthly_history(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    """The finished months are chartable from one attribute: month, kWh and that month's prices."""
    coordinator, ids = await setup_entry(hass, mock_entry, aioclient_mock)
    monkeypatch.setattr(coordinator, "_source", FakeSource())
    september = datetime(2026, 9, 3, 10, tzinfo=UTC)
    await poll(coordinator, monkeypatch, september + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, september + HOUR + timedelta(minutes=1), 2)
    await poll(coordinator, monkeypatch, datetime(2026, 11, 2, 8, 1, tzinfo=UTC), 2)
    await hass.async_block_till_done()

    months = coordinator.data.months
    monthly = hass.states.get(ids["consumption_effect_current_month"]).attributes[
        "monthly"
    ]
    assert [row["month"] for row in monthly] == [month.period for month in months]
    assert monthly[0]["month"] == "2026-09"
    assert monthly[0]["kwh"] == pytest.approx(2.0)
    assert monthly[0]["weighted_average"] == pytest.approx(months[0].weighted_average)
    assert monthly[0]["simple_average"] == pytest.approx(months[0].simple_average)
    assert monthly[0]["effect"] == pytest.approx(months[0].effect)
    assert "monthly" not in hass.states.get(ids["consumption_effect_7d"]).attributes

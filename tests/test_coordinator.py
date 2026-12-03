"""The coordinator's pipeline.

Intervals are finalized from the price source and the consumption sensor, then folded
into the period bookkeeping.
"""

from datetime import UTC, datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo

from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.kulutusvaikutus.const import (
    CONF_ADDITIONAL_PERIODS,
    CONF_CONSUMPTION_ENTITY_ID,
    CONF_RESOLUTION,
    CONF_SPOT_ENTITY_ID,
    CONF_SPOT_SOURCE,
    CONF_TRACKING_PERIOD,
    CONF_VAT,
    PERIOD_CURRENT_MONTH,
    SPOT_SOURCE_SENSOR,
    TIME_ZONE,
)
from custom_components.kulutusvaikutus.coordinator import KulutusvaikutusCoordinator
from tests.conftest import MOCK_OPTIONS

T0 = datetime(2026, 9, 1, 10, tzinfo=UTC)  # an hourly interval start
HOUR = timedelta(hours=1)
PRICE = 0.10


class FakeSource:
    """A price source with a fixed table; no network."""

    def __init__(self, prices: dict[datetime, float] | None = None) -> None:
        self.prices = prices if prices is not None else {}
        self.default = PRICE if prices is None else None
        self.prefetches = 0

    async def async_sample(self, now: datetime) -> None:
        return None

    async def async_price(self, interval: datetime) -> float | None:
        return self.prices.get(interval, self.default)

    async def async_prefetch(self, now: datetime) -> None:
        self.prefetches += 1


METER_KINDS = {
    "energy": {"unit_of_measurement": "kWh", "device_class": "energy"},
    "power": {"unit_of_measurement": "W", "device_class": "power"},
    "power_kW": {"unit_of_measurement": "kW", "device_class": "power"},
    "other": {"unit_of_measurement": "apples"},
}


def set_meter(hass, kind: str, reading: float | str = 0) -> None:
    """(Re)publish the consumption sensor."""
    hass.states.async_set("sensor.meter", str(reading), METER_KINDS[kind])


async def poll(
    coordinator, monkeypatch, moment: datetime, reading: float | str
) -> None:
    """One coordinator poll at `moment` with the consumption sensor at `reading`."""
    monkeypatch.setattr(dt_util, "utcnow", lambda: moment)
    state = coordinator.hass.states.get(
        "sensor.meter"
    )  # keep the attributes that identify the meter kind
    coordinator.hass.states.async_set(
        "sensor.meter", str(reading), dict(state.attributes) if state else {}
    )
    await coordinator.async_refresh()


def make_coordinator(
    hass, mock_entry, monkeypatch, source=None, meter="energy", **option_changes
) -> KulutusvaikutusCoordinator:
    """An entry on `hass` whose coordinator uses a fake price source and the given meter kind."""
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, **option_changes}
    )
    set_meter(hass, meter)
    coordinator = KulutusvaikutusCoordinator(hass, mock_entry)
    monkeypatch.setattr(
        coordinator, "_source", source if source is not None else FakeSource()
    )
    return coordinator


async def test_first_poll_only_opens_the_current_interval(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 100)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 0
    assert coordinator.data.current_price is None
    assert coordinator.data.price_source == "sahkotin"


async def test_interval_is_finalized_at_the_next_boundary_with_the_meter_delta(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 100)
    await poll(
        coordinator, monkeypatch, T0 + timedelta(minutes=31), 101.5
    )  # mid-interval poll changes nothing
    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 0
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 103.5)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 1
    assert month.kwh == pytest.approx(3.5)
    assert month.weighted_average == pytest.approx(PRICE)
    assert month.start == T0
    assert month.end == T0
    assert coordinator.data.current_price == PRICE
    assert coordinator.data.periods["7d"].intervals == 1


async def test_zero_consumption_still_counts_the_price(
    hass, mock_entry, monkeypatch
) -> None:
    """Intervals without consumption belong to the simple average even though they add nothing to the weighted one."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    source = FakeSource({T0: 0.10, T0 + HOUR: 0.30})

    monkeypatch.setattr(coordinator, "_source", source)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 50)
    await poll(
        coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 50
    )  # 0 kWh in the first hour
    await poll(coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), 51)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 2
    assert month.kwh == 1.0
    assert month.simple_average == pytest.approx(0.20)
    assert month.weighted_average == pytest.approx(0.30)
    assert month.effect == pytest.approx(-0.10)


async def test_unknown_reading_skips_the_interval_once(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), "unknown")
    await poll(
        coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), "unavailable"
    )
    await poll(
        coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), 13
    )  # no start reading
    await poll(coordinator, monkeypatch, T0 + 3 * HOUR + timedelta(minutes=1), 16)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 1
    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == 3.0
    assert (
        caplog.text.count("No consumption reading") == 1
    )  # warned once, not per skipped interval


async def test_missing_price_skips_the_interval(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, source=FakeSource({}))

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 5)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 0
    assert caplog.text.count("No spot price") == 1


async def test_meter_reset_counts_from_zero(hass, mock_entry, monkeypatch) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 900)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == 2.0


async def test_late_poll_finalizes_every_interval_that_ended(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(
        coordinator, monkeypatch, T0 + 3 * HOUR + timedelta(minutes=2), 7
    )  # three hours later

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 3
    assert month.kwh == 7.0
    assert month.end == T0 + 2 * HOUR


async def test_power_reading_applies_until_the_next_reading(
    hass, mock_entry, monkeypatch
) -> None:
    """A power reading covers the time from its own poll to the next poll, and up to the interval end."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, meter="power")

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=31), 2000)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 500)
    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 1
    assert month.kwh == pytest.approx(1.0)  # 2000 W for the second half hour

    await poll(coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), 500)
    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 2
    assert month.kwh == pytest.approx(1.5)  # 500 W over the whole second hour


async def test_power_sensor_in_kilowatts_and_unknown_samples(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, meter="power_kW")

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 2)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=31), "unknown")
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)

    # 2 kW for half an hour; the unknown half hour adds nothing
    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == pytest.approx(1.0)
    await poll(coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), 2)
    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == pytest.approx(3.0)


async def test_power_sensor_without_any_reading_skips_the_interval(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, meter="power")

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), "unavailable")
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 100)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 0


async def test_unsupported_consumption_sensor_is_skipped_with_one_warning(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, meter="other")

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 1)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 0
    assert caplog.text.count("No consumption reading") == 1


async def test_quarter_hour_resolution_shortens_the_interval(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_RESOLUTION: "15min"}
    )
    quarter = timedelta(minutes=15)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + quarter + timedelta(minutes=1), 1)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)

    assert (
        coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 4
    )  # T0, +15, +30, +45 minutes
    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == 2.0


async def test_month_rollover_resets_the_current_month(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    september_end = datetime(2026, 9, 30, 20, tzinfo=UTC)  # 23:00 Helsinki

    await poll(coordinator, monkeypatch, september_end + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, september_end + HOUR + timedelta(minutes=1), 1)
    await poll(
        coordinator, monkeypatch, september_end + 2 * HOUR + timedelta(minutes=1), 3
    )

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 1
    assert month.kwh == 2.0
    assert month.start == september_end + HOUR
    assert coordinator.data.periods["7d"].intervals == 2


async def test_sensor_spot_source_uses_the_latest_sample_of_the_interval(
    hass, mock_entry, monkeypatch
) -> None:
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={
            CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR,
            CONF_SPOT_ENTITY_ID: "sensor.spot",
            CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
        },
        options=MOCK_OPTIONS,
    )
    coordinator = KulutusvaikutusCoordinator(hass, mock_entry)
    set_meter(hass, "energy")

    hass.states.async_set("sensor.spot", "0.40")
    await poll(
        coordinator, monkeypatch, T0 + timedelta(minutes=1), 0
    )  # samples 0.40 for the first interval
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=2), 2)
    hass.states.async_set(
        "sensor.spot", "0.60"
    )  # the next interval's price; must not leak back
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=3), 2)

    assert coordinator.data.periods[
        PERIOD_CURRENT_MONTH
    ].weighted_average == pytest.approx(0.40)
    assert coordinator.data.price_source == "sensor.spot"


async def test_tracking_period_drives_the_cheap_sensors(
    hass, mock_entry, monkeypatch
) -> None:
    """Eight days: an expensive first day, cheap after, and a last hour priced between the two averages."""
    days = 8
    last = days * 24
    prices = {
        T0 + HOUR * i: 0.5 if i < 24 else (0.12 if i == last else 0.1)
        for i in range(last + 1)
    }
    coordinator = make_coordinator(
        hass,
        mock_entry,
        monkeypatch,
        source=FakeSource(prices),
        **{CONF_TRACKING_PERIOD: "7d"},
    )
    for hour in range(last + 1):  # a cumulative meter adding 1 kWh per hour
        await poll(
            coordinator, monkeypatch, T0 + HOUR * hour + timedelta(minutes=1), hour
        )
    await poll(
        coordinator,
        monkeypatch,
        T0 + HOUR * (last + 1) + timedelta(minutes=1),
        last + 1,
    )

    data = coordinator.data
    month_average = data.periods[PERIOD_CURRENT_MONTH].weighted_average
    week_average = data.periods["7d"].weighted_average
    assert month_average == pytest.approx((24 * 0.5 + 168 * 0.1 + 0.12) / 193)
    assert week_average == pytest.approx((167 * 0.1 + 0.12) / 168)
    assert month_average is not None and week_average is not None
    assert week_average < 0.12 < month_average
    # the tracking period is the 7-day window, so the latest price is not cheap
    assert data.cheap is False
    assert data.cheap_ratio == 0.0


async def test_settings_come_from_the_entry(hass, mock_entry, monkeypatch) -> None:
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={
            CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR,
            CONF_SPOT_ENTITY_ID: "sensor.spot",
            CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
        },
        options={
            **MOCK_OPTIONS,
            CONF_RESOLUTION: "15min",
            CONF_ADDITIONAL_PERIODS: [],
            CONF_VAT: False,
        },
    )
    coordinator = KulutusvaikutusCoordinator(hass, mock_entry)
    set_meter(hass, "energy")

    assert coordinator.update_interval == timedelta(minutes=15)
    await coordinator.async_refresh()

    assert coordinator.data.price_source == "sensor.spot"
    assert coordinator.data.vat is False
    assert coordinator.data.resolution == "15min"
    assert list(coordinator.data.periods) == [PERIOD_CURRENT_MONTH]


async def test_start_prefetches_and_schedules_a_daily_fetch(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    source = cast(FakeSource, coordinator._source)
    await coordinator.async_start()
    assert source.prefetches == 1

    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(days=2)
    )  # the daily trigger fires
    await hass.async_block_till_done()
    assert source.prefetches == 2
    coordinator.async_stop()  # cancels the rescheduled timer


async def test_current_month_only_never_trims_history(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_ADDITIONAL_PERIODS: []}
    )

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 1)

    assert len(coordinator._history) == 1


async def test_history_is_trimmed_once_every_window_evicted(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_ADDITIONAL_PERIODS: ["7d", "14d"]}
    )
    for hour in range(15 * 24 + 1):
        await poll(
            coordinator, monkeypatch, T0 + HOUR * hour + timedelta(minutes=1), hour
        )

    periods = coordinator.data.periods
    assert periods["7d"].intervals == 168
    assert periods["14d"].intervals == 336
    assert periods["14d"].start == T0 + timedelta(days=1)
    assert len(coordinator._history) == 15 * 24 - 24


async def test_stop_without_a_timer_is_harmless(hass, mock_entry, monkeypatch) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    coordinator.async_stop()


async def test_daily_fetch_moves_to_tomorrow_once_todays_time_has_passed(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    later_today = datetime.now(ZoneInfo(TIME_ZONE)).replace(
        hour=16, minute=0, second=0, microsecond=0
    )

    class Evening(datetime):  # today at 16:00 Helsinki: today's 15:00 is gone
        @classmethod
        def now(cls, tz=None):
            return later_today

    monkeypatch.setattr(
        "custom_components.kulutusvaikutus.coordinator.datetime", Evening
    )

    scheduled = coordinator._async_schedule_tomorrow_fetch()

    assert scheduled == (later_today + timedelta(days=1)).replace(hour=15)
    coordinator.async_stop()


async def test_a_failing_source_makes_the_entities_unavailable(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    async def sample(now: datetime) -> None:
        raise RuntimeError("price source down")

    monkeypatch.setattr(coordinator._source, "async_sample", sample)
    await coordinator.async_refresh()

    assert coordinator.last_update_success is False

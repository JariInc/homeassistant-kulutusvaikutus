"""The coordinator's pipeline.

Intervals are finalized from the price source and the consumption sensor, then folded
into the period bookkeeping.
"""

from datetime import UTC, date, datetime, timedelta
import logging
import math
from typing import cast
from zoneinfo import ZoneInfo

from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.kulutusvaikutus.calculation import interval_start
from custom_components.kulutusvaikutus.const import (
    CONF_ADDITIONAL_PERIODS,
    CONF_CONSUMPTION_ENTITY_ID,
    CONF_RESOLUTION,
    CONF_SPOT_ENTITY_ID,
    CONF_SPOT_SOURCE,
    CONF_TRACKING_PERIOD,
    CONF_UPDATE_TRIGGER,
    CONF_VAT,
    PERIOD_CURRENT_DAY,
    PERIOD_CURRENT_MONTH,
    SPOT_SOURCE_SENSOR,
    TIME_ZONE,
)
from custom_components.kulutusvaikutus.coordinator import KulutusvaikutusCoordinator
from tests.conftest import MOCK_OPTIONS

LOGGER = "custom_components.kulutusvaikutus.coordinator"

HELSINKI = ZoneInfo("Europe/Helsinki")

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
    "watt_hours": {"unit_of_measurement": "Wh", "device_class": "energy"},
    "megawatt_hours": {"unit_of_measurement": "MWh", "device_class": "energy"},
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


async def test_first_poll_counts_the_running_interval_without_persisting_it(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 100)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 1  # the running interval, nothing consumed yet
    assert month.kwh == 0.0
    assert month.weighted_average is None
    assert coordinator._state()["days"] == []  # only finished intervals are persisted
    assert coordinator.data.current_price == PRICE  # the running interval's price
    assert coordinator.data.price_source == "sahkotin"
    assert coordinator.data.previous_month is None


async def test_interval_is_finalized_at_the_next_boundary_with_the_meter_delta(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 100)
    await poll(
        coordinator, monkeypatch, T0 + timedelta(minutes=31), 101.5
    )  # mid-interval poll only moves the running interval
    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == pytest.approx(1.5)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 103.5)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 2  # the closed interval plus the running one
    assert month.kwh == pytest.approx(3.5)
    assert month.weighted_average == pytest.approx(PRICE)
    assert month.start == datetime(
        2026, 9, 1, tzinfo=HELSINKI
    )  # the day the first row fell in
    assert month.end == T0 + HOUR
    assert coordinator.data.current_price == PRICE
    assert coordinator.data.periods["7d"].intervals == 2


async def test_the_period_end_is_the_end_of_the_last_folded_interval(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 100)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 103.5)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.end == T0 + HOUR  # the last folded interval T0..T0+HOUR just ended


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
    assert month.effect == pytest.approx(
        0.10
    )  # the price paid above the simple average


async def test_a_missing_reading_keeps_the_price_and_drops_only_the_kwh(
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

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert (
        month.intervals == 4
    )  # three closed, two of them unread, plus the running one
    assert month.kwh == 3.0
    assert month.simple_average == PRICE  # every interval's price counts
    assert (
        caplog.text.count("No consumption reading") == 1
    )  # warned once, not per skipped interval


async def test_a_missing_reading_still_counts_the_price(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, source=FakeSource({T0: 0.10, T0 + HOUR: 0.50})
    )

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), "unknown")
    await poll(coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), 5)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    # both prices count; one interval's kWh is unknown
    assert month.simple_average == pytest.approx(0.30)
    assert month.weighted_average is None  # no measured consumption yet


async def test_a_running_price_counts_while_the_meter_is_unavailable(
    hass, mock_entry, monkeypatch
) -> None:
    source = FakeSource({T0: 0.10, T0 + HOUR: 0.50})
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, source=source)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 1)
    await poll(
        coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=30), "unavailable"
    )

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    simple = (0.10 + 0.50 * 0.5) / 1.5
    assert month.intervals == 2
    assert month.simple_average == pytest.approx(simple)
    assert month.weighted_average == pytest.approx(0.10)
    assert month.effect == pytest.approx(0.10 - simple)


async def test_a_meter_back_mid_interval_is_measured_from_its_first_reading(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), "unknown")
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=30), 13)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=50), 15)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.kwh == 2  # from 13, the meter's first reading

    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 16)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.kwh == 3
    assert month.intervals == 2  # the closed interval plus the running one


async def test_missing_price_skips_the_interval(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, source=FakeSource({}))

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 5)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 0
    assert caplog.text.count("No spot price") == 1


async def test_a_watt_hour_meter_is_read_in_kwh(hass, mock_entry, monkeypatch) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, meter="watt_hours")

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 1000)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 1500)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == pytest.approx(0.5)


async def test_a_megawatt_hour_meter_is_read_in_kwh(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, meter="megawatt_hours"
    )

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 1)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 1.0005)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == pytest.approx(0.5)


async def test_meter_reset_counts_from_zero(hass, mock_entry, monkeypatch) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 900)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)

    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == 2.0


async def test_late_poll_finalizes_every_interval_that_ended(
    hass, mock_entry, monkeypatch
) -> None:
    source = FakeSource(
        {T0: 0.05, T0 + HOUR: 0.5, T0 + 2 * HOUR: 0.5, T0 + 3 * HOUR: 0.5}
    )
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, source=source)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(
        coordinator, monkeypatch, T0 + 3 * HOUR + timedelta(minutes=2), 7
    )  # three hours later

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 4  # three closed intervals plus the running one
    assert month.kwh == 7.0
    assert month.end == T0 + 3 * HOUR  # the end of the last closed interval
    # The 7 kWh is split evenly, so the two expensive hours weigh in too: 0.05 alone would mean
    # the whole delta landed in the first interval.
    assert month.weighted_average == pytest.approx(0.35)


async def test_a_late_poll_over_several_intervals_is_reported_once(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)
    assert "assumes even power" not in caplog.text  # one interval, nothing to split

    await poll(coordinator, monkeypatch, T0 + 3 * HOUR + timedelta(minutes=2), 6)
    assert caplog.text.count("assumes even power") == 1


async def test_a_gap_longer_than_a_day_folds_nothing(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    """A clock jump would otherwise walk thousands of intervals and price lookups."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 100)
    await poll(coordinator, monkeypatch, T0 + 48 * HOUR + timedelta(minutes=1), 150)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 1  # only the running interval, no backfill
    assert month.kwh == 0.0
    assert caplog.text.count("the gap is longer than a day") == 1


async def test_a_clock_step_back_does_not_fold_an_interval_twice(
    hass, mock_entry, monkeypatch
) -> None:
    """The clock stepping back replays an interval already folded; it must not count it again."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 100)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 101)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=30), 100.5)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 101.5)

    (day,) = coordinator._state()["days"]
    assert day["count"] == 1  # the first fold, not the replay
    assert day["sum_kwh"] == pytest.approx(1.0)


async def test_an_unsupported_consumption_sensor_counts_only_the_price(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, meter="other")

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 1)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 2  # the finished row and the running zero-kWh row
    assert month.weighted_average is None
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
        coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 5
    )  # T0, +15, +30, +45 minutes closed, and the running one
    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == pytest.approx(2.0)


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
    assert (
        month.intervals == 2
    )  # the running interval plus the one closed after midnight
    assert month.kwh == 2.0
    assert month.start == september_end + HOUR
    assert coordinator.data.periods["7d"].intervals == 3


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
        T0 + HOUR * i: 0.5 if i < 24 else (0.12 if i >= last else 0.1)
        for i in range(last + 2)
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
    # the 7-day window is today plus the six days before it (Sep 3 .. Sep 9): hours 35..192
    assert week_average == pytest.approx((157 * 0.1 + 0.12) / 158)
    assert month_average is not None and week_average is not None
    assert week_average < 0.12 < month_average
    # the tracking period is the 7-day window, so the latest price is not cheap
    assert data.cheap is False


async def test_previous_month_is_archived_after_a_rollover(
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
    assert (
        month.intervals == 2
    )  # the running interval plus the one closed after midnight
    assert month.kwh == 2.0
    assert month.start == datetime(2026, 10, 1, tzinfo=HELSINKI)
    previous = coordinator.data.previous_month
    assert previous is not None
    assert previous.period == "previous_month"
    assert previous.intervals == 1
    assert previous.kwh == 1.0
    assert previous.weighted_average == pytest.approx(PRICE)
    assert previous.start == datetime(2026, 9, 30, tzinfo=HELSINKI)


async def test_the_monthly_history_lists_the_finished_months(
    hass, mock_entry, monkeypatch
) -> None:
    """The archive rows are the finished calendar months, oldest first, in the price unit's own numbers."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    september = T0 + timedelta(days=2)  # 2026-09-03, 12:00 Helsinki
    october = datetime(2026, 10, 5, 8, tzinfo=UTC)

    await poll(coordinator, monkeypatch, september + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, september + HOUR + timedelta(minutes=1), 2)
    await poll(coordinator, monkeypatch, october + timedelta(minutes=1), 2)
    await poll(coordinator, monkeypatch, october + HOUR + timedelta(minutes=1), 5)
    # November is the current month, so the two finished ones show up.
    await poll(coordinator, monkeypatch, datetime(2026, 11, 2, 8, 1, tzinfo=UTC), 5)

    months = coordinator.data.months
    assert [month.period for month in months] == ["2026-09", "2026-10"]
    assert [month.kwh for month in months] == pytest.approx([2.0, 3.0])
    assert months[0].start == datetime(2026, 9, 3, tzinfo=HELSINKI)
    assert months[0].weighted_average == pytest.approx(PRICE)


async def test_days_older_than_the_monthly_history_are_forgotten(
    hass, mock_entry, monkeypatch
) -> None:
    """Twelve months before today is the oldest day kept; older ones are dropped even inside the 60-day window."""
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_ADDITIONAL_PERIODS: ["60d"]}
    )
    first = datetime(2025, 9, 1, 10, tzinfo=UTC)
    for day in range(0, 481, 30):  # every month, September 2025 to December 2026
        await poll(coordinator, monkeypatch, first + timedelta(days=day), day)
        await poll(
            coordinator, monkeypatch, first + timedelta(days=day, hours=1), day + 1
        )  # a gap longer than a day folds nothing, so each step needs its own interval

    today = (first + timedelta(days=480)).date()  # 2026-12-25
    kept = sorted(coordinator._days)
    assert kept[0] == date(
        2025, 12, 30
    )  # the oldest day polled inside the twelve months
    assert kept[-1] == today
    assert [month.period for month in coordinator.data.months][0] == "2025-12"


async def test_the_monthly_history_survives_a_restart(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)
    await poll(coordinator, monkeypatch, datetime(2026, 10, 2, 9, tzinfo=UTC), 4)
    await coordinator.async_flush()

    restarted = make_coordinator(hass, mock_entry, monkeypatch)
    await restarted.async_load()
    await poll(restarted, monkeypatch, datetime(2026, 10, 2, 10, 1, tzinfo=UTC), 4)

    assert restarted.data.months == coordinator.data.months
    assert [month.period for month in restarted.data.months] == ["2026-09"]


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

    assert coordinator.update_interval is None  # events and the boundary timer drive it
    await coordinator.async_refresh()

    assert coordinator.data.price_source == "sensor.spot"
    assert coordinator.data.vat is False
    assert coordinator.data.resolution == "15min"
    assert list(coordinator.data.periods) == [PERIOD_CURRENT_MONTH, PERIOD_CURRENT_DAY]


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


async def test_a_sensor_price_source_schedules_no_daily_fetch(
    hass, mock_entry, monkeypatch
) -> None:
    """A price sensor has nothing to fetch, so the daily 15:00 trigger is not armed."""
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={
            CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR,
            CONF_SPOT_ENTITY_ID: "sensor.spot",
            CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
        },
    )
    set_meter(hass, "energy")
    coordinator = KulutusvaikutusCoordinator(hass, mock_entry)
    source = FakeSource()
    monkeypatch.setattr(coordinator, "_source", source)

    await coordinator.async_start()

    assert coordinator._unsub_daily is None
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(days=2))
    await hass.async_block_till_done()
    assert source.prefetches == 1  # the start prefetch only
    coordinator.async_stop()


async def test_days_are_kept_for_the_monthly_history(
    hass, mock_entry, monkeypatch
) -> None:
    """The monthly history of twelve months decides retention; the windows and the archive add nothing older."""
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_ADDITIONAL_PERIODS: ["14d"]}
    )
    for day in range(
        100
    ):  # one row per day, from September the 1st to December the 9th
        await poll(
            coordinator,
            monkeypatch,
            T0 + timedelta(days=day) + timedelta(minutes=1),
            day,
        )
        await poll(
            coordinator,
            monkeypatch,
            T0 + timedelta(days=day) + HOUR + timedelta(minutes=1),
            day,
        )
    today = (T0 + timedelta(days=99)).date()  # 2026-12-09
    kept = sorted(coordinator._days)
    assert kept[0] == date(2026, 9, 1)  # inside the twelve-month history
    assert kept[-1] == today
    assert coordinator.data.previous_month is not None
    assert (
        coordinator.data.previous_month.intervals == 30 * 24
    )  # one poll a day finalizes a whole day


async def test_days_are_kept_for_the_previous_month_without_windows(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_ADDITIONAL_PERIODS: []}
    )
    start = datetime(2026, 11, 30, 10, tzinfo=UTC)
    for day in range(40):  # one row every two days, into February
        await poll(
            coordinator,
            monkeypatch,
            start + timedelta(days=2 * day) + timedelta(minutes=1),
            day,
        )
        await poll(
            coordinator,
            monkeypatch,
            start + timedelta(days=2 * day) + HOUR + timedelta(minutes=1),
            day,
        )
    kept = sorted(coordinator._days)
    assert kept[0] == date(2026, 11, 30)  # inside the twelve-month history
    assert coordinator.data.previous_month is not None
    assert coordinator.data.previous_month.start == datetime(
        2027, 1, 1, tzinfo=HELSINKI
    )


async def test_stop_without_a_timer_is_harmless(hass, mock_entry, monkeypatch) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    coordinator.async_stop()


@pytest.mark.parametrize(("hour", "days_ahead"), [(10, 0), (16, 1), (15, 1)])
async def test_daily_fetch_is_armed_for_the_next_15_helsinki(
    hass, mock_entry, monkeypatch, hour, days_ahead
) -> None:
    """Before 15:00 Helsinki the fetch is today's; from 15:00 on it is tomorrow's. Pinned to the clock, not the wall."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    fake_now = datetime.now(ZoneInfo(TIME_ZONE)).replace(
        hour=hour, minute=0, second=0, microsecond=0
    )

    class AtHour(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now

    monkeypatch.setattr(
        "custom_components.kulutusvaikutus.coordinator.datetime", AtHour
    )
    monkeypatch.setattr(
        "custom_components.kulutusvaikutus.coordinator._fetch_jitter",
        lambda: timedelta(0),
    )

    scheduled = coordinator._async_schedule_tomorrow_fetch()

    assert scheduled == (fake_now + timedelta(days=days_ahead)).replace(hour=15)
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


async def test_restart_restores_the_period_sums(hass, mock_entry, monkeypatch) -> None:
    """The daily sums are persisted; a new coordinator on the same entry resumes with identical figures."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)
    await poll(coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), 3)
    await (
        coordinator.async_flush()
    )  # what unload does; the 15 s delayed save is skipped in tests
    before = coordinator.data.periods

    restarted = make_coordinator(hass, mock_entry, monkeypatch)
    await restarted.async_load()
    await restarted.async_load()  # loading twice is harmless
    await poll(
        restarted, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=2), 3
    )  # opens an interval, folds nothing
    assert restarted._state() == coordinator._state()  # the finished sums survived
    for period in ("current_month", "7d", "30d"):
        was, now = before[period], restarted.data.periods[period]
        assert (now.kwh, now.intervals, now.start, now.end) == (
            was.kwh,
            was.intervals,
            was.start,
            was.end,
        )
        # The running interval's share of the elapsed time differs between the two polls.
        assert now.weighted_average == pytest.approx(was.weighted_average, abs=1e-9)
        assert now.simple_average == pytest.approx(was.simple_average, abs=1e-3)

    await poll(restarted, monkeypatch, T0 + 3 * HOUR + timedelta(minutes=1), 4)
    after = restarted.data.periods[PERIOD_CURRENT_MONTH]
    assert after.kwh == 4.0  # the new interval adds on top of the restored sums
    assert after.start == datetime(2026, 9, 1, tzinfo=HELSINKI)
    assert after.end == T0 + 3 * HOUR  # the end of the last finalized interval


async def test_the_price_basis_survives_a_restart(
    hass, mock_entry, monkeypatch
) -> None:
    """A store summed on the entry's own basis is restored unchanged."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)

    assert coordinator._state()["resolution"] == "hourly"
    assert coordinator._state()["vat"] is True
    await coordinator.async_flush()

    restarted = make_coordinator(hass, mock_entry, monkeypatch)
    await restarted.async_load()

    assert restarted._days.keys() == coordinator._days.keys()


@pytest.mark.parametrize(
    ("stored_vat", "vat", "factor"),
    [(True, False, 1 / 1.255), (False, True, 1.255)],
)
async def test_a_changed_vat_basis_rescales_the_sums(
    hass, mock_entry, monkeypatch, caplog, stored_vat, vat, factor
) -> None:
    """VAT-inclusive prices are the ex-VAT ones times 1.255, so the days are kept, rescaled, with one warning."""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_VAT: stored_vat}
    )
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)
    await coordinator.async_flush()
    folded = next(iter(coordinator._days.values())).aggregator

    restarted = make_coordinator(hass, mock_entry, monkeypatch, **{CONF_VAT: vat})
    await restarted.async_load()

    loaded = next(iter(restarted._days.values())).aggregator
    assert loaded.sum_price == pytest.approx(folded.sum_price * factor)
    assert loaded.sum_price_kwh == pytest.approx(folded.sum_price_kwh * factor)
    assert (loaded.sum_kwh, loaded.count) == (folded.sum_kwh, folded.count)
    warnings = [record for record in caplog.records if record.name == LOGGER]
    assert len(warnings) == 1  # one warning per load, not per day
    assert warnings[0].levelno == logging.WARNING


async def test_a_sensor_source_keeps_its_sums_when_the_vat_switch_flips(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    """The VAT switch never touches a user's price sensor, so it must not touch its stored sums either."""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={
            CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR,
            CONF_SPOT_ENTITY_ID: "sensor.spot",
            CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
        },
    )
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)
    await coordinator.async_flush()
    folded = next(iter(coordinator._days.values())).aggregator

    restarted = make_coordinator(hass, mock_entry, monkeypatch, **{CONF_VAT: False})
    await restarted.async_load()

    loaded = next(iter(restarted._days.values())).aggregator
    assert loaded == folded  # same sums, no rescale, no warning
    assert not [record for record in caplog.records if record.name == LOGGER]


async def test_a_changed_resolution_starts_the_sums_over(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    """A quarter-hour day counts four times in the simple average, so the hourly days are dropped."""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)
    await coordinator.async_flush()

    restarted = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_RESOLUTION: "15min"}
    )
    await restarted.async_load()

    assert restarted._days == {}
    warnings = [record for record in caplog.records if record.name == LOGGER]
    assert len(warnings) == 1  # one warning per load, not per day
    assert warnings[0].levelno == logging.WARNING


async def test_a_store_without_a_price_basis_keeps_its_days(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    """A store written before the basis was recorded has no such keys and is loaded as it is."""
    caplog.set_level(logging.WARNING, logger=LOGGER)
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await coordinator._store.async_save(
        {
            "days": [
                {
                    "day": "2026-09-01",
                    "sum_price": 0.1,
                    "sum_price_kwh": 0.2,
                    "sum_kwh": 2.0,
                    "count": 1,
                    "last": T0.isoformat(),
                }
            ]
        }
    )

    await coordinator.async_load()

    assert [sums.aggregator.count for sums in coordinator._days.values()] == [1]
    assert not caplog.records


async def test_setup_logs_what_it_detected(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    """The INFO line names the sensor, its kind, the price source and the poll interval."""
    caplog.set_level(logging.INFO, logger=LOGGER)
    make_coordinator(hass, mock_entry, monkeypatch, meter="watt_hours")

    assert "detected as energy" in caplog.text
    assert "sahkotin" in caplog.text


async def test_a_non_numeric_reading_is_reported_on_the_poll(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    """A sensor that is unknown at poll time is reported even when no interval is finalized."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), "unknown")
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=2), "unavailable")

    assert caplog.text.count("has no numeric reading") == 1


async def test_a_non_finite_reading_cannot_poison_the_sums(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    """A NaN meter reading skips its interval like an unknown one instead of poisoning the sums."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 100)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 105)
    await poll(coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), "nan")
    await poll(
        coordinator, monkeypatch, T0 + 3 * HOUR + timedelta(minutes=1), 110
    )  # no start reading

    days = coordinator._state()["days"]
    assert [day["sum_kwh"] for day in days] == [5.0]
    assert all(
        math.isfinite(value)
        for day in days
        for value in day.values()
        if isinstance(value, float)
    )
    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.kwh == 5.0
    assert caplog.text.count("No consumption reading") == 1


async def test_a_missing_price_for_now_is_reported_once(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, source=FakeSource({}))

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=2), 0)

    assert caplog.text.count("Missing spot price") == 1


async def test_a_returning_problem_is_reported_again(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    """A warn-once expires when its condition clears, so a later recurrence warns again."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch, source=FakeSource({}))
    source = cast(FakeSource, coordinator._source)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), "unknown")
    assert caplog.text.count("has no numeric reading") == 1
    assert caplog.text.count("Missing spot price") == 1

    source.prices[T0] = PRICE  # the price arrives
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=2), 100)
    del source.prices[T0]  # and disappears again

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=3), 100)
    assert caplog.text.count("Missing spot price") == 2

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=4), "unknown")
    assert caplog.text.count("has no numeric reading") == 2


async def test_a_missing_reading_is_reported_again_after_it_recovered(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), "unknown")
    await poll(
        coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 10
    )  # interval T0 folds with no reading
    await poll(
        coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), 11
    )  # interval T0+HOUR folds with kWh, so the warn expires
    await poll(
        coordinator, monkeypatch, T0 + 3 * HOUR + timedelta(minutes=1), "unknown"
    )  # interval T0+2*HOUR folds with no reading again

    assert caplog.text.count("No consumption reading") == 2


async def test_a_zero_consumption_period_is_reported_once(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), 0)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.weighted_average is None
    assert caplog.text.count("No consumption in current_month") == 1


async def test_debug_logs_one_line_per_poll_and_per_folded_interval(
    hass, mock_entry, monkeypatch, caplog
) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)

    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 2)

    assert caplog.text.count("Refresh at ") == 2
    assert caplog.text.count("Folded ") == 1


# The timer tests need moments in the future: the harness runs on the real clock.
BASE = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(hours=2)


def count_refreshes(coordinator, monkeypatch) -> list[int]:
    """Record how often the coordinator actually refreshes."""
    calls: list[int] = []
    original = coordinator.async_refresh

    async def counted() -> None:
        calls.append(1)
        await original()

    monkeypatch.setattr(coordinator, "async_refresh", counted)
    return calls


async def move_meter(hass, reading: float, moment: datetime, monkeypatch) -> None:
    """Publish a meter reading at `moment` and let the listeners run."""
    monkeypatch.setattr(dt_util, "utcnow", lambda: moment)
    set_meter(hass, "energy", reading)
    await hass.async_block_till_done()


async def first_refresh(coordinator, hass, monkeypatch, reading: float = 0) -> None:
    """One refresh at BASE, then the value and boundary triggers armed."""
    await move_meter(hass, reading, BASE, monkeypatch)
    await coordinator.async_refresh()
    await coordinator.async_start()


async def test_realtime_refreshes_per_event_but_at_most_once_a_second(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_UPDATE_TRIGGER: "realtime"}
    )
    await first_refresh(coordinator, hass, monkeypatch)
    try:
        calls = count_refreshes(coordinator, monkeypatch)

        for step in range(
            1, 6
        ):  # five events inside one second: too soon for another refresh
            await move_meter(
                hass, step, BASE + timedelta(seconds=0.1 * step), monkeypatch
            )
        assert calls == []

        await move_meter(hass, 9, BASE + timedelta(seconds=1), monkeypatch)
        assert calls == [1]  # the cap drops events, it does not starve the trigger
    finally:
        coordinator.async_stop()


@pytest.mark.parametrize("second_event", [False, True])
async def test_realtime_coalesces_meter_changes_during_the_one_second_gap(
    hass, mock_entry, monkeypatch, second_event
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_UPDATE_TRIGGER: "realtime"}
    )
    await first_refresh(coordinator, hass, monkeypatch)
    try:
        calls = count_refreshes(coordinator, monkeypatch)

        await move_meter(hass, 5, BASE + timedelta(seconds=0.5), monkeypatch)
        assert calls == []
        deferred = coordinator._unsub_deferred
        assert deferred is not None
        if second_event:
            await move_meter(hass, 6, BASE + timedelta(seconds=0.8), monkeypatch)
            assert coordinator._unsub_deferred is deferred

        monkeypatch.setattr(dt_util, "utcnow", lambda: BASE + timedelta(seconds=1))
        async_fire_time_changed(hass, BASE + timedelta(seconds=1))
        await hass.async_block_till_done()

        assert calls == [1]
        assert coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == (
            6.0 if second_event else 5.0
        )
    finally:
        coordinator.async_stop()


async def test_a_10wh_trigger_waits_for_the_threshold(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await first_refresh(coordinator, hass, monkeypatch, reading=100)
    try:
        calls = count_refreshes(coordinator, monkeypatch)

        await move_meter(hass, 100.005, BASE + timedelta(seconds=30), monkeypatch)
        await move_meter(hass, 100.009, BASE + timedelta(seconds=60), monkeypatch)
        assert calls == []  # 5 Wh and 9 Wh are below the 10 Wh trigger

        await move_meter(hass, 101, BASE + timedelta(seconds=90), monkeypatch)
        assert calls == [1]
    finally:
        coordinator.async_stop()


async def test_a_meter_reset_reaches_the_threshold(
    hass, mock_entry, monkeypatch
) -> None:
    """The step is measured as an absolute change, so a meter reset cannot stall the trigger."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await first_refresh(coordinator, hass, monkeypatch, reading=500)
    try:
        calls = count_refreshes(coordinator, monkeypatch)

        await move_meter(hass, 0, BASE + timedelta(seconds=30), monkeypatch)
        assert calls == [1]
    finally:
        coordinator.async_stop()


async def test_price_period_has_no_value_trigger_but_follows_the_price_period(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_UPDATE_TRIGGER: "price_period"}
    )
    await first_refresh(coordinator, hass, monkeypatch)
    try:
        calls = count_refreshes(coordinator, monkeypatch)

        await move_meter(hass, 1000, BASE + timedelta(seconds=30), monkeypatch)
        assert calls == []  # no value trigger at all

        monkeypatch.setattr(dt_util, "utcnow", lambda: BASE + HOUR)
        async_fire_time_changed(hass, BASE + HOUR)
        await hass.async_block_till_done()
        assert calls == [1]  # the price-period turn always refreshes
    finally:
        coordinator.async_stop()


async def test_the_price_sensor_always_triggers_a_refresh(
    hass, mock_entry, monkeypatch
) -> None:
    """The price axis is not a value trigger: a price sensor change refreshes even for 1 kWh."""
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={
            CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR,
            CONF_SPOT_ENTITY_ID: "sensor.spot",
            CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
        },
        options={**MOCK_OPTIONS, CONF_UPDATE_TRIGGER: "1kwh"},
    )
    set_meter(hass, "energy")
    coordinator = KulutusvaikutusCoordinator(hass, mock_entry)
    monkeypatch.setattr(coordinator, "_source", FakeSource())
    hass.states.async_set("sensor.spot", "0.05")
    await first_refresh(coordinator, hass, monkeypatch)
    try:
        calls = count_refreshes(coordinator, monkeypatch)

        hass.states.async_set("sensor.spot", "0.06")
        await hass.async_block_till_done()
        assert calls == [1]
    finally:
        coordinator.async_stop()


async def test_the_boundary_timer_closes_the_interval_and_rearms(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await first_refresh(coordinator, hass, monkeypatch)
    try:
        monkeypatch.setattr(dt_util, "utcnow", lambda: BASE + HOUR)
        async_fire_time_changed(hass, BASE + HOUR)
        await hass.async_block_till_done()
        assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 2

        monkeypatch.setattr(dt_util, "utcnow", lambda: BASE + 2 * HOUR)
        async_fire_time_changed(hass, BASE + 2 * HOUR)
        await hass.async_block_till_done()
        assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 3
    finally:
        coordinator.async_stop()


async def test_the_boundary_keeps_turning_when_the_refresh_fails(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    await first_refresh(coordinator, hass, monkeypatch)
    try:
        original = coordinator._source.async_sample

        async def sample(now: datetime) -> None:
            raise RuntimeError("price source down")

        monkeypatch.setattr(coordinator._source, "async_sample", sample)
        monkeypatch.setattr(dt_util, "utcnow", lambda: BASE + HOUR)
        async_fire_time_changed(hass, BASE + HOUR)
        await hass.async_block_till_done()
        assert coordinator.last_update_success is False

        monkeypatch.setattr(coordinator._source, "async_sample", original)
        monkeypatch.setattr(dt_util, "utcnow", lambda: BASE + 2 * HOUR)
        async_fire_time_changed(hass, BASE + 2 * HOUR)
        await hass.async_block_till_done()
        assert coordinator.last_update_success is True  # the axis kept turning
    finally:
        coordinator.async_stop()


async def test_the_armed_boundary_is_the_next_price_period(
    hass, mock_entry, monkeypatch
) -> None:
    for options in ({}, {CONF_RESOLUTION: "15min"}):
        coordinator = make_coordinator(hass, mock_entry, monkeypatch, **options)
        moment = BASE + timedelta(minutes=17)
        monkeypatch.setattr(dt_util, "utcnow", lambda moment=moment: moment)
        assert (
            coordinator._async_arm_boundary()
            == interval_start(moment, coordinator._resolution) + coordinator._interval
        )
        coordinator.async_stop()


async def test_stop_cancels_a_pending_realtime_refresh(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_UPDATE_TRIGGER: "realtime"}
    )
    await first_refresh(coordinator, hass, monkeypatch)
    await move_meter(hass, 1, BASE + timedelta(seconds=0.5), monkeypatch)
    assert coordinator._unsub_deferred is not None

    coordinator.async_stop()
    calls = count_refreshes(coordinator, monkeypatch)
    monkeypatch.setattr(dt_util, "utcnow", lambda: BASE + timedelta(seconds=1))
    async_fire_time_changed(hass, BASE + timedelta(seconds=1))
    await hass.async_block_till_done()

    assert calls == []


async def test_stop_releases_the_triggers(hass, mock_entry, monkeypatch) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_UPDATE_TRIGGER: "realtime"}
    )
    await first_refresh(coordinator, hass, monkeypatch)
    coordinator.async_stop()
    coordinator.async_stop()  # stopping twice is harmless
    calls = count_refreshes(coordinator, monkeypatch)

    await move_meter(hass, 1000, BASE + timedelta(seconds=30), monkeypatch)
    async_fire_time_changed(hass, BASE + HOUR)
    await hass.async_block_till_done()
    assert calls == []


async def test_a_meter_event_without_a_reading_does_not_refresh(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, **{CONF_UPDATE_TRIGGER: "realtime"}
    )
    await first_refresh(coordinator, hass, monkeypatch)
    try:
        calls = count_refreshes(coordinator, monkeypatch)

        await move_meter(hass, 50, BASE + timedelta(minutes=5), monkeypatch)
        monkeypatch.setattr(dt_util, "utcnow", lambda: BASE + timedelta(minutes=10))
        set_meter(hass, "energy", "unknown")
        await hass.async_block_till_done()
        assert calls == [1]  # the numeric change refreshed, the unknown state did not
    finally:
        coordinator.async_stop()


async def test_the_day_period_holds_only_today(hass, mock_entry, monkeypatch) -> None:
    """The current-day figures track today's rows; the month keeps the days before them."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    before_midnight = datetime(2026, 9, 30, 20, tzinfo=UTC)  # 23:00 Helsinki

    await poll(coordinator, monkeypatch, before_midnight + timedelta(minutes=1), 0)
    await poll(
        coordinator, monkeypatch, before_midnight + HOUR + timedelta(minutes=1), 2
    )
    await poll(
        coordinator, monkeypatch, before_midnight + 2 * HOUR + timedelta(minutes=1), 3
    )

    day = coordinator.data.periods[PERIOD_CURRENT_DAY]
    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert day.start == datetime(2026, 10, 1, tzinfo=HELSINKI)
    assert day.kwh == pytest.approx(1.0)  # only the row closed after midnight
    assert day.intervals == 2  # that row plus the running interval
    assert month.kwh == pytest.approx(1.0)  # October, like the day
    assert coordinator.data.previous_month is not None
    assert coordinator.data.previous_month.kwh == pytest.approx(
        2.0
    )  # September's last hour


async def test_the_day_period_is_empty_on_a_fresh_day(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    before_midnight = datetime(2026, 9, 30, 20, tzinfo=UTC)  # 23:00 Helsinki

    await poll(coordinator, monkeypatch, before_midnight + timedelta(minutes=1), 0)
    await poll(
        coordinator, monkeypatch, before_midnight + HOUR + timedelta(minutes=1), 1
    )

    day = coordinator.data.periods[PERIOD_CURRENT_DAY]
    assert day.kwh == 0.0  # only the interval that just opened, nothing consumed yet
    assert day.weighted_average is None
    assert day.effect is None
    assert (
        coordinator.data.periods[PERIOD_CURRENT_MONTH].kwh == 0.0
    )  # October has no row yet
    assert coordinator.data.previous_month is not None
    assert coordinator.data.previous_month.kwh == pytest.approx(
        1.0
    )  # September's last hour


async def test_the_running_interval_joins_the_simple_average_as_time_passes(
    hass, mock_entry, monkeypatch
) -> None:
    """A price turn is seamless: the running interval's price counts for the share of it that elapsed."""
    coordinator = make_coordinator(
        hass, mock_entry, monkeypatch, source=FakeSource({T0: 0.10, T0 + HOUR: 0.50})
    )
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=1), 0)
    await poll(coordinator, monkeypatch, T0 + timedelta(minutes=30), 0.5)
    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=1), 1)

    share = (T0 + HOUR + timedelta(minutes=1) - (T0 + HOUR)) / HOUR
    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.simple_average == pytest.approx(
        (0.10 + 0.50 * share) / (1 + share)
    )  # not (0.10 + 0.50) / 2, which would drop the effect at the turn
    assert month.intervals == 2  # the closed one plus the running one

    await poll(coordinator, monkeypatch, T0 + HOUR + timedelta(minutes=30), 1)
    half = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert half.simple_average == pytest.approx((0.10 + 0.50 * 0.5) / 1.5)

    await poll(coordinator, monkeypatch, T0 + 2 * HOUR + timedelta(minutes=1), 1)
    closed = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert closed.simple_average == pytest.approx(0.30)  # the finished row, exactly


async def test_the_daily_fetch_is_jittered(hass, mock_entry, monkeypatch) -> None:
    """Independent installations spread their 15:00 fetch instead of hitting sahkotin together."""
    coordinator = make_coordinator(hass, mock_entry, monkeypatch)
    fake_now = datetime.now(ZoneInfo(TIME_ZONE)).replace(
        hour=10, minute=0, second=0, microsecond=0
    )

    class AtHour(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now

    monkeypatch.setattr(
        "custom_components.kulutusvaikutus.coordinator.datetime", AtHour
    )
    monkeypatch.setattr(
        "custom_components.kulutusvaikutus.coordinator._fetch_jitter",
        lambda: timedelta(minutes=5),
    )

    scheduled = coordinator._async_schedule_tomorrow_fetch()

    assert scheduled == fake_now.replace(hour=15, minute=5)
    coordinator.async_stop()

"""Tests for the pure kulutusvaikutus math."""

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
import json
from math import fsum
from zoneinfo import ZoneInfo

import pytest

from custom_components.kulutusvaikutus.calculation import (
    PeriodAggregator,
    PriceRow,
    day_key,
    interval_start,
    month_key,
)
from custom_components.kulutusvaikutus.const import Resolution
from tests.conftest import FIXTURES, load_consumption, load_prices

HELSINKI = ZoneInfo("Europe/Helsinki")
MOMENT = datetime(2026, 9, 1, 10, tzinfo=UTC)

# The bill prints cents per kWh with two decimals.
BILL_ACCURACY = 5e-5

REAL_MONTHS = sorted(
    path.name.removesuffix(".expected.json")
    for path in FIXTURES.glob("*.expected.json")
)


def aggregate(rows: Iterable[PriceRow]) -> PeriodAggregator:
    agg = PeriodAggregator()
    for row in rows:
        agg.add(row)
    return agg


def test_empty_period_is_unknown() -> None:
    agg = PeriodAggregator()
    assert agg.simple_average() is None
    assert agg.weighted_average() is None
    assert agg.effect() is None
    assert agg.cheap_ratio(0.05) is None
    assert agg.cheap_bool(0.05) is None


@pytest.mark.parametrize(
    ("cheap_kwh", "expensive_kwh", "weighted", "effect"),
    [
        (3, 1, 0.15, -0.05),  # load in the cheap hour: a credit, as on the bill
        (1, 3, 0.25, 0.05),  # load in the expensive hour: a surcharge
        (0, 0, None, None),  # no consumption at all: weighted average undefined
    ],
)
def test_effect_sign_follows_when_the_electricity_was_used(
    cheap_kwh: float, expensive_kwh: float, weighted: float | None, effect: float | None
) -> None:
    agg = aggregate(
        [
            PriceRow(datetime(2026, 9, 1, tzinfo=HELSINKI), 0.10, cheap_kwh),
            PriceRow(datetime(2026, 9, 1, 1, tzinfo=HELSINKI), 0.30, expensive_kwh),
        ]
    )
    assert agg.sum_kwh == cheap_kwh + expensive_kwh
    assert agg.simple_average() == pytest.approx(0.20)
    assert agg.weighted_average() == pytest.approx(weighted)
    assert agg.effect() == pytest.approx(effect)


def test_negative_prices_are_just_numbers() -> None:
    agg = aggregate(
        PriceRow(datetime(2026, 9, 1, tzinfo=HELSINKI), price, 1.0)
        for price in (-0.02, 0.10, 0.30)
    )
    assert agg.weighted_average() == pytest.approx(0.38 / 3)
    assert agg.effect() == pytest.approx(0)
    # below zero counts as fully cheap even against a positive average
    assert agg.cheap_ratio(-0.02) == 1.0
    assert agg.cheap_bool(-0.02) is True


# A period whose weighted average is exactly 0.10 EUR/kWh.
CHEAP_PERIOD = aggregate([PriceRow(datetime(2026, 9, 1, tzinfo=HELSINKI), 0.10, 1.0)])


@pytest.mark.parametrize(
    ("price", "expected"),
    [
        (0.15, 0.0),  # above the average: not cheap
        (0.10, 0.0),  # exactly the average is not cheap
        (0.05, 0.5),
        (0.00, 1.0),
        (-0.05, 1.0),  # clamped: nothing is more than free
    ],
)
def test_cheap_ratio_ramp(price: float, expected: float) -> None:
    assert CHEAP_PERIOD.cheap_ratio(price) == pytest.approx(expected)


@pytest.mark.parametrize(("price", "expected"), [(0.10, False), (0.05, True)])
def test_cheap_bool(price: float, expected: bool) -> None:
    assert CHEAP_PERIOD.cheap_bool(price) is expected


def test_negative_weighted_average() -> None:
    agg = aggregate([PriceRow(datetime(2026, 9, 1, tzinfo=HELSINKI), -0.01, 1.0)])
    # the ramp is measured against the average's own size, so it works for a negative average too
    assert agg.cheap_ratio(-0.02) == 1.0
    assert agg.cheap_ratio(-0.015) == pytest.approx(0.5)
    assert agg.cheap_ratio(-0.01) == 0.0
    assert agg.cheap_ratio(-0.005) == 0.0
    assert agg.cheap_ratio(0.01) == 0.0
    assert agg.cheap_bool(-0.02) is True
    assert agg.cheap_bool(-0.01) is False
    assert agg.cheap_bool(-0.005) is False


@pytest.mark.parametrize("weighted", [0.2, 0.05, -0.01])
def test_cheap_ratio_and_boolean_never_disagree(weighted: float) -> None:
    """The ratio is above zero exactly when the boolean says the price is below the average."""
    agg = aggregate([PriceRow(datetime(2026, 9, 1, tzinfo=HELSINKI), weighted, 1.0)])
    for price in (-0.03, -0.01, -0.005, 0.0, 0.005, 0.02, 0.1):
        assert ((agg.cheap_ratio(price) or 0) > 0) == agg.cheap_bool(price)


def test_zero_weighted_average() -> None:
    agg = aggregate([PriceRow(datetime(2026, 9, 1, tzinfo=HELSINKI), 0.0, 1.0)])
    assert agg.cheap_ratio(-0.01) == 1.0
    assert agg.cheap_ratio(0.0) == 0.0
    assert agg.cheap_ratio(0.01) == 0.0
    assert agg.cheap_bool(-0.01) is True
    assert agg.cheap_bool(0.0) is False


def test_sum_of_adds_the_parts() -> None:
    """Periods are summed from their daily sums; the totals must equal folding the rows directly."""
    rows = [
        PriceRow(datetime(2026, 9, 1, hour, tzinfo=HELSINKI), price, kwh)
        for hour, price, kwh in ((0, 0.1, 1.0), (1, 0.3, 2.0), (2, 0.2, 0.5))
    ]
    per_day = [aggregate(rows[:2]), aggregate(rows[2:])]
    assert PeriodAggregator.sum_of(iter(per_day)).count == 3  # any iterable, read once
    total = PeriodAggregator.sum_of(per_day)
    assert (total.sum_price, total.sum_price_kwh, total.sum_kwh, total.count) == (
        aggregate(rows).sum_price,
        aggregate(rows).sum_price_kwh,
        aggregate(rows).sum_kwh,
        aggregate(rows).count,
    )
    assert PeriodAggregator.sum_of([]).count == 0


def test_day_key_follows_helsinki_midnight() -> None:
    assert day_key(datetime.fromisoformat("2026-09-30T20:59:00Z")) == date(2026, 9, 30)
    assert day_key(datetime.fromisoformat("2026-09-30T21:00:00Z")) == date(2026, 10, 1)


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (
            "2026-08-31T21:00:00Z",
            "2026-09",
        ),  # midnight in Helsinki is 21:00 UTC in summer
        ("2026-09-30T20:00:00Z", "2026-09"),
        ("2026-09-30T21:00:00Z", "2026-10"),  # the October billing month starts here
        (
            "2026-10-31T22:00:00Z",
            "2026-11",
        ),  # after the DST change midnight is 22:00 UTC
    ],
)
def test_month_key_is_the_helsinki_calendar_month(utc: str, expected: str) -> None:
    assert month_key(datetime.fromisoformat(utc)) == expected


def test_month_rollover_starts_a_fresh_period() -> None:
    periods: dict[str, PeriodAggregator] = {}
    for row in (
        PriceRow(datetime(2026, 9, 30, 23, tzinfo=HELSINKI), 0.10, 1.0),
        PriceRow(datetime(2026, 10, 1, 0, tzinfo=HELSINKI), 0.30, 1.0),
    ):
        periods.setdefault(month_key(row.timestamp), PeriodAggregator()).add(row)
    assert list(periods) == ["2026-09", "2026-10"]
    assert [agg.sum_price for agg in periods.values()] == [0.10, 0.30]


def hourly_rows(day: datetime) -> list[PriceRow]:
    """One row per clock hour of a Helsinki day, from local midnight in absolute time."""
    end = (day + timedelta(days=1)).astimezone(UTC)
    clock = day.astimezone(UTC)
    rows: list[PriceRow] = []
    while clock < end:
        rows.append(PriceRow(clock.astimezone(HELSINKI), 0.10, 1.0))
        clock += timedelta(hours=1)
    return rows


@pytest.mark.parametrize(
    ("day", "hours"),
    [
        (datetime(2026, 3, 29, tzinfo=HELSINKI), 23),  # clocks forward at 03:00 EET
        (datetime(2026, 10, 25, tzinfo=HELSINKI), 25),  # clocks back at 04:00 EEST
        (datetime(2026, 9, 15, tzinfo=HELSINKI), 24),
    ],
)
def test_dst_days_have_23_or_25_hourly_rows(day: datetime, hours: int) -> None:
    agg = aggregate(hourly_rows(day))
    assert agg.count == hours
    assert agg.sum_kwh == hours
    assert agg.simple_average() == pytest.approx(0.10)


def test_fall_back_hour_is_two_instants() -> None:
    """The repeated hour is two instants, even though Python calls them equal as Helsinki time."""
    rows = hourly_rows(datetime(2026, 10, 25, tzinfo=HELSINKI))
    assert len({row.timestamp.astimezone(UTC) for row in rows}) == 25
    assert len({row.timestamp.replace(tzinfo=None) for row in rows}) == 24


def test_quarter_hour_and_hourly_rows_agree() -> None:
    """Splitting every hour into four equal 15-minute rows changes no result."""
    hourly = [
        PriceRow(datetime(2026, 9, 1, hour, tzinfo=HELSINKI), price, kwh)
        for hour, (price, kwh) in enumerate(((0.05, 1.0), (0.25, 2.0), (0.10, 0.5)))
    ]
    quarter_hour = [
        PriceRow(row.timestamp + timedelta(minutes=15 * step), row.price, row.kwh / 4)
        for row in hourly
        for step in range(4)
    ]
    hourly_agg, quarter_agg = aggregate(hourly), aggregate(quarter_hour)
    assert quarter_agg.count == 4 * hourly_agg.count
    assert quarter_agg.sum_kwh == pytest.approx(hourly_agg.sum_kwh)
    assert quarter_agg.simple_average() == pytest.approx(hourly_agg.simple_average())
    assert quarter_agg.weighted_average() == pytest.approx(
        hourly_agg.weighted_average()
    )
    assert quarter_agg.effect() == pytest.approx(hourly_agg.effect())


@pytest.mark.parametrize("month", REAL_MONTHS)
def test_real_consumption_matches_the_bill(month: str) -> None:
    """Real metering data for one billing month adds up to the consumption on the bill."""
    expected = json.loads((FIXTURES / f"{month}.expected.json").read_text())
    consumption = load_consumption(FIXTURES / f"{month}.csv")
    assert len(consumption) == 720
    assert {month_key(start) for start in consumption} == {expected["period"]}
    agg = aggregate(PriceRow(start, 0.0, kwh) for start, kwh in consumption.items())
    assert agg.count == 720
    assert agg.sum_kwh == pytest.approx(expected["kwh"], abs=0.005)


@pytest.mark.parametrize("month", REAL_MONTHS)
def test_real_prices_match_the_bill(month: str) -> None:
    """Real prices and consumption reproduce the averages and the effect on the bill."""
    prices_path = FIXTURES / f"{month}.prices.csv"
    if not prices_path.is_file():
        pytest.skip(f"{prices_path.name} (hourly spot prices) is not provided yet")
    expected = json.loads((FIXTURES / f"{month}.expected.json").read_text())
    consumption = load_consumption(FIXTURES / f"{month}.csv")
    prices = load_prices(prices_path)
    agg = aggregate(
        PriceRow(start, prices[start], kwh) for start, kwh in consumption.items()
    )
    # an independent exact sum over the same rows
    assert agg.weighted_average() == pytest.approx(
        fsum(prices[s] * k for s, k in consumption.items()) / agg.sum_kwh
    )
    assert agg.simple_average() == pytest.approx(
        expected["simple_average"], abs=BILL_ACCURACY
    )
    assert agg.weighted_average() == pytest.approx(
        expected["weighted_average"], abs=BILL_ACCURACY
    )
    assert agg.effect() == pytest.approx(expected["effect"], abs=BILL_ACCURACY)


def test_hourly_interval_start_is_a_utc_instant() -> None:
    assert interval_start(
        datetime.fromisoformat("2026-09-01T10:37:21+03:00"), Resolution.HOURLY
    ) == datetime.fromisoformat("2026-09-01T07:00:00+00:00")


def test_quarter_hour_interval_start() -> None:
    assert interval_start(
        datetime.fromisoformat("2026-09-01T10:37:21+03:00"), Resolution.QUARTER_HOUR
    ) == datetime.fromisoformat("2026-09-01T07:30:00+00:00")


def test_interval_start_across_dst() -> None:
    """Boundaries follow Helsinki wall-clock time, which is what the price source uses too."""
    spring = datetime.fromisoformat("2026-03-29T03:30:00+03:00")  # the first EEST hour
    assert interval_start(spring, Resolution.HOURLY) == datetime.fromisoformat(
        "2026-03-29T00:00:00+00:00"
    )
    autumn = datetime.fromisoformat(
        "2026-10-25T02:30:00+02:00"
    )  # the repeated hour, second time round
    assert interval_start(autumn, Resolution.HOURLY) == datetime.fromisoformat(
        "2026-10-25T00:00:00+00:00"
    )


def test_the_boundary_step_holds_across_dst() -> None:
    """The coordinator arms the next boundary by adding one interval in UTC, also on a DST night."""
    for moment in (
        datetime.fromisoformat("2026-03-29T03:30:00+03:00"),  # spring forward
        datetime.fromisoformat("2026-10-25T03:30:00+02:00"),  # fall back
    ):
        start = interval_start(moment, Resolution.HOURLY)
        step = start + timedelta(hours=1)
        assert interval_start(step, Resolution.HOURLY) == step


def test_a_running_row_counts_for_its_elapsed_share() -> None:
    """The row of an interval still running joins the simple average gradually, never in one step."""
    finished = PeriodAggregator()
    finished.add(PriceRow(MOMENT, 0.10, 1.0))
    running = PeriodAggregator.from_row(
        PriceRow(MOMENT + timedelta(hours=1), 0.30, 0.4), 0.5
    )
    aggregator = PeriodAggregator.sum_of([finished, running])

    assert aggregator.count == 1
    assert aggregator.intervals == 2  # the finished row plus the running one
    assert aggregator.simple_average() == pytest.approx((0.10 + 0.30 * 0.5) / 1.5)
    assert aggregator.weighted_average() == pytest.approx((0.10 + 0.30 * 0.4) / 1.4)


def test_a_running_row_at_its_first_instant_changes_nothing() -> None:
    """At the very start of the interval the simple average equals the finished rows'."""
    finished = PeriodAggregator()
    finished.add(PriceRow(MOMENT, 0.10, 1.0))
    running = PeriodAggregator.from_row(
        PriceRow(MOMENT + timedelta(hours=1), 0.90, 0.0), 0.0
    )
    aggregator = PeriodAggregator.sum_of([finished, running])

    assert aggregator.simple_average() == pytest.approx(0.10)
    assert aggregator.intervals == 2

"""Pure kulutusvaikutus math, with no Home Assistant imports.

For a billing period, ``kulutusvaikutus = consumption-weighted average spot price -
average spot price`` (EUR/kWh), signed as on the bill: negative when consumption sat in
the cheap hours, i.e. a credit. Rows are folded into running sums in O(1) each, so a
Raspberry Pi never re-scans history on a poll.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from .const import TIME_ZONE, Resolution

_HELSINKI = ZoneInfo(TIME_ZONE)


@dataclass(frozen=True, slots=True)
class PriceRow:
    """One billing interval: spot price (EUR/kWh) and consumption (kWh) in it."""

    # Interval start, tz-aware. Use it in UTC for identity: Python calls the two instants of
    # the fall-back hour equal when they share a Helsinki tzinfo.
    timestamp: datetime
    price: float
    kwh: float


def day_key(timestamp: datetime) -> date:
    """The Helsinki calendar day of a row: the unit the daily sums and the day-aligned windows use."""
    return timestamp.astimezone(_HELSINKI).date()


def month_key(timestamp: datetime) -> str:
    """Billing period of a row as "YYYY-MM": the calendar month in Europe/Helsinki."""
    return timestamp.astimezone(_HELSINKI).strftime("%Y-%m")


def interval_start(now: datetime, resolution: Resolution) -> datetime:
    """Start of the hourly or 15-minute interval containing `now`, as a UTC instant."""
    local = now.astimezone(_HELSINKI).replace(second=0, microsecond=0)
    minutes = 0 if resolution is Resolution.HOURLY else local.minute - local.minute % 15
    return local.replace(minute=minutes).astimezone(UTC)


@dataclass(slots=True)
class PeriodAggregator:
    """Running sums for one billing period: add rows, read the averages, never re-scan."""

    sum_price: float = 0.0
    sum_price_kwh: float = 0.0
    sum_kwh: float = 0.0
    count: int = 0
    # The row still running: `running` is the share of its interval that has elapsed, so its
    # price joins the simple average gradually and a period turn is seamless; `partial` says a
    # row is running even at its first instant, when that share is still 0.
    running: float = 0.0
    partial: bool = False

    def add(self, row: PriceRow) -> None:
        """Fold one interval into the running sums."""
        self.sum_price += row.price
        self.sum_price_kwh += row.price * row.kwh
        self.sum_kwh += row.kwh
        self.count += 1

    @classmethod
    def from_row(cls, row: PriceRow, share: float) -> PeriodAggregator:
        """The row that is still running: `share` of its interval has elapsed and its kWh is so far."""
        return cls(
            sum_price=row.price * share,
            sum_price_kwh=row.price * row.kwh,
            sum_kwh=row.kwh,
            running=share,
            partial=True,
        )

    @classmethod
    def sum_of(cls, parts: Iterable[PeriodAggregator]) -> PeriodAggregator:
        """One aggregator holding the totals of several others, e.g. the days of a period."""
        parts = list(parts)
        return cls(
            sum_price=sum(part.sum_price for part in parts),
            sum_price_kwh=sum(part.sum_price_kwh for part in parts),
            sum_kwh=sum(part.sum_kwh for part in parts),
            count=sum(part.count for part in parts),
            running=sum(part.running for part in parts),
            partial=any(part.partial for part in parts),
        )

    @property
    def intervals(self) -> int:
        """Rows the period holds: the finished ones plus the one still running."""
        return self.count + (1 if self.partial else 0)

    def simple_average(self) -> float | None:
        """Mean of the interval prices, the running one for the elapsed share of it; None when empty."""
        span = self.count + self.running
        return self.sum_price / span if span else None

    def weighted_average(self) -> float | None:
        """Consumption-weighted mean price; None when the period used no electricity."""
        return self.sum_price_kwh / self.sum_kwh if self.sum_kwh else None

    def effect(self) -> float | None:
        """Kulutusvaikutus of the period; None when the weighted average is undefined."""
        simple, weighted = self.simple_average(), self.weighted_average()
        if simple is None or weighted is None:
            return None
        return weighted - simple

    def cheap_ratio(self, price: float) -> float | None:
        """How far below this period's weighted average a price is: 0 = not below, 1 = below by the average itself."""
        weighted = self.weighted_average()
        if weighted is None:
            return None
        if weighted == 0:
            return 1.0 if price < 0 else 0.0
        return max(0.0, min(1.0, (weighted - price) / abs(weighted)))

    def cheap_bool(self, price: float) -> bool | None:
        """True when consuming now would lower this period's weighted average."""
        weighted = self.weighted_average()
        return None if weighted is None else price < weighted

"""Coordinator: fold each finished interval into the running period sums.

Every poll samples the interval that just ended and publishes one result set
for all entities.
"""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .calculation import PeriodAggregator, PriceRow, month_key
from .const import (
    CONF_ADDITIONAL_PERIODS,
    CONF_RESOLUTION,
    CONF_SPOT_ENTITY_ID,
    CONF_SPOT_SOURCE,
    CONF_TRACKING_PERIOD,
    CONF_UPDATE_INTERVAL,
    CONF_VAT,
    PERIOD_CURRENT_MONTH,
    PERIOD_DAYS,
    SPOT_SOURCE_SAHKOTIN,
    SPOT_SOURCE_SENSOR,
    Resolution,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PeriodResult:
    """What the sensors show for one billing period."""

    period: str
    start: datetime | None
    end: datetime | None
    kwh: float
    intervals: int
    simple_average: float | None
    weighted_average: float | None
    effect: float | None


@dataclass(frozen=True, slots=True)
class KulutusvaikutusData:
    """Result set published to the entities on every poll."""

    periods: dict[str, PeriodResult]
    current_price: float | None
    tracking_period: str
    cheap_ratio: float | None
    cheap: bool | None
    resolution: Resolution
    vat: bool
    price_source: str
    updated: datetime


@dataclass(frozen=True, slots=True)
class KulutusvaikutusRuntimeData:
    """`entry.runtime_data`."""

    coordinator: KulutusvaikutusCoordinator


KulutusvaikutusConfigEntry = ConfigEntry[KulutusvaikutusRuntimeData]


@dataclass(slots=True)
class _Window:
    """A rolling N-day window over the shared row history.

    `evicted` counts how many of the oldest history rows this window no longer includes.
    """

    days: int
    evicted: int = 0
    aggregator: PeriodAggregator = field(default_factory=PeriodAggregator)


class KulutusvaikutusCoordinator(DataUpdateCoordinator[KulutusvaikutusData]):
    """Samples finished intervals and keeps every period's running sums."""

    def __init__(self, hass: HomeAssistant, entry: KulutusvaikutusConfigEntry) -> None:
        """Set up the periods and the poll interval from the entry."""
        self.entry = entry
        self.period_ids: list[str] = [
            PERIOD_CURRENT_MONTH,
            *entry.options[CONF_ADDITIONAL_PERIODS],
        ]
        self._windows = {
            period: _Window(PERIOD_DAYS[period]) for period in self.period_ids[1:]
        }
        self._history: deque[PriceRow] = deque()
        self._month_key = ""
        self._month_start: datetime | None = None
        self._month = PeriodAggregator()
        self._latest: PriceRow | None = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(minutes=int(entry.options[CONF_UPDATE_INTERVAL])),
        )

    async def _async_sample(self) -> PriceRow | None:
        """Return the row of the interval that just ended.

        Phase 3 resolves the spot price and the consumption; until then there is nothing to fold.
        """
        return None

    async def _async_update_data(self) -> KulutusvaikutusData:
        row = await self._async_sample()
        if row is not None:
            self._fold(row)
        return self._results()

    def _fold(self, row: PriceRow) -> None:
        self._history.append(row)
        if (key := month_key(row.timestamp)) != self._month_key:
            self._month_key = key
            self._month_start = row.timestamp
            self._month = PeriodAggregator()
        self._month.add(row)
        for window in self._windows.values():
            window.aggregator.add(row)
            cutoff = row.timestamp - timedelta(days=window.days)
            while (
                window.evicted < len(self._history)
                and self._history[window.evicted].timestamp <= cutoff
            ):
                window.aggregator.remove(self._history[window.evicted])
                window.evicted += 1
        self._latest = row
        self._trim()

    def _trim(self) -> None:
        """Forget history rows no window includes any more."""
        if not self._windows:
            return
        drop = min(window.evicted for window in self._windows.values())
        for _ in range(drop):
            self._history.popleft()
        for window in self._windows.values():
            window.evicted -= drop

    def _results(self) -> KulutusvaikutusData:
        options = self.entry.options
        data = self.entry.data
        latest = self._latest.timestamp if self._latest else None
        periods = {
            PERIOD_CURRENT_MONTH: self._result(
                PERIOD_CURRENT_MONTH, self._month, self._month_start, latest
            )
        }
        for period, window in self._windows.items():
            first = (
                self._history[window.evicted].timestamp
                if window.evicted < len(self._history)
                else None
            )
            periods[period] = self._result(period, window.aggregator, first, latest)
        tracking = self._aggregator(options[CONF_TRACKING_PERIOD])
        price = self._latest.price if self._latest else None
        return KulutusvaikutusData(
            periods=periods,
            current_price=price,
            tracking_period=options[CONF_TRACKING_PERIOD],
            cheap_ratio=tracking.cheap_ratio(price) if price is not None else None,
            cheap=tracking.cheap_bool(price) if price is not None else None,
            resolution=Resolution(options[CONF_RESOLUTION]),
            vat=options[CONF_VAT],
            price_source=(
                data[CONF_SPOT_ENTITY_ID]
                if data[CONF_SPOT_SOURCE] == SPOT_SOURCE_SENSOR
                else SPOT_SOURCE_SAHKOTIN
            ),
            updated=dt_util.now(),
        )

    def _aggregator(self, period: str) -> PeriodAggregator:
        if period == PERIOD_CURRENT_MONTH:
            return self._month
        return self._windows[period].aggregator

    @staticmethod
    def _result(
        period: str,
        aggregator: PeriodAggregator,
        start: datetime | None,
        end: datetime | None,
    ) -> PeriodResult:
        return PeriodResult(
            period=period,
            start=start,
            end=end,
            kwh=aggregator.sum_kwh,
            intervals=aggregator.count,
            simple_average=aggregator.simple_average(),
            weighted_average=aggregator.weighted_average(),
            effect=aggregator.effect(),
        )

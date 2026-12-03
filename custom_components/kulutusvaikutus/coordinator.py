"""Coordinator: fold each finished interval into the running period sums.

Every poll samples the interval that just ended and publishes one result set
for all entities.
"""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import logging
from zoneinfo import ZoneInfo

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .calculation import PeriodAggregator, PriceRow, interval_start, month_key
from .const import (
    CONF_ADDITIONAL_PERIODS,
    CONF_CONSUMPTION_ENTITY_ID,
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
    TIME_ZONE,
    Resolution,
)
from .prices import PriceSource, create_price_source, numeric_state

_LOGGER = logging.getLogger(__name__)
# sahkotin.fi publishes tomorrow's prices around 14:00 Helsinki time.
_TOMORROW_FETCH_HOUR = 15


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


class ConsumptionTracker:
    """Consumption of one interval from a sensor.

    An energy sensor (kWh meter) gives the difference of two readings taken at the
    interval boundaries; a power sensor is integrated over the polls within the interval.
    """

    def __init__(self, hass: HomeAssistant, entity_id: str) -> None:
        """Detect the sensor kind from the entity registry or the state attributes."""
        self._hass = hass
        self._entity_id = entity_id
        self._kind, self._scale = _detect_sensor(hass, entity_id)
        self._start_reading: float | None = None
        self._power_kwh = 0.0
        self._previous_sample = datetime.min.replace(tzinfo=UTC)
        self._sampled = False
        self._ever_sampled = False
        self._last_power = 0.0

    def begin(self, now: datetime) -> None:
        """Start a new interval at this poll."""
        if self._kind is None:
            self._kind, self._scale = _detect_sensor(self._hass, self._entity_id)
        if self._kind == "energy":
            self._start_reading = self._reading()
        elif self._kind == "power":
            self._power_kwh = 0.0
            self._sampled = False  # whether the latest reading was usable
            self._ever_sampled = False
            self._previous_sample = now

    def sample(self, now: datetime) -> None:
        """Account for a power reading: it applies from the previous poll until this one."""
        if self._kind != "power":
            return
        power = self._reading()
        if self._sampled:
            self._power_kwh += (
                self._last_power * (now - self._previous_sample).total_seconds() / 3600
            )
        self._previous_sample = now
        self._sampled = power is not None
        self._ever_sampled = self._ever_sampled or power is not None
        if power is not None:
            self._last_power = power

    def take(self, now: datetime) -> float | None:
        """Consumption of the interval that just ended; None when it could not be measured."""
        if self._kind == "energy":
            reading = self._reading()
            if reading is None or self._start_reading is None:
                return None
            return (
                reading
                if reading < self._start_reading
                else reading - self._start_reading
            )
        if self._kind == "power":
            if not self._ever_sampled:
                return None
            if self._sampled:
                self._power_kwh += (
                    self._last_power
                    * (now - self._previous_sample).total_seconds()
                    / 3600
                )
            return (
                self._power_kwh
            )  # what was measured before an unknown reading still counts
            return self._power_kwh
        return None

    def _reading(self) -> float | None:
        value = numeric_state(self._hass.states.get(self._entity_id))
        return None if value is None else value * self._scale


def _detect_sensor(hass: HomeAssistant, entity_id: str) -> tuple[str | None, float]:
    """(kind, kWh per sensor unit) for an energy or a power sensor; (None, 1) otherwise."""
    known = er.async_get(hass).async_get(entity_id)
    state = hass.states.get(entity_id)
    attributes = state.attributes if state is not None else {}
    device_class = (
        known.device_class if known is not None else None
    ) or attributes.get("device_class")
    unit = (known.unit_of_measurement if known is not None else None) or attributes.get(
        "unit_of_measurement"
    )
    if device_class == SensorDeviceClass.ENERGY or unit in ("kWh", "Wh"):
        return "energy", 0.001 if unit == "Wh" else 1.0
    if device_class == SensorDeviceClass.POWER or unit in ("W", "kW"):
        return "power", 1.0 if unit == "kW" else 0.001
    return None, 1.0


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
        self._resolution = Resolution(entry.options[CONF_RESOLUTION])
        self._interval = (
            timedelta(hours=1)
            if self._resolution is Resolution.HOURLY
            else timedelta(minutes=15)
        )
        self._source: PriceSource = create_price_source(hass, entry)
        self._consumption = ConsumptionTracker(
            hass, str(entry.data[CONF_CONSUMPTION_ENTITY_ID])
        )
        self._pending: datetime | None = None
        self._unsub_timer: Callable[[], None] | None = None
        self._warned: set[str] = set()
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(minutes=int(entry.options[CONF_UPDATE_INTERVAL])),
        )

    async def async_start(self) -> None:
        """Fetch the prices that are missing now and again every day at 15:00 Helsinki time."""
        await self._source.async_prefetch(dt_util.utcnow())
        self._async_schedule_tomorrow_fetch()

    def async_stop(self) -> None:
        """Cancel the daily fetch timer."""
        if self._unsub_timer is not None:
            self._unsub_timer()

    def _async_schedule_tomorrow_fetch(self) -> datetime:
        """Arm the next 15:00 Helsinki fetch; returns that moment."""
        now = datetime.now(ZoneInfo(TIME_ZONE))
        next_fetch = now.replace(
            hour=_TOMORROW_FETCH_HOUR, minute=0, second=0, microsecond=0
        )
        if next_fetch <= now:
            next_fetch += timedelta(days=1)
        self._unsub_timer = async_track_point_in_utc_time(
            self.hass, self._async_tomorrow_fetch, dt_util.as_utc(next_fetch)
        )
        return next_fetch

    async def _async_tomorrow_fetch(self, now: datetime) -> None:
        await self._source.async_prefetch(now)
        self._async_schedule_tomorrow_fetch()

    async def _async_update_data(self) -> KulutusvaikutusData:
        """Sample the current interval, finalize every interval that ended since the last poll."""
        now = dt_util.utcnow()
        await self._source.async_sample(now)
        current = interval_start(now, self._resolution)
        if current != self._pending:
            if self._pending is not None:
                await self._async_finish(self._pending, current, now)
            self._pending = current
            self._consumption.begin(now)
        self._consumption.sample(now)
        return self._results()

    async def _async_finish(
        self, first: datetime, end: datetime, now: datetime
    ) -> None:
        """Fold one row per interval in [first, end); a row without a price or a reading is skipped."""
        interval = first
        while interval < end:
            kwh = self._consumption.take(now)
            price = await self._source.async_price(interval)
            if kwh is None:
                self._warn_once(
                    "reading",
                    "No consumption reading for %s; interval skipped",
                    interval,
                )
            elif price is None:
                self._warn_once(
                    "price", "No spot price for %s; interval skipped", interval
                )
            else:
                self._fold(PriceRow(interval, price, kwh))
            interval += self._interval
            self._consumption.begin(now)

    def _warn_once(self, key: str, message: str, *args: object) -> None:
        if key not in self._warned:
            self._warned.add(key)
            _LOGGER.warning(message, *args)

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

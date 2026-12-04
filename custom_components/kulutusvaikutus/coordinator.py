"""Coordinator.

Fold each finished interval into Helsinki-day sums, keep the billing periods as sums
of those days, persist them so a restart resumes where it left off, and publish one
result set for all entities.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
import logging
from typing import TypedDict
from zoneinfo import ZoneInfo

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .calculation import PeriodAggregator, PriceRow, day_key, interval_start
from .const import (
    CONF_ADDITIONAL_PERIODS,
    CONF_CONSUMPTION_ENTITY_ID,
    CONF_RESOLUTION,
    CONF_SPOT_ENTITY_ID,
    CONF_SPOT_SOURCE,
    CONF_TRACKING_PERIOD,
    CONF_UPDATE_INTERVAL,
    CONF_VAT,
    DOMAIN,
    PERIOD_CURRENT_MONTH,
    PERIOD_DAYS,
    PERIOD_PREVIOUS_MONTH,
    SPOT_SOURCE_SAHKOTIN,
    SPOT_SOURCE_SENSOR,
    TIME_ZONE,
    Resolution,
)
from .prices import PriceSource, create_price_source, numeric_state

_LOGGER = logging.getLogger(__name__)
# sahkotin.fi publishes tomorrow's prices around 14:00 Helsinki time.
_TOMORROW_FETCH_HOUR = 15
_SUMS_STORE_VERSION = 1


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
    previous_month: PeriodResult | None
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
class DaySums:
    """One Helsinki calendar day: running sums and the start of its latest interval."""

    aggregator: PeriodAggregator = field(default_factory=PeriodAggregator)
    last: datetime | None = None


class _StoredDay(TypedDict):
    """One persisted day: ISO date, sums, interval count and the latest interval start."""

    day: str
    sum_price: float
    sum_price_kwh: float
    sum_kwh: float
    count: int
    last: str | None


class _StoredSums(TypedDict):
    days: list[_StoredDay]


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

    @property
    def kind(self) -> str | None:
        """'energy', 'power' or None while the sensor is not an energy or power sensor."""
        return self._kind

    @property
    def entity_id(self) -> str:
        """The consumption sensor this tracker reads."""
        return self._entity_id

    @property
    def state(self) -> str | None:
        """The sensor's raw state, None when the entity does not exist."""
        state = self._hass.states.get(self._entity_id)
        return None if state is None else state.state

    @property
    def reading(self) -> float | None:
        """The latest numeric reading in kWh terms, None when it is not usable."""
        return self._reading()

    def begin(self, now: datetime) -> None:
        """Start a new interval at this poll."""
        if self._kind is None:  # the sensor may have been unavailable at setup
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
    """Samples finished intervals and keeps every period's sums."""

    def __init__(self, hass: HomeAssistant, entry: KulutusvaikutusConfigEntry) -> None:
        """Set up the periods, the stores and the poll interval from the entry."""
        self.entry = entry
        self.period_ids: list[str] = [
            PERIOD_CURRENT_MONTH,
            *entry.options[CONF_ADDITIONAL_PERIODS],
        ]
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
        self._days: dict[date, DaySums] = {}
        self._loaded = False
        self._store: Store[_StoredSums] = Store(
            hass, _SUMS_STORE_VERSION, f"{DOMAIN}_{entry.entry_id}_days"
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(minutes=int(entry.options[CONF_UPDATE_INTERVAL])),
        )
        _LOGGER.info(
            "Consumption %s detected as %s, prices from %s at %s resolution, polling every %s min",
            self._consumption.entity_id,
            self._consumption.kind or "an unknown sensor kind",
            entry.data[CONF_SPOT_SOURCE],
            self._resolution.value,
            entry.options[CONF_UPDATE_INTERVAL],
        )

    async def async_load(self) -> None:
        """Rehydrate the daily sums saved before the last restart."""
        if self._loaded:
            return
        self._loaded = True
        state = await self._store.async_load()
        for stored in (state or {}).get("days", []):
            self._days[date.fromisoformat(stored["day"])] = DaySums(
                PeriodAggregator(
                    stored["sum_price"],
                    stored["sum_price_kwh"],
                    stored["sum_kwh"],
                    stored["count"],
                ),
                dt_util.parse_datetime(stored["last"])
                if stored["last"] is not None
                else None,
            )

    async def async_start(self) -> None:
        """Fetch the prices that are missing now and again every day at 15:00 Helsinki time."""
        await self._source.async_prefetch(dt_util.utcnow())
        self._async_schedule_tomorrow_fetch()

    def async_stop(self) -> None:
        """Cancel the daily fetch timer."""
        if self._unsub_timer is not None:
            self._unsub_timer()

    async def async_flush(self) -> None:
        """Write the daily sums now; called on unload so a pending delayed save is not lost."""
        await self._store.async_save(self._state())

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
        if self._consumption.reading is None:
            self._warn_once(
                "not_numeric",
                "Consumption sensor %s has no numeric reading (%s); consumption is not counted",
                self._consumption.entity_id,
                self._consumption.state,
            )
        price_now = await self._source.async_price(current)
        if price_now is None:
            self._warn_once(
                "no_price_now",
                "Missing spot price for interval %s; the cheap-electricity sensors stay unknown",
                current,
            )
        data = self._results(now, price_now)
        month = data.periods[PERIOD_CURRENT_MONTH]
        _LOGGER.debug(
            "Poll at %s: price now %s, cheap %s, current month %s EUR/kWh over %s kWh in %s intervals",
            current,
            price_now,
            data.cheap,
            month.effect,
            month.kwh,
            month.intervals,
        )
        return data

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

    def _fold(self, row: PriceRow) -> None:
        day = day_key(row.timestamp)
        sums = self._days.setdefault(day, DaySums())
        sums.aggregator.add(row)
        sums.last = row.timestamp
        _LOGGER.debug(
            "Folded %s: %.4f EUR/kWh, %.3f kWh", row.timestamp, row.price, row.kwh
        )
        self._retire(day)
        self._store.async_delay_save(self._state)

    def _retire(self, today: date) -> None:
        """Forget days that neither the longest window nor the previous-month archive needs."""
        longest = max(
            (PERIOD_DAYS[period] for period in self.period_ids[1:]), default=0
        )
        window_start = today - timedelta(days=longest - 1) if longest else today
        previous_month_first = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        keep_from = min(window_start, previous_month_first)
        self._days = {day: sums for day, sums in self._days.items() if day >= keep_from}

    def _state(self) -> _StoredSums:
        return {
            "days": [
                {
                    "day": day.isoformat(),
                    "sum_price": sums.aggregator.sum_price,
                    "sum_price_kwh": sums.aggregator.sum_price_kwh,
                    "sum_kwh": sums.aggregator.sum_kwh,
                    "count": sums.aggregator.count,
                    "last": sums.last.isoformat() if sums.last is not None else None,
                }
                for day, sums in sorted(self._days.items())
            ]
        }

    def _results(self, now: datetime, price_now: float | None) -> KulutusvaikutusData:
        options = self.entry.options
        today = day_key(now)
        tracking = self._aggregator(options[CONF_TRACKING_PERIOD], today)
        return KulutusvaikutusData(
            periods={
                period: self._result(period, self._days_of(period, today))
                for period in self.period_ids
            },
            previous_month=self._previous_month(
                today.replace(day=1) - timedelta(days=1)
            ),
            current_price=price_now,
            tracking_period=options[CONF_TRACKING_PERIOD],
            cheap_ratio=tracking.cheap_ratio(price_now)
            if price_now is not None
            else None,
            cheap=tracking.cheap_bool(price_now) if price_now is not None else None,
            resolution=self._resolution,
            vat=options[CONF_VAT],
            price_source=(
                self.entry.data[CONF_SPOT_ENTITY_ID]
                if self.entry.data[CONF_SPOT_SOURCE] == SPOT_SOURCE_SENSOR
                else SPOT_SOURCE_SAHKOTIN
            ),
            updated=dt_util.now(),
        )

    def _days_of(self, period: str, today: date) -> list[date]:
        """The days a period covers right now: the calendar month, or today plus the N-1 days before it."""
        if period == PERIOD_CURRENT_MONTH:
            month = today.strftime("%Y-%m")
            return sorted(day for day in self._days if day.strftime("%Y-%m") == month)
        start = today - timedelta(days=PERIOD_DAYS[period] - 1)
        return sorted(day for day in self._days if day >= start)

    def _aggregator(self, period: str, today: date) -> PeriodAggregator:
        return PeriodAggregator.sum_of(
            self._days[day].aggregator for day in self._days_of(period, today)
        )

    def _previous_month(self, any_day_of_it: date) -> PeriodResult | None:
        """The month before the current one, kept while its days are retained: the archive."""
        month = any_day_of_it.strftime("%Y-%m")
        days = sorted(day for day in self._days if day.strftime("%Y-%m") == month)
        return self._result(PERIOD_PREVIOUS_MONTH, days) if days else None

    def _result(self, period: str, days: list[date]) -> PeriodResult:
        aggregator = PeriodAggregator.sum_of(self._days[day].aggregator for day in days)
        if aggregator.count and not aggregator.sum_kwh:
            self._warn_once(
                f"empty:{period}",
                "No consumption in %s since %s; its weighted average price stays unknown",
                period,
                days[0],
            )
        moments = (self._days[day].last for day in days)
        last = [moment for moment in moments if moment is not None]
        return PeriodResult(
            period=period,
            start=datetime.combine(days[0], datetime.min.time(), ZoneInfo(TIME_ZONE))
            if days
            else None,
            end=max(last) if last else None,
            kwh=aggregator.sum_kwh,
            intervals=aggregator.count,
            simple_average=aggregator.simple_average(),
            weighted_average=aggregator.weighted_average(),
            effect=aggregator.effect(),
        )

    def _warn_once(self, key: str, message: str, *args: object) -> None:
        if key not in self._warned:
            self._warned.add(key)
            _LOGGER.warning(message, *args)

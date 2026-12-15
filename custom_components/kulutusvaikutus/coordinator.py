"""Coordinator.

Fold each finished interval into Helsinki-day sums, keep the billing periods as sums
of those days, persist them so a restart resumes where it left off, and publish one
result set for all entities.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import logging
import random
from typing import NotRequired, TypedDict

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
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
    CONF_UPDATE_TRIGGER,
    CONF_VAT,
    DEFAULT_UPDATE_TRIGGER,
    DOMAIN,
    HELSINKI,
    PERIOD_CURRENT_DAY,
    PERIOD_CURRENT_MONTH,
    PERIOD_DAYS,
    PERIOD_PREVIOUS_MONTH,
    SPOT_SOURCE_SAHKOTIN,
    SPOT_SOURCE_SENSOR,
    TRIGGER_KWH,
    Resolution,
)
from .prices import PriceSource, create_price_source, numeric_state

_LOGGER = logging.getLogger(__name__)
# sahkotin.fi publishes tomorrow's prices around 14:00 Helsinki time.
_TOMORROW_FETCH_HOUR = 15
# Up to ten minutes of spread after 15:00, so independent installations do not fetch together.
_FETCH_JITTER_SECONDS = 600.0
_SUMS_STORE_VERSION = 1
# Days are kept for twelve months so the monthly history can sum the finished months.
_ARCHIVE_MONTHS = 12
# A realtime meter may fire several times a second; one refresh per second is plenty.
_MIN_REFRESH_GAP = timedelta(seconds=1)
# Coalesces the folds of a catch-up burst into one write of the whole sums file.
_SAVE_DELAY_SECONDS = 15
# sahkotin.fi's `vat` flag multiplies the price by 25.5 % Finnish VAT.
_VAT_FACTOR = 1.255


def _months_ago(today: date, months: int) -> date:
    """The first day of the month `months` calendar months before `today`."""
    index = today.year * 12 + today.month - 1 - months
    return date(index // 12, index % 12 + 1, 1)


def _fetch_jitter() -> timedelta:
    """A random offset for the daily fetch, spread across installations."""
    return timedelta(seconds=random.uniform(0, _FETCH_JITTER_SECONDS))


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
    months: list[PeriodResult]
    current_price: float | None
    tracking_period: str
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
    """The day sums plus the price basis they were summed on; older stores have no basis."""

    days: list[_StoredDay]
    resolution: NotRequired[str]
    vat: NotRequired[bool]


def sums_store(hass: HomeAssistant, entry_id: str) -> Store[_StoredSums]:
    """Where an entry's day sums live; deleted with the entry."""
    return Store(hass, _SUMS_STORE_VERSION, f"{DOMAIN}_{entry_id}_days")


class ConsumptionTracker:
    """Consumption of one interval from a cumulative energy sensor.

    The meter gives the difference of two readings taken at the interval boundaries.
    """

    def __init__(self, hass: HomeAssistant, entity_id: str) -> None:
        """Detect the sensor type from the entity registry or the state attributes."""
        self._hass = hass
        self._entity_id = entity_id
        self._scale = energy_scale(hass, entity_id)
        self._start_reading: float | None = None

    @property
    def kind(self) -> str | None:
        """'energy', or None while the sensor is not an energy sensor."""
        return "energy" if self._scale is not None else None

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
        """The latest numeric reading in kWh, None when it is not usable."""
        return self._reading()

    def begin(self) -> None:
        """Start a new interval at this poll."""
        if self._scale is None:  # the sensor may have been unavailable at setup
            self._scale = energy_scale(self._hass, self._entity_id)
        self._start_reading = self._reading()

    def take(self) -> float | None:
        """Consumption since `begin()`; None when it could not be measured.

        A meter that had no reading at the interval start is measured from its first
        reading after it, so a blip at the boundary costs only the time it lasted.
        """
        reading = self._reading()
        if self._start_reading is None:
            self._start_reading = reading
            return None
        if reading is None:
            return None
        return (
            reading if reading < self._start_reading else reading - self._start_reading
        )

    def _reading(self) -> float | None:
        value = numeric_state(self._hass.states.get(self._entity_id))
        if value is None or self._scale is None:
            return None
        return value * self._scale


def energy_scale(hass: HomeAssistant, entity_id: str) -> float | None:
    """Conversion for an energy sensor: kWh per sensor unit (1 for kWh, 0.001 for Wh, 1000 for MWh); None for other units."""
    known = er.async_get(hass).async_get(entity_id)
    state = hass.states.get(entity_id)
    attributes = state.attributes if state is not None else {}
    device_class = (
        known.device_class if known is not None else None
    ) or attributes.get("device_class")
    unit = (known.unit_of_measurement if known is not None else None) or attributes.get(
        "unit_of_measurement"
    )
    if device_class == SensorDeviceClass.ENERGY or unit in ("kWh", "Wh", "MWh"):
        return {"kWh": 1.0, "Wh": 0.001, "MWh": 1000.0}.get(str(unit))
    return None


class KulutusvaikutusCoordinator(DataUpdateCoordinator[KulutusvaikutusData]):
    """Samples finished intervals and keeps every period's sums."""

    def __init__(self, hass: HomeAssistant, entry: KulutusvaikutusConfigEntry) -> None:
        """Set up the periods, the stores and the update trigger from the entry."""
        self.entry = entry
        self.period_ids: list[str] = [
            PERIOD_CURRENT_MONTH,
            PERIOD_CURRENT_DAY,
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
        self._partial: PriceRow | None = None
        self._partial_share = 0.0
        self._trigger = TRIGGER_KWH[
            entry.options.get(CONF_UPDATE_TRIGGER, DEFAULT_UPDATE_TRIGGER)
        ]
        self._refreshed_reading: float | None = None
        self._last_refresh: datetime | None = None
        self._unsub_daily: Callable[[], None] | None = None
        self._unsub_boundary: Callable[[], None] | None = None
        self._unsub_consumption: Callable[[], None] | None = None
        self._unsub_price: Callable[[], None] | None = None
        self._unsub_deferred: Callable[[], None] | None = None
        self._warned: set[str] = set()
        self._days: dict[date, DaySums] = {}
        self._loaded = False
        self._store = sums_store(hass, entry.entry_id)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=None,  # a value trigger and the price-period boundary drive it
        )
        _LOGGER.info(
            "Consumption %s detected as %s, prices from %s at %s resolution, updates: %s",
            self._consumption.entity_id,
            self._consumption.kind or "an unknown sensor kind",
            entry.data[CONF_SPOT_SOURCE],
            self._resolution.value,
            entry.options.get(CONF_UPDATE_TRIGGER, DEFAULT_UPDATE_TRIGGER),
        )

    async def async_load(self) -> None:
        """Rehydrate the daily sums saved before the last restart, rescaled when only the VAT basis changed."""
        if self._loaded:
            return
        self._loaded = True
        state = await self._store.async_load()
        if state is None:
            return
        if state.get("resolution", self._resolution.value) != self._resolution.value:
            # A quarter-hour day counts four times in the simple average: such rows cannot be summed.
            _LOGGER.warning(
                "Price resolution changed (%s); all stored day sums (current and previous month, monthly history) are discarded",
                self._resolution.value,
            )
            return
        # VAT-inclusive prices are the ex-VAT ones times 1.255, so a VAT change keeps the sums.
        scale = self._price_factor(self.entry.options[CONF_VAT]) / self._price_factor(
            state.get("vat", self.entry.options[CONF_VAT])
        )
        if scale != 1.0:
            _LOGGER.warning(
                "VAT basis changed (VAT %s); the stored day sums are rescaled by %.3f",
                self.entry.options[CONF_VAT],
                scale,
            )
        for stored in state["days"]:
            self._days[date.fromisoformat(stored["day"])] = DaySums(
                PeriodAggregator(
                    stored["sum_price"] * scale,
                    stored["sum_price_kwh"] * scale,
                    stored["sum_kwh"],
                    stored["count"],
                ),
                dt_util.parse_datetime(stored["last"])
                if stored["last"] is not None
                else None,
            )

    def _price_factor(self, vat: bool) -> float:
        """What the prices were multiplied by when summed: sahkotin.fi adds VAT when selected, a user's price sensor never does."""
        if vat and self.entry.data[CONF_SPOT_SOURCE] == SPOT_SOURCE_SAHKOTIN:
            return _VAT_FACTOR
        return 1.0

    async def async_start(self) -> None:
        """Fetch missing prices, then refresh on the meter, the price sensor and every period turn."""
        await self._source.async_prefetch(dt_util.utcnow())
        # Only sahkotin.fi needs the daily fetch; a price sensor has nothing to fetch.
        if self.entry.data[CONF_SPOT_SOURCE] == SPOT_SOURCE_SAHKOTIN:
            self._async_schedule_tomorrow_fetch()
        self._async_arm_boundary()
        self._unsub_consumption = async_track_state_change_event(
            self.hass, [self._consumption.entity_id], self._async_consumption_changed
        )
        if self.entry.data[CONF_SPOT_SOURCE] == SPOT_SOURCE_SENSOR:
            self._unsub_price = async_track_state_change_event(
                self.hass,
                [str(self.entry.data[CONF_SPOT_ENTITY_ID])],
                self._async_price_changed,
            )

    def async_stop(self) -> None:
        """Release the timers and the state listeners; stopping twice is harmless."""
        if self._unsub_daily is not None:
            self._unsub_daily()
            self._unsub_daily = None
        if self._unsub_boundary is not None:
            self._unsub_boundary()
            self._unsub_boundary = None
        if self._unsub_consumption is not None:
            self._unsub_consumption()
            self._unsub_consumption = None
        if self._unsub_price is not None:
            self._unsub_price()
            self._unsub_price = None
        self._cancel_deferred_refresh()

    def _cancel_deferred_refresh(self) -> None:
        """Cancel a coalesced meter refresh, if one is waiting."""
        if self._unsub_deferred is not None:
            self._unsub_deferred()
            self._unsub_deferred = None

    async def _async_consumption_changed(
        self, _event: Event[EventStateChangedData]
    ) -> None:
        """Refresh when the meter moved by the configured amount since the last refresh."""
        if self._trigger is None:
            return
        reading = self._consumption.reading
        if reading is None:
            return
        if (
            self._refreshed_reading is not None
            and abs(reading - self._refreshed_reading) < self._trigger
        ):
            return
        now = dt_util.utcnow()
        if (
            self._last_refresh is not None
            and now - self._last_refresh < _MIN_REFRESH_GAP
        ):
            if self._unsub_deferred is None:
                self._unsub_deferred = async_track_point_in_utc_time(
                    self.hass,
                    self._async_deferred_refresh,
                    self._last_refresh + _MIN_REFRESH_GAP,
                )
            return
        await self.async_refresh()

    async def _async_deferred_refresh(self, _now: datetime) -> None:
        """Refresh once after a meter event was rate-limited."""
        self._unsub_deferred = None
        await self.async_refresh()

    async def _async_price_changed(self, _event: Event[EventStateChangedData]) -> None:
        """The price axis moved: refresh even when the value trigger is off."""
        await self.async_refresh()

    def _async_arm_boundary(self) -> datetime:
        """Arm the refresh that closes the current price period; returns that moment."""
        boundary = interval_start(dt_util.utcnow(), self._resolution) + self._interval
        self._unsub_boundary = async_track_point_in_utc_time(
            self.hass, self._async_boundary, boundary
        )
        return boundary

    async def _async_boundary(self, now: datetime) -> None:
        """Close the interval that ended; keep the axis turning even if this refresh fails."""
        try:
            await self.async_refresh()
        finally:
            self._async_arm_boundary()

    async def async_flush(self) -> None:
        """Write the daily sums now; called on unload so a pending delayed save is not lost."""
        await self._store.async_save(self._state())

    def _async_schedule_tomorrow_fetch(self) -> datetime:
        """Arm the next 15:00 Helsinki fetch; returns that moment."""
        now = datetime.now(HELSINKI)
        next_fetch = now.replace(
            hour=_TOMORROW_FETCH_HOUR, minute=0, second=0, microsecond=0
        )
        if next_fetch <= now:
            next_fetch += timedelta(days=1)
        next_fetch += _fetch_jitter()
        self._unsub_daily = async_track_point_in_utc_time(
            self.hass, self._async_tomorrow_fetch, dt_util.as_utc(next_fetch)
        )
        return next_fetch

    async def _async_tomorrow_fetch(self, now: datetime) -> None:
        await self._source.async_prefetch(now)
        self._async_schedule_tomorrow_fetch()

    async def _async_update_data(self) -> KulutusvaikutusData:
        """Sample the running interval, finalize every interval that ended since the last refresh."""
        now = dt_util.utcnow()
        await self._source.async_sample(now)
        current = interval_start(now, self._resolution)
        if current != self._pending:
            if self._pending is not None:
                await self._async_finish(self._pending, current)
            self._pending = current
            self._consumption.begin()
        if self._consumption.reading is None:
            self._warn_once(
                "not_numeric",
                "Consumption sensor %s has no numeric reading (%s); consumption is not counted",
                self._consumption.entity_id,
                self._consumption.state,
            )
        else:
            # A warn-once expires when its condition clears, so a later recurrence warns again.
            self._warned.discard("not_numeric")
        price_now = await self._source.async_price(current)
        if price_now is None:
            self._warn_once(
                "no_price_now",
                "Missing spot price for interval %s; the cheap-electricity sensors stay unknown",
                current,
            )
        else:
            self._warned.discard("no_price_now")
        kwh = self._consumption.take()
        self._cancel_deferred_refresh()
        self._partial = (
            PriceRow(current, price_now, kwh if kwh is not None else 0.0)
            if price_now is not None
            else None
        )
        self._partial_share = (now - current) / self._interval
        self._refreshed_reading = self._consumption.reading
        self._last_refresh = now
        data = self._results(now, price_now)
        month = data.periods[PERIOD_CURRENT_MONTH]
        _LOGGER.debug(
            "Refresh at %s: price now %s, cheap %s, current month %s EUR/kWh over %s kWh in %s intervals",
            current,
            price_now,
            data.cheap,
            month.effect,
            month.kwh,
            month.intervals,
        )
        return data

    async def _async_finish(self, first: datetime, end: datetime) -> None:
        """Fold one row per interval in [first, end); a row without a price is skipped, one without a reading folds with zero kWh."""
        count = (end - first) // self._interval
        if end - first > timedelta(days=1):
            # A clock step (a Pi without an RTC) must not loop thousands of price lookups.
            self._warn_once(
                "catchup",
                "Skipping the %s intervals from %s to %s; the gap is longer than a day",
                count,
                first,
                end,
            )
            self._consumption.begin()
            return
        self._warned.discard("catchup")
        kwh = self._consumption.take()
        if kwh is not None and count > 1:
            self._warn_once(
                "split",
                "Splitting %.3f kWh over the %s intervals from %s to %s; assumes even power",
                kwh,
                count,
                first,
                end,
            )
        else:
            self._warned.discard("split")
        interval = first
        while interval < end:
            price = await self._source.async_price(interval)
            if price is None:
                self._warn_once(
                    "price", "No spot price for %s; interval skipped", interval
                )
            else:
                self._warned.discard("price")
                if kwh is None:
                    # Every interval belongs to the simple average; only its kWh is unknown.
                    self._warn_once(
                        "reading",
                        "No consumption reading for %s; its consumption is not counted",
                        interval,
                    )
                else:
                    self._warned.discard("reading")
                self._fold(
                    PriceRow(interval, price, kwh / count if kwh is not None else 0.0)
                )
            interval += self._interval
        self._consumption.begin()

    def _fold(self, row: PriceRow) -> None:
        day = day_key(row.timestamp)
        sums = self._days.setdefault(day, DaySums())
        if sums.last is not None and row.timestamp <= sums.last:
            # A clock step back must not count an interval twice.
            return
        sums.aggregator.add(row)
        sums.last = row.timestamp
        _LOGGER.debug(
            "Folded %s: %.4f EUR/kWh, %.3f kWh", row.timestamp, row.price, row.kwh
        )
        self._retire(day)
        self._store.async_delay_save(self._state, _SAVE_DELAY_SECONDS)

    def _retire(self, today: date) -> None:
        """Keep twelve months of day records so the monthly history can sum the finished months (§11.21)."""
        keep_from = _months_ago(today, _ARCHIVE_MONTHS)
        self._days = {day: sums for day, sums in self._days.items() if day >= keep_from}

    def _state(self) -> _StoredSums:
        return {
            "resolution": self._resolution.value,
            "vat": self.entry.options[CONF_VAT],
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
            ],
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
            months=self._months_result(today),
            current_price=price_now,
            tracking_period=options[CONF_TRACKING_PERIOD],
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
        """The days a period covers right now: today, the calendar month, or today plus the N-1 days before it."""
        covered = self._days.keys() | (
            {self._partial_day} if self._partial_day else set()
        )
        if period == PERIOD_CURRENT_DAY:
            return [today] if today in covered else []
        if period == PERIOD_CURRENT_MONTH:
            month = today.strftime("%Y-%m")
            return sorted(day for day in covered if day.strftime("%Y-%m") == month)
        start = today - timedelta(days=PERIOD_DAYS[period] - 1)
        return sorted(day for day in covered if day >= start)

    @property
    def _partial_day(self) -> date | None:
        """The running interval's day, None while its spot price is unavailable."""
        return None if self._partial is None else day_key(self._partial.timestamp)

    def _parts(self, days: list[date]) -> list[PeriodAggregator]:
        """The finished day sums of these days plus the running interval when it falls in them."""
        parts = [self._days[day].aggregator for day in days if day in self._days]
        if self._partial is not None and self._partial_day in days:
            parts.append(PeriodAggregator.from_row(self._partial, self._partial_share))
        return parts

    def _aggregator(self, period: str, today: date) -> PeriodAggregator:
        return PeriodAggregator.sum_of(self._parts(self._days_of(period, today)))

    def _months_result(self, today: date) -> list[PeriodResult]:
        """The finished calendar months still retained, oldest first: the monthly history."""
        current = today.strftime("%Y-%m")
        months: dict[str, list[date]] = {}
        for day in self._days:
            month = day.strftime("%Y-%m")
            if month != current:
                months.setdefault(month, []).append(day)
        return [
            self._result(month, sorted(days)) for month, days in sorted(months.items())
        ]

    def _previous_month(self, any_day_of_it: date) -> PeriodResult | None:
        """The month before the current one, kept while its days are retained: the archive."""
        month = any_day_of_it.strftime("%Y-%m")
        days = sorted(day for day in self._days if day.strftime("%Y-%m") == month)
        return self._result(PERIOD_PREVIOUS_MONTH, days) if days else None

    def _result(self, period: str, days: list[date]) -> PeriodResult:
        aggregator = PeriodAggregator.sum_of(self._parts(days))
        finished = PeriodAggregator.sum_of(
            self._days[day].aggregator for day in days if day in self._days
        )
        if finished.count and not finished.sum_kwh:
            self._warn_once(
                f"empty:{period}",
                "No consumption in %s since %s; its weighted average price stays unknown",
                period,
                days[0],
            )
        else:
            self._warned.discard(f"empty:{period}")
        moments = (self._days[day].last for day in days if day in self._days)
        last = [moment for moment in moments if moment is not None]
        return PeriodResult(
            period=period,
            start=datetime.combine(days[0], datetime.min.time(), HELSINKI)
            if days
            else None,
            end=max(last) + self._interval if last else None,
            kwh=aggregator.sum_kwh,
            intervals=aggregator.intervals,
            simple_average=aggregator.simple_average(),
            weighted_average=aggregator.weighted_average(),
            effect=aggregator.effect(),
        )

    def _warn_once(self, key: str, message: str, *args: object) -> None:
        """Warn the first time only; the caller discards the key when the condition clears, so a recurrence warns again."""
        if key not in self._warned:
            self._warned.add(key)
            _LOGGER.warning(message, *args)

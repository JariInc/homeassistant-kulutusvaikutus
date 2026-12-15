"""Spot price sources.

sahkotin.fi: a Store-backed cache filled by range fetches that back off exponentially,
serving cached prices while failing. Or the user's own price sensor, sampled every poll.
"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
import logging
import math
import random
from typing import Any, Protocol, TypedDict

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .calculation import interval_start
from .const import (
    CONF_RESOLUTION,
    CONF_SPOT_ENTITY_ID,
    CONF_SPOT_SOURCE,
    CONF_VAT,
    DOMAIN,
    SPOT_SOURCE_SAHKOTIN,
    SPOT_SOURCE_SENSOR,
    Resolution,
)

_LOGGER = logging.getLogger(__name__)

SAHKOTIN_URL = "https://sahkotin.fi/prices"
_PRICE_STORE_VERSION = 1
_RETENTION = timedelta(days=60)
# Every fetch reaches 48 h ahead; day-ahead data arrives around 14:00 EET and the API returns only what exists.
FETCH_AHEAD = timedelta(days=2)
_BACKOFF_START = timedelta(seconds=30)
_BACKOFF_CAP = timedelta(minutes=15)


def _finite_float(value: object) -> float | None:
    """Convert a number or numeric string to a finite float."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except OverflowError, ValueError:
        return None
    return number if math.isfinite(number) else None


def numeric_state(state: State | None) -> float | None:
    """The numeric state of an entity, or None when it is missing, unknown, unavailable or not a finite number."""
    if state is None or state.state in ("unknown", "unavailable"):
        return None
    return _finite_float(state.state)


class PriceSource(Protocol):
    """What the coordinator needs from a spot price source."""

    async def async_sample(self, now: datetime) -> None:
        """Note the current price, if the source has a notion of 'current'."""

    async def async_price(self, interval: datetime) -> float | None:
        """Price (EUR/kWh) of the interval starting at `interval`, or None if unknown."""

    async def async_prefetch(self, now: datetime) -> None:
        """Make sure prices exist for [now, end of tomorrow)."""


class _PriceCache(TypedDict):
    """Stored rows: UTC interval start (ISO 8601) and EUR/kWh."""

    prices: list[list[str | float]]


def _iso(moment: datetime) -> str:
    """sahkotin.fi's timestamp format: UTC with milliseconds and a Z suffix."""
    return (
        moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def _intervals(start: datetime, end: datetime, step: timedelta) -> list[datetime]:
    moments = []
    moment = start
    while moment < end:
        moments.append(moment)
        moment += step
    return moments


class SahkotinSource:
    """sahkotin.fi prices (EUR/MWh in, EUR/kWh out), cached in HA storage.

    Fetches are only made for ranges the cache lacks, and a still-missing interval is
    asked for at most once per 15 min; after a failure the next attempt waits 30 s,
    doubling up to 15 min, while cached prices keep being served.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        resolution: Resolution,
        vat: bool,
        *,
        session: Any | None = None,
        now: Callable[[], datetime] = dt_util.utcnow,
        rng: Callable[[float, float], float] = random.uniform,
    ) -> None:
        """Use the HA aiohttp session, the real clock and real randomness unless told otherwise."""
        self._hass = hass
        self._resolution = resolution
        self._vat = vat
        self._session = (
            session if session is not None else async_get_clientsession(hass)
        )
        self._now = now
        # Every entry with the same resolution and VAT basis shares this cache.
        self._store = price_store(hass, resolution, vat)
        self._prices: dict[datetime, float] = {}
        self._loaded = False
        self._failures = 0
        self._retry_at: datetime | None = None
        # The last lazy fetch that came back empty: (interval, attempted at).
        self._lazy_attempt: tuple[datetime, datetime] | None = None
        self._rng = rng
        # Concurrent entries share this source: one fetch at a time, one cache write.
        self._lock = asyncio.Lock()

    @property
    def interval(self) -> timedelta:
        """Length of one price interval."""
        return (
            timedelta(hours=1)
            if self._resolution is Resolution.HOURLY
            else timedelta(minutes=15)
        )

    async def async_sample(self, now: datetime) -> None:
        """The cache is the truth; there is nothing to sample."""

    async def async_prefetch(self, now: datetime) -> None:
        """Fetch whatever is missing within the fetch-ahead window."""
        start = interval_start(now, self._resolution)
        end = now + FETCH_AHEAD
        async with self._lock:
            await self._async_load()
            first_missing = next(
                (
                    moment
                    for moment in _intervals(start, end, self.interval)
                    if moment not in self._prices
                ),
                None,
            )
            if first_missing is not None:
                await self._async_fetch(first_missing, end)

    async def async_price(self, interval: datetime) -> float | None:
        """A cached price, fetched first if the cache lacks it."""
        async with self._lock:
            await self._async_load()
            if interval not in self._prices:
                now = self._now()
                if (
                    self._lazy_attempt is not None
                    and self._lazy_attempt[0] == interval
                    and now - self._lazy_attempt[1] < _BACKOFF_CAP
                ):
                    _LOGGER.debug(
                        "sahkotin.fi: no row for %s, not asking again before %s",
                        interval,
                        self._lazy_attempt[1] + _BACKOFF_CAP,
                    )
                elif await self._async_fetch(interval, now + FETCH_AHEAD):
                    # sahkotin.fi returns only what exists: an empty 200 is the answer too.
                    self._lazy_attempt = (interval, now)
            return self._prices.get(interval)

    async def _async_request(
        self, start: datetime, end: datetime
    ) -> list[tuple[datetime, float]]:
        params = {"start": _iso(start), "end": _iso(end)}
        if self._resolution is Resolution.QUARTER_HOUR:
            params["quarter"] = ""
        if self._vat:
            params["vat"] = ""
        response = await self._session.get(SAHKOTIN_URL, params=params)
        if response.status != 200:
            raise ClientError(f"HTTP {response.status}")
        # sahkotin.fi sends Content-Type text/plain; parse the body as JSON regardless
        data = await response.json(content_type=None)
        rows = []
        for row in data["prices"]:
            moment = dt_util.parse_datetime(row["date"])
            if moment is None:
                continue
            price = _finite_float(row["value"])
            if price is None:
                raise ValueError("sahkotin.fi returned an invalid price")
            rows.append((moment, price))
        return rows

    async def _async_load(self) -> None:
        if self._loaded:
            return
        cache = await self._store.async_load()
        self._prices = {}
        for ts, stored_price in (cache or {}).get("prices", []):
            price = _finite_float(stored_price)
            if price is None:
                continue
            try:
                self._prices[_parse(ts)] = price
            except (TypeError, ValueError) as err:
                # A hand-edited or truncated store must not fail the setup.
                _LOGGER.warning(
                    "Dropping a price cache row with a bad timestamp: %s (%s)", ts, err
                )
        self._loaded = True

    async def _async_fetch(self, start: datetime, end: datetime) -> bool:
        """Fetch a range; `False` when nothing was fetched because of a pending retry or an error."""
        now = self._now()
        if self._retry_at is not None and now < self._retry_at:
            _LOGGER.debug("sahkotin.fi: backing off until %s", self._retry_at)
            return False
        try:
            rows = await self._async_request(start, end)
        except (
            ClientError,
            TimeoutError,
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
        ) as err:
            self._failures += 1
            # 0.8-1.0 jitter: installs that failed together do not retry in lockstep.
            delay = min(
                _BACKOFF_START * 2 ** (self._failures - 1), _BACKOFF_CAP
            ) * self._rng(0.8, 1.0)
            self._retry_at = now + delay
            _LOGGER.warning("sahkotin.fi fetch failed (%s); retrying in %s", err, delay)
            return False
        for moment, value in rows:
            self._prices[moment.astimezone(UTC)] = value / 1000
        _LOGGER.debug(
            "sahkotin.fi: %s rows for [%s, %s), %s intervals cached",
            len(rows),
            start,
            end,
            len(self._prices),
        )
        self._failures = 0
        self._retry_at = None
        cutoff = now - _RETENTION
        self._prices = {
            moment: price for moment, price in self._prices.items() if moment >= cutoff
        }
        await self._store.async_save(
            {
                "prices": [
                    [_iso(moment), price]
                    for moment, price in sorted(self._prices.items())
                ]
            }
        )
        return True


class SensorSource:
    """The user's own spot price sensor, sampled every poll and kept per interval."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry[Any]) -> None:
        """Read the entity named in the entry."""
        self._hass = hass
        self._entity_id: str = entry.data[CONF_SPOT_ENTITY_ID]
        self._resolution = Resolution(entry.options[CONF_RESOLUTION])
        self._samples: dict[datetime, float] = {}
        self._warned = False

    async def async_sample(self, now: datetime) -> None:
        """Keep the latest numeric state seen in the current interval."""
        state = self._hass.states.get(self._entity_id)
        price = numeric_state(state)
        if price is None and not self._warned:
            self._warned = True
            _LOGGER.warning(
                "Spot price sensor %s has no numeric state (%s); intervals without a sample are skipped",
                self._entity_id,
                state.state if state is not None else None,
            )
        if price is not None:
            self._samples[interval_start(now, self._resolution)] = price
        cutoff = interval_start(now, self._resolution) - timedelta(days=1)
        self._samples = {
            moment: price for moment, price in self._samples.items() if moment >= cutoff
        }

    async def async_prefetch(self, now: datetime) -> None:
        """There is nothing to fetch."""

    async def async_price(self, interval: datetime) -> float | None:
        """The latest sample taken in the interval."""
        return self._samples.get(interval)


# One sahkotin.fi source per (resolution, VAT basis), shared by all config entries.
DATA_PRICE_SOURCES: HassKey[dict[tuple[Resolution, bool], SahkotinSource]] = HassKey(
    f"{DOMAIN}_price_sources"
)


def price_store(
    hass: HomeAssistant, resolution: Resolution, vat: bool
) -> Store[_PriceCache]:
    """Where the sahkotin.fi prices of one (resolution, VAT basis) live, shared by all such entries."""
    return Store(
        hass,
        _PRICE_STORE_VERSION,
        f"{DOMAIN}_prices_{resolution.value}_{'vat' if vat else 'novat'}",
    )


def _cache_key(entry: ConfigEntry[Any]) -> tuple[Resolution, bool] | None:
    """The shared-cache key of a sahkotin.fi entry, None when it reads a price sensor."""
    if entry.data.get(CONF_SPOT_SOURCE) != SPOT_SOURCE_SAHKOTIN:
        return None
    return (Resolution(entry.options[CONF_RESOLUTION]), bool(entry.options[CONF_VAT]))


async def async_remove_unused_price_cache(
    hass: HomeAssistant, entry: ConfigEntry[Any]
) -> None:
    """Remove the shared sahkotin.fi price cache when the removed entry was its last user."""
    key = _cache_key(entry)
    if key is None or any(
        other.entry_id != entry.entry_id and _cache_key(other) == key
        for other in hass.config_entries.async_entries(DOMAIN)
    ):
        return
    hass.data.get(DATA_PRICE_SOURCES, {}).pop(key, None)
    await price_store(hass, *key).async_remove()


def create_price_source(hass: HomeAssistant, entry: ConfigEntry[Any]) -> PriceSource:
    """The source the entry is configured for.

    The sahkotin.fi cache is shared by every entry with the same resolution and VAT
    basis, so several instances cost one cache, one prefetch and one backoff.
    """
    if entry.data[CONF_SPOT_SOURCE] == SPOT_SOURCE_SENSOR:
        return SensorSource(hass, entry)
    assert entry.data[CONF_SPOT_SOURCE] == SPOT_SOURCE_SAHKOTIN
    key = (Resolution(entry.options[CONF_RESOLUTION]), bool(entry.options[CONF_VAT]))
    sources = hass.data.setdefault(DATA_PRICE_SOURCES, {})
    if key not in sources:
        sources[key] = SahkotinSource(hass, *key)
    return sources[key]


def _parse(value: object) -> datetime:
    parsed = dt_util.parse_datetime(str(value))
    if parsed is None:
        raise ValueError(f"not an ISO-8601 timestamp: {value}")
    return parsed.astimezone(UTC)

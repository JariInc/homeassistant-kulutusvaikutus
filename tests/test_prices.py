"""The sahkotin.fi client (mocked HTTP, fake clock) and the sensor price source."""

import asyncio
from datetime import UTC, datetime, timedelta

from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.kulutusvaikutus.const import (
    CONF_RESOLUTION,
    CONF_SPOT_ENTITY_ID,
    CONF_SPOT_SOURCE,
    CONF_VAT,
    DOMAIN,
    SPOT_SOURCE_SENSOR,
    Resolution,
)
from custom_components.kulutusvaikutus.prices import (
    SAHKOTIN_URL,
    SahkotinSource,
    SensorSource,
    create_price_source,
    numeric_state,
)
from tests.conftest import MOCK_OPTIONS

T0 = datetime(2026, 9, 1, 10, tzinfo=UTC)
HOUR = timedelta(hours=1)


def row(moment: datetime, value: object) -> dict[str, object]:
    """One sahkotin.fi row: UTC interval start with milliseconds and a Z, EUR/MWh."""
    return {
        "date": moment.astimezone(UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "value": value,
    }


def make_source(hass, mock_entry, clock: list[datetime], **options) -> SahkotinSource:
    """A source on an entry with hourly prices unless `options` say otherwise."""
    mock_entry.add_to_hass(hass)
    merged = {**MOCK_OPTIONS, **options}
    hass.config_entries.async_update_entry(mock_entry, options=merged)
    return SahkotinSource(
        hass,
        Resolution(merged[CONF_RESOLUTION]),
        bool(merged[CONF_VAT]),
        now=lambda: clock[0],
        rng=lambda low, high: 1.0,  # no jitter: the backoff assertions are exact
    )


def requests(aioclient_mock) -> list[dict[str, str]]:
    """Query parameters of every GET made so far."""
    return [
        dict(call[1].query) for call in aioclient_mock.mock_calls if call[0] == "GET"
    ]


async def test_prices_are_converted_and_cached_across_instances(
    hass, mock_entry, aioclient_mock
) -> None:
    clock = [T0]
    aioclient_mock.get(
        SAHKOTIN_URL,
        json={"prices": [row(T0, 100.5), row(T0 + timedelta(minutes=15), 50)]},
    )
    source = make_source(hass, mock_entry, clock, **{CONF_RESOLUTION: "15min"})

    assert await source.async_price(T0) == pytest.approx(0.1005)
    assert await source.async_price(T0 + timedelta(minutes=15)) == pytest.approx(0.05)
    params = requests(aioclient_mock)[0]
    assert params["quarter"] == "" and params["vat"] == ""
    assert params["start"] == "2026-09-01T10:00:00.000Z"

    again = make_source(hass, mock_entry, clock, **{CONF_RESOLUTION: "15min"})
    assert await again.async_price(T0) == pytest.approx(0.1005)
    assert len(requests(aioclient_mock)) == 1  # served from the store


async def test_hourly_without_vat_sends_only_the_range(
    hass, mock_entry, aioclient_mock
) -> None:
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    source = make_source(hass, mock_entry, [T0], vat=False)

    await source.async_prefetch(T0)

    params = requests(aioclient_mock)[0]
    assert set(params) == {"start", "end"}
    assert params["start"] == "2026-09-01T10:00:00.000Z"
    assert params["end"] == (T0 + timedelta(days=2)).isoformat(
        timespec="milliseconds"
    ).replace("+00:00", "Z")


async def test_failures_back_off_and_cached_prices_are_served(
    hass, mock_entry, aioclient_mock
) -> None:
    clock = [T0]
    source = make_source(hass, mock_entry, clock)
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": [row(T0, 100)]})
    await source.async_prefetch(T0)
    aioclient_mock.clear_requests()
    aioclient_mock.get(SAHKOTIN_URL, status=500)

    tomorrow = T0 + timedelta(
        hours=25
    )  # not in the cache; the fetch fails and the next attempt waits 30 s
    assert await source.async_price(tomorrow) is None
    assert source._retry_at == T0 + timedelta(seconds=30)
    assert await source.async_price(tomorrow) is None
    assert len(requests(aioclient_mock)) == 1  # no retry before the backoff is over
    assert await source.async_price(T0) == pytest.approx(
        0.1
    )  # stale cache keeps being served

    clock[0] += timedelta(seconds=31)
    assert await source.async_price(tomorrow) is None
    assert source._retry_at == T0 + timedelta(seconds=31) + timedelta(minutes=1)
    aioclient_mock.clear_requests()
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": [row(tomorrow, 10)]})
    clock[0] += timedelta(minutes=2)
    assert await source.async_price(tomorrow) == pytest.approx(0.01)
    assert source._retry_at is None


async def test_backoff_doubles_up_to_fifteen_minutes(
    hass, mock_entry, aioclient_mock
) -> None:
    clock = [T0]
    aioclient_mock.get(SAHKOTIN_URL, status=503)
    source = make_source(hass, mock_entry, clock)

    waits = []
    for _ in range(7):
        await source.async_price(T0)
        retry_at = source._retry_at
        assert retry_at is not None
        waits.append(retry_at - clock[0])
        clock[0] = retry_at + timedelta(seconds=1)

    assert waits == [
        timedelta(seconds=30),
        timedelta(minutes=1),
        timedelta(minutes=2),
        timedelta(minutes=4),
        timedelta(minutes=8),
        timedelta(minutes=15),
        timedelta(minutes=15),
    ]


async def test_a_missing_interval_is_not_refetched_within_fifteen_minutes(
    hass, mock_entry, aioclient_mock
) -> None:
    """An empty 200 is an answer: the same interval is asked for once per 15 min, not per refresh."""
    clock = [T0]
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    source = make_source(hass, mock_entry, clock)

    for _ in range(5):
        assert await source.async_price(T0) is None
        clock[0] += timedelta(minutes=2)
    assert len(requests(aioclient_mock)) == 1

    clock[0] += timedelta(minutes=15)
    assert await source.async_price(T0) is None
    assert len(requests(aioclient_mock)) == 2


async def test_a_new_interval_after_the_price_turn_gets_its_own_fetch(
    hass, mock_entry, aioclient_mock
) -> None:
    """The throttle remembers one interval: the next hour is fetched straight away."""
    clock = [T0]
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    source = make_source(hass, mock_entry, clock)

    assert await source.async_price(T0) is None
    clock[0] += HOUR
    assert await source.async_price(T0 + HOUR) is None

    assert [params["start"] for params in requests(aioclient_mock)] == [
        "2026-09-01T10:00:00.000Z",
        "2026-09-01T11:00:00.000Z",
    ]


async def test_prefetch_is_not_throttled_by_a_lazy_attempt(
    hass, mock_entry, aioclient_mock
) -> None:
    """The daily fetch must run even right after a lazy fetch came back empty."""
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})
    source = make_source(hass, mock_entry, [T0])

    assert await source.async_price(T0) is None
    await source.async_prefetch(T0)

    assert len(requests(aioclient_mock)) == 2


async def test_rows_with_an_unparseable_date_are_ignored(
    hass, mock_entry, aioclient_mock
) -> None:
    aioclient_mock.get(
        SAHKOTIN_URL, json={"prices": [{"date": "yesterday", "value": 1}, row(T0, 100)]}
    )
    source = make_source(hass, mock_entry, [T0])

    assert await source.async_price(T0) == pytest.approx(0.1)


@pytest.mark.parametrize("bad_value", ["oops", "nan", "inf", None, True])
async def test_invalid_api_prices_back_off_without_caching(
    hass, mock_entry, aioclient_mock, bad_value
) -> None:
    clock = [T0]
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": [row(T0, bad_value)]})
    source = make_source(hass, mock_entry, clock)

    assert await source.async_price(T0) is None
    assert source._retry_at == T0 + timedelta(seconds=30)
    assert source._prices == {}


async def test_unparseable_body_is_a_failure(hass, mock_entry, aioclient_mock) -> None:
    aioclient_mock.get(SAHKOTIN_URL, text="<html>Error</html>")
    source = make_source(hass, mock_entry, [T0])

    assert await source.async_price(T0) is None

    assert source._retry_at == T0 + timedelta(seconds=30)


async def test_prefetch_fetches_only_what_is_missing(
    hass, mock_entry, aioclient_mock
) -> None:
    clock = [T0]
    two_days = [row(T0 + timedelta(hours=i), 50) for i in range(48)]
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": two_days})
    source = make_source(hass, mock_entry, clock)

    await source.async_prefetch(T0)
    await source.async_prefetch(T0)
    assert len(requests(aioclient_mock)) == 1

    clock[0] = T0 + timedelta(hours=1)  # a new hour lies ahead
    await source.async_prefetch(clock[0])
    assert len(requests(aioclient_mock)) == 2
    assert requests(aioclient_mock)[1]["start"] == "2026-09-03T10:00:00.000Z"


async def test_prices_older_than_sixty_days_are_dropped(
    hass, mock_entry, aioclient_mock
) -> None:
    clock = [T0 + timedelta(days=90)]
    aioclient_mock.get(
        SAHKOTIN_URL,
        json={"prices": [row(T0, 100), row(clock[0] - timedelta(days=59), 100)]},
    )
    source = make_source(hass, mock_entry, clock)

    assert await source.async_price(T0) is None  # fetched, then trimmed as too old
    assert await source.async_price(clock[0] - timedelta(days=59)) == pytest.approx(0.1)
    reloaded = make_source(hass, mock_entry, clock)
    assert (
        await reloaded.async_price(T0) is None
    )  # the store never received the old row


async def test_sensor_source_keeps_the_latest_sample_per_interval(
    hass, mock_entry
) -> None:
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR, CONF_SPOT_ENTITY_ID: "sensor.spot"},
        options=MOCK_OPTIONS,
    )
    source = SensorSource(hass, mock_entry)

    hass.states.async_set("sensor.spot", "0.40")
    await source.async_sample(T0 + timedelta(minutes=5))
    hass.states.async_set("sensor.spot", "0.45")
    await source.async_sample(T0 + timedelta(minutes=30))
    hass.states.async_set("sensor.spot", "unknown")
    await source.async_sample(T0 + timedelta(hours=1, minutes=5))
    await source.async_prefetch(T0)

    assert await source.async_price(T0) == 0.45
    assert await source.async_price(T0 + timedelta(hours=1)) is None
    assert await source.async_price(T0 - timedelta(hours=1)) is None
    await source.async_sample(T0 + timedelta(days=2))
    assert source._samples == {}  # a day later nothing older is kept


def test_numeric_state(hass) -> None:
    hass.states.async_set("sensor.a", "1.5")
    hass.states.async_set("sensor.b", "unknown")
    hass.states.async_set("sensor.c", "unavailable")
    hass.states.async_set("sensor.d", "abc")
    hass.states.async_set("sensor.e", "nan")
    hass.states.async_set("sensor.f", "inf")
    hass.states.async_set("sensor.g", "-inf")

    assert numeric_state(hass.states.get("sensor.a")) == 1.5
    assert numeric_state(hass.states.get("sensor.b")) is None
    assert numeric_state(hass.states.get("sensor.c")) is None
    assert numeric_state(hass.states.get("sensor.d")) is None
    assert numeric_state(hass.states.get("sensor.e")) is None
    assert numeric_state(hass.states.get("sensor.f")) is None
    assert numeric_state(hass.states.get("sensor.g")) is None
    assert numeric_state(None) is None


async def test_create_price_source_follows_the_entry(hass, mock_entry) -> None:
    mock_entry.add_to_hass(hass)

    assert isinstance(create_price_source(hass, mock_entry), SahkotinSource)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR, CONF_SPOT_ENTITY_ID: "sensor.spot"},
    )
    assert isinstance(create_price_source(hass, mock_entry), SensorSource)


async def test_an_unusable_spot_sensor_is_reported_once(
    hass, mock_entry, caplog
) -> None:
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR, CONF_SPOT_ENTITY_ID: "sensor.spot"},
        options=MOCK_OPTIONS,
    )
    source = SensorSource(hass, mock_entry)

    hass.states.async_set("sensor.spot", "unavailable")
    await source.async_sample(T0)
    await source.async_sample(T0 + timedelta(minutes=5))
    await source.async_sample(T0 + timedelta(minutes=10))  # the entity is gone now

    assert caplog.text.count("has no numeric state") == 1


async def test_entries_with_the_same_configuration_share_the_cache(
    hass, mock_entry, aioclient_mock
) -> None:
    """Two instances with the same resolution and VAT basis fetch the prices once."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - HOUR
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": [row(now, 100)]})
    mock_entry.add_to_hass(hass)
    other = MockConfigEntry(
        domain=DOMAIN,
        data=dict(mock_entry.data),
        options=dict(MOCK_OPTIONS),
        version=2,
    )
    other.add_to_hass(hass)

    first = create_price_source(hass, mock_entry)
    second = create_price_source(hass, other)

    assert first is second  # one cache, one backoff, one prefetch stream
    assert await first.async_price(now) == pytest.approx(0.1)
    assert await second.async_price(now) == pytest.approx(0.1)
    assert len(requests(aioclient_mock)) == 1


async def test_a_different_configuration_gets_its_own_source(
    hass, mock_entry, aioclient_mock
) -> None:
    """Prices differ by VAT basis and by resolution, so those caches are separate."""
    mock_entry.add_to_hass(hass)
    no_vat = MockConfigEntry(
        domain=DOMAIN,
        data=dict(mock_entry.data),
        options={**MOCK_OPTIONS, CONF_VAT: False},
        version=2,
    )
    no_vat.add_to_hass(hass)
    quarter = MockConfigEntry(
        domain=DOMAIN,
        data=dict(mock_entry.data),
        options={**MOCK_OPTIONS, CONF_RESOLUTION: "15min"},
        version=2,
    )
    quarter.add_to_hass(hass)

    sources = {
        create_price_source(hass, entry) for entry in (mock_entry, no_vat, quarter)
    }

    assert len(sources) == 3


async def test_the_shared_cache_is_persisted_per_configuration(
    hass, mock_entry, aioclient_mock
) -> None:
    """A new source with the same flags reads the rows the previous one saved."""
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": [row(T0, 100)]})
    clock = [T0]
    source = make_source(hass, mock_entry, clock)
    assert await source.async_price(T0) == pytest.approx(0.1)

    restarted = SahkotinSource(
        hass,
        Resolution.HOURLY,
        True,
        now=lambda: T0 + timedelta(minutes=5),
        rng=lambda low, high: 1.0,
    )

    assert await restarted.async_price(T0) == pytest.approx(0.1)
    assert len(requests(aioclient_mock)) == 1  # served from the saved cache


async def test_non_finite_cached_prices_are_discarded(
    hass, mock_entry, aioclient_mock, monkeypatch
) -> None:
    source = make_source(hass, mock_entry, [T0])
    timestamp = T0.isoformat(timespec="milliseconds").replace("+00:00", "Z")

    async def load_cache() -> dict[str, list[list[str | float]]]:
        return {"prices": [[timestamp, float("nan")]]}

    monkeypatch.setattr(source._store, "async_load", load_cache)
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": [row(T0, 100)]})

    assert await source.async_price(T0) == pytest.approx(0.1)


async def test_a_corrupt_cached_timestamp_is_dropped(
    hass, mock_entry, aioclient_mock, monkeypatch, caplog
) -> None:
    """A hand-edited or truncated store loads the rows it can and skips the rest, instead of failing the setup."""
    source = make_source(hass, mock_entry, [T0])
    timestamp = T0.isoformat(timespec="milliseconds").replace("+00:00", "Z")

    async def load_cache() -> dict[str, list[list[str | float]]]:
        return {"prices": [["not-a-timestamp", 42.0], [timestamp, 0.1]]}

    monkeypatch.setattr(source._store, "async_load", load_cache)
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": []})

    assert await source.async_price(T0) == pytest.approx(0.1)
    assert "Dropping a price cache row" in caplog.text


async def test_concurrent_callers_share_one_fetch(hass, aioclient_mock) -> None:
    """Entries set up together share the source: the second caller waits for the first fetch."""
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": [row(T0, 100)]})
    source = SahkotinSource(
        hass, Resolution.HOURLY, True, now=lambda: T0, rng=lambda low, high: 1.0
    )

    prices = await asyncio.gather(
        source.async_price(T0), source.async_price(T0), source.async_price(T0)
    )

    assert [price for price in prices if price is not None] == pytest.approx(
        [0.1, 0.1, 0.1]
    )
    assert len(requests(aioclient_mock)) == 1


async def test_prefetch_reads_the_store_before_fetching(
    hass, mock_entry, aioclient_mock
) -> None:
    """A restart serves the saved rows instead of fetching the whole range again."""
    two_days = [row(T0 + timedelta(hours=i), 50) for i in range(48)]
    aioclient_mock.get(SAHKOTIN_URL, json={"prices": two_days})
    await make_source(hass, mock_entry, [T0]).async_prefetch(T0)
    assert len(requests(aioclient_mock)) == 1

    restarted = SahkotinSource(
        hass, Resolution.HOURLY, True, now=lambda: T0, rng=lambda low, high: 1.0
    )
    await restarted.async_prefetch(T0)

    assert len(requests(aioclient_mock)) == 1


async def test_the_backoff_is_jittered_under_the_cap(hass, aioclient_mock) -> None:
    """Retries are spread 0.8-1.0 of the ladder, so installs that failed together do not retry together."""
    aioclient_mock.get(SAHKOTIN_URL, status=503)
    clock = [T0]
    source = SahkotinSource(
        hass, Resolution.HOURLY, True, now=lambda: clock[0], rng=lambda low, high: low
    )

    waits = []
    for _ in range(7):
        await source.async_price(T0)
        assert source._retry_at is not None
        waits.append(source._retry_at - clock[0])
        clock[0] = source._retry_at + timedelta(seconds=1)

    assert waits == [
        timedelta(seconds=24),
        timedelta(seconds=48),
        timedelta(seconds=96),
        timedelta(seconds=192),
        timedelta(seconds=384),
        timedelta(minutes=12),
        timedelta(minutes=12),
    ]

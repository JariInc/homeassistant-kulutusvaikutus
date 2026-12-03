"""The coordinator's period bookkeeping, driven through its sampling hook."""

from datetime import UTC, datetime, timedelta

from homeassistant.core import HomeAssistant
import pytest

from custom_components.kulutusvaikutus.calculation import PriceRow
from custom_components.kulutusvaikutus.const import (
    CONF_ADDITIONAL_PERIODS,
    CONF_RESOLUTION,
    CONF_SPOT_ENTITY_ID,
    CONF_SPOT_SOURCE,
    CONF_TRACKING_PERIOD,
    CONF_VAT,
    PERIOD_CURRENT_MONTH,
    SPOT_SOURCE_SENSOR,
)
from custom_components.kulutusvaikutus.coordinator import KulutusvaikutusCoordinator
from tests.conftest import MOCK_OPTIONS

T0 = datetime(2026, 9, 1, tzinfo=UTC)


def hourly_rows(count: int, price: float, start: datetime = T0) -> list[PriceRow]:
    """`count` hourly rows of 1 kWh each from `start`."""
    return [PriceRow(start + timedelta(hours=i), price, 1.0) for i in range(count)]


async def refresh_with(
    coordinator: KulutusvaikutusCoordinator,
    monkeypatch: pytest.MonkeyPatch,
    rows: list[PriceRow],
) -> None:
    """Sample the rows one per poll, then None (the stub) once they are used up."""
    remaining = iter(rows)

    async def sample() -> PriceRow | None:
        return next(remaining, None)

    monkeypatch.setattr(coordinator, "_async_sample", sample)
    for _ in rows:
        await coordinator.async_refresh()
    await coordinator.async_refresh()


def coordinator_for(
    hass: HomeAssistant, mock_entry, **option_changes
) -> KulutusvaikutusCoordinator:
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, options={**MOCK_OPTIONS, **option_changes}
    )
    return KulutusvaikutusCoordinator(hass, mock_entry)


async def test_without_a_sample_everything_is_unknown(hass, mock_entry) -> None:
    coordinator = coordinator_for(hass, mock_entry)

    await coordinator.async_refresh()

    data = coordinator.data
    assert list(data.periods) == ["current_month", "7d", "30d"]
    assert data.periods[PERIOD_CURRENT_MONTH].effect is None
    assert data.current_price is None
    assert data.cheap is None
    assert data.cheap_ratio is None
    assert data.price_source == "sahkotin"
    assert data.resolution == "hourly"
    assert data.vat is True


async def test_rows_fold_into_month_and_windows(hass, mock_entry, monkeypatch) -> None:
    coordinator = coordinator_for(hass, mock_entry)
    rows = [*hourly_rows(3, 0.10)[:2], PriceRow(T0 + timedelta(hours=2), 0.30, 1.0)]

    await refresh_with(coordinator, monkeypatch, rows)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 3
    assert month.kwh == 3.0
    assert month.simple_average == pytest.approx(0.50 / 3)
    assert month.weighted_average == pytest.approx(0.50 / 3)
    assert month.effect == pytest.approx(0)
    assert month.start == T0
    assert month.end == T0 + timedelta(hours=2)
    assert (
        coordinator.data.periods["7d"].intervals
        == coordinator.data.periods["30d"].intervals
        == 3
    )
    assert coordinator.data.current_price == 0.30


async def test_rolling_window_drops_rows_older_than_its_length(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = coordinator_for(hass, mock_entry)

    await refresh_with(coordinator, monkeypatch, hourly_rows(8 * 24, 0.10))

    periods = coordinator.data.periods
    assert periods[PERIOD_CURRENT_MONTH].intervals == 192
    assert periods["7d"].intervals == 168
    assert periods["7d"].start == T0 + timedelta(days=1)
    assert periods["30d"].intervals == 192
    assert periods["30d"].start == T0


async def test_month_rollover_starts_a_fresh_month(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = coordinator_for(hass, mock_entry)
    september_end = datetime(2026, 9, 30, 20, tzinfo=UTC)  # 23:00 Helsinki
    rows = [
        PriceRow(september_end, 0.10, 1.0),
        PriceRow(september_end + timedelta(hours=1), 0.30, 2.0),
    ]

    await refresh_with(coordinator, monkeypatch, rows)

    month = coordinator.data.periods[PERIOD_CURRENT_MONTH]
    assert month.intervals == 1
    assert month.kwh == 2.0
    assert month.start == rows[1].timestamp
    assert month.weighted_average == pytest.approx(0.30)
    assert coordinator.data.periods["7d"].intervals == 2
    assert coordinator.data.periods["7d"].weighted_average == pytest.approx(0.70 / 3)


async def test_tracking_period_drives_the_cheap_sensors(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = coordinator_for(hass, mock_entry, **{CONF_TRACKING_PERIOD: "7d"})
    # binary-exact prices so the 7-day average is exactly 0.25
    rows = [*hourly_rows(24, 0.5), *hourly_rows(7 * 24, 0.25, T0 + timedelta(days=1))]

    await refresh_with(coordinator, monkeypatch, rows)

    data = coordinator.data
    assert data.tracking_period == "7d"
    assert data.periods[PERIOD_CURRENT_MONTH].weighted_average == 0.28125
    assert data.periods["7d"].weighted_average == 0.25
    # 0.25 is below the month's average but not below the 7-day average
    assert data.cheap is False
    assert data.cheap_ratio == 0.0


async def test_settings_come_from_the_entry(hass, mock_entry, monkeypatch) -> None:
    hass.states.async_set("sensor.spot", "0.05")
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        data={CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR, CONF_SPOT_ENTITY_ID: "sensor.spot"},
        options={**MOCK_OPTIONS, CONF_VAT: False, CONF_RESOLUTION: "15min"},
    )
    coordinator = KulutusvaikutusCoordinator(hass, mock_entry)
    assert coordinator.update_interval == timedelta(minutes=15)

    await coordinator.async_refresh()

    assert coordinator.data.price_source == "sensor.spot"
    assert coordinator.data.vat is False
    assert coordinator.data.resolution == "15min"


async def test_current_month_only(hass, mock_entry, monkeypatch) -> None:
    coordinator = coordinator_for(hass, mock_entry, **{CONF_ADDITIONAL_PERIODS: []})

    await refresh_with(coordinator, monkeypatch, hourly_rows(3, 0.10))

    assert list(coordinator.data.periods) == [PERIOD_CURRENT_MONTH]
    assert coordinator.data.periods[PERIOD_CURRENT_MONTH].intervals == 3


async def test_a_failing_sample_makes_the_entities_unavailable(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = coordinator_for(hass, mock_entry)

    async def sample() -> PriceRow | None:
        raise RuntimeError("price source down")

    monkeypatch.setattr(coordinator, "_async_sample", sample)
    await coordinator.async_refresh()

    assert coordinator.last_update_success is False


async def test_history_is_trimmed_once_every_window_evicted(
    hass, mock_entry, monkeypatch
) -> None:
    coordinator = coordinator_for(
        hass, mock_entry, **{CONF_ADDITIONAL_PERIODS: ["7d", "14d"]}
    )

    await refresh_with(coordinator, monkeypatch, hourly_rows(15 * 24, 0.10))

    periods = coordinator.data.periods
    assert periods["7d"].intervals == 168
    assert periods["14d"].intervals == 336
    assert periods["14d"].start == T0 + timedelta(days=1)
    assert len(coordinator._history) == 15 * 24 - 24

"""Shared test helpers: loaders for the real-data fixtures in tests/fixtures/."""

import csv
from datetime import datetime
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kulutusvaikutus.const import (
    CONF_ADDITIONAL_PERIODS,
    CONF_CONSUMPTION_ENTITY_ID,
    CONF_EFFECTIVE_PRICE,
    CONF_PRICE_UNIT,
    CONF_RESOLUTION,
    CONF_SPOT_SOURCE,
    CONF_TRACKING_PERIOD,
    CONF_UPDATE_TRIGGER,
    CONF_VAT,
    DOMAIN,
    SPOT_SOURCE_SAHKOTIN,
)

FIXTURES = Path(__file__).parent / "fixtures"

MOCK_OPTIONS = {
    CONF_RESOLUTION: "hourly",
    CONF_PRICE_UNIT: "eur",
    CONF_VAT: True,
    CONF_ADDITIONAL_PERIODS: ["7d", "30d"],
    CONF_TRACKING_PERIOD: "current_month",
    CONF_UPDATE_TRIGGER: "10wh",
    CONF_EFFECTIVE_PRICE: False,
}


def load_consumption(path: Path) -> dict[datetime, float]:
    """Hourly kWh from a Datahub metering export: "Start Time" (UTC) and "Quantity" (decimal comma)."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        return {
            datetime.fromisoformat(row["Start Time"]): float(
                row["Quantity"].replace(",", ".")
            )
            for row in csv.DictReader(file, delimiter=";")
        }


def load_prices(path: Path) -> dict[datetime, float]:
    """Hourly EUR/kWh from a "timestamp,price" CSV with ISO-8601 timestamps (any offset)."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        return {
            datetime.fromisoformat(row["timestamp"]): float(row["price"])
            for row in csv.DictReader(file)
        }


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let the test Home Assistant load custom_components/ from the repo."""
    return


@pytest.fixture
def mock_entry() -> MockConfigEntry:
    """A configured entry; the consumption sensor it names exists in the state machine."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Kulutusvaikutus",
        data={
            CONF_SPOT_SOURCE: SPOT_SOURCE_SAHKOTIN,
            CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
        },
        options=MOCK_OPTIONS,
        version=2,
    )

"""Shared test helpers: loaders for the real-data fixtures in tests/fixtures/."""

import csv
from datetime import datetime
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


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

"""Constants for the Kulutusvaikutus integration."""

from enum import StrEnum

DOMAIN = "kulutusvaikutus"

# Billing months, DST and interval boundaries are all defined in Helsinki time.
TIME_ZONE = "Europe/Helsinki"

PERIOD_CURRENT_MONTH = "current_month"
# Rolling windows a user may add on top of the always-present current month.
PERIOD_DAYS = (7, 14, 30, 60)


class Resolution(StrEnum):
    """Spot price / interval resolution."""

    HOURLY = "hourly"
    QUARTER_HOUR = "15min"

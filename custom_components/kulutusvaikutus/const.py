"""Constants for the Kulutusvaikutus integration."""

from enum import StrEnum

DOMAIN = "kulutusvaikutus"

# Billing months, DST and interval boundaries are all defined in Helsinki time.
TIME_ZONE = "Europe/Helsinki"

# Billing periods: the current calendar month always, plus rolling windows the user adds.
PERIOD_CURRENT_MONTH = "current_month"
# The month before the current one, kept as an archive (ARCHITECTURE.md §9).
PERIOD_PREVIOUS_MONTH = "previous_month"
PERIOD_DAYS = {"7d": 7, "14d": 14, "30d": 30, "60d": 60}
ALL_PERIOD_IDS = (PERIOD_CURRENT_MONTH, *PERIOD_DAYS)
DEFAULT_ADDITIONAL_PERIODS = ["30d"]
DEFAULT_TRACKING_PERIOD = PERIOD_CURRENT_MONTH


class Resolution(StrEnum):
    """Spot price / interval resolution."""

    HOURLY = "hourly"
    QUARTER_HOUR = "15min"


DEFAULT_RESOLUTION = Resolution.HOURLY
DEFAULT_VAT = True
# Select options are strings in HA, so the interval is stored as "15", not 15.
UPDATE_INTERVALS = ("1", "5", "15", "30", "60")
DEFAULT_UPDATE_INTERVAL = "15"

# Spot price source
SPOT_SOURCE_SAHKOTIN = "sahkotin"
SPOT_SOURCE_SENSOR = "sensor"
DEFAULT_SPOT_SOURCE = SPOT_SOURCE_SAHKOTIN

# Config entry keys: `data` holds the source and entities chosen when the entry is added,
# `options` holds everything the options flow may change.
CONF_SPOT_SOURCE = "spot_source"
CONF_SPOT_ENTITY_ID = "spot_entity_id"
CONF_CONSUMPTION_ENTITY_ID = "consumption_entity_id"
CONF_RESOLUTION = "resolution"
CONF_VAT = "vat"
CONF_ADDITIONAL_PERIODS = "additional_periods"
CONF_TRACKING_PERIOD = "tracking_period"
CONF_UPDATE_INTERVAL = "update_interval"

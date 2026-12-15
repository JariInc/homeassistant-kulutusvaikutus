"""Constants for the Kulutusvaikutus integration."""

from enum import StrEnum
from zoneinfo import ZoneInfo

DOMAIN = "kulutusvaikutus"

# Billing months, DST and interval boundaries are all defined in Helsinki time.
TIME_ZONE = "Europe/Helsinki"
# Built once here: ZoneInfo() reads the tz database from disk, which must never run
# inside a function on the event loop.
HELSINKI = ZoneInfo(TIME_ZONE)

# Billing periods: the current calendar month and today always, plus rolling windows the user adds.
PERIOD_CURRENT_MONTH = "current_month"
PERIOD_CURRENT_DAY = "current_day"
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

# How the price sensors display their values; the math and the Store stay in €/kWh.
CONF_PRICE_UNIT = "price_unit"
PRICE_UNIT_EUR = "eur"
PRICE_UNIT_CENT = "cent"
PRICE_UNITS = (PRICE_UNIT_EUR, PRICE_UNIT_CENT)
DEFAULT_PRICE_UNIT = PRICE_UNIT_EUR

# Besides the price-period boundary, what refreshes the sensors: any meter change
# (realtime), a change of at least the given kWh, or nothing at all (price_period).
# The values double as translation keys, so they are lower case.
CONF_UPDATE_TRIGGER = "update_trigger"
TRIGGER_REALTIME = "realtime"
TRIGGER_PRICE_PERIOD = "price_period"
TRIGGER_KWH: dict[str, float | None] = {
    TRIGGER_REALTIME: 0.0,
    "1wh": 0.001,
    "10wh": 0.01,
    "100wh": 0.1,
    "1kwh": 1.0,
    TRIGGER_PRICE_PERIOD: None,
}
UPDATE_TRIGGERS = tuple(TRIGGER_KWH)
DEFAULT_UPDATE_TRIGGER = "10wh"
# Entries stored a poll interval before the trigger existed; async_migrate_entry maps them to this.
LEGACY_CONF_UPDATE_INTERVAL = "update_interval"
LEGACY_INTERVAL_TRIGGER = "1kwh"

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

# Effective price = the contract's base price + kulutusvaikutus, opt-in. The base price is
# entered in c/kWh, as the contract states it, and only divided by 100 for the €/kWh math.
CONF_EFFECTIVE_PRICE = "effective_price"
CONF_BASE_PRICE = "base_price"
DEFAULT_EFFECTIVE_PRICE = False

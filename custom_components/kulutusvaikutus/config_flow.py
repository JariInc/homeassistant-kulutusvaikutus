"""Config flow and options flow.

One form for the source, the entities and the settings; the options flow
edits everything but the source and entities.
"""

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
import probatio

from .const import (
    ALL_PERIOD_IDS,
    CONF_ADDITIONAL_PERIODS,
    CONF_BASE_PRICE,
    CONF_CONSUMPTION_ENTITY_ID,
    CONF_EFFECTIVE_PRICE,
    CONF_PRICE_UNIT,
    CONF_RESOLUTION,
    CONF_SPOT_ENTITY_ID,
    CONF_SPOT_SOURCE,
    CONF_TRACKING_PERIOD,
    CONF_UPDATE_TRIGGER,
    CONF_VAT,
    DEFAULT_ADDITIONAL_PERIODS,
    DEFAULT_EFFECTIVE_PRICE,
    DEFAULT_PRICE_UNIT,
    DEFAULT_RESOLUTION,
    DEFAULT_SPOT_SOURCE,
    DEFAULT_TRACKING_PERIOD,
    DEFAULT_UPDATE_TRIGGER,
    DEFAULT_VAT,
    DOMAIN,
    PERIOD_CURRENT_MONTH,
    PRICE_UNITS,
    SPOT_SOURCE_SAHKOTIN,
    SPOT_SOURCE_SENSOR,
    UPDATE_TRIGGERS,
)
from .coordinator import KulutusvaikutusConfigEntry, energy_scale
from .prices import numeric_state

_DATA_KEYS = (CONF_SPOT_SOURCE, CONF_SPOT_ENTITY_ID, CONF_CONSUMPTION_ENTITY_ID)
_OPTION_KEYS = (
    CONF_RESOLUTION,
    CONF_PRICE_UNIT,
    CONF_VAT,
    CONF_ADDITIONAL_PERIODS,
    CONF_TRACKING_PERIOD,
    CONF_UPDATE_TRIGGER,
    CONF_EFFECTIVE_PRICE,
    CONF_BASE_PRICE,
)


def _select(
    options: list[str], key: str, **config: Any
) -> selector.Selector[selector.SelectSelectorConfig]:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[{"value": option, "label": option} for option in options],
            translation_key=key,
            **config,
        )
    )


def _entity_error(hass: HomeAssistant, entity_id: Any) -> str | None:
    state = hass.states.get(entity_id)
    if state is None:
        return "entity_not_found"
    if numeric_state(state) is None:
        return "entity_not_numeric"
    return None


def _settings_error(user_input: Mapping[str, Any]) -> dict[str, str]:
    """Require the base price of the effective price and a configured tracking period."""
    if user_input.get(CONF_EFFECTIVE_PRICE) and user_input.get(CONF_BASE_PRICE) is None:
        return {CONF_BASE_PRICE: "base_price_required"}
    tracking = user_input[CONF_TRACKING_PERIOD]
    if (
        tracking != PERIOD_CURRENT_MONTH
        and tracking not in user_input[CONF_ADDITIONAL_PERIODS]
    ):
        return {CONF_TRACKING_PERIOD: "tracking_not_additional"}
    return {}


def _source_schema(defaults: Mapping[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(
                CONF_SPOT_SOURCE,
                default=defaults.get(CONF_SPOT_SOURCE, DEFAULT_SPOT_SOURCE),
            ): _select([SPOT_SOURCE_SAHKOTIN, SPOT_SOURCE_SENSOR], CONF_SPOT_SOURCE),
            probatio.Optional(
                CONF_SPOT_ENTITY_ID,
                description=(
                    {"suggested_value": defaults.get(CONF_SPOT_ENTITY_ID)}
                    if defaults
                    else None
                ),
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    filter=selector.EntityWithDeviceFilterSelectorConfig(
                        domain="sensor"
                    )
                )
            ),
            probatio.Required(
                CONF_CONSUMPTION_ENTITY_ID,
                description=(
                    {"suggested_value": defaults.get(CONF_CONSUMPTION_ENTITY_ID)}
                    if defaults
                    else None
                ),
            ): selector.EntitySelector(
                selector.EntitySelectorConfig(
                    filter=selector.EntityWithDeviceFilterSelectorConfig(
                        domain="sensor"
                    )
                )
            ),
        }
    )


def _merged_schema(defaults: Mapping[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {**_source_schema(defaults).schema, **_settings_schema(defaults).schema}
    )


def _settings_schema(defaults: Mapping[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(
                CONF_RESOLUTION,
                default=defaults.get(CONF_RESOLUTION, DEFAULT_RESOLUTION),
            ): _select(["hourly", "15min"], CONF_RESOLUTION),
            probatio.Required(
                CONF_PRICE_UNIT,
                default=defaults.get(CONF_PRICE_UNIT, DEFAULT_PRICE_UNIT),
            ): _select(list(PRICE_UNITS), CONF_PRICE_UNIT),
            probatio.Required(
                CONF_VAT, default=defaults.get(CONF_VAT, DEFAULT_VAT)
            ): selector.BooleanSelector(),
            probatio.Required(
                CONF_ADDITIONAL_PERIODS,
                default=defaults.get(
                    CONF_ADDITIONAL_PERIODS, DEFAULT_ADDITIONAL_PERIODS
                ),
            ): _select(
                list(ALL_PERIOD_IDS[1:]), CONF_ADDITIONAL_PERIODS, multiple=True
            ),
            probatio.Required(
                CONF_TRACKING_PERIOD,
                default=defaults.get(CONF_TRACKING_PERIOD, DEFAULT_TRACKING_PERIOD),
            ): _select(
                list(ALL_PERIOD_IDS),
                CONF_TRACKING_PERIOD,
                # Five options would render as radio buttons by default.
                mode=selector.SelectSelectorMode.DROPDOWN,
            ),
            probatio.Required(
                CONF_UPDATE_TRIGGER,
                default=defaults.get(CONF_UPDATE_TRIGGER, DEFAULT_UPDATE_TRIGGER),
            ): _select(list(UPDATE_TRIGGERS), CONF_UPDATE_TRIGGER),
            probatio.Required(
                CONF_EFFECTIVE_PRICE,
                default=defaults.get(CONF_EFFECTIVE_PRICE, DEFAULT_EFFECTIVE_PRICE),
            ): selector.BooleanSelector(),
            probatio.Optional(
                CONF_BASE_PRICE,
                description=(
                    {"suggested_value": defaults[CONF_BASE_PRICE]}
                    if defaults.get(CONF_BASE_PRICE) is not None
                    else None
                ),
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(
                    min=0,
                    max=100,
                    step=0.01,
                    unit_of_measurement="c/kWh",
                    mode=selector.NumberSelectorMode.BOX,
                )
            ),
        }
    )


class KulutusvaikutusConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the Kulutusvaikutus config flow."""

    VERSION = 2  # 2: update_interval replaced by update_trigger (issue #7)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the single setup form."""
        errors: dict[str, str] = {}
        if user_input is not None:
            sensor_source = user_input[CONF_SPOT_SOURCE] == SPOT_SOURCE_SENSOR
            if sensor_source and not user_input.get(CONF_SPOT_ENTITY_ID):
                errors[CONF_SPOT_ENTITY_ID] = "spot_entity_required"
            else:
                errors = {}
                for key in (CONF_SPOT_ENTITY_ID, CONF_CONSUMPTION_ENTITY_ID):
                    if key == CONF_SPOT_ENTITY_ID and not sensor_source:
                        # The field is unused with sahkotin.fi; a stale suggested value must not block.
                        continue
                    entity_id = user_input[key]
                    if (error := _entity_error(self.hass, entity_id)) is not None:
                        errors[key] = error
                    elif key == CONF_CONSUMPTION_ENTITY_ID and (
                        energy_scale(self.hass, entity_id) is None
                    ):
                        errors[key] = "consumption_not_energy"
            if not errors:
                errors = _settings_error(user_input)
            if not errors:
                return self.async_create_entry(
                    title="Kulutusvaikutus",
                    data={
                        key: user_input[key]
                        for key in _DATA_KEYS
                        if key in user_input
                        and (key != CONF_SPOT_ENTITY_ID or sensor_source)
                    },
                    options={
                        key: user_input[key]
                        for key in _OPTION_KEYS
                        if key in user_input
                    },
                )
        return self.async_show_form(
            step_id="user",
            data_schema=_merged_schema(user_input or {}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: KulutusvaikutusConfigEntry) -> OptionsFlow:
        """Create the options flow."""
        return KulutusvaikutusOptionsFlow(config_entry)


class KulutusvaikutusOptionsFlow(OptionsFlow):
    """Edit resolution, VAT basis, periods and update trigger."""

    def __init__(self, config_entry: KulutusvaikutusConfigEntry) -> None:
        """Keep the entry to read the current options from."""
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the options form."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _settings_error(user_input)
            if not errors:
                return self.async_create_entry(title="", data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=_settings_schema(
                user_input if user_input is not None else self._entry.options
            ),
            errors=errors,
        )

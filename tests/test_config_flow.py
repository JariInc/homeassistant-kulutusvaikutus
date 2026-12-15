"""Config flow and options flow, no network."""

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import selector as selector_module
import pytest

from custom_components.kulutusvaikutus.config_flow import _settings_schema
from custom_components.kulutusvaikutus.const import (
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
    DOMAIN,
    PERIOD_CURRENT_MONTH,
    SPOT_SOURCE_SAHKOTIN,
    SPOT_SOURCE_SENSOR,
    UPDATE_TRIGGERS,
)
from tests.conftest import MOCK_OPTIONS

ENERGY = {"unit_of_measurement": "kWh", "device_class": "energy"}

USER_INPUT = {
    CONF_SPOT_SOURCE: SPOT_SOURCE_SAHKOTIN,
    CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
    **MOCK_OPTIONS,
}


async def test_form_creates_entry(hass) -> None:
    hass.states.async_set("sensor.meter", "1234.5", ENERGY)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Kulutusvaikutus"
    assert result["data"] == {
        CONF_SPOT_SOURCE: SPOT_SOURCE_SAHKOTIN,
        CONF_CONSUMPTION_ENTITY_ID: "sensor.meter",
    }
    assert result["options"] == MOCK_OPTIONS
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.data[CONF_CONSUMPTION_ENTITY_ID] == "sensor.meter"


async def test_sensor_source_needs_a_spot_sensor(hass) -> None:
    hass.states.async_set("sensor.meter", "1234.5", ENERGY)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_SPOT_ENTITY_ID: "spot_entity_required"}


async def test_sensor_source_with_spot_sensor(hass) -> None:
    hass.states.async_set("sensor.meter", "1234.5", ENERGY)
    hass.states.async_set("sensor.spot", "0.05")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            **USER_INPUT,
            CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR,
            CONF_SPOT_ENTITY_ID: "sensor.spot",
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SPOT_ENTITY_ID] == "sensor.spot"


async def test_a_sahkotin_entry_ignores_a_stale_spot_sensor(hass) -> None:
    """The spot sensor field is unused with sahkotin.fi, so a stale value neither blocks nor is stored."""
    hass.states.async_set("sensor.meter", "1234.5", ENERGY)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_SPOT_ENTITY_ID: "sensor.gone"}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_SPOT_ENTITY_ID not in result["data"]


async def test_entities_must_exist_and_be_numeric(hass) -> None:
    hass.states.async_set("sensor.meter", "unknown", ENERGY)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["errors"] == {CONF_CONSUMPTION_ENTITY_ID: "entity_not_numeric"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_CONSUMPTION_ENTITY_ID: "sensor.missing"}
    )
    assert result["errors"] == {CONF_CONSUMPTION_ENTITY_ID: "entity_not_found"}


@pytest.mark.parametrize("spot_state", ["nan", "inf"])
async def test_spot_sensor_must_be_a_finite_number(hass, spot_state) -> None:
    hass.states.async_set("sensor.meter", "1234.5", ENERGY)
    hass.states.async_set("sensor.spot", spot_state)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            **USER_INPUT,
            CONF_SPOT_SOURCE: SPOT_SOURCE_SENSOR,
            CONF_SPOT_ENTITY_ID: "sensor.spot",
        },
    )
    assert result["errors"] == {CONF_SPOT_ENTITY_ID: "entity_not_numeric"}


async def test_tracking_period_must_be_a_configured_period(hass) -> None:
    hass.states.async_set("sensor.meter", "1", ENERGY)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_TRACKING_PERIOD: "60d"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_TRACKING_PERIOD: "tracking_not_additional"}


async def test_options_flow_updates_settings(hass, mock_entry) -> None:
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(mock_entry, options=MOCK_OPTIONS)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    new_options = {
        **MOCK_OPTIONS,
        CONF_VAT: False,
        CONF_RESOLUTION: "15min",
        CONF_UPDATE_TRIGGER: "1kwh",
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], new_options
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert dict(mock_entry.options) == new_options


async def test_options_flow_rejects_unconfigured_tracking_period(
    hass, mock_entry
) -> None:
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**MOCK_OPTIONS, CONF_ADDITIONAL_PERIODS: [], CONF_TRACKING_PERIOD: "7d"},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_TRACKING_PERIOD: "tracking_not_additional"}
    assert mock_entry.options[CONF_TRACKING_PERIOD] == PERIOD_CURRENT_MONTH


async def test_consumption_sensor_must_be_an_energy_sensor(hass) -> None:
    """A numeric sensor of another kind is refused in the flow, not by a setup retry loop."""
    hass.states.async_set("sensor.meter", "1", {"unit_of_measurement": "apples"})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_CONSUMPTION_ENTITY_ID: "consumption_not_energy"}


async def test_an_energy_sensor_in_another_unit_is_refused(hass) -> None:
    """An energy sensor in GJ is not kWh: its readings would be off by a factor of 278."""
    hass.states.async_set(
        "sensor.meter", "1", {"unit_of_measurement": "GJ", "device_class": "energy"}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_CONSUMPTION_ENTITY_ID: "consumption_not_energy"}


async def test_a_watt_hour_meter_is_accepted(hass) -> None:
    hass.states.async_set(
        "sensor.meter", "1000", {"unit_of_measurement": "Wh", "device_class": "energy"}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("trigger", UPDATE_TRIGGERS)
async def test_every_update_trigger_is_accepted(hass, trigger) -> None:
    """The trigger replaces the old poll interval; none of its values is refused."""
    hass.states.async_set("sensor.meter", "1", ENERGY)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_UPDATE_TRIGGER: trigger}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_UPDATE_TRIGGER] == trigger


async def test_the_tracking_period_is_a_dropdown() -> None:
    """Five options render as radio buttons by default; the tracking period asks for a dropdown."""
    schema = _settings_schema({})
    selectors = {
        config["translation_key"]: selector
        for selector, config in (
            (value, value.config)
            for value in schema.schema.values()
            if isinstance(value, selector_module.SelectSelector)
        )
        if "translation_key" in config
    }

    assert selectors[CONF_TRACKING_PERIOD].config["mode"] == "dropdown"
    assert selectors[CONF_RESOLUTION].config.get("mode") is None


async def test_the_price_unit_is_an_option(hass, mock_entry) -> None:
    """The unit follows the options like the other display settings, in both flows."""
    hass.states.async_set("sensor.meter", "1", ENERGY)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_PRICE_UNIT: "cent"}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_PRICE_UNIT] == "cent"

    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**MOCK_OPTIONS, CONF_PRICE_UNIT: "cent"}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options[CONF_PRICE_UNIT] == "cent"


async def test_effective_price_needs_a_base_price(hass) -> None:
    hass.states.async_set("sensor.meter", "1", ENERGY)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_EFFECTIVE_PRICE: True}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_BASE_PRICE: "base_price_required"}


async def test_effective_price_accepts_a_two_decimal_base_price(hass) -> None:
    hass.states.async_set("sensor.meter", "1", ENERGY)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**USER_INPUT, CONF_EFFECTIVE_PRICE: True, CONF_BASE_PRICE: 7.99},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_BASE_PRICE] == 7.99


async def test_the_base_price_is_editable_in_the_options_flow(hass, mock_entry) -> None:
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**MOCK_OPTIONS, CONF_EFFECTIVE_PRICE: True, CONF_BASE_PRICE: 7.99},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options[CONF_BASE_PRICE] == 7.99

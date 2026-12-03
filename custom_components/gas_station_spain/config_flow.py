"""Gas Station Spain Config"""

from __future__ import annotations
import logging
from typing import Any, Self, override
import gas_station_spain_api as gss
import voluptuous as vol
from gas_station_spain_api import GasStationServerUnavailableException
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    TextSelector,
    SelectSelector,
    SelectSelectorConfig,
    SelectOptionDict,
    SelectSelectorMode,
    NumberSelectorConfig,
    NumberSelector,
    NumberSelectorMode,
)
from .const import (
    DOMAIN,
    CONF_FIXED_DISCOUNT,
    CONF_PERCENTAGE_DISCOUNT,
    CONF_SHOW_IN_MAP,
    CONF_STATION,
    CONF_PRODUCT,
    CONF_PROVINCE,
    CONF_MUNICIPALITY,
    CONF_POSTAL_CODE,
    CONF_RADIUS,
    CONF_STATIONS,
)
from .search import InvalidPostalCode, NoStationsForPostalCode, format_address, stations_near_postal_code

_LOGGER = logging.getLogger(__name__)


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Config Flog."""

    VERSION = 2
    province_id: str
    product_id: str
    municipality_id: str
    station_id: str
    show_in_map: bool
    fixed_discount: float
    percentage_discount: float
    postal_code: str | None = None
    radius: float
    station_ids: list[str] | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return OptionFlowHandler(config_entry)

    @override
    def is_matching(self, other_flow: Self) -> bool:
        return False

    async def _handle_api_call(self, api_call, *args, **kwargs):
        """Handle API calls with exception handling."""
        try:
            result = await api_call(*args, **kwargs) if callable(api_call) and not isinstance(api_call, type) else api_call
            return result
        except (GasStationServerUnavailableException, ConnectionError, TimeoutError, OSError):
            return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Search by postal code, or by province and municipality."""
        return self.async_show_menu(step_id="user", menu_options=["postal_code", "province"])

    async def async_step_postal_code(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Postal code and radius: all products of the selected stations."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                nearby = await stations_near_postal_code(user_input[CONF_POSTAL_CODE], float(user_input[CONF_RADIUS]))
            except InvalidPostalCode:
                errors[CONF_POSTAL_CODE] = "invalid_postal_code"
            except NoStationsForPostalCode:
                errors[CONF_POSTAL_CODE] = "unknown_postal_code"
            except (GasStationServerUnavailableException, ConnectionError, TimeoutError, OSError):
                errors["base"] = "server_unavailable"
            else:
                configured = {
                    str(station)
                    for entry in self._async_current_entries(include_ignore=False)
                    for station in [*entry.data.get(CONF_STATIONS, []), entry.data.get(CONF_STATION)]
                    if station is not None
                }
                self._nearby = [n for n in nearby if str(n.station.id) not in configured]
                if not self._nearby:
                    errors["base"] = "no_stations"
                else:
                    self.postal_code = user_input[CONF_POSTAL_CODE].strip()
                    self.radius = float(user_input[CONF_RADIUS])
                    return await self.async_step_stations()
        schema = vol.Schema(
            {
                vol.Required(CONF_POSTAL_CODE): TextSelector(),
                vol.Required(CONF_RADIUS, default=5): NumberSelector(
                    NumberSelectorConfig(min=1, max=50, step=1, unit_of_measurement="km", mode=NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(
            step_id="postal_code",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            last_step=False,
        )

    async def async_step_stations(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Select one or more of the stations found, nearest first."""
        if user_input is not None:
            self.station_ids = user_input[CONF_STATIONS]
            return await self.async_step_options()
        options = [
            SelectOptionDict(
                label=f"{n.station.marquee} - {format_address(n.station.address)}, {format_address(n.station.municipality)} ({n.distance:.1f} km)",
                value=str(n.station.id),
            )
            for n in self._nearby
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_STATIONS): SelectSelector(
                    SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST)
                )
            }
        )
        return self.async_show_form(step_id="stations", data_schema=schema, last_step=False)

    async def async_step_province(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Province and product, one product of one station per entry."""
        if user_input is not None:
            self.product_id = user_input[CONF_PRODUCT]
            self.province_id = user_input[CONF_PROVINCE]
            return await self.async_step_municipality()
        provinces = await self._handle_api_call(gss.get_provinces)
        if provinces is None:
            return self.async_abort(reason="server_unavailable")
        options_provinces = list(map(lambda p: SelectOptionDict(label=p.name, value=str(p.id)), provinces))
        products = gss.get_products()
        options_products = list(map(lambda p: SelectOptionDict(label=p.name, value=str(p.id)), products))
        schema = vol.Schema(
            {
                vol.Required(CONF_PRODUCT): SelectSelector(
                    SelectSelectorConfig(
                        options=options_products,
                        multiple=False,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(CONF_PROVINCE): SelectSelector(
                    SelectSelectorConfig(
                        options=options_provinces,
                        multiple=False,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="province", data_schema=schema, last_step=False)

    async def async_step_municipality(self, user_input: dict[str, Any] | None = None):
        """Municipality selection."""
        if user_input is not None:
            self.municipality_id = user_input[CONF_MUNICIPALITY]
            return await self.async_step_station()
        municipalities = await self._handle_api_call(gss.get_municipalities, id_province=self.province_id)
        if municipalities is None:
            return self.async_abort(reason="server_unavailable")
        options = list(map(lambda m: SelectOptionDict(label=m.name, value=str(m.id)), municipalities))
        schema = vol.Schema(
            {
                vol.Required(CONF_MUNICIPALITY): SelectSelector(
                    SelectSelectorConfig(
                        options=options,
                        multiple=False,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(step_id="municipality", data_schema=schema)

    async def async_step_station(self, user_input: dict[str, Any] | None = None):
        """Gas Station selection."""
        if user_input is not None:
            self.station_id = user_input[CONF_STATION]
            return await self.async_step_options()
        stations = await self._handle_api_call(
            gss.get_gas_stations,
            municipality_id=int(self.municipality_id),
            product_id=int(self.product_id),
            province_id=int(self.province_id),
        )
        if stations is None:
            return self.async_abort(reason="server_unavailable")
        options = list(
            map(
                lambda s: SelectOptionDict(label=f"{s.marquee} - {s.address}", value=str(s.id)),
                stations,
            )
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_STATION): SelectSelector(
                    SelectSelectorConfig(
                        options=options,
                        multiple=False,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(step_id="station", data_schema=schema)

    async def async_step_options(self, user_input: dict[str, Any] | None = None):
        """Reconfigure Conflig Flow."""
        if user_input is not None:
            self.show_in_map = user_input[CONF_SHOW_IN_MAP]
            self.fixed_discount = user_input[CONF_FIXED_DISCOUNT]
            self.percentage_discount = user_input[CONF_PERCENTAGE_DISCOUNT]
            if self.station_ids is not None:
                return self.async_create_entry(
                    title=f"{self.postal_code} ({len(self.station_ids)})",
                    data={
                        CONF_POSTAL_CODE: self.postal_code,
                        CONF_RADIUS: self.radius,
                        CONF_STATIONS: self.station_ids,
                        CONF_FIXED_DISCOUNT: self.fixed_discount,
                        CONF_PERCENTAGE_DISCOUNT: self.percentage_discount,
                        CONF_SHOW_IN_MAP: self.show_in_map,
                    },
                )
            station = await self._handle_api_call(gss.get_gas_station, self.station_id)
            if station is None:
                return self.async_abort(reason="server_unavailable")
            product = next(filter(lambda x: x.id == int(self.product_id), gss.get_products()))
            unique = f"{self.product_id}-{station.id}"
            name = f"{product.name}, {station.marquee} ({station.address})"
            await self.async_set_unique_id(unique)
            return self.async_create_entry(
                title=name,
                data={
                    CONF_PRODUCT: self.product_id,
                    CONF_MUNICIPALITY: self.municipality_id,
                    CONF_STATION: self.station_id,
                    CONF_FIXED_DISCOUNT: self.fixed_discount,
                    CONF_PERCENTAGE_DISCOUNT: self.percentage_discount,
                    CONF_SHOW_IN_MAP: self.show_in_map,
                },
            )
        schema = vol.Schema(
            {
                vol.Required(CONF_FIXED_DISCOUNT, default=0): NumberSelector(
                    config=NumberSelectorConfig(
                        min=0,
                        max=1,
                        step=0.01,
                        unit_of_measurement="€",
                        mode=NumberSelectorMode.SLIDER,
                    ),
                ),
                vol.Required(CONF_PERCENTAGE_DISCOUNT, default=0): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=100,
                        step=0.01,
                        unit_of_measurement="%",
                        mode=NumberSelectorMode.SLIDER,
                    )
                ),
                vol.Optional(CONF_SHOW_IN_MAP, default=False): cv.boolean,
            }
        )
        return self.async_show_form(step_id="options", data_schema=schema)


class OptionFlowHandler(config_entries.OptionsFlow):
    """Option Config."""

    def __init__(self, config_entry):
        self.entry = config_entry

    async def async_step_init(self, user_input=None):
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="Gasolineras de España", data=user_input)
        # Fill options with entry data
        fixed = self.entry.options.get(CONF_FIXED_DISCOUNT, self.entry.data[CONF_FIXED_DISCOUNT])
        percentage = self.entry.options.get(CONF_PERCENTAGE_DISCOUNT, self.entry.data[CONF_PERCENTAGE_DISCOUNT])
        show_in_map = self.entry.options.get(CONF_SHOW_IN_MAP, self.entry.data[CONF_SHOW_IN_MAP])
        schema = vol.Schema(
            {
                vol.Required(CONF_FIXED_DISCOUNT, default=float(fixed)): NumberSelector(
                    config=NumberSelectorConfig(
                        min=0,
                        max=1,
                        step=0.01,
                        unit_of_measurement="€",
                        mode=NumberSelectorMode.SLIDER,
                    ),
                ),
                vol.Required(CONF_PERCENTAGE_DISCOUNT, default=float(percentage)): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=100,
                        step=0.01,
                        unit_of_measurement="%",
                        mode=NumberSelectorMode.SLIDER,
                    )
                ),
                vol.Optional(CONF_SHOW_IN_MAP, default=show_in_map): cv.boolean,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)

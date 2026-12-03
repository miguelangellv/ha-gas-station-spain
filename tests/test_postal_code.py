"""Search by postal code: flow, search and sensors."""

# pylint: disable=redefined-outer-name

from dataclasses import replace
from unittest.mock import AsyncMock, patch

from custom_components.gas_station_spain import search
from custom_components.gas_station_spain.const import (
    CONF_FIXED_DISCOUNT,
    CONF_PERCENTAGE_DISCOUNT,
    CONF_POSTAL_CODE,
    CONF_RADIUS,
    CONF_SHOW_IN_MAP,
    CONF_STATION,
    CONF_STATIONS,
    DOMAIN,
)
from custom_components.gas_station_spain.sensor import StationProductSensor
from gas_station_spain_api.exceptions import GasStationServerUnavailableException
from gas_station_spain_api.gas_station import GasStation
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

BASE = GasStation(
    id=1,
    marquee="Repsol",
    address="CALLE A 1",
    province="BALEARS (ILLES)",
    latitude=39.570,
    longitude=2.650,
    municipality="Palma",
    postal_code="07001",
)
# 07001 is only station 1: 2 is ~0.3 km away, 3 ~1.7 km, 4 ~25 km
STATIONS = [
    BASE,
    replace(BASE, id=2, latitude=39.572, longitude=2.652, address="Calle B 2", postal_code="07003"),
    replace(BASE, id=3, latitude=39.585, longitude=2.650, postal_code="07002", marquee="Cepsa"),
    replace(BASE, id=4, latitude=39.80, longitude=2.70, postal_code="07100", municipality="Sóller"),
]


@pytest.fixture(autouse=True)
def postal_code_table():
    """A small GeoNames table instead of the bundled one."""
    with patch.object(search, "_postal_codes", {"07009": (39.575, 2.652), "28001": (40.42, -3.70)}):
        yield


@pytest.fixture
def mock_stations():
    """All stations of the province."""
    with patch("custom_components.gas_station_spain.search.gss.get_gas_stations", AsyncMock(return_value=list(STATIONS))) as mock:
        yield mock


# --- search ---------------------------------------------------------------


@pytest.mark.parametrize("code", ["0700", "07A01", "53001", "00123", ""])
def test_invalid_postal_codes(code):
    with pytest.raises(search.InvalidPostalCode):
        search.province_of(code)


async def test_nearest_first_within_radius(mock_stations):
    nearby = await search.stations_near_postal_code("07001", 5)
    assert [n.station.id for n in nearby] == [1, 2, 3]
    assert nearby[0].distance < 0.2
    # Balearic Islands have no land neighbours: one request
    mock_stations.assert_awaited_once_with(province_id=7)


async def test_postal_code_location_from_geonames(mock_stations):
    # 07009 has no station; its GeoNames location is between 1/2 and 3
    nearby = await search.stations_near_postal_code("07009", 2)
    assert {n.station.id for n in nearby} == {1, 2, 3}


async def test_unknown_postal_code(mock_stations):
    with pytest.raises(search.NoStationsForPostalCode):
        await search.stations_near_postal_code("07800", 5)


async def test_bundled_table_has_the_postal_codes():
    codes = search._load_postal_codes()  # pylint: disable=protected-access
    assert len(codes) > 10000
    assert codes["17173"] == pytest.approx((42.0858, 2.5411))
    assert codes["07001"] == pytest.approx((39.5694, 2.6502))


async def test_neighbours_are_searched_and_failures_left_out():
    madrid = replace(BASE, id=10, postal_code="28001", latitude=40.42, longitude=-3.70)
    toledo = replace(BASE, id=11, postal_code="45001", latitude=40.30, longitude=-3.75)

    async def by_province(province_id):
        if province_id == 28:
            return [madrid]
        if province_id == 45:
            return [toledo]
        raise GasStationServerUnavailableException(503)

    with patch("custom_components.gas_station_spain.search.gss.get_gas_stations", AsyncMock(side_effect=by_province)) as mock:
        nearby = await search.stations_near_postal_code("28001", 50)
    assert [n.station.id for n in nearby] == [10, 11]
    assert {c.kwargs["province_id"] for c in mock.await_args_list} == {28, 5, 16, 19, 40, 45}


async def test_own_province_unavailable_raises():
    with (
        patch(
            "custom_components.gas_station_spain.search.gss.get_gas_stations",
            AsyncMock(side_effect=GasStationServerUnavailableException(503)),
        ),
        pytest.raises(GasStationServerUnavailableException),
    ):
        await search.stations_near_postal_code("07001", 5)


# --- config flow ----------------------------------------------------------


async def _postal_code_form(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] == FlowResultType.MENU
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "postal_code"})


async def test_full_postal_code_flow(hass: HomeAssistant, mock_stations, mock_setup_entry):
    result = await _postal_code_form(hass)
    assert result["step_id"] == "postal_code"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTAL_CODE: " 07001 ", CONF_RADIUS: 5})
    assert result["step_id"] == "stations"
    options = result["data_schema"].schema[CONF_STATIONS].config["options"]
    assert [o["value"] for o in options] == ["1", "2", "3"]
    assert options[2]["label"].startswith("Cepsa - Calle A 1, Palma (1.")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_STATIONS: ["1", "3"]})
    assert result["step_id"] == "options"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_FIXED_DISCOUNT: 0.05, CONF_PERCENTAGE_DISCOUNT: 0, CONF_SHOW_IN_MAP: True}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "07001 (2)"
    assert result["data"] == {
        CONF_POSTAL_CODE: "07001",
        CONF_RADIUS: 5.0,
        CONF_STATIONS: ["1", "3"],
        CONF_FIXED_DISCOUNT: 0.05,
        CONF_PERCENTAGE_DISCOUNT: 0,
        CONF_SHOW_IN_MAP: True,
    }


@pytest.mark.parametrize(
    ("postal_code", "error"),
    [("7001", {CONF_POSTAL_CODE: "invalid_postal_code"}), ("07800", {CONF_POSTAL_CODE: "unknown_postal_code"})],
)
async def test_postal_code_errors(hass: HomeAssistant, mock_stations, postal_code, error):
    result = await _postal_code_form(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTAL_CODE: postal_code, CONF_RADIUS: 5})
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == error


async def test_server_unavailable_is_a_form_error(hass: HomeAssistant):
    result = await _postal_code_form(hass)
    with patch(
        "custom_components.gas_station_spain.search.gss.get_gas_stations",
        AsyncMock(side_effect=GasStationServerUnavailableException(503)),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTAL_CODE: "07001", CONF_RADIUS: 5})
    assert result["errors"] == {"base": "server_unavailable"}


async def test_configured_stations_are_not_offered(hass: HomeAssistant, mock_stations):
    MockConfigEntry(domain=DOMAIN, data={CONF_STATIONS: ["1"]}).add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, data={CONF_STATION: "2"}).add_to_hass(hass)
    result = await _postal_code_form(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTAL_CODE: "07001", CONF_RADIUS: 5})
    options = result["data_schema"].schema[CONF_STATIONS].config["options"]
    assert [o["value"] for o in options] == ["3"]
    MockConfigEntry(domain=DOMAIN, data={CONF_STATIONS: ["3"]}).add_to_hass(hass)
    result = await _postal_code_form(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTAL_CODE: "07001", CONF_RADIUS: 5})
    assert result["errors"] == {"base": "no_stations"}


# --- sensors --------------------------------------------------------------


def _entry(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="07001 (1)",
        data={
            CONF_POSTAL_CODE: "07001",
            CONF_RADIUS: 5.0,
            CONF_STATIONS: ["1"],
            CONF_FIXED_DISCOUNT: 0.1,
            CONF_PERCENTAGE_DISCOUNT: 0.0,
            CONF_SHOW_IN_MAP: True,
        },
        version=2,
    )
    entry.add_to_hass(hass)
    return entry


async def test_one_sensor_per_sold_product(hass: HomeAssistant):
    entry = _entry(hass)
    with (
        patch("custom_components.gas_station_spain.sensor.gss.get_gas_station", AsyncMock(return_value=BASE)),
        patch("custom_components.gas_station_spain.sensor.gss.get_prices", AsyncMock(return_value={4: 1.869, 1: 1.599})),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert sorted(e.unique_id for e in entities) == ["1_1", "1_4"]
    diesel = hass.states.get(registry.async_get_entity_id("sensor", DOMAIN, "1_4"))
    assert float(diesel.state) == pytest.approx(1.769)
    assert diesel.attributes["Precio Original"] == 1.869
    assert diesel.attributes["latitude"] == BASE.latitude
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.identifiers == {(DOMAIN, "1")}
    assert device.name == "Repsol Calle A 1"


async def test_registered_products_survive_an_unavailable_server(hass: HomeAssistant):
    entry = _entry(hass)
    er.async_get(hass).async_get_or_create("sensor", DOMAIN, "1_4", config_entry=entry)
    with (
        patch(
            "custom_components.gas_station_spain.sensor.gss.get_gas_station",
            AsyncMock(side_effect=GasStationServerUnavailableException(503)),
        ),
        patch("custom_components.gas_station_spain.sensor.gss.get_prices", AsyncMock(return_value={})),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert [e.unique_id for e in entities] == ["1_4"]


async def test_unavailable_website_keeps_prices_and_retries_sooner(hass: HomeAssistant, caplog):
    entry = _entry(hass)
    prices = AsyncMock(return_value={4: 1.869})
    with (
        patch("custom_components.gas_station_spain.sensor.gss.get_gas_station", AsyncMock(return_value=BASE)),
        patch("custom_components.gas_station_spain.sensor.gss.get_prices", prices),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, "1_4")
        state = hass.states.get(entity_id)
        assert float(state.state) == pytest.approx(1.769)

        prices.side_effect = GasStationServerUnavailableException(503)
        coordinators = [e.coordinator for e in hass.data["entity_components"]["sensor"].entities if isinstance(e, StationProductSensor)]
        await coordinators[0].async_refresh()
        await coordinators[0].async_refresh()
        await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert float(state.state) == pytest.approx(1.769)
    assert coordinators[0].update_interval.total_seconds() == 15 * 60
    assert len([r for r in caplog.records if r.levelname == "WARNING" and "not available" in r.message]) == 1
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


@pytest.mark.parametrize(
    ("raw", "formatted"),
    [
        ("CALLE CRUZ, S/N", "Calle Cruz, s/n"),
        ("RDA. FORT ROIG, 21 (URB. MONTJUIC)", "Rda. Fort Roig, 21 (Urb. Montjuic)"),
        ("CARRETERA N-IIA KM. 719,4", "Carretera N-IIA km. 719,4"),
        ("CARRETERA GE-533 KM. 0,3", "Carretera GE-533 km. 0,3"),
        ("CALLE ANTIGA CARRETERA D'AMER, 2", "Calle Antiga Carretera d'Amer, 2"),
        ("AVENIDA DE LA PAU, S/N", "Avenida de la Pau, s/n"),
        ("CALLE CARLOS III, 5", "Calle Carlos III, 5"),
        ("Sarria De Ter", "Sarria de Ter"),
    ],
)
def test_format_address(raw, formatted):
    assert search.format_address(raw) == formatted

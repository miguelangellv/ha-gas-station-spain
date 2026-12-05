"""Find gas stations around a Spanish postal code."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import gzip
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
import re

import gas_station_spain_api as gss
from gas_station_spain_api.gas_station import GasStation

# Land neighbours of each province (INE code). The first two digits of a
# Spanish postal code are the INE code of its province.
_NEIGHBOURS: dict[str, tuple[str, ...]] = {
    "01": ("09", "20", "26", "31", "48"),
    "02": ("03", "13", "16", "18", "23", "30", "46"),
    "03": ("02", "30", "46"),
    "04": ("18", "30"),
    "05": ("10", "28", "37", "40", "45", "47"),
    "06": ("10", "13", "14", "21", "41", "45"),
    "07": (),
    "08": ("17", "25", "43"),
    "09": ("01", "26", "34", "39", "40", "42", "47", "48"),
    "10": ("05", "06", "37", "45"),
    "11": ("29", "41"),
    "12": ("43", "44", "46"),
    "13": ("02", "06", "14", "16", "23", "45"),
    "14": ("06", "13", "18", "23", "29", "41"),
    "15": ("27", "36"),
    "16": ("02", "13", "19", "28", "44", "45", "46"),
    "17": ("08", "25"),
    "18": ("02", "04", "14", "23", "29", "30"),
    "19": ("16", "28", "40", "42", "44", "50"),
    "20": ("01", "31", "48"),
    "21": ("06", "41"),
    "22": ("25", "31", "50"),
    "23": ("02", "13", "14", "18"),
    "24": ("27", "32", "33", "34", "39", "47", "49"),
    "25": ("08", "17", "22", "43", "50"),
    "26": ("01", "09", "31", "42", "50"),
    "27": ("15", "24", "32", "33", "36"),
    "28": ("05", "16", "19", "40", "45"),
    "29": ("11", "14", "18", "41"),
    "30": ("02", "03", "04", "18"),
    "31": ("01", "20", "22", "26", "50"),
    "32": ("24", "27", "36", "49"),
    "33": ("24", "27", "39"),
    "34": ("09", "24", "39", "47"),
    "35": (),
    "36": ("15", "27", "32"),
    "37": ("05", "10", "47", "49"),
    "38": (),
    "39": ("09", "24", "33", "34", "48"),
    "40": ("05", "09", "19", "28", "42", "47"),
    "41": ("06", "11", "14", "21", "29"),
    "42": ("09", "19", "26", "40", "50"),
    "43": ("08", "12", "25", "44", "50"),
    "44": ("12", "16", "19", "43", "46", "50"),
    "45": ("05", "06", "10", "13", "16", "28"),
    "46": ("02", "03", "12", "16", "44"),
    "47": ("05", "09", "24", "34", "37", "40", "49"),
    "48": ("01", "09", "20", "39"),
    "49": ("24", "32", "37", "47"),
    "50": ("19", "22", "25", "26", "31", "42", "43", "44"),
    "51": (),
    "52": (),
}


# Location of each postal code, from GeoNames (CC BY 4.0, https://www.geonames.org),
# built by scripts/build_postal_codes.py
_POSTAL_CODES_FILE = Path(__file__).parent / "postal_codes.csv.gz"
_postal_codes: dict[str, tuple[float, float]] | None = None


def _load_postal_codes() -> dict[str, tuple[float, float]]:
    codes = {}
    with gzip.open(_POSTAL_CODES_FILE, "rt", encoding="ascii") as file:
        for line in file:
            if not line.startswith("#"):
                code, lat, lon = line.rstrip().split(",")
                codes[code] = (float(lat), float(lon))
    return codes


async def _postal_code_location(postal_code: str) -> tuple[float, float] | None:
    global _postal_codes  # pylint: disable=global-statement  # loaded once, on first use
    if _postal_codes is None:
        _postal_codes = await asyncio.get_running_loop().run_in_executor(None, _load_postal_codes)
    return _postal_codes.get(postal_code)


class InvalidPostalCode(ValueError):
    """Not a Spanish postal code."""


class NoStationsForPostalCode(LookupError):
    """The location of the postal code is unknown."""


@dataclass
class NearbyStation:
    """A station and its distance from the searched point."""

    station: GasStation
    distance: float


def province_of(postal_code: str) -> str:
    """Return the province (INE code) of a postal code."""
    code = postal_code.strip()
    if len(code) != 5 or not code.isdigit() or code[:2] not in _NEIGHBOURS:
        raise InvalidPostalCode(postal_code)
    return code[:2]


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great circle distance in km."""
    lat1, lon1, lat2, lon2 = map(radians, (lat1, lon1, lat2, lon2))
    a = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * asin(sqrt(a))


async def _center(stations: list[GasStation], postal_code: str) -> tuple[float, float]:
    """Location of the postal code, else the mean location of its stations."""
    if location := await _postal_code_location(postal_code):
        return location
    same = [s for s in stations if s.postal_code == postal_code]
    if not same:
        raise NoStationsForPostalCode(postal_code)
    return (
        sum(s.latitude for s in same) / len(same),
        sum(s.longitude for s in same) / len(same),
    )


async def stations_near_postal_code(postal_code: str, radius: float) -> list[NearbyStation]:
    """Stations within radius km of a postal code, nearest first.

    The geoportal only searches by province, so the province of the postal
    code and its neighbours are searched. A neighbour that cannot be read is
    left out; the postal code's own province must be read.
    """
    province = province_of(postal_code)
    stations = await gss.get_gas_stations(province_id=int(province))
    center = await _center(stations, postal_code.strip())
    results = await asyncio.gather(
        *(gss.get_gas_stations(province_id=int(p)) for p in _NEIGHBOURS[province]),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, Exception):
            continue  # a neighbour that cannot be read is left out
        if isinstance(result, BaseException):
            raise result
        stations.extend(result)
    seen: set[int] = set()
    nearby = []
    for station in stations:
        if station.id in seen:
            continue
        seen.add(station.id)
        distance = distance_km(center[0], center[1], station.latitude, station.longitude)
        if distance <= radius:
            nearby.append(NearbyStation(station, distance))
    nearby.sort(key=lambda n: n.distance)
    return nearby


_LOWER_WORDS = {"de", "del", "dels", "des", "la", "las", "les", "los", "el", "els", "en", "y", "i", "al", "s/n", "km", "km."}
_ROMAN = re.compile(r"^[IVX]+$")
_ROAD = re.compile(r"^[A-Z]{1,3}-[0-9A-Z]+$")


def format_address(address: str) -> str:
    """Write an address of the geoportal (all capitals) like an address.

    "CARRETERA N-IIA KM. 719,4" -> "Carretera N-IIA km. 719,4",
    "CALLE CRUZ, S/N" -> "Calle Cruz, s/n", "ANTIGA CARRETERA D'AMER" -> "Antiga Carretera d'Amer".
    """
    words = []
    for index, word in enumerate(address.split()):
        core = word.strip(",.;:()")
        lower = word.lower()
        if _ROAD.match(core):
            words.append(word)
        elif index > 0 and lower.rstrip(",;:)") in _LOWER_WORDS:
            words.append(lower)
        elif index > 0 and _ROMAN.match(core):
            words.append(word)
        elif "'" in word and index > 0:
            head, _, tail = word.partition("'")
            words.append(f"{head.lower()}'{tail[:1].upper()}{tail[1:].lower()}")
        else:
            lead = "(" if word.startswith("(") else ""
            parts = word[len(lead) :].split("-")
            words.append(lead + "-".join(part[:1].upper() + part[1:].lower() for part in parts))
    return " ".join(words)

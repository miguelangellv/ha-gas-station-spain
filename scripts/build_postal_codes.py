"""Build postal_codes.csv.gz from the GeoNames postal code dump for Spain.

Usage: download https://download.geonames.org/export/zip/ES.zip, unzip it
and run  python3 scripts/build_postal_codes.py ES.txt

GeoNames data is licensed under CC BY 4.0 (https://www.geonames.org).
A postal code with several places gets the mean of their coordinates.
"""

import csv
import gzip
from pathlib import Path
import sys

TARGET = Path(__file__).parent.parent / "custom_components" / "gas_station_spain" / "postal_codes.csv.gz"


def main(source: str) -> None:
    points: dict[str, list[tuple[float, float]]] = {}
    with open(source, encoding="utf-8") as file:
        for row in csv.reader(file, delimiter="\t"):
            code, lat, lon = row[1], row[9], row[10]
            if len(code) == 5 and code.isdigit() and lat and lon:
                points.setdefault(code, []).append((float(lat), float(lon)))
    with gzip.open(TARGET, "wt", encoding="ascii", newline="") as out:
        out.write("# GeoNames postal codes of Spain, CC BY 4.0, https://www.geonames.org\n")
        for code in sorted(points):
            places = points[code]
            lat = sum(p[0] for p in places) / len(places)
            lon = sum(p[1] for p in places) / len(places)
            out.write(f"{code},{lat:.4f},{lon:.4f}\n")
    print(f"{len(points)} postal codes -> {TARGET}")


if __name__ == "__main__":
    main(sys.argv[1])

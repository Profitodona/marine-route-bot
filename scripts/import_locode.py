"""Convert the UNECE ZIP's location CSVs to the bot's marine port catalog."""

import argparse
import csv
import io
from pathlib import Path
import re
import zipfile


def coordinates(value: str):
    match = re.fullmatch(r"(\d{2})(\d{2})([NS])\s+(\d{3})(\d{2})([EW])", value.strip())
    if not match:
        return "", ""
    lat, lat_min, ns, lon, lon_min, ew = match.groups()
    if int(lat_min) >= 60 or int(lon_min) >= 60:
        return "", ""
    y = (int(lat) + int(lat_min) / 60) * (-1 if ns == "S" else 1)
    x = (int(lon) + int(lon_min) / 60) * (-1 if ew == "W" else 1)
    if abs(y) > 90 or abs(x) > 180:
        return "", ""
    return round(x, 6), round(y, 6)


def convert(source: Path, destination: Path):
    ports = {}
    with zipfile.ZipFile(source) as archive:
        members = sorted(name for name in archive.namelist()
                         if re.search(r"codelistpart\d+\.csv$", name, re.I))
        if not members:
            raise ValueError("The UNECE archive has no location CSVs.")
        for name in members:
            contents = archive.read(name)
            try:
                contents = contents.decode("utf-8-sig")
            except UnicodeDecodeError:
                contents = contents.decode("cp1252")
            for row in csv.reader(io.StringIO(contents)):
                if len(row) < 11:
                    continue
                change, country, location, name, ascii_name, _, function, *_ = row
                code = (country + location).strip()
                if (change.strip() in {"X", "="} or not re.fullmatch(r"[A-Z]{2}[A-Z2-9]{3}", code)
                        or not function.strip().startswith("1")):
                    continue
                lon, lat = coordinates(row[10])
                ports[code] = code, name, ascii_name, lon, lat
    with destination.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(("code", "name", "ascii", "lon", "lat"))
        writer.writerows(ports[code] for code in sorted(ports))
    print(f"Imported {len(ports)} marine port records into {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    convert(args.source, args.destination)

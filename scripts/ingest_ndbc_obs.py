#!/usr/bin/env python3
"""Ingest public NDBC buoy/C-MAN observations for the SCWRF analysis window.

This stage deliberately writes normalized JSONL rather than pretending raw
buoy reports are already WRFDA observations. A source-specific LITTLE_R /
OBSPROC adapter must pass its smoke test before these reports are assimilated.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

UTC = dt.timezone.utc
STATION_TABLE = "https://www.ndbc.noaa.gov/activestations.xml"
REALTIME = "https://www.ndbc.noaa.gov/data/realtime2/{station}.txt"


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "SCWRF-public-observation-ingest/1.0"})
    with urllib.request.urlopen(req, timeout=35) as response:
        return response.read().decode("utf-8", errors="replace")


def stations_in_domain(text: str, bounds: tuple[float, float, float, float]):
    """Read NDBC active-stations XML; only request stations reporting met data."""
    south, north, west, east = bounds
    found = {}
    root = ET.fromstring(text)
    for node in root.iter("station"):
        if node.attrib.get("met", "n").lower() != "y":
            continue
        try:
            station = node.attrib["id"].upper()
            lat = float(node.attrib["lat"])
            lon = float(node.attrib["lon"])
        except (KeyError, ValueError):
            continue
        if south <= lat <= north and west <= lon <= east:
            found[station] = (lat, lon)
    return found


def numeric(value: str):
    try:
        result = float(value)
        if not math.isfinite(result) or result >= 99_000:
            return None
        return result
    except (TypeError, ValueError):
        return None


def parse_station(station: str, lat: float, lon: float, text: str,
                  cycle: dt.datetime, window_minutes: int):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return []
    header = lines[0].lstrip("#").split()
    output = []
    for line in lines[1:]:
        values = line.split()
        if len(values) < len(header):
            continue
        row = dict(zip(header, values))
        try:
            yy, month, day, hour, minute = (int(row[k]) for k in ("YY", "MM", "DD", "hh", "mm"))
            year = yy if yy >= 100 else (2000 + yy if yy < 70 else 1900 + yy)
            when = dt.datetime(year, month, day, hour, minute, tzinfo=UTC)
        except (KeyError, ValueError):
            continue
        if abs((when - cycle).total_seconds()) > window_minutes * 60:
            continue
        wdir = numeric(row.get("WDIR", ""))
        wspd = numeric(row.get("WSPD", ""))
        atmp = numeric(row.get("ATMP", ""))
        dewp = numeric(row.get("DEWP", ""))
        pres = numeric(row.get("PRES", ""))
        # Basic physical checks. NDBC wind speed is m/s; pressure is hPa;
        # air/dewpoint temperatures are Celsius.
        if atmp is not None and not -60 <= atmp <= 55:
            atmp = None
        if dewp is not None and (not -80 <= dewp <= 40 or (atmp is not None and dewp > atmp + 2)):
            dewp = None
        if wspd is not None and not 0 <= wspd <= 75:
            wspd = None
        if wdir is not None and not 0 <= wdir <= 360:
            wdir = None
        if pres is not None and not 850 <= pres <= 1100:
            pres = None
        if all(v is None for v in (wdir, wspd, atmp, dewp, pres)):
            continue
        output.append({
            "source": "NDBC", "platform_type": "buoy_or_cman",
            "station": station, "latitude": lat, "longitude": lon,
            "time": when.isoformat().replace("+00:00", "Z"),
            "air_temperature_K": atmp + 273.15 if atmp is not None else None,
            "dewpoint_K": dewp + 273.15 if dewp is not None else None,
            "wind_direction_deg": wdir, "wind_speed_ms": wspd,
            "sea_level_pressure_hPa": pres,
            "qc": "basic_physical_and_time_checks",
            "assimilation_status": "ingested_not_yet_assimilated",
        })
    return output


def nearest_report(rows, cycle):
    """One report per station: the closest to the analysis time."""
    offset = lambda r: abs((dt.datetime.fromisoformat(r["time"].replace("Z", "+00:00")) - cycle).total_seconds())
    return [min(rows, key=offset)] if rows else []


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cycle", required=True, help="YYYYMMDDHH UTC")
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--window-minutes", type=int, default=60)
    p.add_argument("--bounds", nargs=4, type=float, default=[31.5, 36.5, -122.0, -113.5],
                   metavar=("SOUTH", "NORTH", "WEST", "EAST"))
    args = p.parse_args()
    if not 1 <= args.window_minutes <= 180:
        p.error("--window-minutes must be 1..180")
    cycle = dt.datetime.strptime(args.cycle, "%Y%m%d%H").replace(tzinfo=UTC)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = {"cycle": args.cycle, "source": "NOAA NDBC", "stations_considered": 0,
              "stations_downloaded": 0, "observations": 0, "errors": [], "status": "ok"}
    observations = []
    try:
        stations = stations_in_domain(fetch(STATION_TABLE), tuple(args.bounds))
    except Exception as exc:
        raise SystemExit(f"Unable to retrieve NDBC station table: {exc}")
    report["stations_considered"] = len(stations)
    for station, (lat, lon) in sorted(stations.items()):
        try:
            rows = nearest_report(parse_station(station, lat, lon, fetch(REALTIME.format(station=station)),
                                                cycle, args.window_minutes), cycle)
            report["stations_downloaded"] += 1
            observations.extend(rows)
        except Exception as exc:
            report["errors"].append({"station": station, "error": str(exc)})
    output = args.output_dir / "ndbc_observations.jsonl"
    output.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in observations))
    report["observations"] = len(observations)
    report["status"] = "partial" if report["errors"] else "ok"
    report["assimilation_status"] = "not_assimilated_pending_WRFDA_converter_validation"
    report["output"] = str(output)
    (args.output_dir / "ndbc_report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if not observations:
        print("::warning::NDBC returned no in-window observations; continuing without buoy data")


if __name__ == "__main__":
    main()

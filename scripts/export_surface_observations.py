#!/usr/bin/env python3
"""Download and publish public METAR and NDBC observations as GeoJSON/CSV."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
from pathlib import Path

from prepare_metar_obs import NETWORKS, fetch_network, parse_reports
from ingest_ndbc_obs import STATION_TABLE, REALTIME, fetch, stations_in_domain, parse_station

UTC = dt.timezone.utc
BOUNDS = (31.5, 36.5, -122.0, -113.5)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cycle", required=True, help="YYYYMMDDHH UTC")
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--window-minutes", type=int, default=60)
    args = p.parse_args()
    cycle = dt.datetime.strptime(args.cycle, "%Y%m%d%H").replace(tzinfo=UTC)
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    features = []
    report = {
        "model": "SCWRF", "cycle": args.cycle, "window_minutes": args.window_minutes,
        "bounds": {"south": BOUNDS[0], "north": BOUNDS[1], "west": BOUNDS[2], "east": BOUNDS[3]},
        "sources": {}, "updated_utc": dt.datetime.now(UTC).isoformat(),
    }

    metar_rows = []
    for network in NETWORKS:
        try:
            rows = fetch_network(network, cycle, args.window_minutes)
            metar_rows.extend(rows)
            report["sources"][network] = {"status": "downloaded", "raw_rows": len(rows)}
        except Exception as exc:
            report["sources"][network] = {"status": "error", "error": str(exc)}
            print(f"::warning::{network} download failed: {exc}")
    metars = parse_reports(cycle, metar_rows, args.window_minutes)
    for r in metars:
        props = {
            "source": "METAR", "station": r["station"],
            "time_utc": r["time"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "temperature_K": r["temp_k"], "dewpoint_K": None if r["dew_k"] == -888888.0 else r["dew_k"],
            "wind_speed_ms": None if r["wind_ms"] == -888888.0 else r["wind_ms"],
            "wind_direction_deg": None if r["wind_dir"] == -888888.0 else r["wind_dir"],
            "elevation_m": r["elev_m"],
        }
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]}, "properties": props})
    report["sources"]["METAR"] = {
        "status": "ok" if metars else "no_reports",
        "count": len(metars),
        "networks": list(NETWORKS),
    }

    buoy_rows = []
    try:
        stations = stations_in_domain(fetch(STATION_TABLE), BOUNDS)
        report["sources"]["NDBC_station_table"] = {"status": "downloaded", "stations_in_domain": len(stations)}
        for station, (lat, lon) in sorted(stations.items()):
            try:
                buoy_rows.extend(parse_station(station, lat, lon, fetch(REALTIME.format(station=station)), cycle, args.window_minutes))
            except Exception as exc:
                report.setdefault("ndbc_station_errors", []).append({"station": station, "error": str(exc)})
        report["sources"]["NDBC"] = {"status": "ok" if buoy_rows else "no_reports", "count": len(buoy_rows), "stations_considered": len(stations)}
    except Exception as exc:
        report["sources"]["NDBC"] = {"status": "error", "error": str(exc)}
        print(f"::warning::NDBC download failed: {exc}")

    for r in buoy_rows:
        props = {
            "source": "NDBC", "station": r["station"], "platform_type": r["platform_type"],
            "time_utc": r["time"], "air_temperature_K": r["air_temperature_K"],
            "dewpoint_K": r["dewpoint_K"], "wind_speed_ms": r["wind_speed_ms"],
            "wind_direction_deg": r["wind_direction_deg"], "sea_level_pressure_hPa": r["sea_level_pressure_hPa"],
        }
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["longitude"], r["latitude"]]}, "properties": props})

    collection = {"type": "FeatureCollection", "name": "SCWRF surface observations", "metadata": report, "features": features}
    tmp = out / "observations.geojson.tmp"
    tmp.write_text(json.dumps(collection, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(out / "observations.geojson")
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    for source, rows, fields in (
        ("metar", metars, ["station", "lat", "lon", "elev_m", "time", "temp_k", "dew_k", "wind_ms", "wind_dir"]),
        ("buoys", buoy_rows, ["station", "latitude", "longitude", "time", "air_temperature_K", "dewpoint_K", "wind_speed_ms", "wind_direction_deg", "sea_level_pressure_hPa"]),
    ):
        with (out / f"{source}.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: row.get(k) for k in fields})
    print(json.dumps({"metar": len(metars), "ndbc": len(buoy_rows), "geojson": str(out / "observations.geojson")}, indent=2))


if __name__ == "__main__":
    main()

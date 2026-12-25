#!/usr/bin/env python3
"""Convert normalized NOAA NDBC JSONL reports to WRFDA LITTLE_R input.

NDBC reports are emitted as FM-18 BUOY records. This converter is intentionally
separate from the downloader so the raw normalized observations remain
auditable and unit-tested.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

MISSING = -888888.0


def f20(value): return f"{value:20.5f}"
def f13(value): return f"{value:13.5f}"
def i10(value): return f"{value:10d}"
def i7(value): return f"{value:7d}"


def header(obs):
    from datetime import datetime
    when = datetime.fromisoformat(obs["time"].replace("Z", "+00:00"))
    fields = [
        f20(obs["latitude"]), f20(obs["longitude"]),
        f'{obs["station"]:<40.40}', f'{obs["station"]:<40.40}',
        f'{"FM-18 BUOY":<40.40}', f'{"NOAA NDBC":<40.40}',
        f20(0.0), i10(4), i10(0), i10(0), i10(1), i10(0),
        f'{"F":<10}', f'{"F":<10}', f'{"F":<10}',
        i10(int(when.timestamp())), i10(when.timetuple().tm_yday),
        f'{when:%Y%m%d%H%M%S}'.rjust(20),
    ]
    # LITTLE_R header fields: SLP, reference pressure, ground temperature,
    # sea-surface temperature, surface pressure, precipitation, extrema,
    # pressure tendencies, cloud, ceiling and precipitable water.
    slp = obs.get("sea_level_pressure_hPa")
    for index in range(14):
        value = float(slp) * 100.0 if index == 0 and slp is not None else MISSING
        fields.extend((f13(value), i7(0 if value != MISSING else -88)))
    line = "".join(fields)
    if len(line) != 620:
        raise ValueError(f"LITTLE_R header must be 620 characters, got {len(line)}")
    return line


def data_line(obs):
    # Standard LITTLE_R surface record: pressure, height, T, Td, wind speed,
    # wind direction, U, V, RH, thickness. NDBC wind is direction FROM.
    values = [
        MISSING, 0.0,
        obs.get("air_temperature_K") if obs.get("air_temperature_K") is not None else MISSING,
        obs.get("dewpoint_K") if obs.get("dewpoint_K") is not None else MISSING,
        obs.get("wind_speed_ms") if obs.get("wind_speed_ms") is not None else MISSING,
        obs.get("wind_direction_deg") if obs.get("wind_direction_deg") is not None else MISSING,
        MISSING, MISSING, MISSING, MISSING,
    ]
    line = "".join(f13(float(v)) + i7(0 if v != MISSING else -88) for v in values)
    if len(line) != 200:
        raise ValueError(f"LITTLE_R data record must be 200 characters, got {len(line)}")
    return line


def convert(rows):
    lines = []
    for obs in rows:
        lines.extend((header(obs), data_line(obs)))
        ending = [-777777.0, -777777.0] + [MISSING] * 8
        lines.append("".join(f13(v) + i7(-88 if v == MISSING else 0) for v in ending))
        lines.append(f'{4:7d}{0:7d}{0:7d}')
    return "\n".join(lines) + ("\n" if lines else "")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    rows = [json.loads(line) for line in args.input.read_text().splitlines() if line.strip()]
    for row in rows:
        if row.get("source") != "NDBC" or row.get("platform_type") != "buoy_or_cman":
            raise ValueError("Input contains a non-NDBC or unsupported platform record")
        if not (-90 <= float(row["latitude"]) <= 90 and -180 <= float(row["longitude"]) <= 180):
            raise ValueError(f"Invalid coordinates for {row.get('station')}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(convert(rows), encoding="ascii")
    print(json.dumps({"input_observations": len(rows), "little_r_reports": len(rows),
                      "output": str(args.output), "report_type": "FM-18 BUOY",
                      "status": "converted_not_yet_assimilated"}, indent=2))


if __name__ == "__main__":
    main()

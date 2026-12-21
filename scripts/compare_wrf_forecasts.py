#!/usr/bin/env python3
"""Compare matching baseline and radar-assimilated WRF output files."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from netCDF4 import Dataset


VARIABLES = (
    "T2", "T", "TH2", "U10", "V10", "U", "V", "W",
    "QVAPOR", "QCLOUD", "QRAIN", "QICE", "QSNOW", "QGRAUP",
    "RAINC", "RAINNC", "REFL_10CM", "P", "PB", "PH", "PHB",
)


def files_by_name(directory: Path) -> dict[str, Path]:
    return {p.name: p for p in directory.glob("wrfout_d01_*") if p.is_file()}


def read_variable(path: Path, name: str) -> np.ndarray:
    with Dataset(path, "r") as ds:
        value = ds.variables[name][:]
        return np.asarray(np.ma.filled(value, np.nan), dtype=np.float64)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--radar", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    baseline = files_by_name(args.baseline)
    radar = files_by_name(args.radar)
    common = sorted(set(baseline) & set(radar))
    if len(common) < 2:
        raise SystemExit(
            f"Need at least two matching WRF output times; "
            f"baseline={len(baseline)}, radar={len(radar)}, common={len(common)}"
        )

    args.output.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, object]] = []
    for filename in common:
        for variable in VARIABLES:
            try:
                base = read_variable(baseline[filename], variable)
                analysis = read_variable(radar[filename], variable)
            except KeyError:
                continue
            if base.shape != analysis.shape:
                continue
            valid = np.isfinite(base) & np.isfinite(analysis)
            if not np.any(valid):
                continue
            difference = analysis[valid] - base[valid]
            rows.append({
                "wrf_output": filename,
                "variable": variable,
                "valid_points": int(valid.sum()),
                "mean_radar_minus_baseline": float(np.mean(difference)),
                "mean_absolute_difference": float(np.mean(np.abs(difference))),
                "maximum_absolute_difference": float(np.max(np.abs(difference))),
            })

    if not rows:
        raise SystemExit("No comparable common WRF variables were found.")

    csv_path = args.output / "forecast_differences.csv"
    with csv_path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    summary = {
        "baseline_output_count": len(baseline),
        "radar_output_count": len(radar),
        "matched_output_times": common,
        "compared_variable_time_pairs": len(rows),
        "interpretation": (
            "These are differences between model forecasts, not verification "
            "against observations. A nonzero difference does not establish "
            "that either forecast is more accurate."
        ),
    }
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    print(f"Wrote {csv_path}")


if __name__ == "__main__":
    main()

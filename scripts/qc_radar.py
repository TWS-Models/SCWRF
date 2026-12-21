#!/usr/bin/env python3
"""Quality-control NEXRAD Level II volumes and write CF/Radial NetCDF.

Raw moments are retained. New *_qc fields contain the gate-filtered data.
This is NOT yet a WRFDA ob.radar converter or an operational assimilation step.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def radar_files(root: Path) -> list[Path]:
    found = []
    for path in root.rglob("*"):
        if not path.is_file() or path.name == "manifest.json" or path.name.endswith(".part"):
            continue
        # NEXRAD archive names are usually SITEYYYYMMDD_HHMMSS_Vxx[.gz].
        name = path.name
        if (
            len(name) >= 20
            and name[:4].isalpha()
            and name[4:12].isdigit()
            and "_" in name
        ) or path.suffix.lower() in {".gz", ".bz2", ".ar2v", ".ar2"}:
            found.append(path)
    return sorted(found)


def process_one(source: Path, output_dir: Path, pyart, np) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    radar = pyart.io.read_nexrad_archive(str(source))
    fields = set(radar.fields)
    refl = "reflectivity" if "reflectivity" in fields else ("DBZ" if "DBZ" in fields else None)
    velocity = "velocity" if "velocity" in fields else ("VEL" if "VEL" in fields else None)
    if refl is None:
        raise ValueError(f"no reflectivity field found; available fields: {sorted(fields)}")

    gatefilter = pyart.filters.GateFilter(radar)
    gatefilter.exclude_transition()
    gatefilter.exclude_invalid(refl)
    gatefilter.exclude_outside(refl, -10.0, 80.0)
    if velocity:
        gatefilter.exclude_invalid(velocity)

    excluded = np.asarray(gatefilter.gate_excluded, dtype=bool)
    # Preserve original moments and add explicitly named QC fields.
    refl_qc = np.ma.masked_where(excluded, np.ma.asarray(radar.fields[refl]["data"]))
    radar.add_field_like(refl, "reflectivity_qc", {"data": refl_qc}, replace_existing=True)

    velocity_status = "not_present"
    if velocity:
        try:
            corrected = pyart.correct.dealias_region_based(
                radar, vel_field=velocity, centered=True, gatefilter=gatefilter
            )
            corrected_data = np.ma.masked_where(excluded, np.ma.asarray(corrected["data"]))
            radar.add_field_like(
                velocity, "velocity_qc", {"data": corrected_data}, replace_existing=True
            )
            velocity_status = "dealiased"
        except Exception as exc:
            # Do not silently present folded velocity as corrected velocity.
            velocity_status = f"failed: {type(exc).__name__}: {exc}"

    output = output_dir / f"{source.name}.nc"
    pyart.io.write_cfradial(str(output), radar, format="NETCDF4")
    total = int(excluded.size)
    return {
        "input": str(source),
        "output": str(output),
        "site": str(radar.metadata.get("instrument_name", "unknown")),
        "time_units": str(radar.time["units"]),
        "sweeps": int(radar.nsweeps),
        "rays": int(radar.nrays),
        "gates": total,
        "excluded_gates": int(excluded.sum()),
        "excluded_fraction": round(float(excluded.mean()), 6) if total else None,
        "reflectivity_source_field": refl,
        "reflectivity_qc_field": "reflectivity_qc",
        "velocity_source_field": velocity,
        "velocity_qc_field": "velocity_qc" if velocity and velocity_status == "dealiased" else None,
        "velocity_processing": velocity_status,
        "filters": [
            "transition rays excluded",
            f"invalid {refl} gates excluded",
            f"{refl} outside -10 to 80 dBZ excluded",
            *([f"invalid {velocity} gates excluded"] if velocity else []),
        ],
        "note": "Raw source moments are retained; *_qc fields contain the masked QC products.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("radar-input"))
    parser.add_argument("--output", type=Path, default=Path("radar-qc"))
    args = parser.parse_args()
    if not args.input.is_dir():
        parser.error(f"input directory does not exist: {args.input}")

    try:
        import numpy as np
        import pyart
    except ImportError as exc:
        print("Dependencies missing. Install with: python -m pip install arm_pyart", file=sys.stderr)
        raise SystemExit(3) from exc

    files = radar_files(args.input)
    if not files:
        print(f"No NEXRAD volume files found under {args.input}", file=sys.stderr)
        return 2

    report = {"processor": "Py-ART", "version": pyart.__version__, "processed": [], "failures": []}
    for source in files:
        print(f"== QC {source}")
        try:
            result = process_one(source, args.output, pyart, np)
            report["processed"].append(result)
            print(f"OK {source.name}: {result['rays']} rays, {result['gates']} gates")
        except Exception as exc:
            report["failures"].append({"input": str(source), "error": f"{type(exc).__name__}: {exc}"})
            print(f"ERROR {source}: {exc}", file=sys.stderr)

    args.output.mkdir(parents=True, exist_ok=True)
    report_path = args.output / "qc-report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Processed {len(report['processed'])}/{len(files)} volumes; report: {report_path}")
    return 0 if report["processed"] and not report["failures"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

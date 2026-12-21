#!/usr/bin/env python3
"""Quality-control NEXRAD Level II volumes and write CF/Radial NetCDF.

This is an inspection/preprocessing stage, NOT a WRFDA observation converter.
It retains the original moments, adds corrected_velocity when available, and
writes a JSON report describing exactly which filters were applied.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SUPPORTED_SUFFIXES = (".gz", ".bz2", ".ar2v", ".ar2")


def radar_files(root: Path) -> list[Path]:
    return sorted(
        p for p in root.rglob("*")
        if p.is_file()
        and p.name != "manifest.json"
        and not p.name.endswith(".part")
        and p.suffix.lower() in SUPPORTED_SUFFIXES
        or (
            p.is_file()
            and p.name != "manifest.json"
            and not p.name.endswith(".part")
            and len(p.name) >= 20
            and p.name[:4].isalpha()
            and p.name[4:12].isdigit()
            and "_" in p.name
        )
    )


def process_one(source: Path, output_dir: Path, pyart) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    radar = pyart.io.read_nexrad_archive(str(source))
    fields = set(radar.fields)
    if "reflectivity" not in fields and "DBZ" not in fields:
        raise ValueError(f"no reflectivity field found; available fields: {sorted(fields)}")
    refl = "reflectivity" if "reflectivity" in fields else "DBZ"
    velocity = "velocity" if "velocity" in fields else ("VEL" if "VEL" in fields else None)

    gatefilter = pyart.filters.GateFilter(radar)
    gatefilter.exclude_transition()
    gatefilter.exclude_invalid(refl)
    gatefilter.exclude_outside(refl, -10.0, 80.0)
    if velocity:
        gatefilter.exclude_invalid(velocity)

    velocity_status = "not_present"
    if velocity:
        try:
            corrected = pyart.correct.dealias_region_based(
                radar,
                vel_field=velocity,
                centered=True,
                gatefilter=gatefilter,
            )
            radar.add_field("corrected_velocity", corrected, replace_existing=True)
            velocity_status = "dealiased"
        except Exception as exc:  # retain the volume even if velocity dealiasing fails
            velocity_status = f"failed: {type(exc).__name__}: {exc}"

    output = output_dir / f"{source.name}.nc"
    pyart.io.write_cfradial(str(output), radar, format="NETCDF4")
    excluded = int(gatefilter.gate_excluded.sum())
    total = int(gatefilter.gate_excluded.size)
    return {
        "input": str(source),
        "output": str(output),
        "site": str(radar.metadata.get("instrument_name", "unknown")),
        "scan_start": str(radar.time["units"]),
        "sweeps": int(radar.nsweeps),
        "rays": int(radar.nrays),
        "gates": total,
        "excluded_gates": excluded,
        "excluded_fraction": round(excluded / total, 6) if total else None,
        "reflectivity_field": refl,
        "velocity_field": velocity,
        "velocity_processing": velocity_status,
        "filters": [
            "transition rays excluded from gate filter",
            f"invalid {refl} gates excluded",
            f"{refl} outside -10 to 80 dBZ excluded from gate filter",
            *( [f"invalid {velocity} gates excluded"] if velocity else [] ),
        ],
        "note": "GateFilter is applied to velocity dealiasing; original moments remain in output.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("radar-input"))
    parser.add_argument("--output", type=Path, default=Path("radar-qc"))
    args = parser.parse_args()
    if not args.input.is_dir():
        parser.error(f"input directory does not exist: {args.input}")

    try:
        import pyart
    except ImportError as exc:
        print("Py-ART is required. Install with: python -m pip install arm_pyart", file=sys.stderr)
        raise SystemExit(3) from exc

    files = radar_files(args.input)
    if not files:
        print(f"No NEXRAD volume files found under {args.input}", file=sys.stderr)
        return 2

    report = {"processor": "Py-ART", "version": pyart.__version__, "processed": [], "failures": []}
    for source in files:
        print(f"== QC {source}")
        try:
            result = process_one(source, args.output, pyart)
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

#!/usr/bin/env python3
"""Convert NEXRAD Level II volumes into a WRFDA 3DVAR ob.radar file.

This is a historical-test tool. It never modifies SCWRF's operational forecast.
Input volumes must be uncompressed NEXRAD Level II files and the model grid must
be a WRF wrfinput file containing XLAT, XLONG and HGT.

Radarx performs range/no-data masking, Doppler dealiasing and model-grid
super-obing. This first version applies a conservative RHOHV threshold where
available; it is not a complete hydrometeor/clutter classifier.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
from pathlib import Path

LOG = logging.getLogger("scwrf.radar")

DROP_VARIABLES = ["WRADH", "CCORH", "CFP", "ZDR", "PHIDP"]


def parse_cycle(value: str) -> dt.datetime:
    try:
        return dt.datetime.strptime(value, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("cycle must be YYYYMMDDHH in UTC") from exc


def _has_scan_timestamp(name: str) -> bool:
    import re
    return re.match(r"^[A-Z]{4}\\d{8}_\\d{6}(?:_V\\d+)?(?:\\.gz)?$", name) is not None


def scan_time_from_name(name: str) -> dt.datetime:
    """Parse the UTC scan timestamp embedded in a standard NEXRAD Level II name."""
    import re
    match = re.match(r"^[A-Z]{4}(\\d{8})_(\\d{6})(?:_V\\d+)?(?:\\.gz)?$", name)
    if not match:
        raise ValueError(f"cannot parse NEXRAD scan timestamp from filename: {name}")
    return dt.datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S").replace(
        tzinfo=dt.timezone.utc
    )


def first_time_slice(ds):
    """Remove the singleton WRF Time dimension without changing horizontal grids."""
    if "Time" in ds.dims:
        ds = ds.isel(Time=0)
    return ds


def load_model_grid(path: Path):
    import xarray as xr

    with xr.open_dataset(path) as raw:
        ds = first_time_slice(raw).load()
    missing = [name for name in ("XLAT", "XLONG", "HGT") if name not in ds]
    if missing:
        raise ValueError(f"{path} is missing required WRF grid variables: {', '.join(missing)}")
    lat = ds["XLAT"].squeeze().values
    lon = ds["XLONG"].squeeze().values
    hgt = ds["HGT"].squeeze().values
    if lat.ndim != 2 or lon.shape != lat.shape or hgt.shape != lat.shape:
        raise ValueError("XLAT, XLONG and HGT must resolve to matching 2-D arrays")
    if lat.size == 0:
        raise ValueError("WRF model grid is empty")
    return xr.Dataset(
        {
            "XLAT": (("south_north", "west_east"), lat),
            "XLONG": (("south_north", "west_east"), lon),
            "HGT": (("south_north", "west_east"), hgt),
        }
    )


def prepare_volume(path: Path, max_range_m: float):
    """Read one NEXRAD volume, mask missing gates and dealias Doppler velocity."""
    import numpy as np
    import xradar as xd
    import radarx  # noqa: F401 - registers the .radarx DataTree accessor
    from xradar.io.backends.nexrad_level2 import NEXRADLevel2File

    LOG.info("Reading %s", path.name)
    with NEXRADLevel2File(path) as nexrad:
        nyquist = [
            header["msg_31_data_header"]["RAD"]["nyquist_vel"] / 100.0
            for header in nexrad.msg_31_data_header
        ]

    volume = xd.io.open_nexradlevel2_datatree(path, drop_variables=DROP_VARIABLES)

    def mask_sweep(ds):
        if "range" not in ds.dims:
            return ds
        ds = ds.sel(range=slice(None, max_range_m))
        if "DBZH" in ds:
            ds = ds.assign(DBZH=ds.DBZH.where(np.isfinite(ds.DBZH) & (ds.DBZH > -32.0)))
        if "VRADH" in ds:
            ds = ds.assign(VRADH=ds.VRADH.where(np.isfinite(ds.VRADH) & (ds.VRADH > -63.9)))
        return ds.load()

    volume = volume.map_over_datasets(mask_sweep)
    sweep_names = [name for name in volume.children if name.startswith("sweep")]
    if not sweep_names:
        raise ValueError(f"{path.name}: no sweep groups found")
    if len(nyquist) != len(sweep_names):
        raise ValueError(
            f"{path.name}: found {len(sweep_names)} sweeps but "
            f"{len(nyquist)} Nyquist velocity headers"
        )

    for name, value in zip(sweep_names, nyquist):
        volume[name] = volume[name].to_dataset().assign_coords(nyquist_velocity=value)

    # Dealias only where radial velocity exists. The Nyquist velocity comes from
    # each Level II radial header, not a hard-coded assumed value.
    volume = volume.radarx.assign(volume.radarx.dealias("VRADH"))
    return volume


def combine_superobs(superobs_list):
    """Join per-radar super-observations while preserving radar metadata indices."""
    import xarray as xr

    adjusted = []
    for radar_index, item in enumerate(superobs_list):
        item = item.copy()
        item = item.assign_coords(
            radar_index=("obs", item["radar_index"].values + radar_index)
        )
        adjusted.append(item)
    return xr.concat(
        adjusted,
        dim="obs",
        data_vars="all",
        coords="minimal",
        compat="no_conflicts",
        join="outer",
        combine_attrs="drop_conflicts",
    )


def validate_output(path: Path, expected_radars: int) -> dict:
    """Basic structural checks; WRFDA itself remains the final format validator."""
    lines = path.read_text(encoding="ascii").splitlines()
    if not lines or not lines[0].startswith("TOTAL NUMBER ="):
        raise ValueError("WRFDA output is missing the TOTAL NUMBER header")
    count = int(lines[0][14:17])
    if count != expected_radars:
        raise ValueError(f"WRFDA file declares {count} radars; expected {expected_radars}")
    radar_headers = [line for line in lines if line.startswith("RADAR  ")]
    if len(radar_headers) != expected_radars:
        raise ValueError(
            f"WRFDA file contains {len(radar_headers)} RADAR headers; expected {expected_radars}"
        )
    return {"radars": count, "radar_headers": len(radar_headers), "lines": len(lines)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycle", required=True, type=parse_cycle, help="HRRR cycle YYYYMMDDHH UTC")
    parser.add_argument("--input-dir", type=Path, default=Path("radar-input"))
    parser.add_argument("--wrfinput", type=Path, required=True, help="WRF wrfinput_d01 model-grid file")
    parser.add_argument("--output", type=Path, default=Path("radar-output/ob.radar"))
    parser.add_argument("--sites", nargs="+", default=["KSOX", "KNKX", "KVTX", "KYUX"])
    parser.add_argument("--max-range-km", type=float, default=150.0)
    parser.add_argument("--cells", type=int, default=3, help="super-observation box width in model cells")
    parser.add_argument("--layer-m", type=float, default=500.0)
    parser.add_argument("--top-km", type=float, default=12.0)
    parser.add_argument("--min-rhohv", type=float, default=0.85)
    parser.add_argument("--max-cycle-offset-minutes", type=float, default=20.0)
    parser.add_argument("--threads", type=int, default=0, help="0 lets radarx choose")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    if args.max_range_km <= 0 or args.cells < 1 or args.layer_m <= 0 or args.top_km <= 0:
        parser.error("range, cells, layer height and top height must be positive")
    if not 0.0 <= args.min_rhohv <= 1.0:
        parser.error("--min-rhohv must be between 0 and 1")
    if args.max_cycle_offset_minutes < 0:
        parser.error("--max-cycle-offset-minutes cannot be negative")
    if not args.wrfinput.is_file():
        parser.error(f"WRF input file not found: {args.wrfinput}")
    if not args.input_dir.is_dir():
        parser.error(f"radar input directory not found: {args.input_dir}")

    try:
        import xarray as xr
        import radarx  # noqa: F401
        from radarx.retrieve import superobs
        from radarx.io import write_wrfda_radar
    except ImportError as exc:
        LOG.error("Missing radar processing dependency: %s", exc)
        LOG.error("Install requirements-radar.txt")
        return 2

    model = load_model_grid(args.wrfinput)
    cycle = args.cycle
    volumes = []
    site_names = []
    site_reports = []
    max_offset = args.max_cycle_offset_minutes * 60.0

    for site in dict.fromkeys(s.upper() for s in args.sites):
        candidates = sorted(args.input_dir.rglob(f"{site}*"))
        candidates = [p for p in candidates if p.is_file() and not p.name.endswith(".part")]
        if not candidates:
            LOG.warning("%s: no input volume found; skipping", site)
            site_reports.append({"site": site, "status": "missing_file"})
            continue

        # Downloader writes one selected volume per site. If several are supplied,
        # choose the filename whose embedded scan time is closest to the cycle.
        candidates = [p for p in candidates if _has_scan_timestamp(p.name)]
        if not candidates:
            LOG.warning("%s: no recognizable NEXRAD Level II filenames found", site)
            site_reports.append({"site": site, "status": "unrecognized_filename"})
            continue
        chosen = min(candidates, key=lambda p: abs((scan_time_from_name(p.name) - cycle).total_seconds()))
        offset = abs((scan_time_from_name(chosen.name) - cycle).total_seconds())
        if offset > max_offset:
            LOG.warning("%s: closest scan is %.1f minutes from cycle; skipping", site, offset / 60)
            site_reports.append({"site": site, "status": "outside_time_window", "offset_seconds": offset})
            continue
        try:
            volume = prepare_volume(chosen, args.max_range_km * 1000.0)
            volumes.append(volume)
            site_names.append(site)
            site_reports.append({"site": site, "status": "prepared", "file": chosen.name,
                                  "offset_seconds": int(offset)})
        except Exception as exc:
            LOG.exception("%s: failed to prepare %s", site, chosen.name)
            site_reports.append({"site": site, "status": "error", "error": str(exc)})

    if not volumes:
        LOG.error("No radar volumes passed input and time-window checks")
        return 3

    LOG.info("Creating model-grid super-observations from %s", ", ".join(site_names))
    # Radarx accepts a list of xradar DataTrees for multi-radar super-observing.
    so = superobs(
        volumes,
        model,
        cells=args.cells,
        layers=args.layer_m,
        top=args.top_km * 1000.0,
        field="VRADH_dealiased",
        min_rhohv=args.min_rhohv,
        max_range=args.max_range_km * 1000.0,
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    stats = write_wrfda_radar(
        so,
        args.output,
        time=cycle.strftime("%Y-%m-%d_%H:%M:%S"),
        n_threads=(args.threads or None),
    )
    structure = validate_output(args.output, stats["radars"])
    report = {
        "cycle": cycle.isoformat(),
        "output": str(args.output),
        "sites": site_reports,
        "superob_settings": {
            "cells": args.cells,
            "layer_m": args.layer_m,
            "top_m": args.top_km * 1000.0,
            "min_rhohv": args.min_rhohv,
            "max_range_m": args.max_range_km * 1000.0,
        },
        "writer_stats": stats,
        "structure_check": structure,
        "warning": (
            "Structural validation only. Run the file through the matching WRFDA "
            "4.7 radar reader before any assimilation experiment."
        ),
    }
    report_path = args.output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    LOG.info("Wrote %s", args.output)
    LOG.info("WRFDA writer statistics: %s", stats)
    LOG.info("Report: %s", report_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

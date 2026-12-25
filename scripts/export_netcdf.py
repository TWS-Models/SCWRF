#!/usr/bin/env python3
"""Export compact, compressed hourly WRF diagnostics for the SCWRF live feed."""
import argparse
import datetime as dt
import json
import os
import tempfile

import numpy as np
from netCDF4 import Dataset, chartostring

EPS = 0.622


def values(ds, name):
    a = ds.variables[name][:]
    if a.ndim >= 3:
        a = a[0]
    return np.ma.filled(a, np.nan).astype("float32")


def write_field(out, name, data, units, long_name):
    var = out.createVariable(name, "f4", ("y", "x"), zlib=True,
                             complevel=4, shuffle=True, fill_value=np.float32(-9999.0))
    var[:, :] = np.where(np.isfinite(data), data, -9999.0)
    var.units = units
    var.long_name = long_name


def export_one(path, destination, cycle, hour):
    with Dataset(path) as src:
        lat = values(src, "XLAT")
        lon = values(src, "XLONG")
        t2 = values(src, "T2")
        q2 = values(src, "Q2")
        psfc = values(src, "PSFC")
        u10 = values(src, "U10")
        v10 = values(src, "V10")
        sina = values(src, "SINALPHA")
        cosa = values(src, "COSALPHA")
        # Rotate WRF grid-relative surface winds into earth-relative components.
        ue = u10 * cosa - v10 * sina
        ve = v10 * cosa + u10 * sina
        vapor_pressure = np.maximum(q2 * psfc / (EPS + q2), 1.0)
        log_ratio = np.log(vapor_pressure / 611.2)
        td2 = 243.5 * log_ratio / (17.67 - log_ratio) + 273.15
        rain = values(src, "RAINNC") + values(src, "RAINC")
        refl = None
        if "REFL_10CM" in src.variables:
            raw = np.ma.filled(src.variables["REFL_10CM"][0], np.nan).astype("float32")
            refl = np.nanmax(raw, axis=0)
        times = chartostring(src.variables["Times"][:])
        valid = str(times[0]).strip().replace("_", "T") + "Z"
        attrs = {
            "source": "SCWRF / WRF-ARW",
            "forecast_cycle": cycle,
            "forecast_hour": int(hour),
            "valid_time_utc": valid,
            "grid_projection": str(getattr(src, "MAP_PROJ", "WRF native grid")),
            "DX_m": float(getattr(src, "DX", np.nan)),
            "DY_m": float(getattr(src, "DY", np.nan)),
            "Conventions": "CF-1.8 (projected WRF grid with 2-D latitude/longitude)",
        }

    os.makedirs(os.path.dirname(destination), exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".scwrf-", suffix=".nc", dir=os.path.dirname(destination))
    os.close(fd)
    try:
        with Dataset(temporary, "w", format="NETCDF4") as out:
            ny, nx = lat.shape
            out.createDimension("y", ny)
            out.createDimension("x", nx)
            for key, value in attrs.items():
                out.setncattr(key, value)
            for name, data, units, label in (
                ("latitude", lat, "degrees_north", "WRF grid latitude"),
                ("longitude", lon, "degrees_east", "WRF grid longitude"),
                ("air_temperature_2m", t2, "K", "2 metre air temperature"),
                ("dew_point_temperature_2m", td2, "K", "2 metre dew point temperature"),
                ("eastward_wind_10m", ue, "m s-1", "10 metre earth-relative eastward wind"),
                ("northward_wind_10m", ve, "m s-1", "10 metre earth-relative northward wind"),
                ("surface_air_pressure", psfc, "Pa", "Surface air pressure"),
                ("precipitation_accumulated", rain, "mm", "Accumulated grid-scale plus convective precipitation"),
            ):
                write_field(out, name, data, units, label)
            if refl is not None:
                write_field(out, "composite_reflectivity", refl, "dBZ", "Maximum reflectivity through model column")
            optional = {
                "UP_HELI_0_3KM_MAX": ("updraft_helicity_0_3km_1h_max", "m2 s-2", "1-hour maximum 0-3 km updraft helicity"),
                "LTG_RATE_MAX_1H": ("lightning_flash_rate_1h_max", "flashes s-1", "1-hour maximum total lightning flash rate"),
                "WSPD10MAX": ("wind_speed_10m_1h_max", "m s-1", "1-hour maximum 10 metre wind speed"),
                "HAIL_MAXK1": ("maximum_hail_size_surface", "mm", "Maximum surface hail size"),
            }
            with Dataset(path) as src:
                for source_name, (target_name, units, label) in optional.items():
                    if source_name in src.variables:
                        data = values(src, source_name)
                        if source_name == "HAIL_MAXK1":
                            data *= 25.4 if str(getattr(src.variables[source_name], "units", "")).lower() in ("in", "inch", "inches") else 1.0
                        write_field(out, target_name, data, units, label)
        os.replace(temporary, destination)
    except Exception:
        if os.path.exists(temporary):
            os.remove(temporary)
        raise
    return {"hour": int(hour), "valid_time_utc": valid, "file": os.path.basename(destination)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--cycle", required=True, help="HRRR cycle YYYYMMDDHH UTC")
    ap.add_argument("wrfout", nargs="+")
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)
    entries = []
    for hour, path in enumerate(sorted(args.wrfout)):
        name = f"scwrf_f{hour:03d}.nc"
        dest = os.path.join(args.outdir, name)
        if os.path.exists(dest):
            with Dataset(dest) as ds:
                valid = str(getattr(ds, "valid_time_utc", ""))
            entries.append({"hour": hour, "valid_time_utc": valid, "file": name})
        else:
            entries.append(export_one(path, dest, args.cycle, hour))
    manifest = {
        "model": "SCWRF",
        "cycle": args.cycle,
        "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "format": "NetCDF4 / deflate compression",
        "files": entries,
    }
    tmp = os.path.join(args.outdir, "manifest.json.tmp")
    with open(tmp, "w", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2)
    os.replace(tmp, os.path.join(args.outdir, "manifest.json"))
    print(f"Published {len(entries)} hourly NetCDF files in {args.outdir}")


if __name__ == "__main__":
    main()

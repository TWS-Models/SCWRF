#!/usr/bin/env python3
"""Write MRMS-derived latent heating into wrfinput for WRF's radar DFI.

  mrms_heating.py wrfinput_d01 mrms3d.npz YYYYMMDDHH

The rules follow NOAA GSI's radar_ref2tten.f90 (no smoothing, no satellite cloud
check). RAD_TTEN_DFI is a potential temperature tendency in K/s:
  no radar coverage            -> NO_COVERAGE (WRF keeps its own microphysics heating)
  covered, no qualifying echo  -> 0           (no heating during the filter)
  echo                         -> heating from reflectivity
"""
import sys
import numpy as np

NO_COVERAGE = -999.0          # anything outside [-0.1, 0.1] is ignored by WRF
HEATING_MINUTES = 20.0        # time over which the latent heat is released
MIN_HEIGHT_AGL = 1000.0       # stand-in for GSI's "above the boundary layer"


def nearest(axis, values):
    order = np.argsort(axis)
    ordered = axis[order]
    i = np.clip(np.searchsorted(ordered, values), 1, len(ordered) - 1)
    i -= values - ordered[i - 1] < ordered[i] - values
    return order[i]


def heating(dbz, pressure, temperature, height_agl):
    """dbz: MRMS values on model levels (-99 no echo, -999 no coverage)."""
    echo = (dbz > 0) & (height_agl >= MIN_HEIGHT_AGL)
    echo &= ~((temperature > 277.15) & (dbz < 28))     # warm, weak echo: no heating
    snow = np.where(echo, 10 ** (np.maximum(dbz, 0) / 17.8) / 264083.0 * 1.5, 0.0)
    cp = 3.5 * 8.31451 / 0.0289645
    tten = (1e5 / pressure) ** (1 / 3.5) * (2.501e6 + 3.335e5) * snow / (HEATING_MINUTES * 60 * cp)
    return np.where(dbz <= -900, NO_COVERAGE, np.minimum(tten, 0.01)).astype("float32")


def on_model_levels(mrms, lat, lon, z):
    """MRMS mosaic at each model point; z is (levels, ny, nx) metres above sea level."""
    j, i = nearest(mrms["lat"], lat), nearest(mrms["lon"], lon)
    columns = mrms["dbz"][:, j, i]                      # (mrms levels, ny, nx)
    heights = mrms["height"]
    k = np.clip(np.searchsorted(heights, z), 1, len(heights) - 1)
    lower = np.take_along_axis(columns, k - 1, axis=0)
    upper = np.take_along_axis(columns, k, axis=0)
    w = np.clip((z - heights[k - 1]) / (heights[k] - heights[k - 1]), 0, 1)
    closest = np.where(w < 0.5, lower, upper)
    blended = (1 - w) * np.maximum(lower, 0) + w * np.maximum(upper, 0)
    out = np.where(closest <= -900, -999.0, np.where(closest <= -90, -99.0, blended))
    outside = (lat < mrms["lat"].min()) | (lat > mrms["lat"].max()) \
        | (lon < mrms["lon"].min()) | (lon > mrms["lon"].max())
    return np.where(outside | (z > heights[-1]), -999.0, out)


def main(wrfinput, npz, cycle):
    from netCDF4 import Dataset
    mrms = dict(np.load(npz))
    if str(mrms["cycle"]) != cycle:
        sys.exit(f"MRMS file is for {mrms['cycle']}, not {cycle}")
    with Dataset(wrfinput, "r+") as ds:
        if "RAD_TTEN_DFI" not in ds.variables:
            sys.exit("wrfinput has no RAD_TTEN_DFI: was real.exe run with DFI on?")
        g = lambda name: np.ma.filled(ds[name][0], np.nan).astype("float64")
        z_w = (g("PH") + g("PHB")) / 9.81
        z = 0.5 * (z_w[1:] + z_w[:-1])
        pressure = g("P") + g("PB")
        temperature = (g("T") + 300.0) * (pressure / 1e5) ** (1 / 3.5)
        dbz = on_model_levels(mrms, g("XLAT"), g("XLONG"), z)
        tten = heating(dbz, pressure, temperature, z - g("HGT"))
        ds["RAD_TTEN_DFI"][0] = tten
    covered = tten > NO_COVERAGE
    print(f"radar heating: {covered.mean():.0%} of points covered, "
          f"{int((tten > 0).sum())} heated, max {tten.max() * 3600:.1f} K/h")


if __name__ == "__main__":
    main(*sys.argv[1:])

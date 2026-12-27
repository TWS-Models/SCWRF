"""Numeric copy of each map frame: one gzipped JSON grid per layer and hour.

Written only when FRAME_DATA_DIR is set, so the Pages site does not carry it.
Values are the model's own grid cells (not the north-up PNG image), so the
viewer can draw each cell tilted the way it sits on the Lambert conformal grid.
  grid.json            "native": true, width, height, and corner_lats /
                       corner_lons: (height+1) x (width+1) cell corners, row by row
  <layer>_<h>.json.gz  "values": row by row, width x height, null = no data
"""
import gzip
import json
import os
import re

import numpy as np

# layers whose names do not end in a unit
NO_UNIT = {"Precipitation Type": "category (1 rain, 2 freezing rain, 3 sleet/graupel, 4 snow)",
           "Updraft Helicity": "m2/s2", "Hail": "in"}


def units(name):
    for start, unit in NO_UNIT.items():
        if start in name and (start != "Updraft Helicity" or "(" not in name):
            return unit
    found = re.findall(r"\(([^()]*)\)", name)
    return found[-1] if found else "index"


def corners(a):
    """Cell corners from cell centres: extend one cell outward, then average 4."""
    p = np.pad(np.asarray(a, dtype=float), 1, mode="reflect", reflect_type="odd")
    return (p[:-1, :-1] + p[:-1, 1:] + p[1:, :-1] + p[1:, 1:]) / 4


def write(layer_id, name, hour, valid, val, lat, lon, lo, hi):
    outdir = os.environ.get("FRAME_DATA_DIR")
    if not outdir:
        return
    os.makedirs(outdir, exist_ok=True)
    ny, nx = lat.shape
    grid = os.path.join(outdir, "grid.json")
    if not os.path.exists(grid):
        with open(grid, "w") as f:
            json.dump({"native": True, "width": nx, "height": ny,
                       "corner_lats": np.round(corners(lat), 4).ravel().tolist(),
                       "corner_lons": np.round(corners(lon), 4).ravel().tolist()},
                      f, separators=(",", ":"))
    span = hi - lo
    decimals = 3 if span <= 2 else 2 if span <= 20 else 1 if span <= 500 else 0
    values = np.ma.filled(np.ma.asarray(val, dtype=float), np.nan).ravel()
    values = [(round(v, decimals) if decimals else round(v)) if np.isfinite(v) else None
              for v in values.tolist()]
    body = json.dumps({"name": name, "units": units(name), "frame": hour, "valid": valid,
                       "width": nx, "height": ny, "values": values},
                      separators=(",", ":"), allow_nan=False)
    with open(os.path.join(outdir, f"{layer_id}_{hour}.json.gz"), "wb") as f:
        f.write(gzip.compress(body.encode(), 6, mtime=0))

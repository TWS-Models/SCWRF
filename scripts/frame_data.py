"""Numeric copy of each map frame: one gzipped JSON grid per layer and hour.

Written only when FRAME_DATA_DIR is set, so the Pages site does not carry it.
  grid.json            lats (north to south) and lons (west to east) of the grid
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


def write(layer_id, name, hour, valid, img, gx, gy, native_shape, lo, hi):
    outdir = os.environ.get("FRAME_DATA_DIR")
    if not outdir:
        return
    os.makedirs(outdir, exist_ok=True)
    # The image is finer than the model grid; store about one value per model point.
    ny, nx = native_shape
    rows = np.linspace(0, img.shape[0] - 1, min(img.shape[0], ny)).round().astype(int)
    cols = np.linspace(0, img.shape[1] - 1, min(img.shape[1], nx)).round().astype(int)
    grid = os.path.join(outdir, "grid.json")
    if not os.path.exists(grid):
        lats = np.degrees(2 * np.arctan(np.exp(np.radians(gy[rows, 0]))) - np.pi / 2)
        with open(grid, "w") as f:
            json.dump({"width": len(cols), "height": len(rows),
                       "lats": np.round(lats, 4).tolist(),
                       "lons": np.round(gx[0, cols], 4).tolist()}, f)
    span = hi - lo
    decimals = 3 if span <= 2 else 2 if span <= 20 else 1 if span <= 500 else 0
    values = img[np.ix_(rows, cols)].ravel()
    values = [None if v <= -1e8 else (round(v, decimals) if decimals else round(v))
              for v in values.tolist()]
    body = json.dumps({"name": name, "units": units(name), "frame": hour, "valid": valid,
                       "width": len(cols), "height": len(rows), "values": values},
                      separators=(",", ":"), allow_nan=False)
    with open(os.path.join(outdir, f"{layer_id}_{hour}.json.gz"), "wb") as f:
        f.write(gzip.compress(body.encode(), 6, mtime=0))

#!/usr/bin/env python3
"""Download the 3-D MRMS reflectivity mosaic for one cycle, cut to the model area.

  mrms_3d.py YYYYMMDDHH OUT.npz      (runs on the Actions host; needs pygrib)
"""
import datetime as dt, gzip, sys
import xml.etree.ElementTree as ET
import numpy as np
import verify
from obs_frame0 import BOX, MRMS

# Heights of the MRMS mosaic levels, km above sea level.
LEVELS_KM = ([0.5 + 0.25 * i for i in range(11)] + [3.5 + 0.5 * i for i in range(12)]
             + [float(h) for h in range(10, 20)])


def level(cycle, km):
    """One level, first scan in HH:00 to HH:09."""
    import pygrib
    product, day = f"MergedReflectivityQC_{km:05.2f}", f"{cycle:%Y%m%d}"
    prefix = f"CONUS/{product}/{day}/MRMS_{product}_{day}-{cycle:%H}0"
    listing = ET.fromstring(verify.fetch(f"{MRMS}/?list-type=2&prefix={prefix}"))
    keys = sorted(e.text for e in listing.iter() if e.tag.endswith("}Key"))
    if not keys:
        raise RuntimeError(f"no MRMS scan under {prefix}")
    msg = pygrib.fromstring(gzip.decompress(verify.fetch(f"{MRMS}/{keys[0]}")))
    lat, lon = msg.latlons()
    lat, lon = lat[:, 0], (lon[0] + 180) % 360 - 180
    rows = np.where((lat >= BOX[0]) & (lat <= BOX[1]))[0]
    cols = np.where((lon >= BOX[2]) & (lon <= BOX[3]))[0]
    values = np.ma.filled(msg.values, -999).astype("float32")[np.ix_(rows, cols)]
    return values, lat[rows], lon[cols]


def main(cycle_text, out):
    cycle = dt.datetime.strptime(cycle_text, "%Y%m%d%H")
    layers = []
    for km in LEVELS_KM:
        values, lat, lon = level(cycle, km)
        layers.append(values)
    dbz = np.stack(layers)
    np.savez_compressed(out, cycle=cycle_text, dbz=dbz, lat=lat, lon=lon,
                        height=np.array(LEVELS_KM) * 1000.0)
    print(f"MRMS 3-D: {dbz.shape}, max {dbz.max():.0f} dBZ -> {out}")


if __name__ == "__main__":
    main(*sys.argv[1:])

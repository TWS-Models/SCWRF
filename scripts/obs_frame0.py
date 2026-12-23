#!/usr/bin/env python3
"""Current conditions for the hour-0 pictures: MRMS radar and airport weather reports.

  obs_frame0.py YYYYMMDDHH OUT.npz      download (runs on the Actions host; needs pygrib)

apply() then draws them over the model's hour 0. Only the pictures change: nothing
here is fed into the model, so hour 1 can jump where the model started out wrong.
"""
import datetime as dt, gzip, os, sys
import xml.etree.ElementTree as ET
import numpy as np
import verify

MRMS = "https://noaa-mrms-pds.s3.amazonaws.com"
PRODUCT = "MergedReflectivityQCComposite_00.50"
BOX = (30.5, 37.0, -122.0, -113.0)  # south, north, west, east: larger than the domain


def radar(cycle):
    """QC'd national composite reflectivity, first scan after the cycle time, cut to BOX."""
    import pygrib
    day = f"{cycle:%Y%m%d}"
    prefix = f"CONUS/{PRODUCT}/{day}/MRMS_{PRODUCT}_{day}-{cycle:%H}0"  # HH:00 to HH:09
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
    print(f"MRMS {keys[0].rsplit('/', 1)[-1]}: {values.shape}, max {values.max():.0f} dBZ")
    return {"refl": values, "rlat": lat[rows], "rlon": lon[cols]}


def stations(cycle):
    """Each airport's report closest to the cycle time."""
    out = {k: [] for k in ("slat", "slon", "temp", "dewp", "wind")}
    for lat, lon, reports in verify.observations(cycle, cycle).values():
        when, values = min(reports, key=lambda r: abs(r[0] - cycle))
        if abs(when - cycle) > dt.timedelta(minutes=30):
            continue
        out["slat"].append(lat)
        out["slon"].append(lon)
        for var in ("temp", "dewp", "wind"):
            out[var].append(values.get(var, np.nan))
    print(f"{len(out['slat'])} weather stations")
    return {k: np.array(v, dtype=float) for k, v in out.items()}


def apply(path, cycle, lat, lon, hgt, model):
    """Model hour-0 fields -> observed ones. `model` may hold refl (dBZ), temp and
    dewp (F) and wind (kt); returns only the fields that could be replaced."""
    if not os.path.exists(path):
        return {}
    obs = np.load(path)
    if str(obs["cycle"]) != cycle:
        return {}
    out = {}
    if "refl" in model and "refl" in obs:
        rlat, rlon, z = obs["rlat"], obs["rlon"], obs["refl"]
        i = np.rint((lat - rlat[0]) / (rlat[1] - rlat[0])).astype(int)
        j = np.rint((lon - rlon[0]) / (rlon[1] - rlon[0])).astype(int)
        # strongest of the 3x3 radar pixels (about one model cell), so small cores survive
        out["refl"] = np.max([z[np.clip(i + a, 0, len(rlat) - 1), np.clip(j + b, 0, len(rlon) - 1)]
                              for a in (-1, 0, 1) for b in (-1, 0, 1)], axis=0)
    if "slat" not in obs:
        return out
    # Stations: spread each one's difference from the model to nearby points at a
    # similar height (25 km and 250 m scales); far from any station the model stays.
    inside = []
    for n, (a, o) in enumerate(zip(obs["slat"], obs["slon"])):
        point, km = verify.nearest(lat, lon, a, o)
        if km < 3:
            inside.append((n, point, a, o))
    for var in ("temp", "dewp", "wind"):
        if var not in model:
            continue
        total, weight, used = 0.0, 0.1, 0
        for n, point, a, o in inside:
            diff = obs[var][n] - model[var][point]
            if not np.isfinite(diff) or abs(diff) > 25:  # missing or a bad report
                continue
            km = 111.2 * np.hypot(lat - a, (lon - o) * np.cos(np.radians(a)))
            w = np.exp(-(km / 25) ** 2 - ((hgt - hgt[point]) / 250) ** 2)
            total, weight, used = total + w * diff, weight + w, used + 1
        if used >= 3:
            out[var] = model[var] + total / weight
    if "wind" in out:
        out["wind"] = np.maximum(out["wind"], 0)
    return out


def main(cycle_text, path):
    cycle = dt.datetime.strptime(cycle_text, "%Y%m%d%H").replace(tzinfo=verify.UTC)
    data = {"cycle": cycle_text}
    for name, get in (("radar", radar), ("weather stations", stations)):
        try:
            data.update(get(cycle))
        except Exception as exc:  # hour 0 then shows the model, unlabelled
            print(f"::warning::no {name} for hour 0: {exc}")
    np.savez_compressed(path, **data)


if __name__ == "__main__":
    main(*sys.argv[1:])

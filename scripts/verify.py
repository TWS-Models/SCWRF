#!/usr/bin/env python3
"""Score SCWRF and HRRR against California airport weather observations.

  verify.py save OUT.npz wrfout...   surface fields of one forecast (needs netCDF4)
  verify.py score DIR OUTDIR         score every finished OUT.npz in DIR (needs pygrib)
"""
import csv, datetime as dt, glob, io, os, sys, time, urllib.request
import numpy as np

IEM = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
HRRR = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
VARS = (("temp", "Temperature (F)"), ("dewp", "Dew point (F)"), ("wind", "10 m wind speed (kt)"))
UTC = dt.timezone.utc
f_from_k = lambda k: (k - 273.15) * 1.8 + 32


def save(out, files):
    from netCDF4 import Dataset
    rows = {k: [] for k in ("time", "temp", "dewp", "wind")}
    for path in sorted(files):
        with Dataset(path) as ds:
            g = lambda n: np.ma.filled(ds[n][0], np.nan).astype("float32")
            lat, lon = g("XLAT"), g("XLONG")
            vapour = np.maximum(g("Q2"), 1e-6) * g("PSFC") / (0.622 + g("Q2")) / 100  # hPa
            x = np.log(vapour / 6.112)
            rows["time"].append(b"".join(ds["Times"][0]).decode())
            rows["temp"].append(f_from_k(g("T2")))
            rows["dewp"].append(f_from_k(243.5 * x / (17.67 - x) + 273.15))
            rows["wind"].append(np.hypot(g("U10"), g("V10")) * 1.944)
    np.savez_compressed(out, lat=lat, lon=lon, **{k: np.array(v) for k, v in rows.items()})


def fetch(url, byte_range=None):
    req = urllib.request.Request(url, headers={"Range": f"bytes={byte_range}"} if byte_range else {})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except OSError:
            if attempt == 3:
                raise
            time.sleep(15 * (attempt + 1))


def observations(start, end):
    """{station: (lat, lon, [(time, {var: value}), ...])}"""
    pad = dt.timedelta(minutes=30)
    stamp = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
    url = (f"{IEM}?network=CA_ASOS&data=tmpf&data=dwpf&data=sknt&tz=UTC&format=onlycomma"
           f"&latlon=yes&sts={stamp(start - pad)}&ets={stamp(end + pad)}")
    stations = {}
    for row in csv.DictReader(io.StringIO(fetch(url).decode())):
        values = {}
        for var, column in (("temp", "tmpf"), ("dewp", "dwpf"), ("wind", "sknt")):
            try:
                values[var] = float(row[column])
            except ValueError:
                pass  # "M" marks a missing value
        when = dt.datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        station = stations.setdefault(row["station"], (float(row["lat"]), float(row["lon"]), []))
        station[2].append((when, values))
    return stations


def hrrr_fields(cycle, lead):
    """HRRR 2 m temperature, dew point and 10 m wind for one forecast hour."""
    import pygrib
    url = f"{HRRR}/hrrr.{cycle:%Y%m%d}/conus/hrrr.t{cycle:%H}z.wrfsfcf{lead:02d}.grib2"
    index = [line.split(":") for line in fetch(url + ".idx").decode().splitlines()]
    found = {}
    for i, part in enumerate(index):
        key = (part[3], part[4])
        if key in (("TMP", "2 m above ground"), ("DPT", "2 m above ground"),
                   ("UGRD", "10 m above ground"), ("VGRD", "10 m above ground")):
            end = int(index[i + 1][1]) - 1 if i + 1 < len(index) else ""
            msg = pygrib.fromstring(fetch(url, f"{part[1]}-{end}"))
            found[part[3]] = np.ma.filled(msg.values, np.nan)
            lat, lon = msg.latlons()
    return {"lat": lat, "lon": (lon + 180) % 360 - 180,
            "temp": f_from_k(found["TMP"]), "dewp": f_from_k(found["DPT"]),
            "wind": np.hypot(found["UGRD"], found["VGRD"]) * 1.944}


def nearest(lat, lon, at_lat, at_lon):
    """Index of the closest grid point and its distance in km."""
    d = np.hypot(lat - at_lat, (lon - at_lon) * np.cos(np.radians(at_lat)))
    i = np.unravel_index(np.argmin(d), d.shape)
    return i, float(d[i]) * 111.2


def pairs(run, stations, hrrr):
    """One row per station, forecast hour and variable that all three sources have."""
    times = [dt.datetime.strptime(str(t), "%Y-%m-%d_%H:%M:%S").replace(tzinfo=UTC) for t in run["time"]]
    rows, points = [], {}
    for n, when in enumerate(times[1:], 1):  # hour 0 is the analysis, not a forecast
        lead = round((when - times[0]).total_seconds() / 3600)
        ref = hrrr(times[0], lead)
        for name, (lat, lon, reports) in stations.items():
            if name not in points:
                i, km = nearest(run["lat"], run["lon"], lat, lon)
                points[name] = (i, nearest(ref["lat"], ref["lon"], lat, lon)[0]) if km < 3 else None
            if points[name] is None or not reports:
                continue  # outside the model domain
            obs_time, obs = min(reports, key=lambda r: abs(r[0] - when))
            if abs(obs_time - when) > dt.timedelta(minutes=20):
                continue
            i, j = points[name]
            for var, _ in VARS:
                if var in obs:
                    rows.append([f"{times[0]:%Y%m%d%H}", lead, name, var, obs[var],
                                 round(float(run[var][n][i]), 2), round(float(ref[var][j]), 2)])
    return rows


def summary(rows):
    cycles = sorted({r[0] for r in rows})
    text = ["# SCWRF scorecard", "",
            f"{len(cycles)} forecasts, {cycles[0]} to {cycles[-1]} UTC. MAE is the typical miss "
            "(lower is better). Bias above zero means the model is too high.", ""]
    for var, title in VARS:
        text += [f"## {title}", "", "| Forecast hours | Matches | SCWRF MAE | HRRR MAE | SCWRF bias | HRRR bias |",
                 "|---|---|---|---|---|---|"]
        for label, lo, hi in (("All", 1, 99), ("1-6", 1, 6), ("7-18", 7, 18), ("19-48", 19, 48)):
            sel = [r for r in rows if r[3] == var and lo <= int(r[1]) <= hi]
            if not sel:
                continue
            obs, wrf, ref = (np.array([float(r[c]) for r in sel]) for c in (4, 5, 6))
            text.append(f"| {label} | {len(sel)} | {np.abs(wrf - obs).mean():.2f} | {np.abs(ref - obs).mean():.2f} "
                        f"| {(wrf - obs).mean():+.2f} | {(ref - obs).mean():+.2f} |")
        text.append("")
    return "\n".join(text)


def score(indir, outdir):
    os.makedirs(f"{outdir}/pairs", exist_ok=True)
    now = dt.datetime.now(UTC)
    for path in sorted(glob.glob(f"{indir}/**/*.npz", recursive=True)):
        run = dict(np.load(path))
        first, last = (dt.datetime.strptime(str(run["time"][i]), "%Y-%m-%d_%H:%M:%S").replace(tzinfo=UTC)
                       for i in (0, -1))
        target = f"{outdir}/pairs/{first:%Y%m%d%H}.csv"
        if os.path.exists(target) or now - last < dt.timedelta(hours=2):
            continue  # already scored, or observations not all in yet
        try:
            rows = pairs(run, observations(first, last), hrrr_fields)
        except Exception as exc:
            print(f"::warning::could not score {first:%Y%m%d%H}: {exc}")
            continue
        if rows:
            with open(target, "w", newline="") as f:
                csv.writer(f).writerows(rows)
        print(f"{first:%Y%m%d%H}: {len(rows)} matches")
    rows = [r for p in sorted(glob.glob(f"{outdir}/pairs/*.csv")) for r in csv.reader(open(p))]
    if rows:
        with open(f"{outdir}/README.md", "w") as f:
            f.write(summary(rows) + "\n")


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "save":
        save(args[0], args[1:])
    elif command == "score":
        score(*args)
    else:
        sys.exit(__doc__)

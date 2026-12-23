#!/usr/bin/env python3
"""Plots for the SoCal WRF workflow (numpy + matplotlib + netCDF4 only, no cartopy).

  plot.py geo  --file geo_em.d01.nc --outdir DIR
  plot.py fcst --wrfout wrfout_d01_* --outdir DIR --cycle YYYYMMDDHH

`fcst` writes t2/wind/precip/refl PNGs per output time plus a small index.html viewer.
The coastline is the 0.5 contour of LANDMASK, so no map data has to be downloaded.
"""
import argparse
import datetime as dt
import json
import os
import warnings

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import BoundaryNorm, ListedColormap  # noqa: E402
from netCDF4 import Dataset, chartostring  # noqa: E402
import obs_frame0  # noqa: E402

warnings.filterwarnings("ignore")

CITIES = {
    "Los Angeles": (34.05, -118.24),
    "San Diego": (32.72, -117.16),
    "Riverside": (33.95, -117.40),
    "Palm Springs": (33.83, -116.55),
    "Oxnard": (34.20, -119.18),
}

REFL_COLORS = ["#04e9e7", "#019ff4", "#0300f4", "#02fd02", "#01c501", "#008e00",
               "#fdf802", "#e5bc00", "#fd9500", "#fd0000", "#d40000", "#bc0000", "#f800fd"]
REFL_LEVELS = list(range(5, 75, 5))  # 14 edges -> 13 colours
PRECIP_LEVELS = [0.01, 0.05, 0.10, 0.25, 0.50, 1.0, 1.5, 2.0, 3.0]


def arr(ds, name):
    return np.ma.filled(ds[name][:], np.nan).astype(float)


def decorate(ax, lon, lat, hgt, land):
    ax.contour(lon, lat, land, levels=[0.5], colors="k", linewidths=0.8)
    ax.contour(lon, lat, hgt, levels=[1000, 2000], colors="0.4", linewidths=0.4)
    for name, (la, lo) in CITIES.items():
        if lat.min() < la < lat.max() and lon.min() < lo < lon.max():
            ax.plot(lo, la, "k.", ms=4)
            ax.annotate(name, (lo, la), xytext=(3, 3), textcoords="offset points", fontsize=7)
    ax.set_xlim(lon.min(), lon.max())
    ax.set_ylim(lat.min(), lat.max())
    ax.set_aspect(1 / np.cos(np.deg2rad(float(lat.mean()))))
    ax.tick_params(labelsize=7)


# --------------------------------------------------------------------------- geo
def plot_geo(path, outdir):
    os.makedirs(outdir, exist_ok=True)
    with Dataset(path) as ds:
        lat = arr(ds, "XLAT_M")[0]
        lon = arr(ds, "XLONG_M")[0]
        hgt = arr(ds, "HGT_M")[0]
        land = arr(ds, "LANDMASK")[0]
        try:
            dx = float(ds.getncattr("DX"))
        except Exception:
            dx = float("nan")
    fig, ax = plt.subplots(figsize=(8, 6.6), dpi=110)
    ax.set_facecolor("#cfe6f5")
    m = ax.pcolormesh(lon, lat, np.where(land > 0.5, hgt, np.nan), cmap="terrain",
                      vmin=0, vmax=3000, shading="auto")
    decorate(ax, lon, lat, hgt, land)
    fig.colorbar(m, ax=ax, shrink=0.8, pad=0.02, label="terrain height (m)")
    ax.set_title(f"Model domain: {lon.shape[1]} x {lon.shape[0]} points at {dx / 1000:g} km", fontsize=10)
    fig.tight_layout()
    fig.savefig(os.path.join(outdir, "domain.png"))
    plt.close(fig)


# -------------------------------------------------------------------------- fcst
def load(files):
    d = {k: [] for k in ("times", "t2", "u", "v", "rain", "refl")}
    d["dx"] = None
    for f in sorted(files):
        with Dataset(f) as ds:
            if "lon" not in d:
                d["lon"] = arr(ds, "XLONG")[0]
                d["lat"] = arr(ds, "XLAT")[0]
                d["hgt"] = arr(ds, "HGT")[0]
                d["land"] = arr(ds, "LANDMASK")[0]
                d["sina"] = arr(ds, "SINALPHA")[0]
                d["cosa"] = arr(ds, "COSALPHA")[0]
                try:
                    d["dx"] = float(ds.getncattr("DX"))
                except Exception:
                    pass
            for s in chartostring(ds["Times"][:]):
                d["times"].append(dt.datetime.strptime(str(s).strip(), "%Y-%m-%d_%H:%M:%S"))
            u10, v10 = arr(ds, "U10"), arr(ds, "V10")
            d["u"].append(u10 * d["cosa"] - v10 * d["sina"])   # grid-relative -> earth-relative
            d["v"].append(v10 * d["cosa"] + u10 * d["sina"])
            d["t2"].append(arr(ds, "T2"))
            d["rain"].append(arr(ds, "RAINNC") + arr(ds, "RAINC"))
            if "REFL_10CM" in ds.variables:
                d["refl"].append(arr(ds, "REFL_10CM").max(axis=1))   # composite over height
    for k in ("t2", "u", "v", "rain"):
        d[k] = np.concatenate(d[k], axis=0)
    d["refl"] = np.concatenate(d["refl"], axis=0) if d["refl"] else None
    return d


def local_label(t):
    try:
        from zoneinfo import ZoneInfo
        loc = t.replace(tzinfo=dt.timezone.utc).astimezone(ZoneInfo("America/Los_Angeles"))
        return loc.strftime("%a %b %-d, %-I:%M %p %Z")
    except Exception:
        return ""


def plot_fcst(files, outdir, cycle):
    os.makedirs(outdir, exist_ok=True)
    d = load(files)
    lon, lat, hgt, land = d["lon"], d["lat"], d["hgt"], d["land"]
    nt = len(d["times"])
    dxkm = (d["dx"] or 2500.0) / 1000.0

    t2f = (d["t2"] - 273.15) * 9 / 5 + 32
    wspd = np.hypot(d["u"], d["v"]) * 1.943844            # knots
    precip = (d["rain"] - d["rain"][0]) / 25.4            # inches since start
    refl = d["refl"]

    # hour 0: show current conditions where they are available
    model = {"temp": t2f[0], "wind": wspd[0]}
    if refl is not None:
        model["refl"] = refl[0]
    here = os.path.dirname(os.path.abspath(__file__))
    seen = obs_frame0.apply(os.path.join(here, "../obs0.npz"), cycle, lat, lon, hgt, model)
    if "temp" in seen:
        t2f[0] = seen["temp"]
    if "refl" in seen:
        refl[0] = seen["refl"]
    observed = {k for k, name in (("t2", "temp"), ("refl", "refl")) if name in seen}
    if "wind" in seen:  # speed shading only; the barbs stay the model's
        wspd[0] = seen["wind"]
        observed.add("wind")

    tlo = np.floor(np.nanmin(t2f) / 5) * 5
    thi = np.ceil(np.nanmax(t2f) / 5) * 5
    wmax = max(30.0, np.ceil(np.nanmax(wspd) / 10) * 10)
    pcolors = plt.cm.YlGnBu(np.linspace(0.25, 1.0, len(PRECIP_LEVELS) - 1))
    pcmap = ListedColormap(pcolors)
    pnorm = BoundaryNorm(PRECIP_LEVELS, pcmap.N, clip=True)
    rcmap = ListedColormap(REFL_COLORS)
    rnorm = BoundaryNorm(REFL_LEVELS, rcmap.N, clip=True)
    step = max(1, lon.shape[1] // 16)

    def frame(i, key, title, draw):
        fig, ax = plt.subplots(figsize=(8.2, 6.6), dpi=110)
        ax.set_facecolor("#f4f4f4")
        mesh = draw(ax, i)
        decorate(ax, lon, lat, hgt, land)
        fig.colorbar(mesh, ax=ax, shrink=0.8, pad=0.02)
        valid = d["times"][i]
        ax.set_title(f"{title}{' (observed)' if i == 0 and key in observed else ''}\nWRF {dxkm:g} km | HRRR init {cycle[:8]} {cycle[8:]}Z | "
                     f"+{i:02d} h | valid {valid:%Y-%m-%d %H:%M} UTC", fontsize=9)
        fig.tight_layout()
        fig.savefig(os.path.join(outdir, f"{key}_f{i:02d}.png"))
        plt.close(fig)

    def draw_t2(ax, i):
        return ax.pcolormesh(lon, lat, t2f[i], cmap="RdYlBu_r", vmin=tlo, vmax=thi, shading="auto")

    def draw_wind(ax, i):
        m = ax.pcolormesh(lon, lat, wspd[i], cmap="viridis", vmin=0, vmax=wmax, shading="auto")
        s = (slice(None, None, step), slice(None, None, step))
        ax.barbs(lon[s], lat[s], d["u"][i][s] * 1.943844, d["v"][i][s] * 1.943844,
                 length=4.2, linewidth=0.5, color="w")
        return m

    def draw_precip(ax, i):
        return ax.pcolormesh(lon, lat, np.ma.masked_less(precip[i], PRECIP_LEVELS[0]),
                             cmap=pcmap, norm=pnorm, shading="auto")

    def draw_refl(ax, i):
        return ax.pcolormesh(lon, lat, np.ma.masked_less(refl[i], REFL_LEVELS[0]),
                             cmap=rcmap, norm=rnorm, shading="auto")

    variables = [
        ("t2", "2-m temperature (°F)", draw_t2),
        ("wind", "10-m wind speed (kt) and barbs", draw_wind),
        ("precip", "Accumulated precipitation since init (in)", draw_precip),
    ]
    if refl is not None:
        variables.append(("refl", "Composite reflectivity (dBZ)", draw_refl))

    for i in range(nt):
        for key, title, draw in variables:
            frame(i, key, title, draw)

    data = {
        "cycle": f"{cycle[:4]}-{cycle[4:6]}-{cycle[6:8]} {cycle[8:]}Z",
        "dx": f"{dxkm:g}",
        "vars": [{"key": k, "label": t} for k, t, _ in variables],
        "hours": [{"f": i,
                   "utc": d["times"][i].strftime("%Y-%m-%d %H:%M"),
                   "local": local_label(d["times"][i])} for i in range(nt)],
    }
    with open(os.path.join(outdir, "index.html"), "w") as fh:
        fh.write(INDEX_HTML.replace("__DATA__", json.dumps(data)))


INDEX_HTML = """<!doctype html>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WRF Southern California</title>
<style>
  body{font:15px/1.4 system-ui,sans-serif;max-width:900px;margin:0 auto;padding:12px}
  h1{font-size:20px;margin:4px 0}
  #meta,#lab{color:#555}
  .row{display:flex;gap:10px;align-items:center;margin:8px 0;flex-wrap:wrap}
  input[type=range]{flex:1;min-width:160px}
  img{width:100%;height:auto;border:1px solid #ddd}
</style>
<h1>WRF Southern California</h1>
<div id="meta"></div>
<div class="row"><select id="var"></select><input type="range" id="hr" min="0" value="0"><span id="lab"></span></div>
<img id="img" alt="forecast map">
<script>
const D = __DATA__;
const sel = document.getElementById('var'), rng = document.getElementById('hr'),
      img = document.getElementById('img'), lab = document.getElementById('lab');
document.getElementById('meta').textContent =
  D.dx + ' km WRF, initialised from the HRRR ' + D.cycle + ' cycle. Experimental, not an official forecast.';
D.vars.forEach(v => sel.add(new Option(v.label, v.key)));
rng.max = D.hours.length - 1;
function show() {
  const h = D.hours[+rng.value];
  img.src = sel.value + '_f' + String(h.f).padStart(2, '0') + '.png';
  lab.textContent = '+' + h.f + ' h | ' + h.utc + ' UTC' + (h.local ? ' | ' + h.local : '');
}
sel.onchange = rng.oninput = show;
addEventListener('keydown', e => {
  if (e.key === 'ArrowRight') rng.value = Math.min(+rng.value + 1, +rng.max);
  if (e.key === 'ArrowLeft') rng.value = Math.max(+rng.value - 1, 0);
  show();
});
show();
</script>
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    g = sub.add_parser("geo")
    g.add_argument("--file", required=True)
    g.add_argument("--outdir", required=True)
    f = sub.add_parser("fcst")
    f.add_argument("--wrfout", nargs="+", required=True)
    f.add_argument("--outdir", required=True)
    f.add_argument("--cycle", required=True)
    a = ap.parse_args()
    if a.mode == "geo":
        plot_geo(a.file, a.outdir)
    else:
        plot_fcst(a.wrfout, a.outdir, a.cycle)


if __name__ == "__main__":
    main()

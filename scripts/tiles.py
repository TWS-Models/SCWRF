#!/usr/bin/env python3
"""wrfout -> transparent Web-Mercator PNG layers + layers.json.  tiles.py OUTDIR WRFOUT..."""
import json, os, re, shutil, sys, time, warnings
import numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt, matplotlib.tri as mtri
from matplotlib.colors import ListedColormap
from netCDF4 import Dataset
import frame_data
import obs_frame0
warnings.filterwarnings("ignore")
G, RD, CP, LV, EPS = 9.81, 287.05, 1005.0, 2.5e6, 0.622

def es(t): return 611.2*np.exp(17.67*(t-273.15)/(t-29.65))
def qs(t, p): return EPS*es(t)/np.maximum(p-es(t), 1)
def dewpt(q, p):
    x = np.log(np.maximum(q*p/(EPS+q), 1)/611.2); return 243.5*x/(17.67-x)+273.15
def tlcl(t, td): return 1/(1/(td-56)+np.log(t/td)/800)+56
def thetae(t, p, q):
    tl = tlcl(t, np.minimum(dewpt(q, p), t))
    return t*(1e5/p)**.2854*np.exp(q*(1+.81*q)*(3376/tl-2.54))
def at(x, coord, val):
    """x where coord (nz,ny,nx; increasing upward) equals val."""
    k = np.clip((coord < val).sum(0), 1, len(coord)-1)[None]
    c0, c1, x0, x1 = (np.take_along_axis(a, i, 0)[0] for a, i in ((coord,k-1),(coord,k),(x,k-1),(x,k)))
    return x0+(x1-x0)*np.clip((val-c0)/(c1-c0), 0, 1)

def parcel(T, p, q, z, t0, p0, q0):
    """CAPE, CIN, 0-3 km CAPE, parcel T at 500 hPa, LCL height (m AGL)."""
    tl = tlcl(t0, np.minimum(dewpt(q0, p0), t0)); pl = p0*(tl/t0)**(CP/RD)
    t, pp, tp = tl.copy(), pl.copy(), np.empty_like(T)
    for k in range(len(p)):
        dry = p[k] >= pl
        end = np.where(dry, pl, p[k]); dp = (end-pp)/4
        for _ in range(4):
            r = qs(t, pp)
            t = t+dp*(RD*t+LV*r)/(pp*(CP+LV*LV*r*EPS/(RD*t*t)))
            pp = pp+dp
        tp[k] = np.where(dry, t0*(p[k]/p0)**(RD/CP), t)
    qp = np.where(p >= pl, q0, qs(tp, p))
    tve = T*(1+.61*q)
    b = G*(tp*(1+.61*qp)-tve)/tve
    b = np.where(p <= p0, b, 0)
    dz = np.gradient(z, axis=0)
    cape = (np.maximum(b, 0)*dz).sum(0)
    top = np.where(b > 0, z, -1).max(0)
    cin = np.where(cape > 0, (np.minimum(b, 0)*dz*(z < top)).sum(0), 0)
    low = (np.maximum(b, 0)*dz*(z <= 3000)).sum(0)
    return cape, cin, low, at(tp, -p, -5e4), np.maximum(at(z, -p, -pl), 0)

def fields(ds):
    g = lambda n: np.ma.filled(ds[n][0], np.nan).astype(float)
    p = g("P")+g("PB"); zs = (g("PH")+g("PHB"))/G; hgt = g("HGT")
    z = (zs[1:]+zs[:-1])/2-hgt
    T = (g("T")+300)*(p/1e5)**(RD/CP); q = np.maximum(g("QVAPOR"), 1e-8)
    u, v = g("U"), g("V"); u = (u[..., 1:]+u[..., :-1])/2; v = (v[:, 1:]+v[:, :-1])/2
    s, c = g("SINALPHA"), g("COSALPHA"); u, v = u*c-v*s, v*c+u*s
    u10, v10 = g("U10"), g("V10"); u10, v10 = u10*c-v10*s, v10*c+u10*s
    t2, q2, ps = g("T2"), g("Q2"), g("PSFC"); w10 = np.hypot(u10, v10)
    F, out = lambda k: (k-273.15)*9/5+32, {}
    def add(name, val, lo, hi, cmap="turbo", hide=None):
        out[name] = (val, lo, hi, cmap, hide)
    rh2 = np.clip(100*q2*ps/(EPS+q2)/es(t2), 0, 100); td2 = dewpt(q2, ps); tf = F(t2); mph = w10*2.237
    wc = np.where((tf <= 50) & (mph > 3), 35.74+.6215*tf+(.4275*tf-35.75)*np.maximum(mph, 3)**.16, tf)
    at_c = t2-273.15+.33*rh2/100*es(t2)/100-.7*w10-4
    add("2m Temperature (F)", tf, 0, 110); add("2m Apparent Temperature (F)", at_c*9/5+32, 0, 110)
    add("2m Wind Chill (F)", wc, 0, 110); add("2m Dew Point (F)", F(td2), 0, 75, "BrBG")
    add("2m Relative Humidity (%)", rh2, 0, 100, "BrBG"); add("2m Theta-E (K)", thetae(t2, ps, q2), 270, 360)
    add("10m Wind (kt)", w10*1.944, 0, 60)
    pblh = g("PBLH"); spd = np.hypot(u, v); inpbl = z <= np.maximum(pblh, z[0]+1)
    add("Wind Gust estimate (kt)", np.maximum(w10, np.where(inpbl, spd, 0).max(0))*1.944, 0, 80)
    add("Mixing Height (m)", pblh, 0, 3000)
    add("Ventilation Rate (m2/s)", pblh*(spd*inpbl).sum(0)/np.maximum(inpbl.sum(0), 1), 0, 20000)
    add("Mean Sea Level Pressure (hPa)", ps*np.exp(G*hgt/(RD*(t2+.00325*hgt)))/100, 990, 1040)
    add("Surface Pressure (hPa)", ps/100, 850, 1050)
    rh = np.clip(100*q*p/(EPS+q)/es(T), 0, 100)
    vort = np.gradient(v, ds.DX, axis=2)-np.gradient(u, ds.DY, axis=1)
    for mb in (200, 300, 400, 500, 700, 850, 1000):
        P = mb*100; iso = lambda x: np.where(P <= ps, at(x, -p, -P), np.nan)  # blank below ground
        add(f"{mb}mb Wind (kt)", iso(spd)*1.944, 0, 150)
        if mb == 500:
            add("500mb Geopotential Height (m)", iso(z+hgt), 4800, 6000, "turbo")
        add(f"{mb}mb Temperature (C)", iso(T)-273.15, -70, 35)
        add(f"{mb}mb Dew Point (C)", iso(dewpt(q, p))-273.15, -70, 25)
        add(f"{mb}mb Relative Humidity (%)", iso(rh), 0, 100, "BrBG")
        if mb in (500, 700, 850):
            add(f"{mb}mb Cyclonic Vorticity (1e-5/s)", iso(vort)*1e5, 0, 40, "YlOrRd", 2)
    dp = -np.gradient(p, axis=0)
    add("Precipitable Water (in)", (q*dp).sum(0)/G/25.4, 0, 2)
    m = p >= 3e4
    add("IVT (kg/m/s)", np.hypot((q*u*dp*m).sum(0), (q*v*dp*m).sum(0))/G, 0, 1000)
    cf = g("CLDFRA")*100
    for n, sel in (("Total", p > 0), ("Low", p >= 68e3), ("Medium", (p < 68e3) & (p >= 44e3)), ("High", p < 44e3)):
        add(f"{n} Cloud Cover (%)", np.where(sel, cf, 0).max(0), 0, 100, "Greys_r", 5)
    r = g("REFL_10CM")
    add("Composite Reflectivity (dBZ)", r.max(0), 5, 75, hide=5)
    for km in (1, 4):
        add(f"{km}km AGL Reflectivity (dBZ)", at(r, z, km*1000), 5, 75, hide=5)
    add("263K Isothermal Reflectivity (dBZ)", at(r, -T, -263.15), 5, 75, hide=5)
    add("Echo Top (kft)", np.where(r >= 18, z+hgt, 0).max(0)*.003281, 0, 50, hide=1)
    zl = 10**(np.minimum(r, 56)/10)
    add("Vertically Integrated Liquid (kg/m2)", (3.44e-6*zl**(4/7)*np.gradient(z, axis=0)).sum(0), 0, 60, hide=.5)
    w = g("W"); w = (w[1:]+w[:-1])/2
    # Native model-step maxima, accumulated/reset by the patched WRF source.
    if "LTG_RATE_MAX_1H" in ds.variables:
        add("Total Lightning Flash Rate 1h Max (flashes/s)", g("LTG_RATE_MAX_1H"), 0, 1, "turbo", .001)
    if "UP_HELI_0_3KM_MAX" in ds.variables:
        add("0-3km Updraft Helicity 1h Max (m2/s2)", g("UP_HELI_0_3KM_MAX"), 0, 200, "turbo", 5)
    # Lightning threat (McCaul et al. 2009), flashes/km2/5 min, from the hourly snapshot
    qg, qsn, qi = (np.maximum(g(n), 0) for n in ("QGRAUP", "QSNOW", "QICE"))
    flux = np.maximum(at(w*qg*1000, -T, -258.15), 0)  # w*qg (g/kg) at -15 C
    vii = (p/(RD*T*(1+.61*q))*(qg+qsn+qi)*np.gradient(z, axis=0)).sum(0)
    add("Lightning Threat (flashes/km2/5min)", .95*.042*flux+.05*.2*vii, 0, 5, hide=.02)
    # maxima over the past hour, tracked by the model at every time step
    for key, name, scale, lo, hi, hide in (
            ("WSPD10MAX", "10m Wind 1h Max (kt)", 1.944, 0, 60, None),
            ("W_UP_MAX", "Max Updraft 1h (m/s)", 1, 0, 30, 1),
            ("W_DN_MAX", "Max Downdraft 1h (m/s)", -1, 0, 15, 1),
            ("REFD_MAX", "Lowest Level Reflectivity 1h Max (dBZ)", 1, 5, 75, 5),
            ("GRPL_MAX", "Column Graupel 1h Max (kg/m2)", 1, 0, 30, .5)):
        if key in ds.variables:
            add(name, g(key)*scale, lo, hi, hide=hide)
    # visibility: hydrometeor extinction (1/km, Stoelinga-Warner as updated for RUC/HRRR)
    # and a humidity-based haze limit, lowest model level
    rho = p[0]/(RD*T[0]*(1+.61*q[0]))
    conc = lambda n: np.maximum(g(n)[0], 0)*rho*1000 if n in ds.variables else 0*rho  # g/m3
    beta = (144.7*conc("QCLOUD")**.88 + 2.24*conc("QRAIN")**.75 + 327.8*conc("QICE")
            + 10.36*conc("QSNOW")**.7776 + 4.0*conc("QGRAUP")**.75 + 1e-10)
    haze = 60*np.exp(-2.5*(np.clip(rh[0], 15, 100)-15)/80)
    add("Visibility (mi)", np.minimum(np.minimum(-np.log(.02)/beta, haze)*.6214, 10), 0, 10, "turbo_r")
    # freezing level: first crossing of 0 C going up, above sea level
    cold = T <= 273.15
    k = cold.argmax(0)[None]
    k0 = np.maximum(k-1, 0)
    pick_k = lambda a, i: np.take_along_axis(a, i, 0)[0]
    frac = np.clip((pick_k(T, k0)-273.15)/np.maximum(pick_k(T, k0)-pick_k(T, k), 1e-6), 0, 1)
    fz = pick_k(z, k0)+frac*(pick_k(z, k)-pick_k(z, k0))
    add("Freezing Level Height (kft MSL)", np.where(cold.any(0), np.where(k[0] > 0, fz, 0)+hgt, np.nan)*.003281, 0, 18)
    if "SNOWH" in ds.variables:
        add("Snow Depth (in)", g("SNOWH")*39.37, 0, 48, "cool", .1)
    if "SNOWC" in ds.variables:
        add("Snow Cover (%)", g("SNOWC")*100, 0, 100, "cool", 1)
    if "SMOIS" in ds.variables:
        # Hourly Wildfire Potential. HRRR uses the land model's moisture availability,
        # which is not in wrfout, so it is approximated from soil moisture.
        gust = out["Wind Gust estimate (kt)"][0]/1.944
        vpd = np.maximum(es(t2)-es(np.minimum(td2, t2)), 0)/100
        sm = g("SMOIS")
        # RUC (9 levels at 0, 1, 4, 10 cm ...): mean of the top 10 cm. Otherwise the top layer.
        top = .05*sm[0]+.2*sm[1]+.45*sm[2]+.3*sm[3] if len(sm) == 9 else sm[0]
        moist = np.clip((top-.04)/.31, 0, 1)
        swe = g("SNOW") if "SNOW" in ds.variables else 0*t2
        hwp = .213*gust**1.5*vpd**.73*(1-moist)**5.1*np.exp(-swe/10)
        add("Wildfire Potential (HWP, approx.)", np.where(g("LANDMASK") > .5, hwp, np.nan) if "LANDMASK" in ds.variables else hwp,
            0, 200, "YlOrRd", 1)
    # parcels
    low = p >= ps-1e4; n = np.maximum(low.sum(0), 1)
    k = np.where(p >= ps-3e4, thetae(T, p, q), 0).argmax(0)[None]
    pick = lambda a: np.take_along_axis(a, k, 0)[0]
    parcels = {"Surface-Based": (t2, ps, q2),
               "Mixed-Layer": ((T*(1e5/p)**(RD/CP)*low).sum(0)/n*(ps/1e5)**(RD/CP), ps, (q*low).sum(0)/n),
               "Most-Unstable": (pick(T), pick(p), pick(q))}
    res = {k_: parcel(T, p, q, z, *v_) for k_, v_ in parcels.items()}
    for name, (cape, cin, low3, _, _) in res.items():
        add(f"{name} CAPE (J/kg)", cape, 0, 4000, hide=25)
        add(f"{name} CIN (J/kg)", cin, -300, 0, "viridis")
    sb, ml, mu = res.values()
    add("0-3km CAPE (J/kg)", sb[2], 0, 300, hide=5)
    T5 = at(T, -p, -5e4)
    add("Lifted Index (C)", T5-sb[3], -10, 15, "turbo_r"); add("Best Lifted Index, MU (C)", T5-mu[3], -10, 15, "turbo_r")
    add("LCL Height (m)", ml[4], 0, 3000)
    # shear and helicity (Bunkers right mover)
    hs = np.arange(0, 6001, 250.)
    hu = np.stack([at(u, z, h) if h else u10 for h in hs]); hv = np.stack([at(v, z, h) if h else v10 for h in hs])
    su, sv = hu[-1]-hu[0], hv[-1]-hv[0]; mag = np.maximum(np.hypot(su, sv), .1)
    cu, cv = hu.mean(0)+7.5*sv/mag, hv.mean(0)-7.5*su/mag
    add("Storm Motion (kt)", np.hypot(cu, cv)*1.944, 0, 60)
    srh = {}
    for km in (1, 3):
        a, b = hu[:km*4+1]-cu, hv[:km*4+1]-cv
        srh[km] = (a[1:]*b[:-1]-a[:-1]*b[1:]).sum(0)
        add(f"0-{km}km Storm Relative Helicity (m2/s2)", srh[km], 0, 500)
        add(f"0-{km}km Energy Helicity Index", sb[0]*srh[km]/160000, 0, 5, hide=.1)
    s1 = np.hypot(hu[4]-u10, hv[4]-v10); s6 = mag
    add("0-1km Vertical Shear (kt)", s1*1.944, 0, 60); add("0-6km Vertical Shear (kt)", s6*1.944, 0, 100)
    shr = np.where(s6 < 12.5, 0, np.minimum(s6, 30)/20)
    stp = (ml[0]/1500)*np.clip((2000-ml[4])/1000, 0, 1)*(srh[1]/150)*shr*np.clip((200+ml[1])/150, 0, 1)
    add("Significant Tornado Parameter", np.maximum(stp, 0), 0, 5, hide=.1)
    add("Supercell Composite", np.maximum(mu[0]/1000*srh[3]/50*np.where(s6 < 10, 0, np.minimum(s6, 20)/20), 0), 0, 15, hide=.5)
    # tropopause: first level above 500 hPa where lapse rate < 2 K/km
    lapse = -np.gradient(T, axis=0)/np.gradient(z, axis=0)*1000
    kt = ((lapse < 2) & (p < 5e4)).argmax(0)[None]
    add("Tropopause Height (m)", np.where(kt[0] > 0, np.take_along_axis(z+hgt, kt, 0)[0], np.nan), 6000, 18000)
    add("Tropopause Temperature (C)", np.where(kt[0] > 0, np.take_along_axis(T, kt, 0)[0]-273.15, np.nan), -80, -40)
    # instantaneous 0-3 km updraft helicity
    add("0-3km Updraft Helicity, instant (m2/s2)", (np.maximum(w, 0)*vort*np.gradient(z, axis=0)*(z <= 3000)).sum(0), 0, 150, hide=5)
    acc = {"rain": g("RAINNC")+g("RAINC"), "snow": g("SNOWNC")}
    for key, name in (("graupel", "GRAUPELNC"), ("hail", "HAILNC")):
        acc[key] = g(name) if name in ds.variables else 0*t2
    acc["freezing"] = t2 <= 273.15
    # Kuchera ratio from the warmest temperature below 500 hPa
    tmax = np.where(p >= 5e4, T, 0).max(0)
    acc["kratio"] = np.maximum(np.where(tmax > 271.16, 12+2*(271.16-tmax), 12+(271.16-tmax)), 0)
    for key in ("UP_HELI_MAX", "HAIL_MAXK1", "HAIL_MAX2D"):
        if key in ds.variables:
            acc[key] = g(key)*(1 if key == "UP_HELI_MAX" else {"m": 39.37, "mm": .03937}.get(ds[key].units.strip(), 39.37))
    return out, acc

# hour-0 layer -> the field observations can replace
OBSERVED = {"refl": "Composite Reflectivity (dBZ)", "temp": "2m Temperature (F)",
            "dewp": "2m Dew Point (F)", "wind": "10m Wind (kt)"}

def observe(ds, out):
    """Swap observed values into hour 0; returns the names of the layers changed."""
    cycle = re.sub(r"\D", "", getattr(ds, "START_DATE", ""))[:10]
    grid = [np.ma.filled(ds[n][0], np.nan).astype(float) for n in ("XLAT", "XLONG", "HGT")]
    here = os.path.dirname(os.path.abspath(__file__))
    new = obs_frame0.apply(os.path.join(here, "../obs0.npz"), cycle, *grid, {k: out[n][0] for k, n in OBSERVED.items()})
    for key, val in new.items():
        out[OBSERVED[key]] = (val, *out[OBSERVED[key]][1:])
    return [OBSERVED[k] for k in new]

def main(outdir, files):
    os.makedirs(outdir, exist_ok=True); files = sorted(files)
    with Dataset(files[0]) as ds:
        lat, lon = ds["XLAT"][0].filled(), ds["XLONG"][0].filled()
        cycle = getattr(ds, "START_DATE", "")
    merc = lambda a: np.degrees(np.log(np.tan(np.pi/4+np.radians(a)/2)))
    y = merc(lat); ny, nx = lat.shape
    i = np.arange(ny*nx).reshape(ny, nx)
    a, b, c, d = i[:-1, :-1], i[:-1, 1:], i[1:, 1:], i[1:, :-1]
    tri = mtri.Triangulation(lon.ravel(), y.ravel(), np.r_[np.c_[a.ravel(), b.ravel(), c.ravel()], np.c_[a.ravel(), c.ravel(), d.ravel()]])
    W = 690; H = int(W*np.ptp(y)/np.ptp(lon))
    gx, gy = np.meshgrid(np.linspace(lon.min(), lon.max(), W), np.linspace(y.max(), y.min(), H))
    index = f"{outdir}/layers.json"
    layers = json.load(open(index))["layers"] if os.path.exists(index) else {}
    hist = []
    observed = json.load(open(index)).get("observed", []) if os.path.exists(index) else []
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../web/map.html"), f"{outdir}/index.html")
    def save(name, val, lo, hi, cmap, hide, h):
        img = mtri.LinearTriInterpolator(tri, np.nan_to_num(val, nan=-9e9).ravel())(gx, gy).filled(-9e9)
        if isinstance(cmap, ListedColormap):  # categories: never blend between codes
            score = np.stack([mtri.LinearTriInterpolator(tri, (val == c).astype(float).ravel())(gx, gy).filled(0)
                              for c in range(cmap.N+1)])
            img = np.where(img > -1e8, score.argmax(0), -9e9)
        rgba = plt.get_cmap(cmap)(np.clip((img-lo)/(hi-lo), 0, 1))
        rgba[..., 3] = (img > -1e8) & (True if hide is None else img >= hide)
        L = layers.setdefault(name, {"id": re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"), "lo": lo, "hi": hi, "hours": []})
        L["hours"] += [] if h in L["hours"] else [h]; plt.imsave(f"{outdir}/{L['id']}_{h}.png", rgba)
        frame_data.write(L["id"], name, h, valid, img, gx, gy, lat.shape, lo, hi)
    for h, f in enumerate(files):  # one wrfout file per forecast hour
        done = f"{outdir}/acc_{h}.npz"  # written last, so it marks a finished hour
        if os.path.exists(done):
            hist.append(dict(np.load(done))); continue
        with Dataset(f) as ds:
            valid = b"".join(ds["Times"][0]).decode()
            out, acc = fields(ds)
            if h == 0:
                observed = observe(ds, out)
        hist.append(acc)
        for name, spec in out.items():
            save(name, *spec, h)
        total = lambda j, k: hist[j][k]-hist[0][k]
        # Rolling precipitation windows. 48-hour totals appear automatically
        # when the forecast contains at least 48 hourly output files.
        for n in (0, 1, 3, 6, 12, 24, 48):
            if h >= n:
                j = h-n if n else 0; tag = f"{n}h" if n else "Total"
                label = "Total Precipitation (in)" if n == 0 else f"{n} h Precipitation (in)"
                save(label, (acc["rain"]-hist[j]["rain"])/25.4, 0, 3, "YlGnBu", .01, h)
                save(f"{tag} Snowfall 10:1 (in)", (acc["snow"]-hist[j]["snow"])*10/25.4, 0, 24, "cool", .1, h)
        if h:
            step = lambda t, k: np.maximum(hist[t][k]-hist[t-1][k], 0)
            frozen = lambda t: step(t, "snow")+step(t, "graupel")+step(t, "hail")
            liquid = lambda t: np.maximum(step(t, "rain")-frozen(t), 0)
            tot = step(h, "rain")
            ff = np.clip(frozen(h)/np.maximum(tot, 1e-6), 0, 1)
            wet = tot >= .254  # at least 0.01 in during the hour
            kind = np.where(ff < .5, np.where(acc["freezing"], 2, 1),
                            np.where(step(h, "snow") >= step(h, "graupel")+step(h, "hail"), 4, 3))
            save("Precipitation Type 1h (green rain, red freezing rain, purple sleet/graupel, blue snow)",
                 np.where(wet, kind, 0), .5, 4.5, ListedColormap(["#2ca02c", "#d62728", "#9467bd", "#1f77b4"]), .5, h)
            save("Frozen Precipitation 1h (%)", np.where(wet, 100*ff, np.nan), 0, 100, "cool", 0, h)
        zr = sum((np.where(hist[t]["freezing"], liquid(t), 0) for t in range(1, h+1)), 0*acc["rain"])
        save("Total Freezing Rain (in)", zr/25.4, 0, 1, "plasma", .01, h)
        kuch = sum((np.maximum(hist[t]["snow"]-hist[t-1]["snow"], 0)*hist[t]["kratio"] for t in range(1, h+1)), 0*acc["snow"])
        save("Total Snowfall Kuchera (in)", kuch/25.4, 0, 24, "cool", .1, h)
        if "UP_HELI_MAX" in acc:
            save("2-5km Updraft Helicity 1h Max", acc["UP_HELI_MAX"], 0, 200, "turbo", 5, h)
            save("2-5km Updraft Helicity Run Max", np.max([x["UP_HELI_MAX"] for x in hist], 0), 0, 200, "turbo", 5, h)
        if "HAIL_MAXK1" in acc:
            save("Max Hail Size Surface (in)", acc["HAIL_MAXK1"], 0, 3, "turbo", .1, h)
        if "HAIL_MAX2D" in acc:
            save("Max Hail Size Run Max (in)", np.max([x["HAIL_MAX2D"] for x in hist], 0), 0, 3, "turbo", .1, h)
        np.savez(done, **acc)
        json.dump({"bounds": [[float(lat_) for lat_ in (lat.min(), lon.min())], [float(lat.max()), float(lon.max())]], "cycle": cycle, "version": int(time.time()), "observed": observed, "layers": layers},
                  open(index, "w"))
    print(len(layers), "layers")

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])

#!/usr/bin/env python3
"""Fetch quality-controlled ASOS/METAR surface reports and write WRFDA LITTLE_R.

The output is deliberately a conventional-observation input only. It does not
edit the live forecast or radar observations. OBSPROC converts LITTLE_R to
WRFDA's ob.ascii format.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import math
import urllib.error
import urllib.parse
import urllib.request
import time
from pathlib import Path

UTC = dt.timezone.utc
IEM = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
NETWORKS = ("CA_ASOS", "AZ_ASOS", "NV_ASOS", "MX__ASOS")
MISSING = -888888.0
# Geographic envelope for the expanded SCWRF domain: Central/Southern
# California through Yuma, with adjacent Pacific stations. OBSPROC performs
# the final Lambert-grid filtering.
BOUNDS = (31.5, 36.5, -125.5, -113.3)  # south, north, west, east

# IEM can temporarily rate-limit shared GitHub Actions egress IPs. Retry
# throttling and transient server errors, respecting Retry-After where given.
IEM_MAX_ATTEMPTS = 6
IEM_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
IEM_RETRY_BASE_SECONDS = 10
IEM_RETRY_MAX_SECONDS = 120
IEM_REQUEST_GAP_SECONDS = 3
_last_iem_request = 0.0


def stamp(value: dt.datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_network(network: str, cycle: dt.datetime, window_minutes: int):
    global _last_iem_request
    params = [
        ("station", ""), ("data", "tmpf"), ("data", "dwpf"),
        ("data", "sknt"), ("data", "drct"), ("data", "alti"),
        ("year1", (cycle-dt.timedelta(minutes=window_minutes)).strftime("%Y")),
        ("month1", (cycle-dt.timedelta(minutes=window_minutes)).strftime("%m")),
        ("day1", (cycle-dt.timedelta(minutes=window_minutes)).strftime("%d")),
        ("hour1", (cycle-dt.timedelta(minutes=window_minutes)).strftime("%H")),
        ("minute1", (cycle-dt.timedelta(minutes=window_minutes)).strftime("%M")),
        ("year2", (cycle+dt.timedelta(minutes=window_minutes)).strftime("%Y")),
        ("month2", (cycle+dt.timedelta(minutes=window_minutes)).strftime("%m")),
        ("day2", (cycle+dt.timedelta(minutes=window_minutes)).strftime("%d")),
        ("hour2", (cycle+dt.timedelta(minutes=window_minutes)).strftime("%H")),
        ("minute2", (cycle+dt.timedelta(minutes=window_minutes)).strftime("%M")),
        ("tz", "UTC"), ("format", "onlycomma"), ("latlon", "yes"),
        ("elev", "yes"), ("missing", "empty"), ("trace", "T"),
        ("network", network),
    ]
    url = IEM + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "SCWRF-METAR-DA/1.1 (surface observation downloader)",
            "Accept": "text/csv,*/*;q=0.8",
        },
    )

    for attempt in range(IEM_MAX_ATTEMPTS):
        # Space requests to reduce the chance of triggering IEM's shared-IP
        # rate limit when a workflow requests CA, AZ, and NV in succession.
        elapsed = time.monotonic() - _last_iem_request
        if _last_iem_request and elapsed < IEM_REQUEST_GAP_SECONDS:
            time.sleep(IEM_REQUEST_GAP_SECONDS - elapsed)
        try:
            with urllib.request.urlopen(req, timeout=90) as response:
                text = response.read().decode("utf-8", errors="replace")
            _last_iem_request = time.monotonic()
            return list(csv.DictReader(io.StringIO(text)))
        except urllib.error.HTTPError as exc:
            _last_iem_request = time.monotonic()
            if exc.code not in IEM_RETRYABLE_STATUS or attempt == IEM_MAX_ATTEMPTS - 1:
                raise
            retry_after = exc.headers.get("Retry-After")
            try:
                server_wait = float(retry_after) if retry_after else 0.0
            except (TypeError, ValueError):
                server_wait = 0.0
            wait = min(
                IEM_RETRY_MAX_SECONDS,
                max(server_wait, IEM_RETRY_BASE_SECONDS * (2 ** attempt)),
            )
            print(
                f"::warning::IEM {network} returned HTTP {exc.code}; "
                f"retry {attempt + 1}/{IEM_MAX_ATTEMPTS - 1} in {wait:.0f}s"
            )
            time.sleep(wait)
        except urllib.error.URLError:
            _last_iem_request = time.monotonic()
            if attempt == IEM_MAX_ATTEMPTS - 1:
                raise
            wait = min(IEM_RETRY_MAX_SECONDS, IEM_RETRY_BASE_SECONDS * (2 ** attempt))
            print(
                f"::warning::IEM {network} connection failed; "
                f"retry {attempt + 1}/{IEM_MAX_ATTEMPTS - 1} in {wait:.0f}s"
            )
            time.sleep(wait)
    raise RuntimeError(f"IEM request for {network} failed after {IEM_MAX_ATTEMPTS} attempts")


def number(row, key):
    try:
        value = float(row.get(key, ""))
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def parse_reports(cycle: dt.datetime, rows, window_minutes: int = 20):
    reports = {}
    south, north, west, east = BOUNDS
    for row in rows:
        lat, lon = number(row, "lat"), number(row, "lon")
        temp_f, dew_f = number(row, "tmpf"), number(row, "dwpf")
        speed_kt, direction = number(row, "sknt"), number(row, "drct")
        if None in (lat, lon, temp_f):
            continue
        if not (south <= lat <= north and west <= lon <= east):
            continue
        if not (-80 <= temp_f <= 140):
            continue
        if dew_f is not None and (dew_f > temp_f + 3 or not (-100 <= dew_f <= 100)):
            continue
        if speed_kt is not None and not (0 <= speed_kt <= 120):
            continue
        if direction is not None and not (0 <= direction <= 360):
            continue
        if speed_kt is None or direction is None:
            speed_kt, direction = None, None
        try:
            when = dt.datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
        except (KeyError, ValueError):
            continue
        if abs((when-cycle).total_seconds()) > window_minutes*60:
            continue
        station = (row.get("station") or "").strip().upper()
        if not station:
            continue
        # IEM reports station elevation in metres.
        elev = number(row, "elevation")
        elev_m = elev if elev is not None else 0.0
        if not (-500 <= elev_m <= 5000):
            continue
        # Station pressure from the altimeter setting (inHg) and elevation (m).
        alti = number(row, "alti")
        pres_pa = MISSING
        if alti is not None and 27.0 <= alti <= 32.0:
            pres_pa = 100.0 * ((alti * 33.8639) ** 0.190284 - 8.42288e-5 * elev_m) ** (1 / 0.190284)
        report = {
            "station": station, "lat": lat, "lon": lon, "elev_m": elev_m,
            "time": when, "temp_k": (temp_f-32.0)*5.0/9.0+273.15,
            "dew_k": (dew_f-32.0)*5.0/9.0+273.15 if dew_f is not None else MISSING,
            "wind_ms": speed_kt*0.514444 if speed_kt is not None else MISSING,
            "wind_dir": direction % 360.0 if direction is not None else MISSING,
            "pres_pa": pres_pa if elev is not None else MISSING,
            "valid_fields": 2 + (dew_f is not None) + (speed_kt is not None),
        }
        previous = reports.get(station)
        if previous is None or abs((when-cycle).total_seconds()) < abs((previous["time"]-cycle).total_seconds()):
            reports[station] = report
    return sorted(reports.values(), key=lambda r: r["station"])


def f20(value):
    return f"{value:20.5f}"


def i10(value):
    return f"{value:10d}"


def i7(value):
    return f"{value:7d}"


def f13(value):
    return f"{value:13.5f}"


def little_r_header(report):
    when = report["time"]
    # LITTLE_R uses fixed-width fields; do not insert separators.
    fields = [
        f20(report["lat"]), f20(report["lon"]),
        f'{report["station"]:<40.40}', f'{report["station"]:<40.40}',
        f'{"FM-15 METAR":<40.40}', f'{"IEM ASOS":<40.40}',
        f20(report["elev_m"]),
        i10(report["valid_fields"]), i10(0), i10(0), i10(1), i10(0),
        f'{"F":<10}', f'{"F":<10}', f'{"F":<10}',
        i10(int(when.timestamp())), i10(when.timetuple().tm_yday),
        f'{when:%Y%m%d%H%M%S}'.rjust(20),
    ]
    # SLP, reference pressure, ground temp, SST, PSFC, precip, max/min/night
    # temperatures, 3/24-h pressure tendency, cloud, ceiling, PW.
    for _ in range(14):
        fields.extend((f13(MISSING), i7(-88)))
    line = "".join(fields)
    if len(line) != 620:
        raise ValueError(f"LITTLE_R header must be 620 characters, got {len(line)}")
    return line


def little_r_data(report):
    # Without a measured pressure OBSPROC fills a standard-atmosphere value and
    # WRFDA ignores it. Wind is meteorological FROM direction.
    values = [
        report.get("pres_pa", MISSING), report["elev_m"], report["temp_k"], report["dew_k"],
        report["wind_ms"], report["wind_dir"], MISSING, MISSING,
        MISSING, MISSING,
    ]
    line = "".join(f13(v) + i7(0 if v != MISSING else -88) for v in values)
    return line


def write_little_r(reports, path: Path):
    lines = []
    for report in reports:
        lines.append(little_r_header(report))
        lines.append(little_r_data(report))
        # End-of-report record: pressure and height use the -777777 flag.
        ending = [-777777.0, -777777.0] + [MISSING]*8
        lines.append("".join(f13(v) + i7(-88 if v == MISSING else 0) for v in ending))
        lines.append(f'{report["valid_fields"]:7d}{0:7d}{0:7d}')
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="ascii")
    return len(lines)//4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycle", required=True, help="analysis time YYYYMMDDHH UTC")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--window-minutes", type=int, default=20)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    cycle = dt.datetime.strptime(args.cycle, "%Y%m%d%H").replace(tzinfo=UTC)
    if args.window_minutes < 1 or args.window_minutes > 60:
        parser.error("--window-minutes must be 1..60")

    if args.self_test:
        sample = {
            "station": "TEST", "lat": 33.0, "lon": -117.0, "elev_m": 100.0,
            "time": cycle, "temp_k": 293.15, "dew_k": 283.15,
            "wind_ms": 5.0, "wind_dir": 270.0, "valid_fields": 5,
        }
        assert len(little_r_header(sample)) == 620
        assert len(little_r_data(sample)) == 200
        assert write_little_r([sample], args.output) == 1
        print("LITTLE_R fixed-width self-test passed")
        return

    rows = []
    for network in NETWORKS:
        try:
            got = fetch_network(network, cycle, args.window_minutes)
            print(f"{network}: downloaded {len(got)} reports")
            rows.extend(got)
        except Exception as exc:
            print(f"::warning::{network} download failed: {exc}")
    reports = parse_reports(cycle, rows)
    if not reports:
        raise SystemExit("No valid in-domain METAR reports found; not creating empty input")
    count = write_little_r(reports, args.output)
    summary = {
        "cycle": args.cycle, "source": "Iowa Environmental Mesonet ASOS",
        "networks": list(NETWORKS), "window_minutes": args.window_minutes,
        "report_count": count, "stations": [r["station"] for r in reports],
        "bounds": {"south": BOUNDS[0], "north": BOUNDS[1], "west": BOUNDS[2], "east": BOUNDS[3]},
        "units": {"temperature": "K", "dewpoint": "K", "wind_speed": "m/s", "height": "m"},
    }
    args.output.with_suffix(".json").write_text(json.dumps(summary, indent=2)+"\n")
    print(f"Wrote {count} quality-controlled METAR reports to {args.output}")


if __name__ == "__main__":
    main()

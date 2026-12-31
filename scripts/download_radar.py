#!/usr/bin/env python3
"""Download the closest archived NEXRAD Level II volume for each SCWRF radar.

This is an ingestion/validation stage only. It does NOT convert Level II into
WRFDA ob.radar format and does not alter the operational WRF forecast.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

BUCKET = "https://unidata-nexrad-level2.s3.amazonaws.com/"
DEFAULT_SITES = ("KSOX", "KNKX", "KVTX", "KYUX", "KVBX", "KEYX", "KHNX", "KESX", "KMUX")
NAME_RE = re.compile(r"^(?P<site>[A-Z]{4})(?P<date>\d{8})_(?P<time>\d{6})(?:_V\d+)?(?:\.gz)?$")


def utc_cycle(value: str) -> dt.datetime:
    if not re.fullmatch(r"\d{10}", value):
        raise argparse.ArgumentTypeError("cycle must be YYYYMMDDHH in UTC")
    return dt.datetime.strptime(value, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)


def list_day(site: str, day: dt.date) -> list[dict]:
    prefix = f"{day:%Y/%m/%d}/{site}/"
    token = None
    objects: list[dict] = []
    while True:
        params = {"list-type": "2", "prefix": prefix}
        if token:
            params["continuation-token"] = token
        url = BUCKET + "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={"User-Agent": "SCWRF-NEXRAD/1.0"})
        with urllib.request.urlopen(request, timeout=45) as response:
            root = ET.fromstring(response.read())
        ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
        for item in root.findall("s3:Contents", ns):
            key = item.findtext("s3:Key", default="", namespaces=ns)
            size = int(item.findtext("s3:Size", default="0", namespaces=ns))
            name = key.rsplit("/", 1)[-1]
            match = NAME_RE.match(name)
            if not match or match.group("site") != site:
                continue
            stamp = dt.datetime.strptime(
                match.group("date") + match.group("time"), "%Y%m%d%H%M%S"
            ).replace(tzinfo=dt.timezone.utc)
            objects.append({"key": key, "name": name, "size": size, "time": stamp})
        truncated = root.findtext("s3:IsTruncated", default="false", namespaces=ns)
        if truncated.lower() != "true":
            break
        token = root.findtext("s3:NextContinuationToken", default="", namespaces=ns)
        if not token:
            raise RuntimeError(f"S3 listing for {site} {day} was truncated without a continuation token")
    return objects


def download(obj: dict, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    url = BUCKET + urllib.parse.quote(obj["key"], safe="/")
    request = urllib.request.Request(url, headers={"User-Agent": "SCWRF-NEXRAD/1.0"})
    temporary = destination.with_suffix(destination.suffix + ".part")
    try:
        with urllib.request.urlopen(request, timeout=120) as response, temporary.open("wb") as out:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                out.write(block)
        if temporary.stat().st_size != obj["size"]:
            raise RuntimeError(
                f"size mismatch for {obj['name']}: expected {obj['size']}, got {temporary.stat().st_size}"
            )
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycle", required=True, type=utc_cycle, help="HRRR analysis cycle YYYYMMDDHH UTC")
    parser.add_argument("--sites", nargs="+", default=DEFAULT_SITES, help="NEXRAD site IDs")
    parser.add_argument("--window-minutes", type=int, default=20,
                        help="maximum absolute scan-time offset from cycle (default: 20)")
    parser.add_argument("--out", type=Path, default=Path("radar-input"))
    args = parser.parse_args()

    if args.window_minutes < 1 or args.window_minutes > 120:
        parser.error("--window-minutes must be between 1 and 120")
    sites = tuple(dict.fromkeys(site.upper() for site in args.sites))
    if any(not re.fullmatch(r"[A-Z]{4}", site) for site in sites):
        parser.error("each radar site must be a four-letter ID")

    start = args.cycle - dt.timedelta(minutes=args.window_minutes)
    end = args.cycle + dt.timedelta(minutes=args.window_minutes)
    days = {start.date(), end.date(), args.cycle.date()}
    manifest = {
        "cycle": args.cycle.isoformat(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "source": "NOAA NEXRAD Level II archive (Unidata AWS Open Data)",
        "sites": [],
    }
    args.out.mkdir(parents=True, exist_ok=True)
    failures = []

    for site in sites:
        print(f"== {site}: searching scans from {start.isoformat()} to {end.isoformat()}")
        try:
            candidates = []
            for day in sorted(days):
                candidates.extend(list_day(site, day))
            candidates = [obj for obj in candidates if start <= obj["time"] <= end and obj["size"] > 0]
            if not candidates:
                print(f"WARNING: no scan found for {site} in the requested window")
                manifest["sites"].append({"site": site, "status": "no_scan"})
                continue
            # Select the scan closest to the HRRR cycle. If tied, prefer the earlier scan.
            chosen = min(candidates, key=lambda obj: (abs((obj["time"] - args.cycle).total_seconds()),
                                                       obj["time"] > args.cycle, obj["time"]))
            destination = args.out / site / chosen["name"]
            print(f"Downloading {chosen['name']} ({chosen['size'] / 1e6:.1f} MB)")
            download(chosen, destination)
            record = {
                "site": site,
                "status": "downloaded",
                "scan_time": chosen["time"].isoformat(),
                "offset_seconds_from_cycle": int((chosen["time"] - args.cycle).total_seconds()),
                "s3_key": chosen["key"],
                "file": str(destination),
                "size_bytes": chosen["size"],
                "url": BUCKET + urllib.parse.quote(chosen["key"], safe="/"),
            }
            manifest["sites"].append(record)
            print(f"OK {site}: offset {record['offset_seconds_from_cycle']} seconds")
        except (urllib.error.URLError, TimeoutError, ET.ParseError, RuntimeError, OSError) as exc:
            print(f"ERROR {site}: {exc}", file=sys.stderr)
            failures.append({"site": site, "error": str(exc)})
            manifest["sites"].append({"site": site, "status": "error", "error": str(exc)})

    manifest["failures"] = failures
    manifest_path = args.out / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    downloaded = sum(item.get("status") == "downloaded" for item in manifest["sites"])
    print(f"\nDownloaded {downloaded}/{len(sites)} radar volumes. Manifest: {manifest_path}")
    if downloaded == 0:
        return 2
    if failures:
        print(f"WARNING: {len(failures)} radar station(s) failed; continuing with {downloaded} usable station(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

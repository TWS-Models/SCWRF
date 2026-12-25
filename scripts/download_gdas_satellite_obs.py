#!/usr/bin/env python3
"""Download GDAS PREPBUFR and satellite-wind BUFR inputs for WRFDA AMV assimilation.

WRFDA 4.7.1 reads the global PREPBUFR file as ob.bufr and the additional
satellite wind dump as satwnd.bufr when ob_format=1 and use_satwnd_bufr=.true.
The files are intentionally kept out of the repository and used only in the
forecast runner's temporary assimilation directory.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod"
MAX_ATTEMPTS = 5
RETRYABLE = {408, 425, 429, 500, 502, 503, 504}


def download(url: str, destination: Path) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    last_error = None
    for attempt in range(MAX_ATTEMPTS):
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "SCWRF-WRFDA-Satellite/1.0", "Accept": "*/*"},
        )
        try:
            with urllib.request.urlopen(request, timeout=180) as response, temporary.open("wb") as out:
                while True:
                    block = response.read(1024 * 1024)
                    if not block:
                        break
                    out.write(block)
            size = temporary.stat().st_size
            with temporary.open("rb") as stream:
                prefix = stream.read(256)
            if size < 1024 or b"<html" in prefix.lower() or b"<!doctype" in prefix.lower():
                raise RuntimeError(f"download did not look like a BUFR file ({size} bytes)")
            temporary.replace(destination)
            return {"url": url, "file": destination.name, "bytes": size, "status": "downloaded"}
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in RETRYABLE or attempt == MAX_ATTEMPTS - 1:
                break
            retry_after = exc.headers.get("Retry-After")
            try:
                wait = max(float(retry_after), 15.0) if retry_after else 15.0 * (2 ** attempt)
            except (TypeError, ValueError):
                wait = 15.0 * (2 ** attempt)
            wait = min(wait, 180.0)
            print(f"::warning::GDAS returned HTTP {exc.code}; retrying in {wait:.0f}s")
            time.sleep(wait)
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
            last_error = exc
            if attempt == MAX_ATTEMPTS - 1:
                break
            wait = min(180.0, 15.0 * (2 ** attempt))
            print(f"::warning::GDAS download attempt {attempt + 1} failed: {exc}; retrying in {wait:.0f}s")
            time.sleep(wait)
    temporary.unlink(missing_ok=True)
    raise RuntimeError(f"failed to download {url}: {last_error}") from last_error


def download_any(urls: list[str], destination: Path) -> dict:
    errors = []
    for url in urls:
        try:
            return download(url, destination)
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            print(f"::warning::GDAS source path failed; trying alternate path: {url}")
    raise RuntimeError("all GDAS source paths failed: " + " | ".join(errors))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycle", required=True, help="GDAS cycle YYYYMMDDHH UTC")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    cycle = dt.datetime.strptime(args.cycle, "%Y%m%d%H")
    # Operational GDAS observation dumps are issued on 00/06/12/18Z cycles.
    # Their six-hour observation window is screened by WRFDA against the
    # requested HRRR analysis time, which may be 3 hours later.
    gdas_cycle = cycle.replace(hour=(cycle.hour // 6) * 6)
    day, hour = gdas_cycle.strftime("%Y%m%d"), gdas_cycle.strftime("%H")
    day_root = f"{BASE}/gdas.{day}"
    root = f"{day_root}/{hour}/atmos"
    products = {
        # NCEP publishes the unrestricted PREPBUFR file with the .nr suffix
        # at the date directory; retain an alternate layout for mirrors.
        "prepbufr": (
            [f"{day_root}/gdas.t{hour}z.prepbufr.nr",
             f"{root}/gdas.t{hour}z.prepbufr"],
            args.output_dir / "ob.bufr",
        ),
        # WRFDA's own 4.7.1 documentation specifies this /HH/atmos path.
        "satwnd": (
            [f"{root}/gdas.t{hour}z.satwnd.tm00.bufr_d",
             f"{day_root}/gdas.t{hour}z.satwnd.tm00.bufr_d"],
            args.output_dir / "satwnd.bufr",
        ),
    }
    report = {
        "requested_hrrr_cycle": args.cycle,
        "gdas_observation_cycle": gdas_cycle.strftime("%Y%m%d%H"),
        "source": "NOAA/NCEP GDAS",
        "products": {},
    }
    for name, (urls, path) in products.items():
        report["products"][name] = download_any(urls, path)
        print(f"{name}: downloaded {report['products'][name]['bytes']} bytes")
    report["status"] = "ready"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "satellite_amv_download_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

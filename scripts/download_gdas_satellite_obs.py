#!/usr/bin/env python3
"""Download RAP PREPBUFR and satellite-wind BUFR observations for WRFDA.

WRFDA 4.7.1 reads the RAP PREPBUFR file as ob.bufr and the additional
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

BASES = (
    "https://nomads.ncep.noaa.gov/pub/data/nccf/com/obsproc/prod",
    "https://ftpprd.ncep.noaa.gov/pub/data/nccf/com/obsproc/prod",
)
MAX_ATTEMPTS = 5
RETRYABLE = {404, 408, 425, 429, 500, 502, 503, 504}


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
            print(f"::warning::RAP returned HTTP {exc.code}; retrying in {wait:.0f}s")
            time.sleep(wait)
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
            last_error = exc
            if attempt == MAX_ATTEMPTS - 1:
                break
            wait = min(180.0, 15.0 * (2 ** attempt))
            print(f"::warning::RAP download attempt {attempt + 1} failed: {exc}; retrying in {wait:.0f}s")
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
            print(f"::warning::RAP source path failed; trying alternate path: {url}")
    raise RuntimeError("all RAP source paths failed: " + " | ".join(errors))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycle", required=True, help="analysis cycle YYYYMMDDHH UTC")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    cycle = dt.datetime.strptime(args.cycle, "%Y%m%d%H")
    # RAP observation dumps are hourly and posted about an hour after the cycle,
    # so they match the analysis time. ".nr" is the public, non-restricted set.
    day, hour = cycle.strftime("%Y%m%d"), cycle.strftime("%H")
    roots = [f"{base}/rap.{day}" for base in BASES]
    products = {
        "prepbufr": (
            [f"{root}/rap.t{hour}z.prepbufr.tm00.nr" for root in roots],
            args.output_dir / "ob.bufr",
        ),
        "satwnd": (
            [f"{root}/rap.t{hour}z.satwnd.tm00.bufr_d" for root in roots],
            args.output_dir / "satwnd.bufr",
        ),
    }
    report = {
        "requested_cycle": args.cycle,
        "source": "NOAA/NCEP RAP observation dump",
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

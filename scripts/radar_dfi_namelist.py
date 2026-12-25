#!/usr/bin/env python3
"""Turn on radar DFI (twice-DFI) in a rendered namelist.input.

  radar_dfi_namelist.py namelist.input YYYYMMDDHH [window_minutes]
"""
import datetime as dt, sys


def enable(text, cycle, window=20):
    start = dt.datetime.strptime(cycle, "%Y%m%d%H")
    # Backward to t0 - window, then forward to t0 + window/2.
    stops = {"bckstop": start - dt.timedelta(minutes=window),
             "fwdstop": start + dt.timedelta(minutes=window / 2)}
    lines = ["&dfi_control", " dfi_opt = 3,", " dfi_radar = 1,", " dfi_nfilter = 7,",
             f" dfi_cutoff_seconds = {window * 60},", " dfi_write_filtered_input = .false.,",
             " dfi_write_dfi_history = .false.,"]
    for name, when in stops.items():
        lines += [f" dfi_{name}_{unit} = {getattr(when, unit)},"
                  for unit in ("year", "month", "day", "hour", "minute", "second")]
    # WRF's radar code adds dry potential temperature, so moist theta must be off.
    assert text.count("&dynamics\n") == 1 and "use_theta_m" not in text
    text = text.replace("&dynamics\n", "&dynamics\n use_theta_m = 0,\n")
    return text + "\n".join(lines) + "\n/\n"


if __name__ == "__main__":
    path, cycle, *window = sys.argv[1:]
    text = open(path).read()
    open(path, "w").write(enable(text, cycle, *map(int, window)))

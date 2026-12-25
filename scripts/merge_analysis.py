#!/usr/bin/env python3
"""Copy a WRFDA analysis into wrfinput, keeping fields that WRFDA did not write."""
import sys

from netCDF4 import Dataset


def merge(analysis, wrfinput):
    with Dataset(analysis) as src, Dataset(wrfinput, "r+") as dst:
        src.set_auto_maskandscale(False)
        dst.set_auto_maskandscale(False)
        copied = 0
        for name, var in src.variables.items():
            if name in dst.variables and dst[name].shape == var.shape:
                dst[name][...] = var[...]
                copied += 1
        for required in ("U", "V", "T", "QVAPOR"):
            if required not in src.variables:
                raise ValueError(f"analysis is missing {required}")
    return copied


if __name__ == "__main__":
    print(f"merged {merge(*sys.argv[1:])} analysis fields into wrfinput")

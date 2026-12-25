#!/usr/bin/env python3
"""Fail if wrfinput or wrfbdy lacks non-zero water- and ice-friendly aerosols."""
import sys

import numpy as np
from netCDF4 import Dataset


def main(wrfinput, wrfbdy):
    bad = []
    with Dataset(wrfinput) as init, Dataset(wrfbdy) as bdy:
        for ds, names in ((init, ("QNWFA", "QNIFA")), (bdy, ("QNWFA_BXS", "QNIFA_BXS"))):
            for name in names:
                if name not in ds.variables or not np.nanmax(np.abs(ds[name][:])) > 0:
                    bad.append(name)
    if bad:
        print("missing or all-zero aerosol fields:", ", ".join(bad), file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))

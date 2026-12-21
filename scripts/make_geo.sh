#!/usr/bin/env bash
# One-time step: build static/geo_em.d01.nc (terrain, land use, soil) for the domain in
# config/domain.env, plus static/domain.png to eyeball it. Runs inside the wrf image with
# the repo at /work and the WPS_GEOG dataset at $GEOG_PATH (default /geog).
set -euo pipefail

REPO=${REPO:-/work}
# shellcheck source=lib.sh
source "$REPO/scripts/lib.sh"
# shellcheck source=../config/domain.env
source "$REPO/config/domain.env"

[[ -d $GEOG_PATH/topo_gmted2010_30s ]] || die "WPS_GEOG not found at $GEOG_PATH (expected $GEOG_PATH/topo_gmted2010_30s)"

W=$(mktemp -d)
cd "$W"
mkdir geogrid
cp /opt/WPS/geogrid/GEOGRID.TBL.ARW geogrid/GEOGRID.TBL

START_DATE=2000-01-01_00:00:00   # geogrid ignores the dates but the namelist needs them
END_DATE=$START_DATE
render "$REPO/config/namelist.wps.template" namelist.wps

/opt/WPS/geogrid.exe > geogrid.log 2>&1 || { tail -n 40 geogrid.log; die "geogrid failed"; }
grep -q 'Successful completion of geogrid' geogrid.log || { tail -n 40 geogrid.log; die "geogrid did not finish"; }

mkdir -p "$REPO/static"
cp geo_em.d01.nc "$REPO/static/"
python3 "$REPO/scripts/plot.py" geo --file geo_em.d01.nc --outdir "$REPO/static"
echo "wrote $REPO/static/geo_em.d01.nc and domain.png"

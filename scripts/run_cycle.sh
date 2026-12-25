#!/usr/bin/env bash
# One forecast cycle: HRRR native files -> WPS -> real.exe -> wrf.exe -> plots.
# Runs INSIDE the wrf image with the repo mounted at /work.
#
# Disk note: an HRRR native file expands to ~6 GB of WPS intermediate data per time,
# so WPS runs one time at a time (download -> ungrib -> metgrid -> delete) instead of
# unpacking all hours at once.
set -euo pipefail

REPO=${REPO:-/work}
# shellcheck source=lib.sh
source "$REPO/scripts/lib.sh"
# shellcheck source=../config/domain.env
source "$REPO/config/domain.env"

RUN=${RUN_DIR:-$REPO/run}
OUT=${OUT_DIR:-$REPO/out}
GEO_EM=$REPO/static/geo_em.d01.nc

ulimit -s unlimited 2>/dev/null || true
[[ -f $GEO_EM ]] || die "static/geo_em.d01.nc is missing - run the make-geo workflow once first"

# Refuse to use a stale geogrid built for a different DX/DY. This catches the
# common case where domain.env changed but make-geo was not rerun.
geo_header=$(ncdump -h "$GEO_EM") || die "could not inspect $GEO_EM"
geo_dx=$(awk -F= '/:DX[[:space:]]*=/ {gsub(/[ ;f]/,"",$2); print $2; exit}' <<< "$geo_header")
geo_dy=$(awk -F= '/:DY[[:space:]]*=/ {gsub(/[ ;f]/,"",$2); print $2; exit}' <<< "$geo_header")
[[ -n $geo_dx && -n $geo_dy ]] || die "could not read DX/DY from $GEO_EM"
awk -v actual="$geo_dx" -v expected="$DX" 'BEGIN {exit !(actual+0 == expected+0)}' || die "static geo_em DX=$geo_dx but config requires DX=$DX; run the make-geo workflow before forecasting"
awk -v actual="$geo_dy" -v expected="$DX" 'BEGIN {exit !(actual+0 == expected+0)}' || die "static geo_em DY=$geo_dy but config requires DY=$DX; run the make-geo workflow before forecasting"
for dim in "WEST-EAST $E_WE" "SOUTH-NORTH $E_SN"; do
  read -r name want <<< "$dim"
  have=$(awk -v key=":${name}_GRID_DIMENSION" '$1==key {print $3; exit}' <<< "$geo_header")
  [[ $have == "$want" ]] || die "static geo_em $name size is '$have' but config requires $want; run the make-geo workflow"
done
[[ $FCST_HOURS =~ ^[0-9]+$ ]] || die "FCST_HOURS must be an integer, got '$FCST_HOURS'"

# Experimental: MRMS reflectivity as latent heating during a digital filter.
export RADAR_DFI=${RADAR_DFI:-0}
MRMS3D=${MRMS3D:-$REPO/mrms3d.npz}
if [[ $RADAR_DFI == 1 && ${STAGE:-all} != wps ]]; then
  # A normal WRF build would run the filter and silently ignore the heating.
  [[ -f /opt/WRF/RADAR_DFI ]] || die "RADAR_DFI=1 needs an image built with DFI_RADAR=1"
  [[ -s $MRMS3D ]] || die "RADAR_DFI=1 but $MRMS3D is missing (run scripts/mrms_3d.py)"
fi

rm -rf "$RUN" "$OUT"
mkdir -p "$RUN/wps" "$RUN/wrf" "$OUT/logs"

collect_logs() {
  cp "$RUN"/wps/*.log "$OUT/logs/" 2>/dev/null || true
  cp "$RUN"/wrf/rsl.* "$RUN"/wrf/*.log "$OUT/logs/" 2>/dev/null || true
  cp "$RUN"/radar/*.log "$RUN"/radar/work/*.log "$OUT/logs/" 2>/dev/null || true
  cp "$RUN"/radar/rsl.error.conventional "$RUN"/radar/gts_omb_oma_01 "$OUT/logs/" 2>/dev/null || true
  cp "$RUN"/radar/output/obsproc.log "$RUN"/radar/output/obs.json "$OUT/logs/" 2>/dev/null || true
  cp "$RUN"/radar/input/manifest.json "$RUN"/radar/output/*.json "$OUT/logs/" 2>/dev/null || true
  cp "$RUN"/radar/input/satellite_amv_download_report.json "$OUT/logs/" 2>/dev/null || true
  cp "$RUN"/radar/output/ndbc_observations.jsonl "$OUT/logs/" 2>/dev/null || true
  cp "$RUN"/radar/output/ndbc_ob.ascii "$RUN"/radar/output/ndbc_obsproc.log "$RUN"/radar/output/ndbc_assimilation_report.json "$OUT/logs/" 2>/dev/null || true
}
trap collect_logs EXIT

# ---- pick the HRRR cycle ---------------------------------------------------
CYCLE=${CYCLE:-}
if [[ -z $CYCLE ]]; then
  CYCLE=$(pick_cycle) || die "no HRRR cycle with f${FCST_HOURS} on S3 in the last 5 hours"
fi
[[ $CYCLE =~ ^[0-9]{10}$ ]] || die "bad CYCLE '$CYCLE' (want YYYYMMDDHH)"
# Child stages (notably WRFDA radar assimilation) require the selected cycle.
export CYCLE
echo "== HRRR cycle $CYCLE, forecast length ${FCST_HOURS} h"

CYC_EPOCH=$(date -u -d "${CYCLE:0:4}-${CYCLE:4:2}-${CYCLE:6:2} ${CYCLE:8:2}:00:00" +%s)
END_EPOCH=$(( CYC_EPOCH + FCST_HOURS * 3600 ))
wps_time() { date -u -d "@$1" +%Y-%m-%d_%H:%M:%S; }

# ---- WPS: one time at a time -----------------------------------------------
cd "$RUN/wps"
mkdir -p geogrid metgrid
cp /opt/WPS/geogrid/GEOGRID.TBL.ARW geogrid/GEOGRID.TBL
cp /opt/WPS/metgrid/METGRID.TBL.ARW metgrid/METGRID.TBL
cp /opt/WPS/metgrid/gribmap.txt metgrid/ 2>/dev/null || true
# HRRR aerosols have no surface value. Copy the lowest model level down so they
# have the same number of levels as the other 3-D fields, as real.exe requires.
sed -i -E 's/^name=(QNWFA|QNIFA)[[:space:]]*$/&\n        fill_lev=200100:\1(1)/' metgrid/METGRID.TBL
[[ $(grep -cE 'fill_lev=200100:QN[WI]FA\(1\)' metgrid/METGRID.TBL) -eq 2 ]] || die "could not add aerosol surface fill to METGRID.TBL"
ln -s /opt/WPS/ungrib/Variable_Tables/Vtable.raphrrr Vtable   # HRRR native (hybrid) levels
cp "$GEO_EM" .

# STAGE: all (default), wps (only the hours in HOURS), or model (met_em from met-in/)
STAGE=${STAGE:-all}
hours=${HOURS:-$(seq 0 "$FCST_HOURS")}
[[ $STAGE != model ]] || hours=""
for fhr in $hours; do
  vt=$(wps_time $(( CYC_EPOCH + fhr * 3600 )))
  START_DATE=$vt
  END_DATE=$vt
  render "$REPO/config/namelist.wps.template" namelist.wps

  url=$(hrrr_url "$CYCLE" "$fhr")
  echo "== f$(printf '%02d' "$fhr") $vt  <- $url"
  curl -fsS --retry 3 --retry-delay 5 --retry-connrefused -o GRIBFILE.AAA "$url"
  add_soil "$CYCLE" "$fhr" GRIBFILE.AAA

  /opt/WPS/ungrib.exe > "ungrib_f${fhr}.log" 2>&1 || { tail -n 30 "ungrib_f${fhr}.log"; die "ungrib failed at f${fhr}"; }
  grep -q 'Successful completion of ungrib' "ungrib_f${fhr}.log" || die "ungrib did not finish at f${fhr}"

  /opt/WPS/metgrid.exe > "metgrid_f${fhr}.log" 2>&1 || { tail -n 30 "metgrid_f${fhr}.log"; die "metgrid failed at f${fhr}"; }
  grep -q 'Successful completion of metgrid' "metgrid_f${fhr}.log" || die "metgrid did not finish at f${fhr}"

  rm -f GRIBFILE.AAA ./HRRR:*
done
if [[ $STAGE == model ]]; then
  for t in "$REPO"/met-in/*.tar; do tar -xf "$t"; done
  n=$(ls met_em.d01.*.nc | wc -l)
  (( n == FCST_HOURS + 1 )) || die "expected $(( FCST_HOURS + 1 )) met_em files, got $n"
fi
ls met_em.d01.*.nc > /dev/null || die "no met_em files were produced"
if [[ $STAGE == wps ]]; then
  tar -cf "$REPO/met.tar" met_em.d01.*.nc
  exit 0
fi

# ---- real.exe + wrf.exe ----------------------------------------------------
cd "$RUN/wrf"
for f in /opt/WRF/run/*; do
  b=${f##*/}
  [[ $b == namelist.input ]] || ln -sf "$f" .
done
ln -s ../wps/met_em.d01.*.nc .

first=$(ls met_em.d01.*.nc | head -n1)
# num_metgrid_levels is a netCDF dimension; NUM_METGRID_SOIL_LEVELS is a global attribute.
hdr=$(ncdump -h "$first")
NUM_METGRID_LEVELS=$(awk 'tolower($1)=="num_metgrid_levels" {print $3; exit}' <<< "$hdr")
NUM_METGRID_SOIL_LEVELS=$(awk 'toupper($1)==":NUM_METGRID_SOIL_LEVELS" {print $3; exit}' <<< "$hdr")
if [[ -z $NUM_METGRID_LEVELS || -z $NUM_METGRID_SOIL_LEVELS ]]; then
  grep -i -E 'metgrid|soil|st_layers|sm_layers' <<< "$hdr" || true
  die "could not read level counts from $first (levels='${NUM_METGRID_LEVELS}' soil='${NUM_METGRID_SOIL_LEVELS}')"
fi
echo "== met_em levels: $NUM_METGRID_LEVELS, soil levels: $NUM_METGRID_SOIL_LEVELS"

RUN_HOURS=$FCST_HOURS
START_YEAR=$(date -u -d "@$CYC_EPOCH" +%Y);  START_MONTH=$(date -u -d "@$CYC_EPOCH" +%-m)
START_DAY=$(date -u -d "@$CYC_EPOCH" +%-d);  START_HOUR=$(date -u -d "@$CYC_EPOCH" +%-H)
END_YEAR=$(date -u -d "@$END_EPOCH" +%Y);    END_MONTH=$(date -u -d "@$END_EPOCH" +%-m)
END_DAY=$(date -u -d "@$END_EPOCH" +%-d);    END_HOUR=$(date -u -d "@$END_EPOCH" +%-H)
render "$REPO/config/namelist.input.template" namelist.input
[[ $RADAR_DFI != 1 ]] || python3 "$REPO/scripts/radar_dfi_namelist.py" namelist.input "$CYCLE" "${DFI_WINDOW_MINUTES:-20}"

echo "== real.exe"
mpirun -np 1 ./real.exe > real.log 2>&1 || true
grep -q 'SUCCESS COMPLETE REAL_EM INIT' rsl.error.0000 || { tail -n 30 rsl.error.0000 || true; die "real.exe failed"; }

# Missing aerosols would not stop WRF (Thompson substitutes a generic profile),
# so check that HRRR's reached both the initial and boundary files.
python3 "$REPO/scripts/check_aerosols.py" wrfinput_d01 wrfbdy_d01 || die "HRRR aerosols did not reach WRF"

# Mandatory NEXRAD radial-velocity assimilation: WRF must never start from the
# unadjusted HRRR analysis if radar data or WRFDA processing is unavailable.
echo "== mandatory NEXRAD / WRFDA radial-velocity assimilation"
bash "$REPO/scripts/run_wrfda_radar.sh"

# After WRFDA, so that merging the analysis cannot overwrite the heating.
if [[ $RADAR_DFI == 1 ]]; then
  python3 "$REPO/scripts/mrms_heating.py" wrfinput_d01 "$MRMS3D" "$CYCLE" || die "could not add MRMS heating"
fi

# Optional historical WRFDA handoff. Disabled for scheduled/normal forecasts.
# Preserve the exact initial and boundary conditions produced by real.exe before
# wrf.exe advances or otherwise changes the run directory.
if [[ ${SAVE_WRFDA_INPUTS:-0} == 1 || ${SAVE_WRFDA_INPUTS:-false} == true ]]; then
  echo "== preserving WRFDA initialization files"
  INIT_OUT="$OUT/initialization"
  mkdir -p "$INIT_OUT"
  for required in wrfinput_d01 wrfbdy_d01 namelist.input; do
    [[ -s "$required" ]] || die "requested WRFDA artifact but $required is missing/empty"
    cp -L "$required" "$INIT_OUT/$required"
  done
  {
    echo "cycle=$CYCLE"
    echo "forecast_hours=$FCST_HOURS"
    echo "created_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "wrf_version=4.7.1"
    echo "domain_dx_m=$DX"
    echo "domain_e_we=$E_WE"
    echo "domain_e_sn=$E_SN"
    echo "domain_e_vert=$E_VERT"
    echo "initial_condition=HRRR via WPS/metgrid/real.exe"
  } > "$INIT_OUT/metadata.txt"
  (cd "$INIT_OUT" && sha256sum wrfinput_d01 wrfbdy_d01 namelist.input > SHA256SUMS)
  echo "== WRFDA initialization bundle saved to $INIT_OUT"
fi

# Thompson microphysics (mp_physics=8) computes these lookup tables at startup
# unless the files exist. They depend only on the WRF build, so keep them
# between runs.
TABLE_DIR=$REPO/cache/thompson
TABLES=(qr_acr_qg_V4.dat qr_acr_qsV2.dat freezeH2O.dat)
for t in "${TABLES[@]}"; do
  [[ ! -s $TABLE_DIR/$t ]] || cp "$TABLE_DIR/$t" .
done

NP=${NP:-$(nproc)}
echo "== wrf.exe on $NP ranks"
SECONDS=0
mpirun -np "$NP" ./wrf.exe > wrf.log 2>&1 || true
grep -q 'SUCCESS COMPLETE WRF' rsl.error.0000 || { tail -n 30 rsl.error.0000 || true; die "wrf.exe failed"; }
# The patched WRF image adds two fields. Warn if they are missing, but never
# throw away a finished forecast over two map layers.
missing=0
for f in "$RUN"/wrf/wrfout_d01_*; do
  [[ -s $f ]] || continue
  hdr=$(ncdump -h "$f")
  for var in UP_HELI_0_3KM_MAX LTG_RATE_MAX_1H; do
    grep -Eq "^[[:space:]]*(float|double)[[:space:]]+$var\\(" <<< "$hdr" || { echo "::warning::$var is missing from $f (is the WRF image up to date?)"; missing=1; }
  done
done
(( missing )) || echo "== native 0-3 km UH and 1h lightning fields verified in wrfout"
echo "== wrf.exe finished in $((SECONDS / 60)) min ($SECONDS s)"
awk '/Timing for main/ {s += $(NF-2); n++} END {if (n) printf "== %d time steps, %.0f s total, %.2f s per step\n", n, s, s/n}' rsl.error.0000
grep 'table computation' rsl.error.0000 || echo "== no table computation timing in the log"

# Save only after a successful run, so a partial file is never cached.
mkdir -p "$TABLE_DIR"
for t in "${TABLES[@]}"; do
  [[ ! -s $t ]] || cp "$t" "$TABLE_DIR/$t"
done

# ---- keep the raw NetCDF output --------------------------------------------
# Colons are not allowed in uploaded artifact file names, so 00:00:00 becomes 00-00-00.
echo "== copying wrfout files to $OUT/wrfout"
mkdir -p "$OUT/wrfout"
for f in "$RUN"/wrf/wrfout_d01_*; do
  cp "$f" "$OUT/wrfout/$(basename "${f//:/-}")"
done

# ---- plots -----------------------------------------------------------------
echo "== plotting"
python3 "$REPO/scripts/plot.py" fcst --wrfout "$RUN"/wrf/wrfout_d01_* --outdir "$OUT/site" --cycle "$CYCLE"
[[ -n ${SKIP_TILES:-} ]] || python3 "$REPO/scripts/tiles.py" "$OUT/site/map" "$RUN"/wrf/wrfout_d01_* || echo "map layers failed"
echo "== done: $OUT/site"

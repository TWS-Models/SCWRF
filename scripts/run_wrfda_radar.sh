#!/usr/bin/env bash
# Mandatory NEXRAD radial-velocity assimilation. Called after real.exe and before wrf.exe.
set -euo pipefail

: "${CYCLE:?CYCLE must be YYYYMMDDHH}"
source "${REPO:-/work}/scripts/lib.sh"
REPO=${REPO:-/work}
WRF_DIR=${WRF_DIR:-$REPO/run/wrf}
RADAR_DIR=${RADAR_DIR:-$REPO/run/radar}
source "$REPO/config/domain.env"

# The workflow passes true/false; manual runs may pass 1/0.
for flag in ENABLE_METAR_ASSIMILATION ENABLE_NDBC_ASSIMILATION ENABLE_SATELLITE_AMV_ASSIMILATION; do
  case "${!flag:-0}" in
    1|true) export "$flag=1" ;;
    *)      export "$flag=0" ;;
  esac
done
RADAR_PYTHON=/opt/radar-venv/bin/python
[[ -x "$RADAR_PYTHON" ]] || die "Radar Python environment is missing; rebuild the WRF image."
"$RADAR_PYTHON" -c "import radarx, xradar, xarray, netCDF4" || die "Radar Python dependencies are incomplete; rebuild the WRF image."

mkdir -p "$RADAR_DIR/input" "$RADAR_DIR/output" "$RADAR_DIR/work"
cd "$RADAR_DIR"

# GDAS PREPBUFR includes conventional reports and satellite-derived winds.
# WRFDA reads PREPBUFR + the additional satwnd BUFR directly in this mode.
if [[ "${ENABLE_SATELLITE_AMV_ASSIMILATION:-0}" == "1" ]]; then
  echo "== downloading GDAS PREPBUFR and satellite AMV BUFR for $CYCLE"
  if python3 "$REPO/scripts/download_gdas_satellite_obs.py" \
    --cycle "$CYCLE" --output-dir "$RADAR_DIR/input"; then
    export ENABLE_METAR_ASSIMILATION=0 ENABLE_NDBC_ASSIMILATION=0
    echo "::notice::Satellite BUFR mode supplies conventional reports; separate METAR/NDBC LITTLE_R assimilation is disabled."
  else
    echo "::warning::GDAS observations unavailable; continuing with radar + METAR, without satellite AMVs"
    export ENABLE_SATELLITE_AMV_ASSIMILATION=0 ENABLE_METAR_ASSIMILATION=1 ENABLE_NDBC_ASSIMILATION=0
  fi
fi

# Public buoy observations are ingested and QC'd independently of MADIS.
# They are staged as normalized JSONL until the WRFDA conventional-observation
# converter is validated; never label downloaded buoy data as assimilated.
echo "== ingesting public NOAA NDBC buoy/C-MAN observations"
python3 "$REPO/scripts/ingest_ndbc_obs.py" \
  --cycle "$CYCLE" --output-dir "$RADAR_DIR/output" \
  --window-minutes "${NDBC_WINDOW_MINUTES:-60}" \
  --bounds "$NDBC_SOUTH" "$NDBC_NORTH" "$NDBC_WEST" "$NDBC_EAST" || echo "::warning::NDBC ingestion failed; continuing with radar analysis"

if [[ "${ENABLE_NDBC_ASSIMILATION:-0}" == "1" ]]; then
  if [[ "${ENABLE_METAR_ASSIMILATION:-0}" == "1" ]]; then
    die "Enable either NDBC or METAR conventional assimilation, not both; combined OBSPROC stream is not validated yet."
  fi
  if ! bash "$REPO/scripts/run_wrfda_ndbc.sh" || [[ ! -s "$RADAR_DIR/output/ndbc_ob.ascii" ]]; then
    echo "::warning::No usable NDBC observations; continuing without buoy assimilation"
    export ENABLE_NDBC_ASSIMILATION=0
  fi
fi

echo "== downloading available NEXRAD Level II scans for $CYCLE"
set +e
"$RADAR_PYTHON" "$REPO/scripts/download_radar.py" --cycle "$CYCLE" --out "$RADAR_DIR/input"
download_rc=$?
set -e
if [[ $download_rc -ne 0 ]]; then
  cat "$RADAR_DIR/input/manifest.json" 2>/dev/null || true
  die "No usable NEXRAD Level II radar station is available; refusing baseline forecast."
fi

echo "== converting available radar volumes to WRFDA ob.radar"
"$RADAR_PYTHON" "$REPO/scripts/make_radar_observations.py" \
  --cycle "$CYCLE" \
  --input-dir "$RADAR_DIR/input" \
  --wrfinput "$WRF_DIR/wrfinput_d01" \
  --output "$RADAR_DIR/output/ob.radar"
test -s "$RADAR_DIR/output/ob.radar" || die "Radar converter produced no ob.radar file"
grep -q '^TOTAL NUMBER = *[1-9]' "$RADAR_DIR/output/ob.radar" || die "ob.radar contains no usable radar sites"

# Conventional surface observations are opt-in until the isolated smoke test
# confirms OBSPROC and the combined radar + conventional WRFDA analysis.
if [[ "${ENABLE_METAR_ASSIMILATION:-0}" == "1" ]]; then
  if ! bash "$REPO/scripts/run_wrfda_metar.sh"; then
    echo "::warning::METAR processing failed; continuing with radar only"
    export ENABLE_METAR_ASSIMILATION=0
  fi
fi

WORK="$RADAR_DIR/work"
rm -rf "$WORK"
mkdir -p "$WORK"
cp -a /opt/WRFDA/run/. "$WORK/"
cp /opt/WRFDA/var/run/be.dat.cv3 "$WORK/be.dat"
cp /opt/WRFDA/var/build/da_wrfvar.exe "$WORK/da_wrfvar.exe"
cp "$WRF_DIR/wrfinput_d01" "$WORK/fg"
cp "$WRF_DIR/wrfbdy_d01" "$WORK/wrfbdy_d01"
cp "$RADAR_DIR/output/ob.radar" "$WORK/ob.radar"
if [[ "${ENABLE_SATELLITE_AMV_ASSIMILATION:-0}" == "1" ]]; then
  test -s "$RADAR_DIR/input/ob.bufr" || die "GDAS PREPBUFR is missing"
  test -s "$RADAR_DIR/input/satwnd.bufr" || die "GDAS satellite-wind BUFR is missing"
  cp "$RADAR_DIR/input/ob.bufr" "$WORK/ob.bufr"
  cp "$RADAR_DIR/input/satwnd.bufr" "$WORK/satwnd.bufr"
  cp "$RADAR_DIR/input/satellite_amv_download_report.json" "$WORK/"
fi
if [[ "${ENABLE_METAR_ASSIMILATION:-0}" == "1" ]]; then
  test -s "$RADAR_DIR/output/ob.ascii" || die "METAR assimilation enabled but ob.ascii is missing"
  cp "$RADAR_DIR/output/ob.ascii" "$WORK/ob.ascii"
  cp "$RADAR_DIR/output/obs.json" "$WORK/metar-observation-report.json"
fi
if [[ "${ENABLE_NDBC_ASSIMILATION:-0}" == "1" ]]; then
  test -s "$RADAR_DIR/output/ndbc_ob.ascii" || die "NDBC assimilation enabled but ndbc_ob.ascii is missing"
  cp "$RADAR_DIR/output/ndbc_ob.ascii" "$WORK/ob.ascii"
  cp "$RADAR_DIR/output/ndbc_report.json" "$WORK/ndbc-observation-report.json"
fi
cp "$RADAR_DIR/input/manifest.json" "$WORK/radar-manifest.json"
cp "$RADAR_DIR/output/ob.report.json" "$WORK/radar-observation-report.json"

python3 - "$WORK/namelist.input" "$CYCLE" "$DX" "$E_WE" "$E_SN" "$E_VERT" "$SF_SURFACE_PHYSICS" "$NUM_SOIL_LAYERS" "$BE_TUNING" <<'PY'
import datetime as dt
import os
import sys
path, cycle_text, dx, e_we, e_sn, e_vert, lsm, soil_layers, be_tuning = sys.argv[1:]
use_satellite = os.environ.get("ENABLE_SATELLITE_AMV_ASSIMILATION", "0") == "1"
ob_format = 1 if use_satellite else 2
use_satwnd = ".true." if use_satellite else ".false."
cycle = dt.datetime.strptime(cycle_text, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
stamp = lambda t: t.strftime("%Y-%m-%d_%H:%M:%S.0000")
start, end = cycle - dt.timedelta(minutes=20), cycle + dt.timedelta(minutes=20)
theta = " use_theta_m = 0,\n" if os.environ.get("RADAR_DFI") == "1" else ""  # match the model
use_buoy = ".true." if os.environ.get("ENABLE_NDBC_ASSIMILATION", "0") == "1" else ".false."
text = f"""&wrfvar1
 var4d = .false.,
 print_detail_radar = .true.,
 print_detail_obs = .true.,
/
&wrfvar2
 analysis_accu = 1200,
/
&wrfvar3
 ob_format = {ob_format},
/
&wrfvar4
 use_radarobs = .true.,
 use_radar_rv = .true.,
 use_radar_rf = .false.,
 use_radar_rhv = .false.,
 use_radar_rqv = .false.,
 use_buoyobs = {use_buoy},
 use_geoamvobs = .true.,
 use_polaramvobs = .true.,
 use_satwnd_bufr = {use_satwnd},
/
&wrfvar5
/
&wrfvar6
 max_ext_its = 1,
 ntmax = 50,
 orthonorm_gradient = .true.,
/
&wrfvar7
 cv_options = 3,
 as1 = {be_tuning},
 as2 = {be_tuning},
 as3 = {be_tuning},
 as4 = {be_tuning},
 as5 = {be_tuning},
 cloud_cv_options = 0,
/
&wrfvar8
/
&wrfvar9
/
&wrfvar10
 test_transforms = .false.,
 test_gradient = .false.,
/
&wrfvar11
/
&wrfvar12
/
&wrfvar13
/
&wrfvar14
/
&wrfvar15
/
&wrfvar16
/
&wrfvar17
/
&wrfvar18
 analysis_date = "{stamp(cycle)}",
/
&wrfvar19
/
&wrfvar20
/
&wrfvar21
 time_window_min = "{stamp(start)}",
/
&wrfvar22
 time_window_max = "{stamp(end)}",
/
&time_control
 start_year = {cycle.year},
 start_month = {cycle.month},
 start_day = {cycle.day},
 start_hour = {cycle.hour},
 end_year = {cycle.year},
 end_month = {cycle.month},
 end_day = {cycle.day},
 end_hour = {cycle.hour},
/
&fdda
/
&domains
 e_we = {e_we},
 e_sn = {e_sn},
 e_vert = {e_vert},
 dx = {dx}.,
 dy = {dx}.,
/
&dfi_control
/
&tc
/
&physics
 mp_physics = 8,
 ra_lw_physics = 4,
 ra_sw_physics = 4,
 sf_sfclay_physics = 5,
 sf_surface_physics = {lsm},
 bl_pbl_physics = 5,
 cu_physics = 0,
 num_soil_layers = {soil_layers},
/
&scm
/
&dynamics
{theta}/
&bdy_control
/
&grib2
/
&fire
/
&namelist_quilt
/
&perturbation
/
"""
open(path, "w").write(text)
PY

cd "$WORK"
test -x ./da_wrfvar.exe
test -s fg && test -s wrfbdy_d01 && test -s ob.radar && test -s be.dat
ulimit -s unlimited || true
echo "== running WRFDA 3DVAR radial-velocity assimilation"
grep -Fq "use_radar_rv = .true.," namelist.input || die "WRFDA radial-velocity assimilation is disabled"
# Reflectivity is off: it needs cv_options 5 or 7 with a domain-specific be.dat.
set +e
mpirun -np 1 ./da_wrfvar.exe > wrfda.log 2>&1
rc=$?
[[ $rc -eq 0 ]] || tail -n 30 rsl.error.0000 wrfda.log
if [[ ( $rc -ne 0 || ! -s wrfvar_output ) && -s ob.ascii ]]; then
  cp rsl.error.0000 "$RADAR_DIR/rsl.error.conventional" 2>/dev/null
  echo "::warning::WRFDA failed with surface/buoy observations; retrying with radar velocity only"
  rm -f ob.ascii wrfvar_output rsl.out.* rsl.error.*
  sed -i 's/use_buoyobs = .true.,/use_buoyobs = .false.,/' namelist.input
  export ENABLE_METAR_ASSIMILATION=0 ENABLE_NDBC_ASSIMILATION=0
  mpirun -np 1 ./da_wrfvar.exe > wrfda.log 2>&1
  rc=$?
  [[ $rc -eq 0 ]] || tail -n 30 rsl.error.0000
fi
set -e
if [[ $rc -ne 0 ]]; then tail -n 100 wrfda.log || true; die "WRFDA exited with status $rc"; fi
if [[ ! -s wrfvar_output ]]; then tail -n 100 wrfda.log || true; die "WRFDA did not create wrfvar_output"; fi
# The analysis changed the initial state, so the lateral boundary tendencies
# from real.exe no longer match it. Recompute them before wrf.exe runs.
cat > parame.in <<'EOT'
&control_param
 da_file            = './wrfvar_output',
 wrf_bdy_file       = './wrfbdy_d01',
 wrf_input          = './fg',
 domain_id          = 1,
 update_lateral_bdy = .true.,
 update_low_bdy     = .false.,
 update_lsm         = .false.,
 iswater            = 17,
/
EOT
/opt/WRFDA/var/build/da_update_bc.exe > update_bc.log 2>&1 || { tail -n 40 update_bc.log; die "da_update_bc failed"; }
grep -q 'Update_bc completed successfully' update_bc.log || { tail -n 40 update_bc.log; die "da_update_bc did not finish"; }
cp update_bc.log "$RADAR_DIR/update_bc.log"
cp wrfbdy_d01 "$WRF_DIR/wrfbdy_d01"
# WRFDA runs with standard Thompson and does not write the aerosol fields, so
# copy its analysis into the original initial file instead of replacing it.
python3 "$REPO/scripts/merge_analysis.py" wrfvar_output "$WRF_DIR/wrfinput_d01" || die "could not merge the WRFDA analysis"
cp wrfda.log "$RADAR_DIR/wrfda.log"
# Observation counts WRFDA actually used, by type.
if [[ -s gts_omb_oma_01 ]]; then
  cp gts_omb_oma_01 "$RADAR_DIR/"
  echo "== observation types in the WRFDA analysis:"
  grep -Ei 'radar|metar|buoy|geoamv|polaramv|satwnd' gts_omb_oma_01 || echo "(none listed; check gts_omb_oma_01)"
fi
cp rsl.out.* rsl.error.* "$RADAR_DIR/" 2>/dev/null || true
cp wrfvar_output "$RADAR_DIR/wrfvar_output"
if [[ "${ENABLE_NDBC_ASSIMILATION:-0}" == "1" ]]; then
  python3 - "$RADAR_DIR/output/ndbc_report.json" "$RADAR_DIR/output/ndbc_assimilation_report.json" <<'PY'
import json, sys
src, dst = sys.argv[1:]
try:
    report = json.load(open(src))
except Exception:
    report = {"source": "NOAA NDBC"}
report["assimilation_status"] = "WRFDA analysis completed with NDBC ob.ascii supplied; individual accepted-observation count must be confirmed from WRFDA diagnostics"
report["wrfda_input"] = "ob.ascii"
report["wrfda_log"] = "wrfda.log"
json.dump(report, open(dst, "w"), indent=2)
PY
fi
echo "== WRFDA assimilation complete; radar-adjusted analysis installed as wrfinput_d01"

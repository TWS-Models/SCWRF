#!/usr/bin/env bash
# Experimental public NDBC buoy/C-MAN conventional-observation assimilation.
set -euo pipefail
: "${CYCLE:?CYCLE must be YYYYMMDDHH}"
REPO=${REPO:-/work}
RADAR_DIR=${RADAR_DIR:-$REPO/run/radar}
OUT="$RADAR_DIR/output"
WORK="$RADAR_DIR/ndbc-work"
source "$REPO/config/domain.env"
mkdir -p "$OUT"
rm -rf "$WORK"
mkdir -p "$WORK"
test -s "$OUT/ndbc_observations.jsonl" || {
  echo "No normalized NDBC observations; skipping buoy assimilation"
  exit 0
}
python3 "$REPO/scripts/prepare_ndbc_little_r.py" \
  --input "$OUT/ndbc_observations.jsonl" --output "$WORK/obs.little_r"
test -s "$WORK/obs.little_r" || { echo "NDBC LITTLE_R converter produced no data"; exit 1; }
test -x /opt/WRFDA/var/obsproc/obsproc.exe || {
  echo "WRFDA OBSPROC executable missing"; exit 1;
}
cp /opt/WRFDA/var/obsproc/obserr.txt "$WORK/obserr.txt"
cp /opt/WRFDA/var/obsproc/msfc.tbl "$WORK/msfc.tbl"
cp /opt/WRFDA/var/obsproc/obsproc.exe "$WORK/obsproc.exe"
python3 - "$WORK/namelist.obsproc" "$CYCLE" "${NDBC_WINDOW_MINUTES:-60}" "$REF_LAT" "$REF_LON" "$TRUELAT1" "$TRUELAT2" "$E_SN" "$E_WE" "$DX" <<'PY'
import datetime as dt
import sys
path, text, window, ref_lat, ref_lon, true1, true2, e_sn, e_we, dx = sys.argv[1:]
cycle = dt.datetime.strptime(text, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
window = int(window)
stamp = lambda t: t.strftime("%Y-%m-%d_%H:%M:%S")
start, end = cycle-dt.timedelta(minutes=window), cycle+dt.timedelta(minutes=window)
namelist = f"""&record1
 obs_gts_filename = 'obs.little_r',
 obs_err_filename = 'obserr.txt',
 fg_format = 'WRF',
 gts_from_mmm_archive = .false.,
/
&record2
 time_window_min = '{stamp(start)}',
 time_analysis = '{stamp(cycle)}',
 time_window_max = '{stamp(end)}',
/
&record3
 max_number_of_obs = 20000,
 fatal_if_exceed_max_obs = .true.,
/
&record4
 qc_test_vert_consistency = .true.,
 qc_test_convective_adj = .true.,
 qc_test_above_lid = .true.,
 remove_above_lid = .true.,
 domain_check_h = .false.,
 Thining_SATOB = .false.,
 Thining_SSMI = .false.,
 Thining_QSCAT = .false.,
/
&record5
 print_gts_read = .true.,
 print_duplicate_loc = .true.,
 print_duplicate_time = .true.,
 print_uncomplete = .true.,
/
&record6
 ptop = 5000.0,
 base_pres = 100000.0,
 base_temp = 300.0,
 base_lapse = 50.0,
 base_strat_temp = 215.0,
 base_tropo_pres = 20000.0,
/
&record7
 iproj = 1,
 phic = {float(ref_lat)},
 xlonc = {float(ref_lon)},
 truelat1 = {float(true1)},
 truelat2 = {float(true2)},
 moad_cen_lat = {float(ref_lat)},
 standard_lon = {float(ref_lon)},
/
&record8
 idd = 1,
 maxnes = 1,
 nestix = {int(e_sn)},
 nestjx = {int(e_we)},
 dis = {float(dx) / 1000.0},
 numc = 1,
 nesti = 1,
 nestj = 1,
/
&record9
 output_ob_format = 2,
 write_buoy = .true.,
 write_metar = .false.,
 write_synop = .false.,
 write_ship = .false.,
 write_sound = .false.,
 write_pilot = .false.,
 write_amdar = .false.,
 write_airep = .false.,
 write_profl = .false.,
 write_satob = .false.,
/
&record10
 wind_sd = .false.,
/
"""
open(path, "w").write(namelist)
PY
cd "$WORK"
ulimit -s unlimited || true
obsproc_rc=0
./obsproc.exe > obsproc.log 2>&1 || obsproc_rc=$?
for f in obs_gts_*.3DVAR; do [[ -s $f ]] && cp "$f" ob.ascii; done
# Preserve diagnostics even when OBSPROC rejects every report. This is
# essential for diagnosing projection/domain failures in CI.
cp obsproc.log "$OUT/ndbc_obsproc.log" 2>/dev/null || true
cp obs_gts_read.diag "$OUT/ndbc_obs_gts_read.diag" 2>/dev/null || true
cp namelist.obsproc "$OUT/ndbc_namelist.obsproc" 2>/dev/null || true
cp obs.little_r "$OUT/ndbc_obs.little_r" 2>/dev/null || true
if [[ $obsproc_rc -ne 0 ]]; then
  tail -n 100 obsproc.log
  exit "$obsproc_rc"
fi
test -s ob.ascii || { tail -n 100 obsproc.log; echo "OBSPROC did not create ob.ascii"; exit 1; }
cp ob.ascii "$OUT/ndbc_ob.ascii"
echo "== NDBC OBSPROC output: $(wc -l < "$OUT/ndbc_ob.ascii") lines"

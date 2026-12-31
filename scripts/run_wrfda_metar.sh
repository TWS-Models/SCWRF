#!/usr/bin/env bash
# Optional conventional METAR assimilation preparation. Called by the radar
# WRFDA stage only when ENABLE_METAR_ASSIMILATION=1.
set -euo pipefail
: "${CYCLE:?CYCLE must be YYYYMMDDHH}"
REPO=${REPO:-/work}
RADAR_DIR=${RADAR_DIR:-$REPO/run/radar}
OUT="$RADAR_DIR/output"
WORK="$RADAR_DIR/metar-work"
# Use the exact operational WRF grid, not a guessed placeholder domain.
source "$REPO/config/domain.env"
mkdir -p "$OUT"
rm -rf "$WORK"
mkdir -p "$WORK"
echo "== downloading and QC'ing ASOS/METAR reports for $CYCLE"
rm -f "$OUT/obs.little_r"
if [[ "${ENABLE_METAR_ASSIMILATION:-1}" == "1" ]]; then
  python3 "$REPO/scripts/prepare_metar_obs.py" \
    --cycle "$CYCLE" --output "$OUT/obs.little_r" \
    --window-minutes "${METAR_WINDOW_MINUTES:-20}" || echo "::warning::no airport reports"
fi
if [[ "${ENABLE_NDBC_ASSIMILATION:-0}" == "1" && -s "$OUT/ndbc_observations.jsonl" ]]; then
  if python3 "$REPO/scripts/prepare_ndbc_little_r.py" \
    --input "$OUT/ndbc_observations.jsonl" --output "$WORK/ndbc.little_r"; then
    cat "$WORK/ndbc.little_r" >> "$OUT/obs.little_r"
  else
    echo "::warning::buoy conversion failed"
  fi
fi
test -s "$OUT/obs.little_r" || { echo "No LITTLE_R station reports"; exit 1; }
test -x /opt/WRFDA/var/obsproc/obsproc.exe || {
  echo "WRFDA OBSPROC executable missing; rebuild the WRF image"; exit 1;
}
cp /opt/WRFDA/var/obsproc/obserr.txt "$WORK/obserr.txt"
cp /opt/WRFDA/var/obsproc/msfc.tbl "$WORK/msfc.tbl"
cp /opt/WRFDA/var/obsproc/obsproc.exe "$WORK/obsproc.exe"
cp "$OUT/obs.little_r" "$WORK/obs.little_r"
python3 - "$WORK/namelist.obsproc" "$CYCLE" "${METAR_WINDOW_MINUTES:-20}" "$REF_LAT" "$REF_LON" "$TRUELAT1" "$TRUELAT2" "$E_SN" "$E_WE" "$DX" <<'PY'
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
 write_metar = .true.,
/
&record10
 wind_sd = .false.,
/
"""
open(path, "w").write(namelist)
PY
cd "$WORK"
ulimit -s unlimited || true
./obsproc.exe > obsproc.log 2>&1 || { tail -n 100 obsproc.log; exit 1; }
for f in obs_gts_*.3DVAR; do [[ -s $f ]] && cp "$f" ob.ascii; done
test -s ob.ascii || { tail -n 100 obsproc.log; echo "OBSPROC did not create ob.ascii"; exit 1; }
cp ob.ascii "$OUT/ob.ascii"
cp obsproc.log "$OUT/obsproc.log"
echo "== OBSPROC created $(wc -l < "$OUT/ob.ascii") lines of WRFDA conventional observations"

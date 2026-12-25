#!/usr/bin/env bash
# End-to-end synthetic NDBC -> LITTLE_R -> WRFDA OBSPROC smoke test.
set -euo pipefail
REPO=${REPO:-/work}
CYCLE=${CYCLE:-2026122400}
RADAR_DIR=${RADAR_DIR:-$REPO/run/radar}
OUT="$RADAR_DIR/output"
mkdir -p "$OUT"
rm -f "$OUT/ndbc_observations.jsonl" "$OUT/ndbc_ob.ascii" "$OUT/ndbc_obsproc.log" "$OUT/ndbc_obs_gts_read.diag"
cat > "$OUT/ndbc_observations.jsonl" <<'JSONL'
{"source":"NDBC","platform_type":"buoy_or_cman","station":"46025","latitude":33.76,"longitude":-119.05,"time":"2026-12-24T00:00:00Z","air_temperature_K":291.15,"dewpoint_K":284.15,"wind_direction_deg":270.0,"wind_speed_ms":5.2,"sea_level_pressure_hPa":1013.2,"qc":"synthetic_smoke_test","assimilation_status":"test_only"}
JSONL
echo "== synthetic NDBC OBSPROC smoke test: cycle=$CYCLE"
bash "$REPO/scripts/run_wrfda_ndbc.sh"
test -s "$OUT/ndbc_ob.ascii" || { echo "OBSPROC produced no NDBC ob.ascii"; exit 1; }
if ! grep -R -q "46025" "$OUT/ndbc_ob.ascii" "$OUT/ndbc_obsproc.log" "$OUT/ndbc_obs_gts_read.diag" 2>/dev/null; then
  echo "OBSPROC output/logs do not show synthetic station 46025; inspect diagnostics."
  exit 1
fi
echo "PASS: synthetic station 46025 was found in OBSPROC output or diagnostics."
wc -l "$OUT/ndbc_ob.ascii"

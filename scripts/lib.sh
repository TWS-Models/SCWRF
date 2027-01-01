#!/usr/bin/env bash
# Shared helpers; sourced by run_cycle.sh and make_geo.sh.

die() { echo "ERROR: $*" >&2; exit 1; }

# Every @TOKEN@ a template may contain. Only variables that are set get substituted;
# any token left over after rendering is treated as an error.
TEMPLATE_VARS=(
  START_DATE END_DATE GEOG_PATH BC_INTERVAL_S
  DX E_WE E_SN E_VERT DZBOT TIME_STEP REF_LAT REF_LON TRUELAT1 TRUELAT2
  RUN_HOURS HISTORY_INTERVAL
  SF_SURFACE_PHYSICS NUM_SOIL_LAYERS SF_URBAN_PHYSICS
  ADAPTIVE_DT MAX_TIME_STEP RADT MP_PHYSICS
  START_YEAR START_MONTH START_DAY START_HOUR
  END_YEAR END_MONTH END_DAY END_HOUR
  NUM_METGRID_LEVELS NUM_METGRID_SOIL_LEVELS
)

# render TEMPLATE OUTPUT
render() {
  local tpl=$1 out=$2 v
  local -a args=()
  for v in "${TEMPLATE_VARS[@]}"; do
    [[ -n ${!v+x} ]] || continue
    args+=(-e "s|@${v}@|${!v}|g")
  done
  sed "${args[@]}" "$tpl" > "$out"
  if grep -n '@[A-Z_][A-Z_]*@' "$out"; then
    die "unrendered tokens left in $out (see lines above)"
  fi
}

# URL of a RAP 13-km native-level (hybrid) file: rap_url YYYYMMDDHH FHR
# RAP's awp130bgrb product provides native hybrid-level fields and soil data.
# It does not provide HRRR QNWFA/QNIFA; Thompson uses its built-in aerosol profile.
# Hours beyond 21 on a cycle that stops at f21 come from the extended cycle
# (03/09/15/21Z, out to 51 h) before it, at the same valid time.
rap_url() {
  local cycle=$1 fhr=$2 back epoch
  if (( fhr > 21 && 10#${cycle:8:2} % 6 != 3 )); then
    back=$(( (10#${cycle:8:2} + 3) % 6 ))
    (( back )) || back=6
    epoch=$(date -u -d "${cycle:0:8} ${cycle:8:2}:00:00" +%s)
    cycle=$(date -u -d "@$(( epoch - back * 3600 ))" +%Y%m%d%H)
    fhr=$(( fhr + back ))
  fi
  local ymd=${cycle:0:8} hh=${cycle:8:2} ff
  printf -v ff '%02d' "$fhr"
  echo "https://noaa-rap-pds.s3.amazonaws.com/rap.${ymd}/rap.t${hh}z.awp130bgrbf${ff}.grib2"
}

# Newest RAP cycle (UTC, YYYYMMDDHH) whose last needed forecast hour is already on S3.
pick_cycle() {
  local off c h now_hour base_hour base_day base_epoch
  # Align to an exact operational cycle boundary before searching backward.
  now_hour=$(date -u +%H)
  base_hour=$((10#$now_hour))
  base_day=$(date -u +%Y%m%d)
  base_epoch=$(date -u -d "${base_day} ${base_hour}:00:00" +%s)
  for off in 0 1 2 3 4 5; do
    c=$(date -u -d "@$((base_epoch - off * 3600))" +%Y%m%d%H)
    h=${FCST_HOURS:-12}
    if curl -fsSI --max-time 20 --retry 2 --retry-delay 3 "$(rap_url "$c" "$h")" >/dev/null 2>&1; then
      echo "$c"
      return 0
    fi
  done
  return 1
}

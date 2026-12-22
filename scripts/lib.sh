#!/usr/bin/env bash
# Shared helpers; sourced by run_cycle.sh and make_geo.sh.

die() { echo "ERROR: $*" >&2; exit 1; }

# Every @TOKEN@ a template may contain. Only variables that are set get substituted;
# any token left over after rendering is treated as an error.
TEMPLATE_VARS=(
  START_DATE END_DATE GEOG_PATH BC_INTERVAL_S
  DX E_WE E_SN E_VERT TIME_STEP REF_LAT REF_LON TRUELAT1 TRUELAT2
  RUN_HOURS HISTORY_INTERVAL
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

# URL of an HRRR native-level (wrfnat) file: hrrr_url YYYYMMDDHH FHR
hrrr_url() {
  local ymd=${1:0:8} hh=${1:8:2} ff
  printf -v ff '%02d' "$2"
  echo "https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.${ymd}/conus/hrrr.t${hh}z.wrfnatf${ff}.grib2"
}

# Append HRRR soil temp/moisture (from wrfprs): add_soil YYYYMMDDHH FHR GRIBFILE
add_soil() {
  local url idx ranges r
  local -a get=(curl -fsS --retry 3 --retry-delay 5 --retry-connrefused)
  url=$(hrrr_url "$1" "$2")
  url=${url/wrfnat/wrfprs}
  idx=$("${get[@]}" "$url.idx") || die "could not fetch $url.idx"
  ranges=$(awk -F: '
    want {print start "-" $2-1; want=0}
    $4=="TSOIL" || $4=="SOILW" {start=$2; want=1}
    END {if (want) print start "-"}' <<< "$idx")
  [[ $(wc -w <<< "$ranges") -eq 18 ]] || die "expected 18 soil records in $url"
  for r in $ranges; do
    "${get[@]}" -r "$r" -o soil.part "$url" || die "soil download failed ($r)"
    cat soil.part >> "$3"
  done
  rm -f soil.part
}

# Newest HRRR cycle (UTC, YYYYMMDDHH) whose last needed forecast hour is already on S3.
pick_cycle() {
  local off c h
  for off in 1 2 3 4 5 6; do
    c=$(date -u -d "$((off * 3)) hours ago" +%Y%m%d%H)
    case "${c:8:2}" in
      00|06|12|18) h=12 ;;
      03|09|15|21) h=6 ;;
      *) continue ;;
    esac
    if curl -fsSI --max-time 20 --retry 2 --retry-delay 3 "$(hrrr_url "$c" "$h")" >/dev/null 2>&1; then
      echo "$c"
      return 0
    fi
  done
  return 1
}

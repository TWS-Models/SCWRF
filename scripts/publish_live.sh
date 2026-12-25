#!/usr/bin/env bash
# Runs on the Actions host beside the model; pushes progress, maps and compact NetCDF to live.
set -uo pipefail
LOG=run/wrf/rsl.error.0000
mkdir -p live_out live_out/netcdf
done_frames=0
REMOTE="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"

# Keep one local clone so later live updates are incremental instead of
# re-uploading every NetCDF file and map tile on every two-minute refresh.
rm -rf /tmp/pub
git init -q -b live /tmp/pub
git -C /tmp/pub remote add origin "$REMOTE"
git -C /tmp/pub fetch -q origin live && git -C /tmp/pub reset --hard -q FETCH_HEAD || true

while true; do
  finished=0; [[ -f /tmp/wrf_exit ]] && finished=1
  stage="Preparing input data"; pct=0
  if [[ -f $LOG ]]; then
    stage="Initializing"
    mapfile -t files < <(grep -o 'Writing wrfout_d01_[0-9_:-]*' "$LOG" | awk '{print $2}' | awk '!seen[$0]++')
    now=$(grep 'Timing for main' "$LOG" | tail -n1 | grep -o '[0-9-]\{10\}_[0-9:]\{8\}' | head -n1)
    hours=$(awk '$1=="run_hours" {gsub(/[^0-9]/,"",$3); print $3}' run/wrf/namelist.input)
    if [[ -n $now && ${#files[@]} -gt 0 && ${hours:-0} -gt 0 ]]; then
      start=${files[0]#wrfout_d01_}
      pct=$(( 100 * ($(date -u -d "${now/_/ }" +%s) - $(date -u -d "${start/_/ }" +%s)) / (hours * 3600) ))
      (( pct > 100 )) && pct=100
      (( pct < 0 )) && pct=0
      stage="Running model"
    fi
    if (( ${#files[@]} > done_frames )); then
      cycle=$(date -u -d "${files[0]:11:10} ${files[0]:22:2}:00" +%Y%m%d%H)
      if [[ ! -s live_out/observations/report.json ]] || ! grep -q "\"cycle\": \"$cycle\"" live_out/observations/report.json; then
        docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -v "$PWD":/work "$IMAGE" \
          python3 /work/scripts/export_surface_observations.py --cycle "$cycle" --output-dir /work/live_out/observations --window-minutes 90 || echo "surface observation export failed"
      fi
      docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -e MPLCONFIGDIR=/tmp -v "$PWD":/work "$IMAGE" \
        python3 /work/scripts/plot.py fcst --cycle "$cycle" \
        --outdir /work/live_out --wrfout "${files[@]/#//work/run/wrf/}" || echo "plot generation failed"
      docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -v "$PWD":/work "$IMAGE" \
        python3 /work/scripts/export_netcdf.py --outdir /work/live_out/netcdf --cycle "$cycle" "${files[@]/#//work/run/wrf/}" || echo "NetCDF export failed"
      docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -e MPLCONFIGDIR=/tmp -v "$PWD":/work "$IMAGE" \
        python3 /work/scripts/tiles.py /work/live_out/map "${files[@]/#//work/run/wrf/}" || echo "map layers failed"
      done_frames=${#files[@]}
    fi
  fi
  if (( finished )); then
    if [[ $(cat /tmp/wrf_exit) == 0 ]]; then stage="Complete"; pct=100; else stage="Run failed"; fi
  fi

  find /tmp/pub -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
  cp live_out/*.png /tmp/pub/ 2>/dev/null || true
  cp live_out/index.html /tmp/pub/forecast.html 2>/dev/null || true
  cp web/live.html /tmp/pub/index.html 2>/dev/null || true
  cp web/live.html /tmp/pub/live.html 2>/dev/null || true
  mkdir -p /tmp/pub/map /tmp/pub/netcdf /tmp/pub/observations
  cp live_out/observations/* /tmp/pub/observations/ 2>/dev/null || true
  cp live_out/map/*.png /tmp/pub/map/ 2>/dev/null || true
  cp live_out/map/layers.json live_out/map/index.html /tmp/pub/map/ 2>/dev/null || true
  cp live_out/netcdf/*.nc live_out/netcdf/manifest.json /tmp/pub/netcdf/ 2>/dev/null || true
  printf '{"stage":"%s","percent":%d,"frames":%d,"updated":%d,"run":"%s","netcdf_files":%d}\n' \
    "$stage" "$pct" "$done_frames" "$(date +%s)" "$GITHUB_RUN_NUMBER" "$(find live_out/netcdf -maxdepth 1 -name 'scwrf_f*.nc' | wc -l)" > /tmp/pub/status.json
  git -C /tmp/pub add -A
  if ! git -C /tmp/pub diff --cached --quiet; then
    git -C /tmp/pub -c user.name=wrf-bot -c user.email=wrf-bot@users.noreply.github.com commit -qm live
    git -C /tmp/pub push -q -u origin live || echo "live push failed"
  fi

  (( finished )) && break
  sleep 120
done

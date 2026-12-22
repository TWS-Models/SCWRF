#!/usr/bin/env bash
# Runs on the Actions host beside the model; pushes progress and frames to the "live" branch.
set -uo pipefail
LOG=run/wrf/rsl.error.0000
mkdir -p live_out
done_frames=0

while true; do
  finished=0; [[ -f /tmp/wrf_exit ]] && finished=1
  stage="Preparing input data"; pct=0
  if [[ -f $LOG ]]; then
    stage="Initializing"
    mapfile -t files < <(grep -o 'Writing wrfout_d01_[0-9_:-]*' "$LOG" | awk '{print $2}')
    now=$(grep 'Timing for main' "$LOG" | tail -n1 | grep -o '[0-9-]\{10\}_[0-9:]\{8\}' | head -n1)
    hours=$(awk '$1=="run_hours" {gsub(/[^0-9]/,"",$3); print $3}' run/wrf/namelist.input)
    if [[ -n $now && ${#files[@]} -gt 0 && ${hours:-0} -gt 0 ]]; then
      start=${files[0]#wrfout_d01_}
      pct=$(( 100 * ($(date -u -d "${now/_/ }" +%s) - $(date -u -d "${start/_/ }" +%s)) / (hours * 3600) ))
      stage="Running model"
    fi
    if (( ${#files[@]} > done_frames )); then
      docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -e MPLCONFIGDIR=/tmp -v "$PWD":/work "$IMAGE" \
        python3 /work/scripts/plot.py fcst --cycle "$(date -u -d "${files[0]:11:10} ${files[0]:22:2}:00" +%Y%m%d%H)" \
        --outdir /work/live_out --wrfout "${files[@]/#//work/run/wrf/}" && done_frames=${#files[@]}
      docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -e MPLCONFIGDIR=/tmp -v "$PWD":/work "$IMAGE" \
        python3 /work/scripts/tiles.py /work/live_out/map "${files[@]/#//work/run/wrf/}" || echo "map layers failed"
    fi
  fi
  if (( finished )); then
    if [[ $(cat /tmp/wrf_exit) == 0 ]]; then stage="Complete"; pct=100; else stage="Run failed"; fi
  fi

  rm -rf /tmp/pub && git init -q -b live /tmp/pub
  cp live_out/*.png /tmp/pub/ 2>/dev/null
  mkdir -p /tmp/pub/map && cp live_out/map/{*.png,layers.json} /tmp/pub/map/ 2>/dev/null
  printf '{"stage":"%s","percent":%d,"frames":%d,"updated":%d,"run":"%s"}\n' \
    "$stage" "$pct" "$done_frames" "$(date +%s)" "$GITHUB_RUN_NUMBER" > /tmp/pub/status.json
  git -C /tmp/pub add -A
  git -C /tmp/pub -c user.name=wrf-bot -c user.email=wrf-bot@users.noreply.github.com commit -qm live
  git -C /tmp/pub push -qf "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" live || echo "live push failed"

  (( finished )) && break
  sleep 120
done

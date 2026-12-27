#!/usr/bin/env bash
# Publish progress without disturbing the last completed forecast. A new cycle
# is staged privately and becomes live only after wrf.exe exits successfully.
set -uo pipefail
LOG=run/wrf/rsl.error.0000
mkdir -p live_out live_out/netcdf frame_data
done_frames=0
active_path=""
REMOTE="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"

rm -rf /tmp/pub
git init -q -b live /tmp/pub
git -C /tmp/pub remote add origin "$REMOTE"
git -C /tmp/pub fetch -q origin live && git -C /tmp/pub reset --hard -q FETCH_HEAD || true
mkdir -p /tmp/pub/runs
[[ -s /tmp/pub/index.html ]] || cp web/live.html /tmp/pub/index.html 2>/dev/null || true
[[ -s /tmp/pub/live.html ]] || cp web/live.html /tmp/pub/live.html 2>/dev/null || true
latest_path=""
if [[ -s /tmp/pub/latest.json ]]; then
  latest_path=$(python3 -c 'import json; print(json.load(open("/tmp/pub/latest.json")).get("path",""))' 2>/dev/null || true)
fi
latest_cycle=""
if [[ -s /tmp/pub/latest.json ]]; then
  latest_cycle=$(python3 -c 'import json; print(json.load(open("/tmp/pub/latest.json")).get("cycle",""))' 2>/dev/null || true)
fi

publish_status() {
  local stage="$1" pct="$2" active="$3" frames="$4"
  python3 - "$stage" "$pct" "$active" "$frames" "$latest_cycle" "$latest_path" "$active_path" "$GITHUB_RUN_NUMBER" <<'PY'
import json,sys,time
stage,pct,active,frames,latest_cycle,latest_path,active_path,run=sys.argv[1:]
data={"stage":stage,"percent":int(pct),"frames":int(frames),"updated":int(time.time()),
      "run":run,"active_cycle":active,"latest_cycle":latest_cycle,
      "latest_path":latest_path,"active_path":active_path,
      "has_completed_run":bool(latest_path)}
for key,path in (("netcdf_files",latest_path),("active_netcdf_files",active_path)):
    try:
        manifest=json.load(open("/tmp/pub/"+path+"netcdf/manifest.json"))
        data[key]=len(manifest.get("files",[]))
    except Exception: data[key]=0
json.dump(data,open("/tmp/pub/status.json","w"))
PY
}

sync_progress() {
  local cycle="$1" day="${1:0:8}" hour="${1:8:2}"
  active_path="in_progress/$day/${hour}z/"
  mkdir -p "/tmp/pub/$active_path"
  cp -a live_out/. "/tmp/pub/$active_path/"
  printf '{"cycle":"%s","run":"%s","updated_utc":"%s"}\n' "$cycle" "$GITHUB_RUN_NUMBER" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "/tmp/pub/$active_path/progress.json"
}

push_live() {
  git -C /tmp/pub add -A
  if ! git -C /tmp/pub diff --cached --quiet; then
    git -C /tmp/pub -c user.name=wrf-bot -c user.email=wrf-bot@users.noreply.github.com commit -qm live
    git -C /tmp/pub push -q -u origin live || echo "live push failed"
  fi
}

publish_completed_run() {
  local cycle="$1"
  local day="${cycle:0:8}" hour="${cycle:8:2}" folder stage
  folder="runs/$day/${hour}z"
  stage="/tmp/pub/runs/$day/.${hour}z-staging-${GITHUB_RUN_NUMBER}"
  rm -rf "$stage"
  mkdir -p "$stage"
  cp -a live_out/. "$stage/"
  cp web/live.html "$stage/live.html" 2>/dev/null || true
  # Do not replace a good run with a partial export.
  [[ -s "$stage/index.html" && -s "$stage/netcdf/manifest.json" && -s "$stage/map/layers.json" ]] || {
    echo "::warning::Completed model lacks required forecast/map/NetCDF products; retaining previous live run"
    rm -rf "$stage"
    return 1
  }
  printf '{"cycle":"%s","completed_utc":"%s","run":"%s"}\n' "$cycle" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$GITHUB_RUN_NUMBER" > "$stage/cycle.json"

  # Atomic directory replacement: the old cycle remains until the new staging
  # directory is complete. A same-cycle retry cannot expose a half-written run.
  mkdir -p "/tmp/pub/runs/$day"
  if [[ -d "/tmp/pub/$folder" ]]; then
    mv "/tmp/pub/$folder" "/tmp/pub/$folder.previous"
  fi
  mv "$stage" "/tmp/pub/$folder"
  rm -rf "/tmp/pub/$folder.previous"

  latest_path="$folder/"
  latest_cycle="$cycle"
  rm -rf "/tmp/pub/in_progress/$day/${hour}z"
  active_path=""
  python3 - "$folder" "$cycle" <<'PY'
import json,sys,time
path,cycle=sys.argv[1:]
json.dump({"path":path+"/","cycle":cycle,"completed":int(time.time())},
          open("/tmp/pub/latest.json","w"),indent=2)
PY

  # Keep the newest and immediately previous completed forecast. Older cycles
  # are pruned only now, after this forecast is safely in its final folder.
  python3 - <<'PY'
import json,os,shutil
root="/tmp/pub/runs"
entries=[]
for day in os.listdir(root):
    dp=os.path.join(root,day)
    if not os.path.isdir(dp): continue
    for hour in os.listdir(dp):
        p=os.path.join(dp,hour)
        if os.path.isdir(p) and os.path.isfile(os.path.join(p,"cycle.json")):
            entries.append((os.path.getmtime(os.path.join(p,"cycle.json")),p,day,hour))
entries.sort(reverse=True)
keep=entries[:2]
for _,p,_,_ in entries[2:]:
    shutil.rmtree(p)
for day in os.listdir(root):
    dp=os.path.join(root,day)
    if os.path.isdir(dp) and not os.listdir(dp): os.rmdir(dp)
json.dump([{"path":os.path.relpath(p,"/tmp/pub")+"/","day":d,"cycle_folder":h}
           for _,p,d,h in keep],open("/tmp/pub/runs.json","w"),indent=2)
PY

  # Refresh root-level compatibility paths only after archive commit is staged.
  find /tmp/pub -maxdepth 1 -type f \( -name 't2_f*.png' -o -name 'wind_f*.png' -o -name 'precip_f*.png' -o -name 'refl_f*.png' \) -delete
  rm -rf /tmp/pub/map /tmp/pub/netcdf /tmp/pub/observations
  mkdir -p /tmp/pub/map /tmp/pub/netcdf /tmp/pub/observations
  cp -a "/tmp/pub/$folder/." /tmp/pub/ 2>/dev/null || true
  cp "/tmp/pub/$folder/index.html" /tmp/pub/forecast.html 2>/dev/null || true
  cp web/live.html /tmp/pub/index.html 2>/dev/null || true
  cp web/live.html /tmp/pub/live.html 2>/dev/null || true
}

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
      cycle="${CYCLE:-$(date -u -d "${files[0]:11:10} ${files[0]:22:2}:00" +%Y%m%d%H)}"
      if [[ ! -s live_out/observations/report.json ]] || ! grep -q "\"cycle\": \"$cycle\"" live_out/observations/report.json; then
        docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -v "$PWD":/work "$IMAGE" \
          python3 /work/scripts/export_surface_observations.py --cycle "$cycle" --output-dir /work/live_out/observations --window-minutes 60 || echo "surface observation export failed"
      fi
      docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -e MPLCONFIGDIR=/tmp -v "$PWD":/work "$IMAGE" \
        python3 /work/scripts/plot.py fcst --cycle "$cycle" --outdir /work/live_out --wrfout "${files[@]/#//work/run/wrf/}" || echo "plot generation failed"
      docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -v "$PWD":/work "$IMAGE" \
        python3 /work/scripts/export_netcdf.py --outdir /work/live_out/netcdf --cycle "$cycle" "${files[@]/#//work/run/wrf/}" || echo "NetCDF export failed"
      docker run --rm --cpu-shares 128 --user "$(id -u):$(id -g)" -e MPLCONFIGDIR=/tmp -e FRAME_DATA_DIR=/work/frame_data -v "$PWD":/work "$IMAGE" \
        python3 /work/scripts/tiles.py /work/live_out/map "${files[@]/#//work/run/wrf/}" || echo "map layers failed"
      sync_progress "$cycle"
      python3 scripts/publish_modeldata.py SCWRF "$cycle" running || echo "ModelData frame upload failed"
      done_frames=${#files[@]}
    fi
  fi

  active_cycle="${CYCLE:-unknown}"
  if (( finished )); then
    rc=$(cat /tmp/wrf_exit)
    if [[ "$rc" == 0 ]]; then
      stage="Finalizing completed run"; pct=100
      cycle="${CYCLE:-}"
      if [[ ! "$cycle" =~ ^[0-9]{10}$ && -f $LOG ]]; then
        first=$(grep -o 'Writing wrfout_d01_[0-9_:-]*' "$LOG" | head -n1 | awk '{print $2}')
        [[ -n "$first" ]] && cycle=$(date -u -d "${first#wrfout_d01_}" +%Y%m%d%H)
      fi
      if [[ "$cycle" =~ ^[0-9]{10}$ ]] && publish_completed_run "$cycle"; then
        stage="Complete"; pct=100
      else
        stage="Model finished; publication incomplete, previous run retained"; pct=100
      fi
    else
      stage="Run failed; previous completed forecast retained"
    fi
  fi
  publish_status "$stage" "$pct" "$active_cycle" "$done_frames"
  push_live
  if (( finished )); then
    final=failed; [[ "$(cat /tmp/wrf_exit)" == 0 ]] && final=complete
    python3 scripts/publish_modeldata.py SCWRF "$CYCLE" "$final" || echo "ModelData frame upload failed"
    break
  fi
  sleep 120
done

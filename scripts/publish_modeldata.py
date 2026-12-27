#!/usr/bin/env python3
"""Push the frames made so far to ModelData.  publish_modeldata.py MODEL CYCLE STATUS

Frames go to the main branch, one folder per model:
  <model>/latest.json             newest cycle and its status
  <model>/runs/<cycle>/map/       PNG frames and layers.json
  <model>/runs/<cycle>/data/      numeric grids (see frame_data.py)
The two newest cycles are kept.
"""
import glob
import json
import os
import random
import shutil
import subprocess
import sys
import time

model, cycle, status = sys.argv[1:4]
token = os.environ.get("MODELDATA_TOKEN")
remote = os.environ.get("MODELDATA_REMOTE") or (
    token and f"https://x-access-token:{token}@github.com/Temecula-Weather-Service/ModelData.git")
if not remote:
    sys.exit("::warning::MODELDATA_TOKEN is not set; frames not sent to ModelData")

work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), f"modeldata-{model}")
stamp = work + ".last-push"
# Limit pushes during a run; the final status is always sent.
if status == "running" and os.path.exists(stamp) and \
        time.time() - os.path.getmtime(stamp) < int(os.environ.get("MODELDATA_MIN_SECONDS", "600")):
    sys.exit(0)


def git(*args, check=True):
    return subprocess.run(["git", "-C", work, *args], check=check).returncode


if not os.path.isdir(os.path.join(work, ".git")):
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--filter=blob:none", "--no-checkout",
                    "-b", "main", remote, work], check=True)
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    git("sparse-checkout", "set", model)

def stage():
    runs = os.path.join(work, model, "runs")
    run = os.path.join(runs, cycle)
    copied = 0
    for source, dest, patterns in (("live_out/map", "map", ("*.png", "layers.json")),
                                   ("frame_data", "data", ("*.json.gz", "grid.json"))):
        os.makedirs(os.path.join(run, dest), exist_ok=True)
        for pattern in patterns:
            for path in glob.glob(os.path.join(source, pattern)):
                shutil.copy(path, os.path.join(run, dest))
                copied += 1
    summary = {"model": model, "cycle": cycle, "status": status, "updated": int(time.time()),
               "path": f"{model}/runs/{cycle}/"}
    for path in (os.path.join(run, "status.json"), os.path.join(work, model, "latest.json")):
        with open(path, "w") as f:
            json.dump(summary, f)
    others = sorted(c for c in os.listdir(runs) if c != cycle)
    for old in others[:-1]:
        shutil.rmtree(os.path.join(runs, old))
    return copied


# Other models push to main too: start from its newest commit and retry.
for attempt in range(8):
    git("fetch", "-q", "--depth", "1", "origin", "main")
    git("reset", "-q", "--hard", "FETCH_HEAD")
    copied = stage()
    git("add", "-A", "--", model)
    git("commit", "-q", "--allow-empty", "-m", f"{model} {cycle} frames")
    if git("push", "-q", "origin", "HEAD:main", check=False) == 0:
        break
    time.sleep(random.uniform(1, 10))
else:
    sys.exit("::warning::Could not push frames to ModelData main")
open(stamp, "w").close()
print(f"ModelData main: {model} {cycle} {status}, {copied} files")

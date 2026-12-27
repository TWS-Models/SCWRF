#!/usr/bin/env python3
"""Push the frames made so far to ModelData.  publish_modeldata.py MODEL CYCLE STATUS

Each model has its own branch, frames-<model>, holding a single commit that is
replaced on every update, so ModelData's history does not grow with each frame.
  latest.json                     newest cycle and its status
  runs/<cycle>/map/               PNG frames and layers.json
  runs/<cycle>/data/              numeric grids (see frame_data.py)
The two newest cycles are kept.
"""
import glob
import json
import os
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

branch = f"frames-{model.lower()}"
work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), branch)


def git(*args, check=True):
    return subprocess.run(["git", "-C", work, *args], check=check).returncode


if not os.path.isdir(os.path.join(work, ".git")):
    os.makedirs(work, exist_ok=True)
    git("init", "-q")
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    git("remote", "add", "origin", remote)
    found = git("ls-remote", "--exit-code", "origin", f"refs/heads/{branch}", check=False)
    if found == 0:
        git("fetch", "-q", "--depth", "1", "origin", branch)
        git("checkout", "-q", "-B", branch, "FETCH_HEAD")
    elif found == 2:  # the branch does not exist yet
        git("checkout", "-q", "--orphan", branch)
    else:  # could not reach ModelData: retry from scratch next time
        shutil.rmtree(work)
        sys.exit("::warning::Could not reach ModelData")

run = os.path.join(work, "runs", cycle)
copied = 0
for source, dest, patterns in (("live_out/map", "map", ("*.png", "layers.json")),
                               ("frame_data", "data", ("*.json.gz", "grid.json"))):
    os.makedirs(os.path.join(run, dest), exist_ok=True)
    for pattern in patterns:
        for path in glob.glob(os.path.join(source, pattern)):
            shutil.copy(path, os.path.join(run, dest))
            copied += 1

summary = {"model": model, "cycle": cycle, "status": status, "updated": int(time.time()),
           "path": f"runs/{cycle}/"}
for path in (os.path.join(run, "status.json"), os.path.join(work, "latest.json")):
    with open(path, "w") as f:
        json.dump(summary, f)

runs = os.path.join(work, "runs")
others = sorted(c for c in os.listdir(runs) if c != cycle)
for old in others[:-1]:
    shutil.rmtree(os.path.join(runs, old))

git("add", "-A")
amend = ["--amend"] if git("rev-parse", "-q", "--verify", "HEAD", check=False) == 0 else []
git("commit", "-q", "--allow-empty", *amend, "-m", f"{model} {cycle} frames")
git("push", "-q", "-f", "origin", f"HEAD:{branch}")
print(f"ModelData {branch}: {cycle} {status}, {copied} files")

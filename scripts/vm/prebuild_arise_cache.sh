#!/usr/bin/env bash
# Build ARISE's code graph once per task, before any agent runs, and keep it in a host folder
# that run_compare.sh mounts at /cache in every task container.
#
#   bash scripts/vm/prebuild_arise_cache.sh <instance_id>=<base_commit> [...]
#
# Why: ARISE builds its graph of the whole repository on the first arise_* call in a container
# (about 24 min for sympy on one core) and caches it only inside that container. SWE-agent stops a
# command after execution_timeout (900 s), so without this the first ARISE call times out and every
# later call rebuilds. ARISE reads /cache/<commit12>_full.pkl when /cache exists
# (arise/retrieval/session.py). S1 and S2 read the same file, so the comparison stays fair.
# The key is the commit checked out in /testbed. A SWE-bench image's HEAD is not the task's base
# commit (it differs only in file modes), and SWE-agent checks out the base commit before the agent
# starts, so the graph is built after checking out <base_commit> and is named after it.
# Tasks whose graph is already in the cache are skipped. Builds run in parallel, one core each.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SWE=$ROOT/testing/prior_work/_upstream/debugging/swe-agent
CACHE=${RB_ARISE_CACHE:-$HOME/rb-work/arise-cache}
JOBS=${RB_PREBUILD_JOBS:-8}
mkdir -p "$CACHE" "$CACHE/logs"
[ $# -gt 0 ] || { echo "usage: prebuild_arise_cache.sh <instance_id>=<base_commit> ..." >&2; exit 1; }

build() {  # build <instance_id>=<base_commit>
  local iid=${1%%=*} base=${1#*=} img
  [ -n "$base" ] && [ "$base" != "$1" ] || { echo "$1 FAILED: no =<base_commit>"; return; }
  img="docker.io/swebench/sweb.eval.x86_64.$(echo "${iid/__/_1776_}" | tr 'A-Z' 'a-z'):latest"
  local start=$SECONDS
  docker run --rm -e BASE="$base" -v "$SWE/tools/arise:/src:ro" -v "$CACHE:/cache" "$img" bash -c '
    git -C /testbed checkout -q -f "$BASE" || exit 1
    commit=$(git -C /testbed rev-parse HEAD | cut -c1-12)
    if [ -f /cache/${commit}_full.pkl ]; then echo "cached ${commit}"; exit 0; fi
    cp -r /src /tmp/a && bash /tmp/a/install.sh >/dev/null 2>&1
    /tmp/a/bin/arise_search /testbed main --top-k 1 >/dev/null
    [ -f /cache/${commit}_full.pkl ] || { echo "no cache file written"; exit 1; }
    chmod a+rw /cache/${commit}_full.pkl; echo "built ${commit}"
  ' >"$CACHE/logs/$iid.log" 2>&1 && status=ok || status=FAILED
  echo "$iid $status $((SECONDS - start))s $(tail -1 "$CACHE/logs/$iid.log")"
}
export -f build
export SWE CACHE
printf '%s\n' "$@" | xargs -P "$JOBS" -I{} bash -c 'build {}'

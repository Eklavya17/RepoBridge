#!/usr/bin/env bash
# One-time setup on the Linux test VM for the ARISE vs. ARISE + RepoBridge comparison.
#
#   bash scripts/vm/setup.sh                    # from the root of a RepoBridge checkout
#   MODELS="gemma4:e4b qwen2.5:1.5b" bash scripts/vm/setup.sh
#
# Needs: Linux x86-64, docker (usable without sudo), git, python3 >= 3.11, curl, and Ollama
# already installed and running (https://ollama.com). It installs nothing system-wide: three
# virtualenvs under $RB_WORK (default ~/rb-work), pinned SWE-agent and ARISE clones, the
# SWE-bench Lite task data, three repository clones, and Ollama models with an RB_CTX-token context
# (default 32768).
# Safe to rerun: finished steps are skipped.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
WORK=${RB_WORK:-$HOME/rb-work}
MODELS=${MODELS:-"gemma4:e4b"}
# Measured on the 32-core m3.xl (gemma4:e4b, 11.7k-token prompt): 16 threads generate 7.6 tok/s,
# 24 threads 5.2, 32 threads 3.3. Ollama's default uses every core, which is the slowest.
THREADS=${RB_THREADS:-16}
# 16k was too small: S2 (ARISE prompt + 3000-token RepoBridge block) ran out of context at step 7
# of the smoke test. gemma4 supports far more; 32k costs only RAM. run_compare.sh must use the same RB_CTX.
CTX=${RB_CTX:-32768}
SWE=$ROOT/testing/prior_work/_upstream/debugging/swe-agent
ARISE=$ROOT/testing/prior_work/_upstream/debugging/arise
DATA=$ROOT/testing/benchmarks/debugging/data
TASKS=$ROOT/testing/benchmarks/debugging/swe-bench-lite-pilot.toml

step() { printf '\n== %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

step "Checking tools"
for t in docker git python3 curl ollama; do command -v "$t" >/dev/null || die "$t is not installed"; done
python3 - <<'EOF' || die "python3 >= 3.11 is needed"
import sys; sys.exit(sys.version_info < (3, 11))
EOF
docker info >/dev/null 2>&1 || die "docker is not usable by $(whoami) (add the user to the docker group)"
ollama list >/dev/null 2>&1 || die "ollama is installed but not running (start it: ollama serve)"
mkdir -p "$WORK"

step "RepoBridge virtualenv ($WORK/rb-venv)"
[ -x "$WORK/rb-venv/bin/python" ] || python3 -m venv "$WORK/rb-venv"
"$WORK/rb-venv/bin/pip" install -q --upgrade pip
"$WORK/rb-venv/bin/pip" install -q -e "$ROOT[dev]"
RBPY=$WORK/rb-venv/bin/python

step "Pinned SWE-agent and ARISE"
(cd "$ROOT" && "$RBPY" scripts/fetch_prior_work.py --only swe-agent && "$RBPY" scripts/fetch_prior_work.py --only arise)
[ -x "$WORK/swe-venv/bin/python" ] || python3 -m venv "$WORK/swe-venv"
"$WORK/swe-venv/bin/pip" install -q --upgrade pip
"$WORK/swe-venv/bin/pip" install -q -e "$SWE" -e "$ARISE[eval]"

step "ARISE tools inside SWE-agent (tools/arise), with the pinned wheel and networkx"
rm -rf "$SWE/tools/arise"
cp -r "$ARISE/src/arise/swe_agent_bundle" "$SWE/tools/arise"
"$WORK/swe-venv/bin/pip" wheel -q "$ARISE" --no-deps -w "$SWE/tools/arise"
"$WORK/swe-venv/bin/pip" download -q networkx==3.2.1 --no-deps -d "$SWE/tools/arise"
ls "$SWE"/tools/arise/arise-*.whl "$SWE"/tools/arise/networkx-*.whl >/dev/null \
  || die "tools/arise must hold arise-*.whl and networkx-*.whl (otherwise install.sh fetches the latest ARISE)"

step "SWE-bench harness virtualenv ($WORK/harness-venv, swebench==5.0.2; repair scoring only)"
[ -x "$WORK/harness-venv/bin/python" ] || python3 -m venv "$WORK/harness-venv"
"$WORK/harness-venv/bin/pip" install -q --upgrade pip
"$WORK/harness-venv/bin/pip" install -q swebench==5.0.2

step "SWE-bench Lite task data"
JSONL=$DATA/princeton-nlp__SWE-bench_Lite.jsonl
[ -f "$JSONL" ] || (cd "$ROOT" && "$RBPY" testing/benchmarks/select_subset.py fetch --dataset princeton-nlp/SWE-bench_Lite)
WANT=$("$RBPY" -c "import tomllib,sys;print(tomllib.load(open(sys.argv[1],'rb'))['data_sha256'])" "$TASKS")
HAVE=$(sha256sum "$JSONL" | cut -d' ' -f1)
if [ "$WANT" != "$HAVE" ]; then
  echo "WARNING: $JSONL differs from the pilot's pinned data (sha256 $HAVE, pinned $WANT)."
  echo "         The dataset changed upstream. The 20 task IDs are still used; issue text may differ."
fi

step "Repository clones for indexing (testing/benchmarks/debugging/data/repos)"
mkdir -p "$DATA/repos"
for r in django/django matplotlib/matplotlib sympy/sympy; do
  d=$DATA/repos/${r#*/}
  [ -d "$d/.git" ] || git clone -q "https://github.com/$r" "$d"
done

step "Ollama models with a $CTX-token context and $THREADS threads"
for m in $MODELS; do
  tag=$(echo "$m" | tr ':' '-')-$((CTX / 1024))k
  ollama show "$m" >/dev/null 2>&1 || ollama pull "$m"
  # Recreated every run (cheap: no download) so a changed RB_THREADS takes effect.
  printf 'FROM %s\nPARAMETER num_ctx %s\nPARAMETER num_thread %s\n' "$m" "$CTX" "$THREADS" > "$WORK/Modelfile"
  ollama create "$tag" -f "$WORK/Modelfile" >/dev/null
  echo "model ready: $tag"
done

step "ARISE tools work inside one task container (also caches sympy-13773's graph, ~25 min the first time)"
mkdir -p "$WORK/arise-cache"
docker run --rm -v "$SWE/tools/arise:/src:ro" -v "$WORK/arise-cache:/cache" \
  docker.io/swebench/sweb.eval.x86_64.sympy_1776_sympy-13773:latest \
  bash -c 'cp -r /src /tmp/a && bash /tmp/a/install.sh >/dev/null && /tmp/a/bin/arise_search /testbed matmul | head -5 && chmod -R a+rwX /cache' \
  || die "arise_search failed in the container; S1/S2 would run without their tools"

step "Unit tests"
(cd "$ROOT" && "$RBPY" -m pytest -q -x tests/unit/test_arise_compare.py)

printf '\nSetup done. Next: bash scripts/vm/run_compare.sh fl gemma4:e4b one\n'

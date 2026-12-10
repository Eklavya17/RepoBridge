#!/usr/bin/env bash
# Planted bugs in real repositories: build the cases once, then run RepoBridge on them.
#
#   bash scripts/vm/run_planted.sh                        # openai:gpt-4o-mini, graph and traced
#   bash scripts/vm/run_planted.sh gemma4:e4b             # an Ollama model instead
#
# 1. If testing/planted/manifest.json does not exist, make_planted.py searches for RB_PLANTED_N
#    cases (default 10) and writes it. Commit the manifest: it is the record of the set.
#    If the manifest exists but the cases folder does not, the cases are rebuilt from it.
# 2. run_end_to_end.py runs each case with graph context (C2) and graph context + tracer (C2T)
#    at RB_PLANTED_BUDGET tokens (default 6000) and records every reply.
# OPENAI_API_KEY is loaded from $ROOT/.env (gitignored; copy .env.example).
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
WORK=${RB_WORK:-$HOME/rb-work}
RBPY=$WORK/rb-venv/bin/python
if [ -f "$ROOT/.env" ]; then set -a; . "$ROOT/.env"; set +a; fi
MODEL=${1:-openai:gpt-4o-mini}
N=${RB_PLANTED_N:-10}
SEED=${RB_PLANTED_SEED:-527}
BUDGET=${RB_PLANTED_BUDGET:-6000}
PLANTED=$ROOT/testing/planted
CASES=$PLANTED/cases
TAG=$(echo "$MODEL" | tr ':/' '--')
OUT=$ROOT/testing/results/planted/$TAG

if [[ "$MODEL" == openai:* ]] && [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "OPENAI_API_KEY is not set: put it in $ROOT/.env" >&2
  exit 1
fi

cd "$ROOT"
if [ ! -f "$PLANTED/manifest.json" ]; then
  echo "== Searching for $N planted bugs (seed $SEED); this runs the repositories' test suites"
  "$RBPY" "$PLANTED/make_planted.py" --n "$N" --seed "$SEED" --work "$WORK/planted-repos"
elif [ ! -d "$CASES" ]; then
  echo "== Rebuilding the cases from $PLANTED/manifest.json"
  "$RBPY" "$PLANTED/make_planted.py" --rebuild "$PLANTED/manifest.json" --work "$WORK/planted-repos"
fi

mkdir -p "$OUT"
echo "== RepoBridge on $(ls "$CASES" | wc -l) planted bugs ($MODEL, budget $BUDGET tokens)"
"$RBPY" testing/runners/run_end_to_end.py --fixtures-dir "$CASES" --models "$MODEL" \
  --contexts graph traced --budgets "$BUDGET" --arms none \
  --record "$OUT/cassette.json" --out "$OUT"
echo "Summary: $OUT/summary.json"

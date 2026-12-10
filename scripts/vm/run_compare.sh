#!/usr/bin/env bash
# Run SWE-agent with and without ARISE tools, with and without RepoBridge context, on the same
# SWE-bench Lite tasks, then score. Run scripts/vm/setup.sh first.
#
#   bash scripts/vm/run_compare.sh <fl|apr> <model> [one|five|pilot|heldout|<id regex>] [systems]
#   bash scripts/vm/run_compare.sh fl gemma4:e4b one            # smoke test: 1 task, S1 and S2
#   bash scripts/vm/run_compare.sh fl gemma4:e4b pilot "S0 S0R S1 S2"
#   bash scripts/vm/run_compare.sh apr openai/gpt-4o-mini heldout "S0 S0R S1 S2"
#
# Models: an Ollama model (made by setup.sh), or openai/<model> for the OpenAI API. The API key
# is read from OPENAI_API_KEY, which this script loads from $ROOT/.env (gitignored; copy
# .env.example). API runs stop each task at RB_COST_PER_TASK dollars (default 0.50) and each
# system at RB_COST_TOTAL dollars (default 10); set a spending limit on the account as well.
#
# Tasks: pilot = swe-bench-lite-pilot.toml (20), heldout = swe-bench-lite-heldout.toml (10, none
# of them in the pilot).
#
# Systems (every one reads the same instance file; only the prompt overlay differs):
#   S0   SWE-agent, shell tools                       ARISE fl_baseline.yaml / apr_baseline.yaml
#   S0R  S0 + RepoBridge context                      *_baseline_repobridge.yaml
#   S1   SWE-agent + ARISE tools (ARISE-Full)          arise.yaml + fl.yaml / apr.yaml
#   S2   S1 + RepoBridge context                       arise.yaml + fl_repobridge.yaml / apr_repobridge.yaml
# Default systems: S1 S2 (the claim: RepoBridge context improves ARISE).
#
# Finished tasks are skipped on a rerun (SWE-agent's own resume). Results go to
# testing/results/arise_compare/ (gitignored).
set -euo pipefail

MODE=${1:?usage: run_compare.sh <fl|apr> <ollama model> [tasks] [systems]}
MODEL=${2:?model: an Ollama model such as gemma4:e4b, or openai/gpt-4o-mini}
TASKSEL=${3:-one}
SYSTEMS=${4:-"S1 S2"}
[ "$MODE" = fl ] || [ "$MODE" = apr ] || { echo "mode must be fl or apr" >&2; exit 1; }

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
# Keys and settings from .env (never committed). set -a exports every variable it defines.
if [ -f "$ROOT/.env" ]; then set -a; . "$ROOT/.env"; set +a; fi
WORK=${RB_WORK:-$HOME/rb-work}
BUDGET=${RB_PACK_BUDGET:-3000}
CALLS=${RB_CALL_LIMIT:-30}
PARSER=${RB_PARSER:-thought_action}
SWE=$ROOT/testing/prior_work/_upstream/debugging/swe-agent
ARISE=$ROOT/testing/prior_work/_upstream/debugging/arise
DATA=$ROOT/testing/benchmarks/debugging/data
TASKS=$ROOT/testing/benchmarks/debugging/swe-bench-lite-pilot.toml
[ "$TASKSEL" = heldout ] && TASKS=$ROOT/testing/benchmarks/debugging/swe-bench-lite-heldout.toml
OUT=$ROOT/testing/results/arise_compare
INST=$OUT/instances
ACACHE=${RB_ARISE_CACHE:-$WORK/arise-cache}
OVL=$OUT/overlays
RBPY=$WORK/rb-venv/bin/python
SWEPY=$WORK/swe-venv/bin/python
CTX=${RB_CTX:-32768}   # the same RB_CTX as setup.sh used
if [[ "$MODEL" == openai/* ]]; then
  API=openai
  TAG=$(echo "${MODEL#openai/}" | tr ':/' '--')
  [ -n "${OPENAI_API_KEY:-}" ] || { echo "OPENAI_API_KEY is not set: put it in $ROOT/.env" >&2; exit 1; }
else
  API=ollama
  TAG=$(echo "$MODEL" | tr ':' '-')-$((CTX / 1024))k
fi
RUNS=$OUT/runs/$MODE-$TAG

case "$TASKSEL" in
  one) FILTER='sympy__sympy-13773' ;;
  five) FILTER='django__django-11797|django__django-12453|matplotlib__matplotlib-23964|matplotlib__matplotlib-24970|sympy__sympy-13773' ;;
  pilot|heldout) FILTER=$("$RBPY" -c "import tomllib,sys;print('|'.join(t['instance_id'] for t in tomllib.load(open(sys.argv[1],'rb'))['task']))" "$TASKS") ;;
  *) FILTER=$TASKSEL ;;
esac

mkdir -p "$OUT" "$RUNS" "$ACACHE"
# Builds only the selected tasks; tasks already in instances.jsonl are kept and skipped.
# The pack budget is fixed per instance file: delete $INST to rebuild with another RB_PACK_BUDGET.
echo "== Instances with RepoBridge context (pack budget $BUDGET tokens)"
(cd "$ROOT" && "$RBPY" testing/baselines/arise/make_instances.py --tasks "$TASKS" \
  --data "$DATA/princeton-nlp__SWE-bench_Lite.jsonl" --repos "$DATA/repos" --out "$INST" \
  --budget "$BUDGET" --only "$FILTER")
if [[ " $SYSTEMS " == *" S1 "* || " $SYSTEMS " == *" S2 "* ]]; then
  echo "== ARISE graph cache ($ACACHE)"
  mapfile -t IDS < <("$RBPY" -c "import json,re,sys
for l in open(sys.argv[1]):
    i = json.loads(l)
    if re.fullmatch(sys.argv[2], i['instance_id']):
        print(i['instance_id'] + '=' + i['base_commit'])" "$INST/instances.jsonl" "$FILTER")
  bash "$ROOT/scripts/vm/prebuild_arise_cache.sh" "${IDS[@]}"
fi
"$RBPY" "$ROOT/testing/baselines/arise/make_overlays.py" "$ARISE/configs" "$OVL" >/dev/null

cat > "$OUT/instances_file.yaml" <<EOF
# Same tasks, images and issue text for every system (replaces ARISE's swe_bench_lite.yaml).
instances:
  type: file
  path: $INST/instances.jsonl
  filter: "^($FILTER)\$"
  deployment:
    type: docker
    pull: missing
    remove_container: true
    platform: linux/amd64
    # ARISE's prebuilt graph (prebuild_arise_cache.sh); S0/S0R never call ARISE, so it is unused there.
    docker_args: ["-v", "$ACACHE:/cache"]
agent:
  tools:
    execution_timeout: 900
EOF

if [ "$API" = openai ]; then
  # api_key: SWE-agent reads "$NAME" values from the environment; the key itself is not written.
  MODEL_LINES="    name: $MODEL
    api_key: \$OPENAI_API_KEY
    temperature: 0.0
    per_instance_cost_limit: ${RB_COST_PER_TASK:-0.50}
    total_cost_limit: ${RB_COST_TOTAL:-10}"
else
  MODEL_LINES="    name: openai/$TAG
    api_base: http://localhost:11434/v1
    api_key: dummy
    temperature: 0.0
    per_instance_cost_limit: 0
    total_cost_limit: 0"
fi
cat > "$OUT/model-$TAG.yaml" <<EOF
agent:
  model:
$MODEL_LINES
    per_instance_call_limit: $CALLS
    max_input_tokens: $((CTX - 4096 - 1024))   # context minus max_tokens and a margin
    completion_kwargs: {max_tokens: 4096}
  history_processors: []
  tools:
    # Same parser for every system. ARISE's fl.yaml/apr.yaml use single_bash_code_block, which
    # accepts only a block labelled bash; gemma4:e4b labels its blocks shell and was stopped at
    # step 1 after three requeries (smoke test, 2026-12-03). thought_action runs the last code
    # block, whatever its label. RB_PARSER=single_bash_code_block restores ARISE's choice.
    parse_function:
      type: $PARSER
EOF

overlays() {  # overlays <system>
  local base=$MODE
  case "$1" in
    S0) echo "--config $ARISE/configs/${base}_baseline.yaml" ;;
    S0R) echo "--config $OVL/${base}_baseline_repobridge.yaml" ;;
    S1) echo "--config $ARISE/configs/arise.yaml --config $ARISE/configs/${base}.yaml" ;;
    S2) echo "--config $ARISE/configs/arise.yaml --config $OVL/${base}_repobridge.yaml" ;;
    *) echo "unknown system $1" >&2; exit 1 ;;
  esac
}

for S in $SYSTEMS; do
  echo "== $S ($MODE, $TAG, tasks: $TASKSEL)"
  # shellcheck disable=SC2046
  (cd "$SWE" && "$SWEPY" -m sweagent.run.run_batch --config config/default.yaml $(overlays "$S") \
    --config "$OUT/instances_file.yaml" --config "$OUT/model-$TAG.yaml" \
    --num_workers 1 --output_dir "$RUNS/$S")
done

echo "== Scores"
if [ "$MODE" = fl ]; then
  ARGS=()
  for S in $SYSTEMS; do ARGS+=("$S=$RUNS/$S"); done
  "$RBPY" "$ROOT/testing/baselines/arise/score_fl.py" --gold "$INST/gold.json" \
    --only "$FILTER" --out "$RUNS/scores.json" "${ARGS[@]}" | tee "$RUNS/scores.md"
else
  ARGS=()
  for S in $SYSTEMS; do
    (cd "$SWE" && "$SWEPY" -m sweagent.run.merge_predictions "$RUNS/$S")
    RUN_ID=$S-$TAG
    (cd "$RUNS" && "$WORK/harness-venv/bin/python" -m swebench.harness.run_evaluation \
      --dataset_name princeton-nlp/SWE-bench_Lite --predictions_path "$RUNS/$S/preds.json" \
      --max_workers 1 --run_id "$RUN_ID" --timeout 1800 --instance_ids $(echo "$FILTER" | tr '|' ' '))
    REPORT=$(ls "$RUNS"/*."$RUN_ID".json | head -1)
    ARGS+=("$S=$RUNS/$S/preds.json:$REPORT")
  done
  "$RBPY" "$ROOT/testing/baselines/arise/score_apr.py" --gold "$INST/gold.json" \
    --only "$FILTER" --out "$RUNS/scores.json" "${ARGS[@]}" | tee "$RUNS/scores.md"
fi

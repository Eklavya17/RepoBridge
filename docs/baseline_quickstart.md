# Baseline quickstart: ARISE on SWE-agent, with our models

**What you run:** bug localization on SWE-bench Lite. The model reads an issue and lists the functions
it thinks are wrong. No patches.

- **S0** = SWE-agent with shell tools only
- **S1** = SWE-agent with shell tools and the ARISE tools

**Why this one:** it needs no RepoBridge code, uses our own models, and ships with a scorer.
Localization can still show a difference when small models repair nothing. RepoAudit is not used: it
takes no issue as input, and for Python it only looks for null dereferences.

Status: written from the pinned sources on 2026-12-02. **Nobody has run these commands yet.** If one
fails, write down the fix and tell us.

## 1. You need

- Linux x86-64, Docker, git, Python 3.11 or newer, an NVIDIA GPU and [Ollama](https://ollama.com)
- `gemma4:e4b` is a 9.6 GB download. On our 6 GB laptop GPU it is slow.
- About 4 GB of disk per task image (one sympy image measured 3.95 GB): roughly 20 GB for 5 tasks,
  80 GB for 20

## 2. Install (once)

```bash
mkdir baseline && cd baseline
python3 -m venv .venv && source .venv/bin/activate
git clone https://github.com/SWE-agent/SWE-agent && git -C SWE-agent checkout 3ea751c087f32b16e039a2233dd6eefecef325d5
git clone https://github.com/FARD-Lab/ARISE arise && git -C arise checkout 3abdc361ba2cb627b8c83c2493dafd1d7cc874dd
pip install -e ./SWE-agent -e "./arise[eval]"

# ARISE tools, plus the two wheels they need to install inside each task container
cp -r arise/src/arise/swe_agent_bundle SWE-agent/tools/arise
pip wheel ./arise --no-deps -w SWE-agent/tools/arise
pip download networkx==3.2.1 --no-deps -d SWE-agent/tools/arise
ls SWE-agent/tools/arise/*.whl          # must list arise-*.whl and networkx-*.whl
```

If the arise wheel is missing, the installer silently tries the latest GitHub version instead of our
pinned one.

Models, with a 16k context. Ollama's `/v1` API takes the context size from the model, not the request:

```bash
for m in qwen2.5:1.5b gemma4:e4b; do
  ollama pull $m
  printf 'FROM %s\nPARAMETER num_ctx 16384\n' $m > Modelfile
  ollama create $(echo $m | tr ':' '-')-16k -f Modelfile
done
ollama list                             # qwen2.5-1.5b-16k and gemma4-e4b-16k
```

Settings, one file per model:

```bash
for m in gemma4-e4b-16k qwen2.5-1.5b-16k; do cat > $m.yaml <<EOF
agent:
  model:
    name: openai/$m
    api_base: http://localhost:11434/v1
    api_key: dummy
    temperature: 0.0
    per_instance_cost_limit: 0
    total_cost_limit: 0
    per_instance_call_limit: 30
    max_input_tokens: 12000
    completion_kwargs: {max_tokens: 4096}
  history_processors: []
EOF
done
```

Keep the last three model settings. Without them a run can loop, overflow the context, or generate
without end.

## 3. Check the ARISE tools in one container

```bash
docker run --rm -v "$PWD/SWE-agent/tools/arise:/src:ro" \
  docker.io/swebench/sweb.eval.x86_64.sympy_1776_sympy-13773:latest \
  bash -c 'cp -r /src /tmp/a && bash /tmp/a/install.sh && /tmp/a/bin/arise_search /testbed matmul'
```

It should print search results. Do not go on until it does: otherwise S1 runs without its tools.

## 4. Run

Run one task first, for S0 and S1 with gemma. Run from `baseline/` with the venv active:

```bash
run() {   # run <S0|S1> <model> <task regex>
  local cfg="--config ../arise/configs/fl_baseline.yaml"
  [ "$1" = S1 ] && cfg="--config ../arise/configs/arise.yaml --config ../arise/configs/fl.yaml"
  ( cd SWE-agent && python -m sweagent.run.run_batch --config config/default.yaml $cfg \
      --config ../arise/configs/swe_bench_lite.yaml --config ../$2.yaml \
      --num_workers 1 --instances.filter "$3" --output_dir ../out/$1-$2 )
}
ONE='sympy__sympy-13773'
run S0 gemma4-e4b-16k "$ONE"
run S1 gemma4-e4b-16k "$ONE"
```

Check the result with section 5. If the model's commands run, and S1 really calls `arise_*` tools, run
the five-task slice on both models (20 runs):

```bash
FIVE='django__django-11797|django__django-12453|matplotlib__matplotlib-23964|matplotlib__matplotlib-24970|sympy__sympy-13773'
for m in gemma4-e4b-16k qwen2.5-1.5b-16k; do run S0 $m "$FIVE"; run S1 $m "$FIVE"; done
```

The slice is every fourth task of our 20-task pilot list. Use it to check that everything works, and
**not to compare with RepoBridge**: our graph pack already finds the right function in 4 of these 5,
but only 8 of 19 over the pilot. For that, run all 20
(`testing/benchmarks/debugging/swe-bench-lite-pilot.toml`).

Finished tasks are skipped on a rerun. To redo one, delete its folder under `out/`.

Watch the GPU with `ollama ps`. If it shows CPU, restart Ollama.

## 5. Look at the results

Save as `summary.py` in `baseline/` and run `python summary.py`:

```python
import json
import re
from pathlib import Path

ANSWER = re.compile(r"LOCATIONS\s*\n.*?file\s*:.*?\nEND_LOCATIONS", re.S | re.I)

for p in sorted(Path("out").rglob("*.traj")):
    t = json.loads(p.read_text())
    info, steps = t.get("info", {}), t.get("trajectory", [])
    actions = [s.get("action") or "" for s in steps]
    stats = info.get("model_stats", {})
    print(
        p.relative_to("out").parts[0], p.stem,
        "exit:", info.get("exit_status"),
        "calls:", stats.get("api_calls"),
        "tokens:", stats.get("tokens_sent", 0) + stats.get("tokens_received", 0),
        "arise calls:", sum("arise_" in a for a in actions),
        "answered:", any(ANSWER.search(a) for a in actions),
    )
```

Then the ARISE scores, per run (the files it reads are the `.traj` files in each output folder):

```bash
for d in out/*/; do (cd arise && python evaluation/run_eval.py --traj-dir ../$d --token-usage --output ../$d/scores.json); done
```

The main number is `func_recall@1`. Look also at `func_recall@5` and `file_recall@1`.

| Check | What it means |
|---|---|
| `n` in the score table is below the number of tasks you ran | Tasks without a `.traj` file are **left out, not counted as 0**. Report them as errors |
| `exit` is `exit_context` or `exit_cost`, or `calls` is at 30 | The run stopped at a limit. Count it as a miss |
| `answered: False` | The model gave no parsable answer. It is scored 0 |
| `arise calls: 0` in S1 | The ARISE tools were not used, so S1 is really S0 for that task |

Read two or three `.traj` files yourself before believing the numbers.

## 6. Fill this in

| Model | System | Tasks | Func R@1 | Func R@5 | File R@1 | Errors | No answer | Mean calls | Mean tokens |
|---|---|---|---|---|---|---|---|---|---|
| gemma4-e4b-16k | S0 | | | | | | | | |
| gemma4-e4b-16k | S1 | | | | | | | | |
| qwen2.5-1.5b-16k | S0 | | | | | | | | |
| qwen2.5-1.5b-16k | S1 | | | | | | | | |

Send back `out/`, the two `.yaml` files, `pip freeze`, `ollama --version`, and the GPU model.

## 7. How to read it

- **Not ARISE's published numbers.** The paper used a 32B model on 300 tasks. Keep ours in a separate
  table.
- **Five tasks show whether it works, not which system is better.** On 20, one task is 5 points.
- **ARISE's scorer takes the gold function from the patch's hunk header**, which can name the function
  before the edit instead of the edited one. RepoBridge uses the functions the patch changes
  (`patched_entities`). Before comparing the two, score both with the RepoBridge rule.
- **Token counts come from an approximate tokenizer.** Compare them only between S0 and S1.
- **All scores near zero** means these models are too small for this agent, not that S0 and S1 are
  equal.

For the paper's 32B setup and repair runs, see [baselines_vm.md](baselines_vm.md).

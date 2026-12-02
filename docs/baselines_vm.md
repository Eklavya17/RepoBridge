# Running the baselines on a VM (plan, not run)

B0 = SWE-agent. B1 = SWE-agent + ARISE-Full. Same model, server, tasks and call limit for both.
Nothing here has been executed. Commands come from the pinned READMEs and source (checked
2026-12-02).

## 1. Machine

Linux x86-64 with Docker and an NVIDIA GPU. Disk: 200 GB is an estimate (one measured task image
is 3.95 GB, so 20 tasks need at most about 80 GB, plus the model). The harness runs on Linux
directly, so the CRLF problem (evaluation.md §6.7) does not apply.

| Option | Model | Compares with |
|---|---|---|
| A | `Qwen/Qwen2.5-Coder-32B-Instruct-AWQ` on vLLM; ARISE's README asks for 48 GB or more | ARISE's published setting. Still our own rerun: we report our numbers next to theirs |
| B | A smaller model that fits the GPU | B0, B1 and RepoBridge with each other only, never with 22.0% |

## 2. Set up

```
git clone https://github.com/SWE-agent/SWE-agent && git -C SWE-agent checkout 3ea751c087f32b16e039a2233dd6eefecef325d5
git clone https://github.com/FARD-Lab/ARISE arise && git -C arise checkout 3abdc361ba2cb627b8c83c2493dafd1d7cc874dd
pip install -e ./SWE-agent            # Python >= 3.11
(cd arise && uv build)                # dist/arise-*.whl
```

Copy the ARISE bundle and wheel into `SWE-agent/tools/arise` with the script in ARISE's README
("Sync bundles into SWE-agent").

Check before any run:

- **`tools/arise/arise-*.whl` exists.** If it is missing, ARISE's `install.sh` silently installs
  the latest GitHub version instead of our pinned commit.
- **`networkx` can be installed offline.** `install.sh` uses `pip --no-index` with only that
  folder, and ARISE needs `networkx>=3.2`. Put a networkx wheel in `tools/arise` too, then confirm
  `arise_search` works inside one task container.

Serve the model (option A), port 8002:

```
VLLM_USE_FLASHINFER_SAMPLER=0 python -m vllm.entrypoints.openai.api_server \
    --model Qwen/Qwen2.5-Coder-32B-Instruct-AWQ --quantization awq_marlin --port 8002
```

## 3. One shared overlay

`local.yaml`, last in both command lines. `history_processors: []` removes the Claude-only cache
setting in SWE-agent's default config; 30 calls is the limit ARISE's repair prompt states.

```yaml
agent:
  model:
    name: openai/Qwen/Qwen2.5-Coder-32B-Instruct-AWQ
    api_base: http://localhost:8002/v1
    api_key: dummy
    temperature: 0.0
    per_instance_cost_limit: 0
    total_cost_limit: 0
    per_instance_call_limit: 30
    max_input_tokens: 0
  history_processors: []
```

## 4. Run

`IDS` is a regular expression built from a task list, so both systems get the same tasks:

```
IDS=$(python -c "import tomllib;print('|'.join(t['instance_id'] for t in tomllib.load(open('swe-bench-lite-pilot.toml','rb'))['task']))")
COMMON="--config ../arise/configs/swe_bench_lite.yaml --config ../local.yaml --num_workers 1 --instances.filter ($IDS)"
# B0
python -m sweagent.run.run_batch --config config/default.yaml --config ../arise/configs/apr_baseline.yaml $COMMON --output_dir out/b0
# B1
python -m sweagent.run.run_batch --config config/default.yaml --config ../arise/configs/arise.yaml --config ../arise/configs/apr.yaml $COMMON --output_dir out/b1
```

1. **One task first** (`sympy__sympy-13773`, B0 and B1). Read both trajectories: the model must
   produce commands that parse, and B1 must really call `arise_*` tools.
2. **Pilot, 20 tasks.** These are development tasks now (evaluation.md §6.8).
3. **Held-out, 20 tasks**, once, after RepoBridge is frozen. `select_subset.py` first needs an
   option to exclude the pilot.

## 5. Score

```
python -m sweagent.run.merge_predictions out/b0        # writes out/b0/preds.json; same for out/b1
python -m swebench.harness.run_evaluation --dataset_name SWE-bench/SWE-bench_Lite \
    --predictions_path out/b0/preds.json --instance_ids <ids> --max_workers 1 --run_id b0 --timeout 1800
```

Use `swebench==5.0.2` and the same harness for RepoBridge patches. Do not use `--instances.evaluate`
(it submits to the hosted sb-cli service). Keep per task: resolved, patch, functions changed (scored
as in §6.4), model calls, tokens, time, and tasks with no patch. Tasks that failed to run are
reported as errors, not dropped.

## 6. Limits on what the result will show

- ARISE's repair prompt gives turn-by-turn guidance (edit by turn 9) that its baseline prompt does
  not. B1 − B0 therefore mixes tools and prompt, as in the paper.
- 20 tasks cannot separate 17% from 22%. Use McNemar, and report localization beside it.
- A model that resolves almost nothing shows a floor, not a tie.

## 7. Bring back

`out/*/preds.json`, trajectories, harness reports, `local.yaml`, both commit hashes, vLLM and GPU
versions, and the task list. Put them in `testing/results/baselines_vm/` (gitignored).

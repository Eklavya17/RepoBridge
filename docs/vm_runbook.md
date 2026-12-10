# VM runbook: does RepoBridge context improve ARISE?

The comparison for the presentation. Everything here is scripted; nothing has been run on the VM
yet.

## What is compared

All systems run SWE-agent at the pinned commit with ARISE's own prompts, on the same SWE-bench
Lite tasks, Docker images and issue text (one instance file). They differ only in the prompt
overlay:

| System | Tools | Prompt | RepoBridge context |
|---|---|---|---|
| S0 | shell | ARISE `fl_baseline.yaml` / `apr_baseline.yaml` | no |
| S0R | shell | the same + RepoBridge block | yes |
| **S1** | shell + ARISE | ARISE `arise.yaml` + `fl.yaml` / `apr.yaml` (ARISE-Full) | no |
| **S2** | shell + ARISE | the same + RepoBridge block | yes |

The RepoBridge block is RepoBridge's issue-only graph pack (`issue_graph_context`, 3000 tokens):
functions reached on the call graph from names in the issue. No test, traceback or gold patch is
used. `make_overlays.py` inserts it after `</issue>` and changes nothing else; a unit test checks
this against the pinned ARISE configs.

**Claim tested:** S2 > S1 (and S0R > S0) on function-level localization (Hit@1, Hit@5), and on
resolved tasks in repair mode. Paired by task, exact McNemar test.

## Run

On the VM, in a RepoBridge checkout of the pushed branch:

```bash
bash scripts/vm/setup.sh                                   # once; ~30 min plus model download
bash scripts/vm/run_compare.sh fl gemma4:e4b one           # smoke test: 1 task, S1 and S2
bash scripts/vm/run_compare.sh fl gemma4:e4b pilot "S0 S0R S1 S2"   # 20 tasks
bash scripts/vm/run_compare.sh apr gemma4:e4b pilot        # repair, S1 and S2, then the harness
```

`MODELS="gemma4:e4b qwen2.5-coder:32b" bash scripts/vm/setup.sh` prepares more models; pass the
same name to `run_compare.sh`. `RB_PACK_BUDGET` and `RB_CALL_LIMIT` change the pack size (3000)
and the per-task call limit (30).

Outputs, under `testing/results/arise_compare/` (gitignored): `instances/instances.jsonl` and
`gold.json`, `overlays/`, and `runs/<mode>-<model>/<system>/` with trajectories plus
`scores.md` and `scores.json`.

## Before believing the numbers

- After the smoke test, read the S1 and S2 `.traj` files: commands must parse, S1/S2 must call
  `arise_*` tools, and S2's first prompt must contain `<repobridge_context>`.
- `gold.json` records whether the gold function is in the RepoBridge pack (8 of 19 on the pilot
  at a 6000-token budget, the same as BM25). S2 can only gain on tasks where the pack helps.
  Report S2's gains split by this.
- 20 tasks: one task is 5 points. With small models, all-zero scores mean the model is too weak
  for the agent, not that systems tie.
- The pilot tasks were used during development (issue anchors). A held-out set needs
  `select_subset.py` with the pilot excluded.

Bring back `testing/results/arise_compare/`, `pip freeze` of the three venvs, `ollama --version`,
and `nvidia-smi`.

## The 20-case set with an API model (added 2026-12-10)

Ten held-out SWE-bench Lite tasks plus ten planted bugs in real repositories, run with
`gpt-4o-mini` through the OpenAI API.

**API key.** On the VM, in the RepoBridge checkout:

```
cp .env.example .env     # .env is gitignored
nano .env                # set OPENAI_API_KEY=...
```

Both scripts below load `.env`. The key is never written to a config: SWE-agent's model file
says `api_key: $OPENAI_API_KEY` and reads the environment. Set a monthly limit on the OpenAI
account too.

**1. Ten held-out Lite tasks** (`testing/benchmarks/debugging/swe-bench-lite-heldout.toml`, seed
528, none in the pilot, same three environments):

```
bash scripts/vm/run_compare.sh apr openai/gpt-4o-mini heldout "S0 S0R S1 S2"
```

Each task stops at `RB_COST_PER_TASK` dollars (default 0.50), each system at `RB_COST_TOTAL`
(default 10). Expected cost for 40 runs: a few dollars to about $15, depending on how many
tasks use all 30 calls.

**2. Ten planted bugs** (`testing/planted/`):

```
bash scripts/vm/run_planted.sh                  # builds the cases once, then runs C2 and C2T
```

The first run searches for cases (it runs the repositories' test suites many times; tens of
minutes) and writes `testing/planted/manifest.json`. Commit the manifest: it is the record of
the set, and `make_planted.py --rebuild` recreates the cases from it. The rules are in
`make_planted.py`'s docstring and were fixed before any case was generated.

**What 20 cases can show.** With 10 paired tasks, a difference is significant (exact McNemar,
p < 0.05) only if one system wins at least 6 tasks and loses none. Report smaller differences as
a trend.

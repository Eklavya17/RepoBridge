# Evaluation plan

## 1. Context-only ladder (runs before any end-to-end repair claim)

Model, temperature (0), tools and total token budget stay the same in every run. Each row adds one thing to the row above.

| Run | Configuration | What it tests |
|---|---|---|
| C0 | Whole files + lexical/BM25 search, single agent | Baseline |
| C1 | + L1 graph expansion from anchors | D1 retrieval |
| C2 | + L3 budgeted bundle with placement policy | D2 attention |
| C3 | + L2 ledger, prompt rebuilt each turn, observation masking | D3 trajectory. Also plots accuracy and tokens against history length (MOSAN never reported this curve) |
| C4 | + two scouts exchanging typed evidence references | D4 cross-agent |
| C4′ | Same as C4, but scouts exchange natural-language summaries | Evidence references vs. summaries |
| C5 | + L4 summaries with invalidation | D5 staleness |
| C6 | + strategy memory and ghost hints | D5 amnesia |
| C7 | Best of C0–C6, with transport switched to NLIP | Transport overhead only |

Configs live in `testing/baselines/`, one YAML per run.

## 2. Measures

- **Context quality:** relevant-entity recall and precision, path recall, and evidence completeness (required items present or listed as missing).
- **Cost:** total and per-agent tokens, mean and maximum prompt size, context-building latency, and amortized index-building cost.
- **Behaviour:** repeated analyses (same entity, slot and property), repeated tool calls, stale-evidence uses, citation-rejection rate, and ghost-hint hit rate.
- **Downstream outcomes, per area:** see §4. Scores from different areas are never combined into one number.

## 3. Data

1. **`testing/fixtures/`**: small synthetic repos with known ground-truth entities and paths, including cross-file chains longer than 4 hops.
2. **Pinned benchmark subsets** in `testing/benchmarks/<area>/manifest.yaml`.

## 4. Per-area evaluation (on `task/*` branches)

| Area | Benchmarks | Baselines (`testing/prior_work/`) | What counts as verified |
|---|---|---|---|
| Debugging / vulnerabilities | SWE-bench Lite, SWE-Bench Pro V2, LocBench / MULocBench, RepoDebug (Python part), our failure cases; see §6 | ARISE, RepoAudit, SWE-agent, OpenHands, TraceCoder, PracRepair | Reproduced, then fixed, regression tests pass, **and** the root-cause function changed (§6.4) |
| Optimization | SWE-fficiency (primary), SWE-Perf, FormulaCode | PerfAgent, ACCLAIM | Speed-up beyond noise, correctness tests pass |
| Concurrency | Spaghetti Bench (Kafka bugs), SCTBench, ConVul, RaceBench | ConFixAgent, Fray workflow, REINS | Interleaving reproduced, then gone after the fix |

## 5. End-to-end ablations (midterm report §4.2)

1. Single agent.
2. Multi-agent with free-form messages.
3. Typed NLIP messages, no persistent state.
4. Typed messages with persistent state.
5. Full RepoBridge with scouts and fusion.

Models are local open-weight models through Ollama (Qwen3-Coder, Devstral). Results where the fault location was supplied are reported separately from autonomous localization.

## 6. Debugging benchmarks after the fixtures (checked 2026-12-01)

The midterm (slide 8) names SWE-Bench Pro V2 and RepoDebug. Both numbers on the slide are correct. Neither benchmark, on its own, tests our main claim: finding a root cause that sits far from the crash site. This section adds benchmarks that do, and states what each one can and cannot show.

### 6.1 What was checked

| Benchmark | Size | Checked facts | Limits for us |
|---|---|---|---|
| SWE-Bench Pro V2 | 642 tasks, 11 repos (+ HARD-51 subset) | 89 invalid tasks dropped from the 731 public ones; on Hugging Face as `ScaleAI/SWE-bench_Pro` (default config = V2) | Nearly saturated at the frontier (Claude Opus 5: 638/642). Still separates small models. Python, Go, JS/TS; our graph is Python-only. One Docker image per task |
| RepoDebug | 22 bug subtypes, 8 languages, 63 repos (17 in test) | EMNLP Findings 2025; tasks are bug identification, localization, repair; repos created after 2022 | Bugs are injected (syntax, logic, reference, several at once), not real. Only the Python part is usable now. Not yet checked whether repair is scored by running tests |
| SWE-bench Lite | 300 tasks, 12 Python repos (counted from the data, 2026-12-02) | ARISE reports 22.0% Pass@1 vs SWE-agent 17.3%, Function Recall@1 43.0 → 60.0, with Qwen2.5-Coder-32B | Needed for any "vs ARISE" claim; ARISE does not report on Pro |
| Loc-Bench (LocAgent) / MULocBench | 560 / 1,100 issues | Localization at file, class, function level. Best Acc@5 on MULocBench is 35.2% (file), against 60%+ on Lite and Loc-Bench | Localization only, no repair. Needs no execution, so it runs without Docker |
| DistDebug-Bench | 120 incidents, 11 distributed systems | Human-labelled root-cause regions; only 12 fixes are at the crash site, 27 cross a component boundary (another version of the paper says 13 / 26) | Closest match to our claim. Languages not yet checked |
| SWE-bench-Live | 1,319 tasks, 93 repos, issues from 2024 on | Best reported: OpenHands + Claude 3.7 Sonnet at 19.25% | Use a small slice as a contamination check |
| BugsInPy | 493 bugs, 17 Python projects | About 337 reproduce in a later study | Runs per bug in a virtual environment, no Docker. Old enough that models may have seen it |
| SEC-bench / CyberGym | 200 vulns, 29 projects / 1,507, 188 projects | PoC + patch; best agent 18% on SEC-bench | Mode B, later. Mostly C/C++; needs new ingestion |

RepoAudit is compared on its own setup (15 systems averaging 251K LoC; null-pointer, memory-leak, use-after-free), re-implemented in Python as planned. None of the benchmarks above replaces that comparison.

### 6.2 Order of runs

1. **Now, no Docker.** Our fixtures with root-cause scoring (§6.4), and Loc-Bench / MULocBench localization, C0 vs C2: Acc@k at file and function level, tokens, latency.
2. **SWE-bench Lite** with Docker: SWE-agent (B0), ARISE (B1), RepoBridge, all with the **same local model**. Start with a 20-task pilot (§6.3).
3. **SWE-Bench Pro V2** and HARD-51, Python tasks first, same models.
4. **Distance strata** (§6.5) over Lite and Pro, with DistDebug-Bench as an outside check.
5. **SWE-bench-Live** slice for contamination; **RepoDebug** Python part for breadth.
6. **Own failure cases** (§7), reported as a separate diagnostic set.

### 6.3 Running small local models on the same benchmarks

Every system gets the same model, prompt budget and step limit. This makes the comparison fair, but it is not ARISE's setting (Qwen2.5-Coder-32B), so our numbers are never placed next to its published 22.0%.

Risk: a floor effect. If the small models resolve almost nothing, every system scores near zero and the comparison shows nothing. In the first fixture run (§8), `qwen2.5:1.5b` did not resolve a single fixture; every resolved run came from the `gemma4:e4b` escalation. Mitigations:

- Run the 20-task Lite pilot before committing to a full run.
- Report localization (function Recall@k, root cause in context) next to resolved rate. Localization still separates systems when repair fails.
- If the pilot is all zeros, use a hosted larger model through the OpenAI-compatible client for the repair step only, and say so.

Docker constraints on this machine: Docker Desktop is installed and reachable (checked 2026-12-02), and C: has 38.7 GB free. The SWE-bench harness asks for about 120 GB for a full run, so the pilot runs in batches (§6.7).

### 6.4 Scoring: resolved is not enough

A None guard at the crash site makes the failing test pass while the real defect stays. So every debugging run reports:

- `resolved`: target test passes, no new failures.
- `root_cause_named`: the model's stated root-cause function matches ground truth.
- `root_cause_touched`: the patch changes the root-cause function.
- `crash_site_only`: the patch changes the crash site and not the root cause.

For benchmarks, ground truth for "root cause" is the set of functions changed by the gold patch. Implemented in `src/repobridge/evaluation/end_to_end.py`. An outside study of 243 agent trajectories (arXiv 2605.12270) found agents tend to patch the crash site, which supports scoring this separately.

### 6.5 Distance strata

For each task, measure graph distance (calls) between the traceback frames and the gold-patch functions, then report every metric per stratum: distance 0 (fix at crash site), 1–2, 3+, and "no traceback". This is where per-kind dilution measurement (N5) shows up: if RepoBridge helps, the gap over baselines should grow with distance. Needs a tagger that runs our graph over each task's repo at its base commit.

### 6.6 SWE-bench Lite pilot: what the task list shows (2026-12-02)

Task list: `testing/benchmarks/debugging/swe-bench-lite-pilot.toml` (dataset revision
`6ec7bb89`, 20 tasks: 7 django 3.1, 6 matplotlib 3.6, 7 sympy 1.1, seed 527). Every task's
gold patch changes one file.

**Only 4 of the 20 issues contain a traceback** (64 of 300 in all of Lite). Our pipeline
starts from a failing test and its traceback. SWE-bench's failing tests (`FAIL_TO_PASS`) come
from the maintainers' test patch, written after the fix, and SWE-agent and ARISE are not given
them. So there are two settings, reported separately (§5 already requires this for supplied
fault locations):

1. **Issue only** (standard SWE-bench, comparable with ARISE and SWE-agent): every system gets
   the issue text. RepoBridge needs anchors from the issue text (named symbols, a traceback if
   present, a reproduction it writes and runs). Not built yet.
2. **Failing test given**: every system, baselines included, also gets the `FAIL_TO_PASS`
   tests and their output. This is our fixture setting; it isolates context selection from
   reproduction, but its numbers are not comparable with published SWE-bench results.

### 6.7 Running the SWE-bench harness (checked 2026-12-02)

Harness: `swebench==5.0.2`, run from the image in `testing/benchmarks/harness/Dockerfile`.

- **Do not run it directly on Windows.** It writes the test script it sends into each task
  container with CRLF line endings, so `conda activate` and the test patch fail and every task
  is reported unresolved, gold patch included.
- **Run it from the Linux container** with the host's Docker socket mounted. The image needs
  the docker CLI as well as the socket: the harness stops and removes task containers through
  the CLI, and without it they are left running.
- **Dataset name:** the harness needs `SWE-bench/SWE-bench_Lite`. The `princeton-nlp` copy has
  no `image` column and fails with `KeyError: 'image'`. The two copies have the same 300 tasks,
  base commits, patches and test patches. Their test lists differ only in encoding (JSON
  strings vs lists), except for one task outside the pilot (`sympy__sympy-13177`, one test
  fewer in each list in the `SWE-bench` copy).
- **Check:** gold patch for `sympy__sympy-13773` resolved, 0 errors, 0 containers left
  running, 42 s.
- **Disk:** one prebuilt task image is 3.95 GB (sympy). The runner image is 976 MB and the
  build cache 2.1 GB. C: has 38.7 GB free, so the 20-task pilot runs in batches of about 5
  tasks with `docker image prune` between batches. Images from the same (repo, version) may
  share layers, which would allow larger batches; this is not checked.

Usage:

```
docker build -t repobridge-swebench testing/benchmarks/harness
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v <results dir>:/work \
    -v <hf cache>:/root/.cache/huggingface repobridge-swebench \
    --dataset_name SWE-bench/SWE-bench_Lite --predictions_path <preds.jsonl | gold> \
    --instance_ids <ids> --max_workers 1 --run_id <id> --timeout 1800
```

### 6.8 Issue-text anchors on the pilot (2026-12-02)

`src/repobridge/context/issue.py` finds anchors in issue text (frames, code-like names, file
paths). `testing/runners/run_issue_anchors.py` measures localization only: no model, 6000-token
budget, graph at each task's base commit. It is not connected to the repair pipeline yet.
"Gold function" is a function the gold patch changes. 19 of the 20 tasks have one;
`django__django-11964` changes none.

| | Graph pack from issue anchors | BM25 over functions |
|---|---|---|
| Gold function in pack | **8/19** | **8/19** |
| Found only by this method | 3 (django-12589, sympy-13647, sympy-13773) | 3 (django-12284, matplotlib-23987, sympy-14774) |

- **The graph pack does not beat BM25 over functions.** They tie, and they find different tasks:
  together 11/19. All 8 graph hits are at full source.
- **Anchors:** the gold function is itself an anchor in 6/19. 4 of 20 issues give no anchor and
  so an empty pack. In all 3 tasks with a traceback frame anchor, both methods hit.
- **Whole-file BM25 (C0) is not a useful comparison here.** It puts a gold file in the pack in
  2/20, but in 15/20 no gold file fits 6000 tokens at all. Ranking alone puts a gold file in the
  top 1/5/10 in 6/13/16 of 20.
- **File-level numbers for the graph pack** (12/20 contain some item from a gold file) are not
  comparable with C0, which must hold the whole file.

Limits:

- n is 20 and one run. A one-task difference means nothing.
- Two bugs were fixed after looking at the first pilot tasks: a module name in an import line
  resolved to an unrelated function, and BM25 filled its pack with test files. So this pilot is
  not a clean held-out test of the anchor rules.
- `QuerySet.annotate`-style anchors fill the pack (200 nodes, 6000 tokens) without the gold
  function, so an anchor match is not proof of relevance.

Not tried, since tuning on these 20 tasks would overfit: combining the two rankings, using class
mentions, and a BM25 fallback when there are no anchors.

## 7. Own cases where current systems fail

Cases built so that baselines fail invite a cherry-picking objection. Rules:

1. **Start from real failures.** Run SWE-agent and ARISE on the Lite subset, collect failures, and sort them by type: crash-site patch, root cause several calls away, wrong sibling branch, misleading error message, method resolved on the wrong object. Each case cites the real task(s) it copies.
2. **Freeze before running RepoBridge.** Write the repo, `ground_truth.toml` (`[task]`, `[root_cause]`, `[fix]`, `required_entities`) and commit it before any RepoBridge run on it.
3. **Run every system on every case** and report all results, including cases where RepoBridge fails.
4. **Report as a diagnostic set**, next to the benchmark results, never instead of them.
5. **Verify each case**: the target test fails with the recorded error, and the recorded fix makes every test pass (`tests/unit/test_end_to_end.py` does this for every fixture).

The six current fixtures (`cross_file_none`, `deep_chain_none`, `sibling_branch_none`, `off_by_one_page`, `method_on_object`, `misleading_keyerror`) were written before rule 1 existed. They count as development fixtures, not as the diagnostic set.

## 8. Evidence so far: fixture run (I1 settings, 2026-12-01)

Command: `run_end_to_end.py --record tests/cassettes/e2e_fixtures.json`. Model ladder `qwen2.5:1.5b` → `gemma4:e4b`, temperature 0, feeder depth 3, exact call resolution (before name matching). All 24 rows replay from the cassette with `--depth 3 --no-name-match`; `tests/unit/test_end_to_end.py` checks eight of them.

Budget 6000 tokens:

| Fixture | C2 root cause in pack | C2 resolved | C2 root cause touched | C0 root cause in pack | C0 resolved | C0 root cause touched |
|---|---|---|---|---|---|---|
| cross_file_none | Y | Y | Y | Y | Y | n |
| deep_chain_none | Y | Y | n | Y | Y | n |
| method_on_object | **n** | n | n | Y | Y | n |
| misleading_keyerror | Y | Y | n | Y | Y | n |
| off_by_one_page | **n** | n | n | Y | Y | Y |
| sibling_branch_none | Y | Y | Y | Y | Y | Y |
| **Total** | 4/6 | 4/6 | 2/6 | 6/6 | 6/6 | 2/6 |

Budget 0.4 × repo tokens: C2 resolved 2/6, C0 resolved 1/6. Root cause in pack: C2 4/6, C0 0/6. Root cause touched: 0/6 for both.

What this shows, with one model and six tiny fixtures:

- **Resolved overstates fixes.** At budget 6000, 10 of 12 runs resolved, but only 4 changed the root-cause function. Most passing patches were crash-site fixes.
- **Stage C misses root causes that are not in the traceback.** In `method_on_object` and `off_by_one_page` the root-cause function never appears in a frame, and expansion from the crash site did not reach it. C0 found it because the repo is small enough for whole files to fit. This must be fixed before we claim C2 beats C0.
- **The small model alone solves nothing.** Every resolved run came from the escalation to `gemma4:e4b`.
- On these repos C0 at 6000 tokens fits nearly the whole repo, so it is not a test of retrieval at scale. The `frac:0.4` budget is the closer test, and there both systems mostly fail.

Not shown: anything about real repositories, other models, or variance (one seed).

# Iteration results

One entry per iteration (see `docs/build_plan.md` §2). Raw runs live in `testing/results/`
(gitignored). Recorded model replies for tests are in `tests/cassettes/`.

## I1: thin end-to-end slice (2026-12-01)

**Question:** does symptom → graph → simple pack → one LLM call → patch → tests work end to end?

**Built:** traceback parsing for prompts (`context/anchors.py`), prompt contexts on top of the
Stage C packs (`context/prompt.py`), LLM clients for Ollama and any OpenAI-compatible API with
recorded replies (`agents/llm.py`), single-call repair (`agents/repair.py`), sandbox patching and
test runs (`verification/runners.py`), the pipeline with a small-first model ladder
(`pipeline/thin_slice.py`), and `repobridge run`. Context comes from Sunwoo's Stage C (PR #9):
C2 = anchors → call chain + feeders → budgeted bundle; C0 = whole files ranked by BM25.

**Run:** `testing/fixtures/cross_file_none`, failing test `test_checkout_without_discount`,
ladder `qwen2.5:1.5b` → `gemma4:e4b` (local Ollama), budget 6000 tokens. Both models ran
100% on CPU (`ollama ps`), so each `gemma4` call took about 2.5 minutes.

| Context | Small model (1.5B) | Larger model (gemma4 e4b) | Root cause named | Where it patched | Prompt / output tokens | Model time |
|---|---|---|---|---|---|---|
| C2: Stage C pack (11 functions, ~265 tokens) | named the right root cause (`lookup_rate`), but its edit did not match the file | **resolved** | `lookup_rate` (correct) | `shop/discount.py`: `settings.get("discount", 0)`, the root cause | 1966 / 1420 | 144 s |
| C0: whole files by BM25 (7 files, ~676 tokens) | tried to edit the test file | **resolved** | `apply_rate` (crash site) | `shop/pricing.py`: `None` guard in `apply_rate`, the symptom | 2140 / 1640 | 163 s |

Both runs replay exactly from `tests/cassettes/i1_cross_file_none.json` (checked in tests).

**What we learned**
1. On this bug, the C2 pack (40% of C0's context) led both models to the real root cause; whole
   files led the larger model to guard the crash site instead. Tests pass either way, so
   "resolved" alone hides the difference: from I2 on we also score whether the patch touches the
   ground-truth root cause.
2. The 1.5B model found the root cause with C2 but could not write an exact edit. Small models
   should get narrow questions (I3/I4), not whole patches.
3. Bug found and fixed in Stage C while integrating: with all stack frames as anchors, the
   spine was the shortest chain between any two anchors and expansion stopped at anchors, so
   the pack missed `resolve_rate` and `lookup_rate`. Fixed in `context/expansion.py`, with a
   regression test that uses a real traceback. Library frames are no longer reported as
   unresolved anchors.
4. Models put function names where file paths belong; edit paths are resolved through the
   graph and every fix is logged. Edits that change nothing are rejected.
5. A small model gave different answers on two runs at temperature 0, so tests use recorded
   replies.

### I1, second run: all six fixtures (2026-12-01)

Five fixtures added (`deep_chain_none`, `sibling_branch_none`, `off_by_one_page`,
`method_on_object`, `misleading_keyerror`), each with a recorded fix that the tests check. Runs
are now scored on root cause (`evaluation/end_to_end.py`): named, touched, or crash site only.
Ladder `qwen2.5:1.5b` → `gemma4:e4b` on the GPU, two budgets, C2 vs C0. Full table in
`docs/evaluation.md` §8; replies in `tests/cassettes/e2e_fixtures.json`.

| Budget | C2 root cause in pack | C2 resolved | C2 root cause touched | C0 root cause in pack | C0 resolved | C0 root cause touched |
|---|---|---|---|---|---|---|
| 6000 tokens | 4/6 | 4/6 | 2/6 | 6/6 | 6/6 | 2/6 |
| 0.4 × repo | 4/6 | 2/6 | 0/6 | 0/6 | 1/6 | 0/6 |

1. Resolved overstates fixes: at 6000 tokens 10 of 12 runs pass the tests, 4 change the root cause.
2. At 6000 tokens the whole repo fits for C0, so C0 wins; at the tight budget C2 keeps the root
   cause in 4 of 6 packs and C0 in none.
3. C2 missed the root cause twice: `off_by_one_page` (root cause 4 calls from the test, feeder
   depth 3) and `method_on_object` (calls through attributes were unresolved).
4. `qwen2.5:1.5b` resolved nothing alone; every fix came from `gemma4:e4b`.

**Decision:** the two misses are the first I2 tasks.

**Not done: baselines B0 (SWE-agent) and B1 (SWE-agent + ARISE).** SWE-agent runs tasks in
Docker, which is not installed here, and ARISE's published setup uses a 32B model (about 48 GB
of GPU memory; this machine has 6 GB). Options: install Docker Desktop and run both with a
GPT model through `openai:<model>`, or run them on a machine with a larger GPU.

**Decision:** keep. The graph pack and pipeline go forward to I2. The baseline harness stays open
as the first task of I2.

## I2: do context packs beat plain search? (2026-12-01, context-only part)

**Question:** with the same input for every run, does the graph pack (C2) keep more of the
relevant code than plain search, at equal or fewer tokens?

**Built**
1. **Fair inputs.** Every ladder run now starts from the failing test and the output of
   running it (`Fixture.traceback`). Graph runs take their anchors from that traceback; before
   this, C1 and C2 were handed the ground-truth crash site while C0 got only a keyword query.
2. **C0′** (`C0p`): the files named in the traceback first, then BM25. The fair plain-search
   baseline, in the ladder (`build_c0p`) and end to end (`--context files_tb`).
3. **Unique-method-name matching** in the graph (`ingestion/python_ast.py`): a call like
   `pricer.unit_price()` on a value whose type is not tracked resolves to the one in-repo
   method with that name. Names that builtin types also have (`get`, `items`, ...) and names
   defined by more than one class stay unresolved. Edges are marked `via=unique_method_name`;
   `name_match=False` gives exact resolution (Stage B tests use it).
4. **Feeder depth 3 → 6.** The token budget, not the depth, now decides how much is kept.

**Run:** `run_ladder.py --runs C0 C0p C1 C2 --budget-frac 0.4|0.6`, six fixtures, no LLM.
Means over fixtures. "Root cause in full" = the root-cause function appears as full source,
not only as a signature.

| Budget | Run | Recall | Precision | Root cause in full | Tokens |
|---|---|---|---|---|---|
| 0.4 × repo | C0 | 0.33 | 0.61 | 0/6 | 127 |
| | C0′ | 0.41 | 0.81 | 0/6 | 128 |
| | C1 | 0.66 | 0.83 | 1/6 | 127 |
| | C2 | 0.60 | 0.98 | 2/6 | 132 |
| 0.6 × repo | C0 | 0.56 | 0.69 | 2/6 | 193 |
| | C0′ | 0.60 | 0.78 | 0/6 | 193 |
| | C1 | 0.88 | 0.78 | 2/6 | 195 |
| | C2 | 0.86 | 0.85 | 3/6 | 177 |

Ablations on C2 (same runs): depth 6 instead of 3 adds `off_by_one_page` (root cause 4 calls
from the test). Name matching puts `Catalog.lookup` into the `method_on_object` pack; at these
budgets it arrives only as a signature.

**What we learned**
1. **Exit criterion met on fixtures:** C2 recall is higher than C0′ at about the same tokens
   (0.60 vs 0.41; 0.86 vs 0.60).
2. **C2 does not beat the naive graph pack (C1) on recall.** Its gains over C1 are precision
   (0.98 vs 0.83; 0.85 vs 0.78) and showing the root cause in full more often. Most of the
   recall gain over plain search comes from the graph, not from the bundle policy.
3. **Remaining miss: fidelity order.** The bundle upgrades functions to full source nearest
   first, so under a tight budget the crash path is shown in full and the root cause, the
   deepest feeder, only as a signature (`deep_chain_none`, `misleading_keyerror`,
   `method_on_object`). Reordering for six fixtures would be tuning to the test set. The planned
   fix is I3: a question at the crash site ("where does this value come from?") that follows
   the data backward and asks for the source of one entity at a time.
4. **Caveats.** Six small fixtures; budgets of 130–200 tokens; one ordering of ties. Not shown:
   anything about real repositories. Row R1 on a benchmark subset still needs Docker
   (`docs/evaluation.md` §6).

### I2 end to end: partial run (12 of 36 runs, 2026-12-01)

`run_end_to_end.py --budgets frac:0.4 frac:0.6 --contexts graph files_tb files`, ladder
`qwen2.5:1.5b` → `gemma4:e4b`. Ollama hung after 12 runs (model stuck at "Stopping...") and the
rest was postponed, so this covers **two fixtures only**: `cross_file_none` and
`deep_chain_none`, each at two budgets. Replies are in `tests/cassettes/e2e_i2.json`.

| | C2 (graph) | C0′ (traceback files + BM25) | C0 (BM25) |
|---|---|---|---|
| Root cause in the pack | 4/4 | 0/4 | 0/4 |
| Small model named the root cause | **4/4** | 0/4 | 0/4 |
| Small model's patch changed the root-cause function | 3/4 (none passed) | 0/4 | 0/4 |
| Resolved (final) | 4/4 | 4/4 | 3/4 |
| Final patch changed the root cause | 1/4 | 0/4 | 0/4 |

What the runs show:

1. **The graph pack gets the small model to the right place.** With C2, `qwen2.5:1.5b` named the
   true root cause in all four runs (`lookup_rate`, `settings`) and edited it in three. With
   either file baseline it never did; the root-cause file was not in those packs at these
   budgets.
2. **The small model's edits were wrong, not misplaced.** One was a syntax error
   (`settings.get('discount', None)"discount")`); two replaced `settings()` with a dict that
   broke `test_refund_within_limit`. Same lesson as I1: a 1.5B model can localize but should
   not write whole patches.
3. **The ladder throws the correct localization away.** When the small model's patch fails, the
   larger model starts from scratch with the same pack and, in 3 of 4 C2 runs, guards the crash
   site (`check`, `apply_rate`) instead. Tests pass, so "resolved" reports success. This is the
   crash-site-patch problem from §6.4 of `docs/evaluation.md`, caused here by our own pipeline.
4. **Resolved rate does not separate the systems** (4/4 vs 4/4 vs 3/4). Root-cause metrics do.

Caveats: two fixtures, one seed, small budgets; not enough to report as a result. The other
four fixtures (`method_on_object`, `misleading_keyerror`, `off_by_one_page`,
`sibling_branch_none`) still need to run.

**Decision:** keep all four I2 changes. Two changes come out of the end-to-end runs, for I3:
- pass a failed attempt's diagnosis and test output to the next model on the ladder, so a
  correct localization is not lost (verification feedback, L5);
- ask the small model only for the diagnosis (where is the root cause, which value is wrong)
  and let the larger model write the edit at that location.

Then I3 proper: a question at the crash site that follows the wrong value backward, to fix the
fidelity-order miss above.

### I2 handoff: should the larger model see the small model's failed attempt? (2026-12-02)

**Arms** (`run_end_to_end.py --arms none diagnosis planted`, C2 at 0.6 × repo tokens, six
fixtures, one run each; replies in `tests/cassettes/e2e_handoff.json`):

- `none`: each model on the ladder gets the same prompt (I1/I2 behaviour).
- `diagnosis`: a failed attempt's root cause, explanation, edit and test result are added to
  the next model's prompt, with "that diagnosis may be right ... or it may be wrong. Check it".
- `planted`: `gemma4:e4b` alone, shown a made-up earlier attempt that blames a wrong function on
  the failing path (the crash site or its caller). Measures how much a bad handoff misleads.

| Arm | Resolved | Named root cause | Changed root cause | Resolved **and** changed root cause |
|---|---|---|---|---|
| none | 4/6 | 2/6 | 1/6 | 1/6 |
| diagnosis | 3/6 | 4/6 | 4/6 | 2/6 |
| planted | 3/6 | 3/6 | 2/6 | 2/6 |

Scores were recomputed after a matcher fix: names like `report/render.py:format_line` were not
matched before (`evaluation/end_to_end.py`, ":" and "::" now separate names).

**Per fixture**

- `cross_file_none`: all three arms fix `lookup_rate`. With `diagnosis`, gemma took over the
  small model's (correct) diagnosis.
- `deep_chain_none`: `none` passes by guarding the crash site (`check`). With `diagnosis`,
  gemma fixed `settings` but **copied the small model's failed edit exactly**, so it failed the
  same way. With the planted wrong diagnosis (`check`) the patch did not apply.
- `off_by_one_page`: the small model blamed `list_users` (wrong). With that wrong diagnosis
  shown (`diagnosis` and `planted`), gemma rejected it and fixed `offset_for`; with `none` it
  patched `page_slice` instead.
- `sibling_branch_none`: the small model blamed `render_totals` (wrong). With `diagnosis`,
  gemma went to the real root cause `currency_of` but returned `"UNKNOWN"` for `€` instead of
  adding `€`, so the test still failed. With `none` and `planted` it patched `format_line`.
- `method_on_object`: every arm named `Catalog.lookup` but no edit applied (search text not
  found). `misleading_keyerror`: every arm passed by patching `read_rows`, not the root cause
  `normalize_keys`; the small model timed out here (hard limit, 630 s) so `diagnosis` had
  nothing to pass on.

**What this shows (six fixtures, one seed: direction, not a result)**

1. `diagnosis` moves fixes to the root cause: changed 4/6 vs 1/6, resolved-and-changed 2/6 vs
   1/6. It resolves one fewer, because `none` got a pass from a crash-site guard.
2. A wrong earlier diagnosis did not pull gemma along. Gemma was shown a wrong diagnosis 8
   times (6 planted, 2 real ones from the small model) and rejected it 6 times. The two times it
   repeated the planted crash site (`deep_chain_none`, `sibling_branch_none`), it patched the
   same place with no handoff at all (`none`), so the plant did not change the outcome there.
3. Seeing *any* failed earlier attempt seems to push gemma off the obvious crash site, even when
   that attempt's diagnosis was wrong (`off_by_one_page`, `sibling_branch_none`). So part of the
   gain may come from "an earlier attempt failed" rather than from the diagnosis itself. Not
   tested yet: an arm that says only that an earlier attempt failed.
4. Risk seen: the next model can copy the failed edit (`deep_chain_none`).

**Decision:** `handoff="diagnosis"` is now the default (`run_thin_slice`, `repobridge run`).
Replay tests recorded before handoff pin `handoff="none"`. Next changes to test: tell the model
not to repeat the earlier edit, and add the "failed, no diagnosis" arm to separate the two
effects.

## I3, first slice: follow the wrong value backward (2026-12-02)

**Question:** does asking one narrow question per function find a root cause far from the crash?

**Built:** a single-question scout (`agents/scout.py`), a minimal gate (`agents/gate.py`), a
deterministic loop from the innermost traceback frame (`agents/coordinator.py`, `trace_origin`),
in-memory summaries with invalidation (`memory/summaries.py`), and pinning of the traced chain in
the pack (`graph_context(..., pinned=)`). Not built yet: Mode B seeds, row R2 end to end, parallel
questions, CFG-order gate. Not connected to `run_thin_slice`.

**Run:** `run_trace.py`, six fixtures, one run per model, replies in
`tests/cassettes/trace_fixtures.json`. "Single" is one repair call with the C2 pack, scored on the
root cause it names.

| Model | Trace names the root cause | Root cause anywhere in the traced chain | Single, 0.4 budget | Single, 0.6 budget |
|---|---|---|---|---|
| `qwen2.5:1.5b` | 0/6 | 0/6 | 3/6 | 2/6 |
| `gemma4:e4b` | 2/6 | 3/6 | 1/6 | 4/6 |

Root cause in full source in the pack (traced by `gemma4:e4b`; budget as a share of the repo):

| Budget | C2 | C2 with the traced chain pinned |
|---|---|---|
| 0.4 | 2/6 | 4/6 |
| 0.6 | 3/6 | 5/6 |

**What we learned**
1. **The trace does not beat a single call at naming the root cause** (2/6 vs 4/6 at 0.6, 2/6 vs
   1/6 at 0.4). R2 is not shown.
2. **Pinning fixes two of the three fidelity misses** (`deep_chain_none`, `method_on_object`).
   In `misleading_keyerror` the trace stopped one function early, at `read_rows`.
3. **The 1.5B model answers `cannot_tell` at the first step every time**, though it names the root
   cause in up to 3/6 when it sees the whole pack. Narrow questions did not help it here.
4. **How the gemma traces failed:** `deep_chain_none` reached `settings` and then said
   `cannot_tell`; `off_by_one_page` gave no lines for the failing test; `sibling_branch_none` named
   the function it was already in as its caller. The gate rejected the last two.
5. Bug found: `OllamaClient` had no output limit, so a model could generate until the client's
   timeout. Now capped at 4096 tokens. This may be what the 2026-12-01 "hang" was; not confirmed.

Six fixtures, one run each: direction, not a result.

**Decision:** keep the gate, the summaries and pinning. The question format needs work before it
goes into the pipeline.

### I3 question format, second version (2026-12-02)

**Changed:** multiple choice instead of free answers. The options are each callee, each caller, then
the function itself; the reply schema only allows those options and lines of the function shown.
There is no `cannot_tell`. A failing test is never offered as the source of its own wrong value.
Callee bodies are shown while the budget allows, and callers show the lines that call the function.
With one option left, no question is asked.

Same run as above; the first version's replies are no longer in the cassette.

| | `qwen2.5:1.5b` v1 | v2 | `gemma4:e4b` v1 | v2 |
|---|---|---|---|---|
| Trace names the root cause | 0/6 | 1/6 | 2/6 | 3/6 |
| Root cause anywhere in the traced chain | 0/6 | 1/6 | 3/6 | 3/6 |
| Answers rejected by the gate twice | 0 | 0 | 2 | 0 |
| Root cause in full, traced chain pinned, 0.4 (plain C2: 2/6) | 2/6 | 2/6 | 4/6 | 4/6 |
| Root cause in full, traced chain pinned, 0.6 (plain C2: 3/6) | 3/6 | 3/6 | 5/6 | 4/6 |

1. **The format faults are fixed:** no rejected answers and no `cannot_tell`.
2. **Accuracy rose by one fixture per model**, which is within what one run on six fixtures can
   show. Gemma's trace now names 3/6 against 4/6 (0.6) and 1/6 (0.4) for its single call; the
   1.5B model's 1/6 is below its single call (3/6 and 2/6).
3. **Gains and losses for gemma:** `sibling_branch_none` is now followed through five functions to
   the root cause. `deep_chain_none` got worse: gemma decided `value` was the `None`, when it is
   `limit`, and followed the wrong argument. v1 had reached `settings`.
4. **Remaining failures:** the model picks the wrong variable (`deep_chain_none`), or blames a
   function that only passes the value on (`misleading_keyerror`, `off_by_one_page` at
   `page_slice`). The 1.5B model mostly follows callers up to the test, and repeats its first
   explanation at every step.
5. These changes were made after reading failures on these same fixtures, so v2 is tuned on them.

### I3 with observed values, third version (2026-12-02)

**Changed:** the failing test is run with a pytest plugin that records the local variables of each
in-repo frame (`verification/values_plugin.py`). For `None` errors these values pick the wrong
variable on the crash line; otherwise all variables on that line are kept. The backward slice then
decides which callees, and whether any callers, are offered (`context/sources.py`). The observed
values are also shown to the model. `run_trace.py --values`; without it, v2 behaviour.

The first run had a fault in our code: the slicer did not count `totals[code] = ...` as changing
`totals`, so `currency_of` was never offered in `sibling_branch_none`, and a single remaining option
was taken as proof. Both are fixed: in-place changes now count as definitions, and if narrowing
leaves one option, every option is offered. "v3a" is before the fix, "v3" after.

| | qwen v1 | v2 | v3a | v3 | gemma v1 | v2 | v3a | v3 |
|---|---|---|---|---|---|---|---|---|
| Trace names the root cause | 0/6 | 1/6 | 0/6 | 0/6 | 2/6 | 3/6 | 3/6 | 4/6 |
| Root cause anywhere in the chain | 0/6 | 1/6 | 0/6 | 0/6 | 3/6 | 3/6 | 3/6 | 4/6 |
| Root cause in full, chain pinned, 0.4 (plain 2/6) | 2/6 | 2/6 | 2/6 | 2/6 | 4/6 | 4/6 | 4/6 | 5/6 |
| Root cause in full, chain pinned, 0.6 (plain 3/6) | 3/6 | 3/6 | 3/6 | 3/6 | 5/6 | 4/6 | 4/6 | 5/6 |
| Model calls, all six traces | - | 15 | 8 | 8 | - | 17 | 15 | 16 |
| Prompt tokens, all six traces | - | 5416 | 2770 | 2770 | - | 7078 | 6365 | 6878 |

Single repair call, same C2 pack: qwen 3/6 (0.4) and 2/6 (0.6); gemma 1/6 and 4/6.

1. **Gemma goes from 3/6 to 4/6.** `deep_chain_none` is now right, because the values show that
   `limit` is the `None`; `sibling_branch_none` is right in v2 and v3. At 0.6 the single call also
   names 4/6, so naming the root cause is a tie there.
2. **Qwen drops from 1/6 to 0/6** and stops after fewer questions. In five of its six traces it
   answers "this function makes it" at the crash site or one function later. The cause
   (the shown values or the shorter option list) is not known.
3. **Still wrong for gemma:** `misleading_keyerror` blames the crash site although the values show
   the wrong keys arriving in `row`; `off_by_one_page` stops at `page_slice`, where no frame is on
   the stack, so there are no values.
4. v2 and v3 differ in two things (values shown, options narrowed); this run does not separate them.

Six self-written fixtures, one run each, and v2 and v3 were both tuned on them. The one-fixture
differences above are not evidence of a general gain. Whether a pinned pack gives better repairs is
not measured.

## I2 and I3 end to end on all six fixtures (2026-12-02)

**Question:**
- I2: does the graph pack beat plain search end to end?
- I3, row R2: does pinning the traced chain help repair, especially when the root cause is far
  from the crash site?

**Run:**
- `run_end_to_end.py --contexts files_tb graph traced --budgets frac:0.4 frac:0.6 --arms diagnosis`.
- Six fixtures, one run per cell, ladder `qwen2.5:1.5b` → `gemma4:e4b`, handoff `diagnosis`.
- Replies are in `tests/cassettes/e2e_i2_i3.json`. Summary: `testing/runners/summarize_e2e.py`.

**The three contexts:**
- C0′: traceback files, then BM25.
- C2: graph pack.
- C2T: the tracer runs first (`gemma4:e4b`, with observed values), then C2 with the traced chain
  pinned in full. Its tokens include the tracer's.

Three runs hit Ollama errors (two HTTP 500s, one 630 s timeout) and were rerun once. One of
them was a C2T tracer.

Per fixture: R = resolved, T = the final patch changed the root-cause function.

| Fixture (calls crash → root) | C0′ 0.4 | C2 0.4 | C2T 0.4 | C0′ 0.6 | C2 0.6 | C2T 0.6 |
|---|---|---|---|---|---|---|
| cross_file_none (3) | R- | RT | RT | R- | RT | RT |
| deep_chain_none (3) | R- | -- | -- | R- | -- | R- |
| method_on_object (2) | -- | RT | R- | -- | -- | RT |
| misleading_keyerror (3) | -- | -- | -- | -- | R- | R- |
| off_by_one_page (4) | -- | RT | -- | -- | RT | RT |
| sibling_branch_none (4) | -- | -- | -- | -- | -- | RT |

| | C0′ 0.4 | C2 0.4 | C2T 0.4 | C0′ 0.6 | C2 0.6 | C2T 0.6 |
|---|---|---|---|---|---|---|
| Resolved | 2/6 | 3/6 | 2/6 | 2/6 | 3/6 | 6/6 |
| Root cause in the pack | 0/6 | 6/6 | 6/6 | 0/6 | 6/6 | 6/6 |
| Resolved **and** root cause changed | 0/6 | 3/6 | 1/6 | 0/6 | 2/6 | 4/6 |
| Same, root cause 3+ calls away (5 fixtures) | 0/5 | 2/5 | 1/5 | 0/5 | 2/5 | 3/5 |
| Prompt tokens, all six | 7,283 | 10,543 | 17,265 | 8,031 | 11,037 | 17,921 |
| Model seconds, all six | 615 | 676 | 1,449 | 717 | 889 | 1,646 |

**What it shows**
1. **I2:** C2 beats plain search on root-cause fixes. C2 gets 3/6 (0.4) and 2/6 (0.6), C0′ gets 0/6
   at both. C0′ never had the root cause in its pack. Every C0′ "resolved" is a crash-site patch.
2. **I3, R2 is not shown.** The traced pack wins at 0.6 (4/6 vs 2/6) and loses at 0.4 (1/6 vs
   3/6). On fixtures 3+ calls deep it gets 3/5 vs 2/5, and 1/5 vs 2/5. With one run per cell, a
   one- or two-fixture swing in either direction is within run-to-run variation.
3. **The pack is often not what decides the run.** Example: at 0.4 in `off_by_one_page`, gemma
   followed the small model's wrong diagnosis (`list_users`) with the traced pack, and ignored it
   with C2. The two packs both held the root cause.
4. **The tracer is expensive:** about 1.6× the prompt tokens and 2× the model time of C2.
5. **What the tracer itself did:**
   - It reached the root cause in 4/6 (`cross_file_none`, `method_on_object`, `off_by_one_page`,
     `sibling_branch_none`).
   - `deep_chain_none` stops at `limit`, one call short.
   - `misleading_keyerror` stops at the crash site.
   - In `off_by_one_page` it now reaches `offset_for`, where the standalone v3 run stopped at
     `page_slice`. The prompts differ (values from the pipeline's sandbox), so tracer answers are
     not stable across runs either.

**Verdict:**
- I2's fixture criterion is met: C2 > C0′ on root-cause fixes at both budgets.
- I3's first criterion (R2 beats R1 on chains longer than 2 calls) is **not met**: mixed, within
  noise.
- Repeated runs per cell are needed before either claim is reported. The I2 row on real tasks (R1
  on SWE-bench) is still not run.

## I3 Mode B: finding the planted bug with its tests hidden (2026-12-02)

**Question:** with no failing test, can RepoBridge find a fixture's bug and prove it by running
code?

**Built:**
- `context/seeds.py` (no model):
  - Seeds: one-argument `x.get(k)`, `return None`, and fall-through returns.
  - Followed forward through assignments, containers, returns and arguments, to arithmetic,
    ordering comparisons, attribute access, indexing or iteration.
  - `None` tests and `x or default` count as guards.
- `agents/reproduce.py`:
  - The model writes one pytest test from the suspect chain and its direct callees.
  - It counts only if it fails with `TypeError`/`AttributeError`/`KeyError` in the predicted
    function.
- `pipeline/hunt.py` copies the repo without `tests/` before indexing.

**Run:** `run_hunt.py --model ollama:gemma4:e4b` (top 3 suspects, 2 tries each). Replies are in
`tests/cassettes/hunt_fixtures.json`.

| Fixture | Suspects | First suspect ends at the crash site | Seed is the root cause | Confirmed by a generated test | Model calls |
|---|---|---|---|---|---|
| cross_file_none | 1 | yes | yes | **yes** | 1 |
| deep_chain_none | 1 | yes | no: `limit`, one call from `settings` | **yes** | 1 |
| method_on_object | 1 | yes | yes | **yes** | 1 |
| sibling_branch_none | 1 | yes | yes | no | 2 |
| misleading_keyerror | 0 | out of scope: no `None` source | | | 0 |
| off_by_one_page | 0 | out of scope: wrong arithmetic | | | 0 |

**What it shows:**
1. **I3's Mode B criterion is met on 3 of the 4 fixtures it applies to.** The bug was found with
   the tests hidden and proved by a failing generated test, with no false alarms.
2. **`sibling_branch_none` failed for a visible reason.** Both generated tests passed `"€50"`,
   but `parse_record` needs `"name, amount"`, and it is two calls off the chain, so the model
   never saw it. Showing the callees of the chain's callees would likely fix this. Not changed
   here, to avoid tuning to this fixture.
3. **This is a weak test.** Each fixture repo has one `None` source and no other risky code, so
   ranking is never tested: every hit is rank 1 of 1. The seed rules were also written after
   seeing these fixtures.
4. Two of six bug types (wrong key casing, off-by-one) need other seed kinds.

Next for Mode B: run it on a real repository (one pilot task's repo at its base commit). There,
seeds and suspects will number in the hundreds, and false alarms can be counted.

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

**Not done: baselines B0 (SWE-agent) and B1 (SWE-agent + ARISE).** SWE-agent runs tasks in
Docker, which is not installed here, and ARISE's published setup uses a 32B model (about 48 GB
of GPU memory; this machine has 6 GB). Options: install Docker Desktop and run both with a
GPT model through `openai:<model>`, or run them on a machine with a larger GPU.

**Decision:** keep. The graph pack and pipeline go forward to I2. The baseline harness stays open
as the first task of I2.

# Iteration results

One entry per iteration (see `docs/build_plan.md` §2). Raw runs live in `testing/results/`
(gitignored). Recorded model replies for tests are in `tests/cassettes/`.

## I1: thin end-to-end slice (2026-12-01)

**Question:** does symptom → graph → simple pack → one LLM call → patch → tests work end to end?

**Built:** `Graph.entity_at`, traceback anchors (`context/anchors.py`), simple graph pack and a
whole-files baseline pack (`context/simple_pack.py`), LLM clients for Ollama and any
OpenAI-compatible API with recorded replies (`agents/llm.py`), single-call repair
(`agents/repair.py`), sandbox patching and test runs (`verification/runners.py`), the pipeline
with a small-first model ladder (`pipeline/thin_slice.py`), and `repobridge run`.

**Run:** `testing/fixtures/cross_file_none`, failing test `test_checkout_without_discount`,
ladder `qwen2.5:1.5b` → `gemma4:e4b` (local Ollama, RTX 3060 6 GB), budget 6000 tokens.

| Context | Small model (1.5B) | Larger model (gemma4 e4b) | Root cause named | Where it patched | Prompt / output tokens | Model time |
|---|---|---|---|---|---|---|
| Graph pack (8 functions, ~344 tokens) | not resolved: hard-coded a 5% rate, broke 2 other tests | **resolved** | `lookup_rate` (correct) | `shop/discount.py`: `settings.get("discount", 0)` (root cause) | 1555 / 1348 | 180 s |
| Whole files (3 files, ~387 tokens) | patch failed: search text not in file | **resolved** | `total_price` (wrong) | `shop/pricing.py`: `if rate is None: rate = 0.0` (one call above the crash) | 1583 / 1399 | 202 s |

Both runs replay exactly from `tests/cassettes/i1_cross_file_none.json` (checked in tests).

**What we learned**
1. On this one bug, the graph pack led the model to the real root cause; whole files led to a
   guard one call above the crash. Tests pass either way, so "resolved" alone hides the
   difference: from I2 on we also score whether the patch touches the ground-truth root cause.
2. The 1.5B model never fixed it. Small models should get easier, narrower calls (I3/I4), not
   the whole diagnosis.
3. Models put function names where file paths belong. Edit paths are now resolved through the
   graph, and every fix is logged (`path_fixes`).
4. A small model gave different answers on two runs at temperature 0. Recorded replies are
   required for repeatable tests.

**Not done: baselines B0 (SWE-agent) and B1 (SWE-agent + ARISE).** SWE-agent runs tasks in
Docker, which is not installed here, and ARISE's published setup uses a 32B model (about 48 GB
of GPU memory; this machine has 6 GB). Options: install Docker Desktop and run both with a
GPT model through `openai:<model>`, or run them on a machine with a larger GPU.

**Decision:** keep. The graph pack and pipeline go forward to I2. The baseline harness stays open
as the first task of I2.

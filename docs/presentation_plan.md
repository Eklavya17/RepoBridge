# Minimum plan for the Dec 8 presentation

**Changed 2026-12-03:** the demo must show RepoBridge improving ARISE. That comparison (SWE-agent
+ ARISE with and without RepoBridge context, same tasks) is scripted in
[`vm_runbook.md`](vm_runbook.md) and runs on the test VM. The items below still apply around it.

Written 2026-12-03. Goal: what we show is real, reproducible on a laptop with no GPU, and honest
about what is not done. No new features unless one is listed here.

## What we already have

| Claim | Evidence | Where |
|---|---|---|
| The graph pack (C2) beats file search (C0′) on fixtures | Resolved and root cause changed: C2 3/6 and 2/6, C0′ 0/6 at both budgets. Every C0′ "resolve" patched the crash site only | `docs/results/iterations.md`, I2/I3 section |
| The traced pack (C2T) helps on long chains | **Not shown.** 4/6 vs 2/6 at budget 0.6 but 1/6 vs 3/6 at 0.4; one run each | same |
| Mode B finds a bug without its test | 3 of the 4 fixtures with a `None` bug, confirmed by a generated failing test | same, Mode B section |
| Real benchmark, localization only | On the 20-task SWE-bench Lite pilot, the issue-anchor pack holds the gold function in 8/19, **the same as BM25** (11/19 combined) | `docs/evaluation.md` |
| Ledger and masking | Built and unit-tested; prompt stays at or under 2K tokens; **not yet used by a model run** | commit `e54cf5b` |
| Architecture slides | 2 slides already built | `docs/slides/architecture/` |

## Must do (about 1 day)

| # | Task | Output | Time |
|---|---|---|---|
| 1 | **Results figure and table.** Extend `make_report.py` (or `summarize_e2e.py`) to draw one chart from `testing/results/e2e/i2_i3/summary_merged.json`: per context and budget, resolved vs. "resolved and changed the root cause" | `docs/results/fig_e2e.png` + table | 1 h |
| 2 | **Offline demo.** `scripts/demo.py <fixture>` replays the recorded replies (`tests/cassettes/e2e_i2_i3.json`) and prints, side by side: C0′ patches the crash site; C2T's tracer chain and its root-cause patch, and the test result. No Ollama, under a minute | a demo that cannot fail on stage | 2 h |
| 3 | **README status.** Replace "Status: skeleton" with what runs now, the demo command, and links to the results | README | 30 min |
| 4 | **Results slide.** One slide: the figure from 1, the Lite pilot localization line, and three limitations (below). It goes into the existing deck | updated `repobridge_architecture.pptx` | 1 h |
| 5 | **Freeze.** Full test suite, then a local tag `presentation-2026-12-08`; you push | tag | 15 min |

Limitations to say out loud:
1. Six self-written fixtures, one run per setting; the tracer and Mode B rules were written after
   seeing them.
2. No end-to-end SWE-bench resolve rate yet; on real issues our pack localizes no better than
   BM25.
3. Baselines (ARISE, SWE-agent) run on the VM by a teammate; their numbers go in only if they
   arrive.

## Should do if time allows (runs overnight)

| # | Task | Why | Cost |
|---|---|---|---|
| 6 | Repeat the 36-run fixture grid twice more and report the range | Turns "C2T vs C2 within noise" into a measured statement; the C2 > C0′ claim needs it too | about 3–4 h of Ollama, unattended |
| 7 | Baseline localization on the same Lite tasks (teammate, `docs/baseline_quickstart.md`) | A comparison row on real tasks | teammate's time |

## Cut until after the presentation

- I4 E.1–E.4 (localizer, stricter gate, coordinator). E.1/E.3 were started (design only, no code).
- I5–I7, Mode B on a real repo, VM testing.
- Ledger measurements (row R4): need the coordinator.

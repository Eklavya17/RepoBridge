# Build plan: from the graph to the full architecture

This document turns the literature into concrete build steps for the rest of RepoBridge (Stages C–H). Each step names the paper mechanism it borrows, what we change, and how we measure it.

> **Update 2026-12-01:** the base system (ARISE) and the frozen architecture are now in [`architecture_v1.md`](architecture_v1.md). Its ablation (B0/B1/R1–R5) replaces the generic ladder for end-to-end claims. Stages below are unchanged; they build the R-rows.

Status as of **2026-11-30**: Stage A (contracts), Stage B (graph) and the communication layer are on `main`. Everything below is still to build.

> **How to read the numbers.** Paper figures come from the papers' own text. Figures marked † were read from a machine summary of the part of the paper we could not read word for word. Check † numbers against the paper before quoting them in the report.

---

## 0. Iterations (I0–I7)

Restored from `45bb736` (iterative plan). Status as of 2026-12-02; numbers are in [`results/iterations.md`](results/iterations.md).

| # | Question it answers | Build (components from §3) | Measure | Done when |
|---|---|---|---|---|
| **I0** ✅ | Can we represent a repo and pass messages? | Contracts, graph, slices, NLIP | Ground-truth queries on the fixture | Done: 147 tests pass |
| **I1** ✅ (B0/B1 not run) | Does a thin end-to-end slice work? | `entity_at`; a simple pack (anchor plus callers and callees, full code, no ranking); LLM adapter with recorded replies (E0.1–E0.2); one LLM call that diagnoses and patches; run the test. **Also:** a harness that runs B0 and B1 on the same tasks (H.1) | Fixed or not, tokens, time, for us and for B0/B1 | The fixture bug is fixed end to end with a local model, and B0 and B1 each produce `run.json` on the dev subset |
| **I2** ✅ on fixtures; R1 on SWE-bench not run | Do context packs beat plain search? | Grounding, linking, fidelity ladder, pins and completeness check (C.1–C.5) replacing the simple pack | C0 / C0′ / C1 / C2: recall, precision, tokens on fixtures; row **R1** on the dev subset | C2 has higher recall than C0′ at equal or fewer tokens. If not, fix ranking before I3 |
| **I3** partly: R2 not shown (mixed); Mode B 3/4 `None` fixtures | Can we follow a bug across function calls? | Questions with `needs`, summaries with invalidation (F.1), a minimal gate; **Mode B seeds** on fixtures | Row **R2**; localization by call-chain depth; repeated analyses. Mode B: suspects found vs. confirmed on fixtures with the failing test hidden | R2 beats R1 on chains longer than 2 calls, and Mode B finds the planted fixture bug without its test |
| **I4** | Do separate agents and the gate help, and at what cost? | Localizer, analyst, coordinator, full gate (E.1–E.4); ledger and masking (D.1–D.3) | Rows **R3, R3′, R3″, R4**; unsupported-claim rate; tokens against turns | Each row's effect is measured; components that don't help are dropped or tuned |
| **I5** | Does it fix real bugs, and confirm new ones? | Fixer and verifier (E.5); generated inputs to confirm Mode B suspects; optional spec-based seeds (ProtocolGuard-style) | Row **R5** = full RepoBridge vs. B1 on the held-out set; Mode B: confirmed new bugs, false-positive rate | Held-out results reported, with McNemar tests |
| **I6** (parallel, task branches) | Does the same core work for optimization and concurrency? | Area overlays and fixtures (Stage G), plugged into whichever core iteration is on `main` | Area metrics; how much of the core is reused unchanged | Each area fixture passes end to end |
| **I7** (after the report) | Does memory across tasks help? | Strategy memory with k = 1 and ghost hints (F.2–F.3) | Row **R6**, k = 0 vs. k = 1 | Reported either way |

---

## 1. What the papers say, in one table

| Need in RepoBridge | Mechanism to borrow | Source | What they report | How we adopt it |
|---|---|---|---|---|
| **Find where to start** (L3 anchors) | Fuse several rankings: fielded BM25 over path/symbol/signature/body, semantic similarity, and Personalized PageRank (PPR) on the import graph, combined with reciprocal-rank fusion (RRF, κ = 60) plus a prior for identifiers named in the issue | **Rivet** (arXiv 2610.34967) | Ablation at 4K tokens: removing grounding costs −21.7 Pass@1 on average† | Same fusion, but run PPR over our **CALLS + IMPORTS** graph. Stack frames become exact anchors through `entity_at` |
| **Collect what the anchors depend on** (L3 linking) | Spread relevance over typed edges, with weights import 1.0, symbol-ref 0.8, caller 0.5, config 0.3† | Rivet | Removing linking: −16.8† | Our edge types instead: callee 1.0, caller 0.7, `TESTS` 0.6, import 0.4. Tune on fixtures |
| **Fit a token budget** (L3 packing) | Tiers first (anchor and direct dependencies, then usage, then config), RRF within a tier, and a ladder of representations: *full → signature → summary*. Downgrade an item before dropping it; per-section caps | Rivet; **Agentless** (arXiv 2407.01489) skeletons; **MASAI** lazy reads | Rivet: best Pass@1 in 16/16 settings, +3.7 to 5.2 points over the strongest baseline. Agentless: skeletons gave better ground-truth coverage than whole files at about 1/7 the cost† | Same ladder, plus what Rivet lacks: **hard pins** (anchor and required callers/tests at signature or better) and a **closure check** that records `missing_requirements` |
| **Search the graph step by step** (scouts) | An LLM picks one neighbour per step; a **pruner** accepts or rejects each fetched node, and only accepted nodes expand. At most 10 iterations, plus a reflection/reformat pass | **CoSIL** (arXiv 2503.22424, ASE 2025) | Function Top-1 0.433 on SWE-bench Lite with a 32B open model, vs. Agentless-FL 0.247 and LocAgent 0.103. Without the pruner: 0.413†; without iterative search: 0.320† | The localizer scout walks *our* static graph, which is cheaper than CoSIL building its graph with the LLM. The pruner is an `accept/reject` call with a JSON schema |
| **Keep long investigations small** (L2 trajectory) | **Observation masking**: keep every reasoning step and action, but replace observations older than the last M = 10 turns with a placeholder. Summarize late, if at all | **The Complexity Trap** (arXiv 2508.21433) | Qwen3-Coder 480B on SWE-bench Verified: raw 53.4% at $1.29, masking 54.8% at $0.61, LLM summary 53.8% at $0.64. Summaries made trajectories about 15% longer† | Masking is the C3 default. The placeholder is our `EV-id: digest`, so masked content stays retrievable by ID. Count turns to watch for trajectories getting longer |
| **Write the ledger without "context collapse"** (L2) | Itemized delta updates (add/update/deprecate a bullet), never a full rewrite | **ACE** (arXiv 2510.04618); MOSAN's ledger | ACE: full rewrites shrink context and lose detail | The cycle summary emits delta `LedgerEvent`s. The post-mortem stays deterministic, as in MOSAN |
| **Narrow agent roles** (L3/L5) | Sub-agents with a fixed (input, strategy, output) contract and step caps that pass only typed outputs, with no chat between them. Sample 5 patches, rank them with a reproduction test | **MASAI** (arXiv 2406.11638) | Lite 28.33% at about $2/issue. Picking among 5 samples with the LLM alone did no better than 1 sample; picking with a reproduction test reached 28.33%† | Our scouts follow the same pattern. Envelopes already carry typed records. The ranker uses executable checks, never LLM judgement alone |
| **Choose among candidate patches** | Regression tests first, then the generated reproduction test, then a majority vote over normalized patches | Agentless | Majority vote alone 25.7%, + regression tests 27.0%, + reproduction test 32.0%† | Debugging verifier (D6) |
| **Shared workspace** | Agents publish structured artifacts to one shared pool and subscribe only to what their role needs | **MetaGPT** (ICLR 2024) | — | The evidence store is the pool. Agents subscribe by `MessageKind` and record type; NLIP or JSON is the transport |
| **Learn across tasks** (L4) | Short, abstract experience entries (understanding, localization, modification), indexed by issue type and description. Retrieve 10, rerank to **k = 1**, and exclude the same repo and newer issues | **SWE-Exp** (arXiv 2507.23361) | DeepSeek-V3: 37.8 → 42.0 Pass@1 with k = 1; k = 2 gave 39.8 and k = 4 gave 39.0†. Gains level off near 300 entries† | Strategy memory and ghost hints: k = 1, hints shape plans only, leakage filters, and we report k = 0 vs. 1 |
| **Competing hypotheses** (optional) | Build several fault-propagation chains from the dependency graph, then argue between them | **SWE-Debate** (arXiv 2507.23348) | +4.2 points from debate† | A later "skeptic" scout that takes the top two `call_chains` |
| **Concurrency context** (Stage G) | Static Happens-Before Graph over read/write events. A method is relevant if it has a *conflicting* event (another thread, same location, at least one write) with **no happens-before path** between them; deadlock-prone lock events also count. **Locks are never used to filter code out**, because bad locking is often the bug | **ConFixAgent** (arXiv 2604.05753) | Step-by-step GPT-4 repair success: 62% original → 65% comments removed → 70% call-graph filter → 76% SHB filter (ideal input: 79%)†. 29 of 33 non-deadlock bugs fixed, vs. 22 for PFIX† | Concurrency overlay: `ACCESSES` edges with R/W, conflict pairs, an HB reachability check. `GUARDED_BY` annotates and never prunes. We reuse their step-by-step ablation design |

**What the papers don't give us.** These are our contribution and what the report has to argue for:
- Pins plus a closure check, so required evidence can't fall out of the budget. Rivet's protection is only heuristic.
- One store and one set of contracts shared by all three areas.
- Citation-gated findings (L5).
- Measuring dilution kind by kind (D1–D5) in the C0–C7 ladder.

---

## 2. Build steps

Each step lists its deliverable (module), the paper it follows, and when it is done. Core steps land on `main` through `core/*` PRs. Area steps go on `task/*` branches (see [`team_guide.md`](team_guide.md)).

### Stage C: context packs (L3). Next and on the critical path.

| Step | Build | From | Done when |
|---|---|---|---|
| C.1 | `Graph.entity_at(path, line)` and a `skeleton(entity)` rendering (signatures, decorators, docstring first line) | Agentless, MASAI | Stack frames in the fixture map to the right entities; skeletons stay under 15% of full tokens |
| C.2 | `context/anchors.py`: fielded BM25 (path 3.0, symbol 2.5, signature/doc 1.5, body 1.0†) + PPR over CALLS/IMPORTS + RRF (κ = 60) + a prior for identifiers in the issue + exact stack-frame anchors | Rivet | Anchor recall@6 on the fixtures; the decoy is not in the top 6 |
| C.3 | `context/expansion.py`: propagate anchor scores over typed edges (callee 1.0, caller 0.7, tests 0.6, import 0.4; tune later), depth ≤ 3, node cap; record unresolved calls | Rivet, our graph | Ground-truth required entities all reachable with score > 0 |
| C.4 | `context/bundle.py`: tiers → RRF order → fidelity ladder (full → signature → summary → reference) → per-section caps → **pins and closure check** → placement (anchor first, question last) → `ContextBundle` | Rivet; our L3 design | Never over budget; pinned items always present; `missing_requirements` lists every closure gap |
| C.5 | Baselines: C0 = BM25 over whole files; C0′ = Agentless-style tree → files → skeletons. `repobridge bundle` CLI | Agentless | C0, C0′, C1 and C2 recall, precision and tokens on every fixture, at 2K/4K/8K budgets |
| C.6 | Debugging fixture #2 and a fixture for each other area (on task branches) | — | Each has `ground_truth.toml` and a passing test |

### Stage E0: LLM adapter (parallel with C; needed by everything after)

| Step | Build | Done when |
|---|---|---|
| E0.1 | `agents/llm.py`: Ollama client for Qwen3-Coder / Devstral with JSON-schema-constrained output, temperature 0, token and latency accounting | A `ScoutFinding` comes back schema-valid from a local model |
| E0.2 | Record/replay cassettes, so tests and CI run without a model | The test suite passes offline |
| E0.3 | Prompt budget guard: refuse to send prompts above the order budget; log tokens to the ledger | Over-budget prompts are refused |

### Stage D: ledger and trajectory control (L2)

| Step | Build | From | Done when |
|---|---|---|---|
| D.1 | `memory/ledger.py`: append-only SQLite of `LedgerEvent` with the four sections | MOSAN SiLA | Events round-trip; nothing is ever deleted or overwritten |
| D.2 | Coordinator prompt renderer: top-N frontier, open hypotheses, applicable lessons, budget left, counts. Hard cap of about 2K tokens | MOSAN Decider | Prompt size stays flat as investigation length grows (plot it) |
| D.3 | `context/masking.py`: keep the last M = 10 raw observations; older ones become `EV-id: digest`. Optional hybrid: summarize only after about 43 turns† | Complexity Trap | C3 run: tokens vs. turns, solve rate, turn-count growth |
| D.4 | Cycle compression as delta bullets (add/update/deprecate) | ACE | No rewrite events exist; a test checks this |

### Stage E: scouts, gate and coordination (L3/L5)

| Step | Build | From | Done when |
|---|---|---|---|
| E.1 | **Localizer scout**: walks the static graph from anchors, with a pruner (accept/reject, JSON) and ≤ 10 iterations. Outputs ranked entities with cited evidence | CoSIL | Function Top-1 and Top-5 on fixtures and the debugging subset vs. C2 pack alone |
| E.2 | **Analyst scout**: one `slot_property`/`cost_property`/`access_property` question in, one `ScoutFinding` with `needs[]` out | RepoAudit, our §5 loop | Findings pass the gate on fixtures |
| E.3 | **Gate** in `agents/gate.py`, reusing `core/rules.py`: schema, citation grounding, CFG order, assumption closure; one retry, then log as an unsupported claim | RepoAudit validator | Rejection rate reported; hallucinated citations are caught |
| E.4 | **Coordinator**: deterministic frontier (dedupe needs against the store and pending orders), spawn policy, cancel on refutation; uses the D.2 renderer | Sub-agent architecture §5, MetaGPT | Repeated analyses drop vs. a single agent (C4 vs. C0) |
| E.5 | **Fixer + ranker**: 5 sampled patches as search/replace edits; rank by regression tests, then reproduction test, then vote | MASAI, Agentless | End-to-end resolve on the fixture and the debugging subset |
| E.6 | C4 vs. C4′: the same scouts exchanging evidence IDs vs. natural-language summaries | Our design | Tokens, repeated analyses and accuracy at equal budget |
| E.7 (optional) | Skeptic scout over the top two call chains | SWE-Debate | Only if time allows |

### Stage F: memory across tasks (L4)

| Step | Build | From | Done when |
|---|---|---|---|
| F.1 | Summary reuse in packs at `summary` fidelity, invalidated by fingerprints (rules already exist) | RepoAudit memory | Second run on the same snapshot reuses summaries; editing a span invalidates them |
| F.2 | Experience entries `{situation_sig, issue_type, description, understanding, localization_pattern, modification_insight, outcome}`, distilled from successful **and** failed runs | SWE-Exp, TraceCoder | Entries contain no repo-specific identifiers |
| F.3 | Retrieval: top 10 by embedding of the generic description, rerank to k = 1, exclude the same repo and newer issues. Injected as a `GhostHint` (plan only) | SWE-Exp, MOSAN | C6: k = 0 vs. k = 1; hint hit rate |

### Stage G: area overlays (task branches)

| Area | Build | From |
|---|---|---|
| Debugging | Trace overlay (`sys.settrace`/coverage → `observed` CALLS edges and values); verifier from E.5 | PracRepair, TraceCoder |
| Optimization | Profile overlay (cProfile/pyinstrument → cost attributes on entities); hotspot anchors; benchmark verifier with repeats and a noise threshold; re-profile after each patch | PerfAgent, SWE-fficiency |
| Concurrency | Conflict overlay: R/W `ACCESSES` per thread entry → conflicting pairs → HB reachability → relevant methods + thread-lifecycle methods + their callers. Locks recorded as `GUARDED_BY` annotations, **never used to filter**. Ablation by stage: comments removed → call-graph filter → conflict filter | ConFixAgent |

### Stage H: evaluation harness

| Step | Build | Done when |
|---|---|---|
| H.1 | `testing/runners/ladder.py`: runs C0–C7 on any fixture or benchmark manifest; writes `testing/results/<run>/run.json` | One command reproduces a table |
| H.2 | Ablations (i)–(v) from the midterm report, using the same model, budget and tools | A table per area |
| H.3 | Report tables in `docs/results/<area>/` | Every number traces back to a `run.json` |

---

## 3. Critical path to the Dec 8 report

There are 8 days left, and the full plan does not fit. This order produces **real numbers for every claim in the report**. Everything else is clearly labelled as future work.

| Days | Core | Areas (in parallel) |
|---|---|---|
| Dec 1–2 | C.1–C.5 (packs + C0/C0′/C1/C2 on fixtures); E0.1–E0.2 | One fixture each (C.6); pin a small subset: 10 SWE-bench Verified tasks, 5 SWE-fficiency tasks, 2–3 Spaghetti Bench bugs or the Python threading fixture |
| Dec 3–4 | D.1–D.3 (ledger, renderer, masking → C3); E.1–E.3 (localizer, analyst, gate) | Overlays: debugging trace, optimization profile, concurrency conflict (on the fixture) |
| Dec 5–6 | E.4–E.6 (coordinator, fixer and ranker, C4 vs. C4′); H.1–H.2 | Run baselines and our pipeline on own subset |
| Dec 7–8 | Tables, write-up | Own area section |
| After Dec 8 | F (memory, C5/C6), E.7, Java front end, larger subsets | NDSS SafeOSE draft (Dec 10) uses whatever is verified by then |

**Cut lines if time runs short,** in order:
1. Drop E.7.
2. Drop F.2–F.3 and report C5 only.
3. Run concurrency on fixtures only.
4. Shrink the subsets.

**Never cut** the C0 → C2 comparison or the gate. They carry the main claim.

---

## 4. Risks the papers warn about

- **Summaries can hurt.** The Complexity Trap found LLM summaries lengthened trajectories and didn't beat masking. Default to masking, and treat summarization as an ablation.
- **More memory can hurt.** SWE-Exp found k = 2 and k = 4 worse than k = 1†. Keep k = 1, filter leakage, and report k = 0.
- **LLM-only ranking adds nothing.** MASAI found that picking among samples needs an executable check†. The ranker must run tests.
- **Heuristic packing can drop required evidence.** Rivet has no hard guarantee, which is why C.4 adds pins and a closure check.
- **Concurrency filters must stay conservative.** ConFixAgent never filters on locks. Our overlay follows the same rule.
- **Benchmark leakage.** SWE-Exp excludes same-repo and newer experiences, and Agentless documents flawed SWE-bench Lite items. Use SWE-bench Verified and leakage filters.

---

## Sources

- Rivet: https://arxiv.org/abs/2610.34967
- The Complexity Trap: https://arxiv.org/abs/2508.21433
- CoSIL: https://arxiv.org/abs/2503.22424
- Agentless: https://arxiv.org/abs/2407.01489
- MASAI: https://arxiv.org/abs/2406.11638
- SWE-Exp: https://arxiv.org/abs/2507.23361
- SWE-Debate: https://arxiv.org/abs/2507.23348
- MetaGPT: https://arxiv.org/abs/2308.00352
- ConFixAgent: https://arxiv.org/abs/2604.05753
- ACE: https://arxiv.org/abs/2510.04618
- IRIS: https://arxiv.org/abs/2405.17238 (LLM-mined taint specifications plus CodeQL; relevant to a later vulnerability lane)
- Practical Code RAG at Scale (NeurIPS 2025): https://nips.cc/virtual/2025/131651
- RepoShapley: https://arxiv.org/abs/2601.03378

# Architecture v1: the pipeline and how it solves each problem

**Status: proposed (2026-12-01). Needs team sign-off.** Once accepted, the decisions in §2–§6 are frozen. Changing one needs an ADR. Only the parameters in §8 stay tunable, and the ablation (§7) runs against this design.

This document answers five design questions:
1. Should agents create sub-agents?
2. How do we give each agent only relevant context?
3. How do we explore a repository to find bugs?
4. How do we maintain call graphs and other state?
5. Where does NLIP fit?

Section 1 shows the whole pipeline. Sections 2–6 take one question each, giving the **decision**, **how it works**, **why**, and **what's built vs. still to build**.

---

## 1. The pipeline at a glance

```
 0. INGEST      repo@commit ──► L1 graph (entities, CALLS/IMPORTS/INHERITS/TESTS, slices) + snapshot ID
                                   + overlays later (traces · profiles · thread/shared-state conflicts)

 1. ANCHOR      issue / failing test / stack trace / profile / race report  ──►  anchor entities
                (no symptom? → seed from risky sources: taint sources, shared vars, hot loops)

 2. LOCALIZE    deterministic graph queries first (callers, callees, chains, slices, tests_for)
                → Localizer scout walks the graph from anchors, pruning branches → ranked suspects

 3. INVESTIGATE Coordinator turns suspects into narrow questions (entity · slot · property)
                → Analyst scouts answer one question each from a budgeted context pack
                → each answer passes the GATE (cites ⊆ pack, order along the code, assumptions accepted)
                → answers become summaries; their `needs` become new questions across function calls

 4. CONFIRM     reproduce with execution: reproduction test / trace / benchmark / controlled schedule
                → observed evidence attached to the same graph entities

 5. REPAIR      Fixer (the only agent that writes, in a sandbox) proposes ~5 patches
 6. VERIFY      regression tests → reproduction test → area check (speed-up, schedule) → pick one
 7. RECORD      everything goes into the ledger + evidence store; failed attempts become lessons;
                a patch creates a new snapshot and invalidates stale summaries
```

Steps 2–4 loop until a hypothesis is confirmed, the question list is empty, or the budget runs out.

---

## 2. Q1: Should agents be allowed to create sub-agents?

**Decision: no open-ended spawning.**
- **Only the coordinator spawns.** It does so through a fixed policy and from a fixed menu of roles.
- **Sub-agents can't spawn others,** so nesting is one level deep. When a sub-agent needs more information, it returns a `needs` list, and the coordinator decides what happens next.

| Role | Writes code? | Input → output |
|---|---|---|
| Coordinator | no | Ledger view → work orders (one question each) |
| Localizer | no | Anchors + graph tools → ranked suspect entities with evidence |
| Analyst | no | One question + context pack → `ScoutFinding` (claim, citations, needs) |
| Reproducer | test file only | Issue + test setup → failing reproduction test |
| Fixer | **yes, the only writer** (sandbox) | Confirmed diagnosis + pack → candidate patches |
| Verifier | no (runs tools) | Patches → test / benchmark / schedule results |

Area variants use the same roles with different questions: **slot** questions for debugging, **cost** questions for optimization, **access** questions for concurrency.

**Spawn policy.** The coordinator does *not* spawn when:
- a tool can answer the question (e.g. "is this parameter ever None?" answered by a type annotation or slice),
- a still-valid summary already answers it,
- or the question's pack doesn't fit the budget. In that case it splits the question first.

It runs scouts **in parallel only** when two or more questions are independent. Otherwise they run one after another. Each investigation has a cap on the total number of scouts.

**Is spawning needed at all?** A limited form is. The main failure of current tools is that evidence crosses function boundaries. ARISE's slices stop at calls, which it links to about 45% of its localization failures. Splitting work into narrow questions lets each agent see a small pack instead of everything. But agents choosing to spawn freely isn't needed, and it makes things worse:
- every new agent re-derives context,
- handoffs lose or overload information,
- parallel writers collide,
- gains can't be attributed in an ablation.

A recent study of Claude Code, Codex and Kimi Code saw lower pass rates and 1.4–3.3× the tokens when sub-agents ran in parallel on bounded tasks (arXiv 2610.10263, as a reference point).

**Built:** the work-order and finding contracts, and the envelopes. **To build:** coordinator, spawn policy, roles (build plan Stage E).
**Tested by:** single agent vs. coordinator + sequential scouts vs. coordinator + parallel scouts (§7, rows R3/R3″).

---

## 3. Q2: How do we give agents only relevant context?

**Decision: tools retrieve and the LLM reasons.** Each agent gets a **small, purpose-built pack for one question**, never raw files or chat history. Each kind of dilution has its own fix:

| Problem | Fix | Status |
|---|---|---|
| **Retrieval:** look-alike code crowds out real dependencies | Start from graph-grounded anchors: exact stack-frame entities, plus keyword search and a graph walk combined by rank fusion. Expand along typed edges (callee > caller > test > import) with depth and node caps | Graph built; anchoring and expansion are Stage C |
| **Attention:** key facts buried in long prompts | **Budgeted pack per question:** tiers (anchor/essential → dependencies → usage); each item shrinks (full code → signature → summary → reference) before it is dropped; **pinned** must-haves; a **completeness check** that lists missing requirements; anchor first and question last; `excluded`/`unresolved` lists stated | Stage C |
| **Trajectory:** long runs bury earlier findings | The coordinator has **no chat history**; its prompt is rebuilt each turn from the ledger (open questions, hypotheses, budget). Inside a scout, tool outputs older than the last 10 turns are replaced by `EV-id: one-line digest` and can be fetched again by ID | Stage D |
| **Handoff:** summaries lose detail between agents | Agents pass **typed findings that cite evidence IDs**. The **gate** rejects claims citing code the agent never saw | Contracts, rules and transport built; gate wiring is Stage E |
| **Staleness:** facts from an old version reused | Every record carries a snapshot; summaries carry fingerprints and are reset when code changes | Built (contracts and rules) |

**Why this design:**
- Retrieval inside the reasoning prompt is RepoAudit's main source of hallucination.
- Context position measurably hurts code reasoning.
- Simple masking of old tool output matched LLM summarization at half the cost (Complexity Trap).
- Graph-grounded, budgeted packing beats plain retrieval (Rivet).

The pieces are known. Our version adds pins, the completeness check, citation gating, and measuring each kind of dilution separately.

---

## 4. Q3: How do we explore a repository to find bugs?

**Decision: two entry modes share one exploration loop.**

**Mode A, symptom-driven** (a failing test, stack trace, issue, slow benchmark or race report). This is the default for all three areas.
1. **Anchor.** Map the symptom to entities: stack frames → `entity_at(file, line)`; issue text → keyword + graph ranking; profile → hot functions; race report → the two accesses.
2. **Narrow cheaply.** Run deterministic graph queries before any LLM call:
   - `callers` and `callees` around the anchor,
   - `call_chains` from the failing test,
   - `tests_for`,
   - `backward_slice` of the failing value.

   Read in stages, coarse to fine: module list → function signatures → full bodies only for the final candidates.
3. **Localizer walk.** Starting from the anchors, the localizer expands one neighbour at a time and keeps only those it judges relevant, for at most 10 steps. It outputs a ranked list of suspects with reasons.
4. **Question frontier.** The coordinator turns suspects into questions, e.g. *"can `lookup_rate.return` be None, and when?"*.
   - Analysts answer with citations.
   - Their `needs` (e.g. *"what does `config.parse` return for empty text?"*) become new questions.
   - This is how exploration crosses function calls without one agent reading everything.
   - Answers are stored as reusable summaries, so no question is asked twice.
5. **Confirm with execution.** A hypothesis isn't accepted on reasoning alone. Each area confirms it its own way:
   - **Debugging:** a reproduction test plus a trace.
   - **Optimization:** a benchmark plus a profile.
   - **Concurrency:** a controlled schedule.

   Observed results are attached to the graph as `observed` edges and values.
6. **Stop** when a hypothesis is reproduced, the frontier is empty, or the budget is spent. Then move on to repair.

**Mode B, bug hunting without a symptom** (vulnerability detection, finding races). Same loop, but the seeds and direction change:

| Area | Seeds | Direction |
|---|---|---|
| Vulnerabilities | Taint sources (inputs, deserialization, file and network reads) | Forward slices toward sinks (RepoAudit-style source → sink exploration) |
| Concurrency | Shared variables accessed from more than one thread entry | Conflicting access pairs with no guaranteed ordering. Locks are recorded but never used to filter code out |
| Optimization | Loops whose cost grows with input size, on paths the benchmark exercises | Toward the hot code |

In Mode B, a finding needs execution evidence before it counts as a bug: a reproducing input, a failing schedule, or a measured slowdown.

**Built:** callers, callees, chains, tests and slices (Stage B). **To build:** `entity_at`, anchoring, localizer, frontier, area confirmations (Stages C, E, G).

---

## 5. Q4: How do we maintain call graphs and other state?

**Decision: one versioned store, with layers kept separate by where each fact came from.**

| Layer | Contents | Where | Status |
|---|---|---|---|
| Static graph | Modules, classes, functions, tests; CONTAINS / IMPORTS / CALLS / INHERITS / TESTS; unresolved calls kept explicitly | SQLite, per snapshot | **Built** |
| Slices | Def-use within one function, computed on demand | From source | **Built** |
| Overlays | **Observed** facts from runs: traces (debugging), profile costs (optimization), thread accesses and locks (concurrency) | Same store, `provenance = observed` | To build (Stage G) |
| Evidence store | Artifacts (spans, traces, test logs) by `EV-` ID with a one-line digest | SQLite index + files | To build (Stage D) |
| Summaries | Answers to (entity@rev, slot, property) with status and fingerprints | SQLite | Contracts and rules built |
| Ledger | Append-only investigation log in four sections | SQLite | To build (Stage D) |
| Strategy memory | What worked for which kind of symptom (k = 1, no repo-specific names) | SQLite | After the report |

**How state stays correct:**
- **Snapshots.** Every fact is tied to a commit SHA, plus a dirty-tree hash. Entity IDs include the revision.
- **Facts are labelled by origin.** Static, observed and LLM-inferred facts are never mixed up. LLM claims enter only through the gate.
- **When code changes** (a patch in the sandbox, or a new commit):
  1. Re-index only the changed modules and the edges into them, creating a new snapshot.
  2. Compare fingerprints.
  3. Reset every summary or evidence item that depends on a changed entity to `proposed`.
- **A query never mixes revisions.** A reader sees the old snapshot or the new one, never half of each.
- **Unknowns stay explicit.** Dynamic calls are `unresolved:<call>`, never guessed.

**Still needed from core:**

| Need | Purpose |
|---|---|
| `entity_at(path, line)` | Stack frames and profile frames |
| `add_overlay(snapshot, …)` | Observed facts |
| Incremental re-index | Re-index from a diff instead of the whole repo |
| A Java front end | Concurrency benchmarks; after the report |

---

## 6. Q5: Where does NLIP fit?

**Decision: all agent-to-agent messages are NLIP messages, including between agents on the same machine.** NLIP is only a message format. It does not change what agents receive, so it is not something the ablation needs to test.

| Where the agents run | Transport | Status |
|---|---|---|
| Same Python process (default) | **Option B:** `InProcessNLIPTransport`. Each message is encoded as NLIP and decoded again, passed as a function call | Built (`communication/nlip/inprocess.py`) |
| Separate processes on one machine, or other machines | **Option A:** `NLIPHTTPTransport` + `make_app` over HTTP (localhost or network) | Built |

- Messages are **envelopes** with eight kinds: work order, result, evidence request and response, invalidate, cancel, ack, error. They carry typed records and evidence **references**.
- Records travel as `structured/json`, references as `ev://` URIs, and the investigation ID as NLIP's conversation token. All transports deliver identical envelopes (`docs/communication.md`, tests in `tests/unit/test_communication.py`).
- **Tools are not agents.** The graph, tests and profilers are reached through tool calls (MCP later), not NLIP.
- **Cost check only:** we report message size and latency for NLIP against plain JSON (`InProcessJSONTransport`) once. Earlier measurement: about 50% more bytes per message.

A full run showing every message is in [`example_runs.md`](example_runs.md).

---

## 7. What we compare against

The ablation runs only after this architecture is signed off.

**Base system to improve on: ARISE** (arXiv 2605.03117). This is a proposal; see [ADR-0005](decisions/ADR-0005-base-system-arise.md).
- Recent (2026), MIT-licensed code, Python.
- Graph plus slicing tools for SWE-agent, reporting 17.3% → 22.0% on SWE-bench Lite.
- Its stated failures match our questions: slices stop at calls (Q3/Q4), wrong-file localization (Q2/Q3), more tokens than plain SWE-agent (Q2), and no verification of its own claims (Q1 gate).

Each row adds one layer, with the same model, budget, turn cap and instances:

| Row | Configuration | Tests the answer to |
|---|---|---|
| B0 | SWE-agent alone | — |
| B1 | SWE-agent + ARISE | The base |
| R1 | + our packs (pins, completeness check) | Q2 |
| R2 | + question frontier and summaries across calls | Q3, Q4 |
| R3 | + read-only scouts, typed evidence, gate | Q1, Q2 |
| R3′ / R3″ | Scouts exchanging prose summaries / all scouts in parallel | Q2 handoffs / Q1 spawn policy |
| R4 | + ledger and masking | Q2 trajectory |
| R5 | + fixer and verifier = full RepoBridge | End to end |
| T | R5 with plain JSON instead of NLIP | Q5: cost check only (bytes, latency) |

**Statistics:** paired runs, McNemar tests with Holm correction.
**Metrics:** resolve rate, file/function/line localization, tokens, repeated analyses, unsupported-claim rate, split by call-chain depth.

**Areas:** optimization and concurrency compare R5 with their overlay against their own baselines (PerfAgent, ConFixAgent).

---

## 8. Parameters, tunable until the final runs

Token budget (2K/4K/8K), masking window, edge weights, expansion depth and node caps, scout cap, number of fixer samples, turn cap.

## 9. Open decisions for the team

1. **Accept ARISE as the base?** The alternative is plain SWE-agent only, which is simpler but weaker as a story.
2. **Mode B before Dec 8?** Should symptom-free bug hunting (vulnerabilities, races) be in scope, or should the report cover Mode A only?
3. **Hardware and model** for re-running B0/B1. ARISE used a 32B model needing ≥ 48 GB of GPU memory.

## References

The design draws on RepoAudit, ARISE, CoSIL, Agentless, MASAI, Rivet, the Complexity Trap, ConFixAgent, ContextSniper and Codetrip; see [`build_plan.md`](build_plan.md) and [`references.md`](references.md). The three harness papers (arXiv 2610.10263, 2610.04921, 2609.37864) are background references only.

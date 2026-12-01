# Example runs: one ingested repository per use case

This shows how a full RepoBridge run works step by step: debugging (bug detection), then optimization, then concurrency. It follows the pipeline in [`architecture_v1.md`](architecture_v1.md) §1.

Each step is marked:
- **[built]**: real command and real output from the current code.
- **[to build]**: the designed behaviour. The stage that builds it is named (see [`build_plan.md`](build_plan.md)).

All agents run in one Python process and talk over **NLIP in-process** (option B, `InProcessNLIPTransport`). Every message below is an NLIP message carrying one of our envelopes.

---

## Part 1: Debugging (bug detection and repair)

**Repository:** `testing/fixtures/cross_file_none/repo`, a small shop package with 7 modules.
**Symptom:** one failing test.

### Step 0: Ingest [built]

```
$ repobridge index testing/fixtures/cross_file_none/repo --snapshot a1b2c3d4e5f6000...
indexed 7 modules, 28 entities, 51 edges (6 unresolved) at a1b2c3d4e5f6
```

The graph now holds every module, class, function and test. It also holds who calls whom, imports and inheritance. Calls it couldn't resolve, such as `settings.get`, `json.loads` and `hook`, are listed explicitly.

### Step 1: Anchor, from symptom to code [to build: Stage C, `entity_at`]

Input: the failing test's traceback.

```
tests/test_checkout.py:6   in test_checkout_without_discount   run_checkout([(10.0, 2)], '{"currency": "EUR"}')
shop/checkout.py:7         in run_checkout                     total = pricing.total_price(items, settings_text)
shop/pricing.py:17         in total_price                      return apply_rate(amount, rate)
shop/pricing.py:11         in apply_rate                       return round(amount * (1 - rate), 2)
TypeError: unsupported operand type(s) for -: 'int' and 'NoneType'
```

Each frame maps to an entity with `entity_at(file, line)`. The error says the right-hand operand of `-` is `None`, and the slice in step 2 finds which variable that is (`rate`). The coordinator writes the first ledger events:

| Ledger event | Section | Contents |
|---|---|---|
| LE-1 `reproduced` | execution | Test `test_checkout_without_discount` fails; trace stored as `EV-trace01` |
| LE-2 `anchors` | strategy | Crash site `shop.pricing.apply_rate`; frames `total_price`, `run_checkout`, the test; failing value `rate` is None |

### Step 2: Localize with cheap graph queries first [built]

No LLM is used yet. Each query answers part of "where did the `None` come from?":

```
$ repobridge query slice shop.pricing.apply_rate --criterion rate
   → rate is a parameter: the value comes from the caller

$ repobridge query callers apply_rate
shop.pricing.total_price            function shop/pricing.py:14

$ repobridge query slice shop.pricing.total_price --criterion rate
shop/pricing.py:14    def total_price(items, settings_text):
shop/pricing.py:15        rate = discount.resolve_rate(settings_text)
calls on slice lines: shop.discount.resolve_rate
```

The `None` comes from `resolve_rate`. The localizer has narrowed the search to that function and below it **without reading any file in full**. Looking only near the crash site, a 2-hop neighbourhood holds 6 entities, and the decoy file `legacy_pricing.py` is not among them.

### Step 3: Investigate with narrow questions [to build: Stages C, E]

The slice stopped at a function call. ARISE stops at this point too. Our coordinator turns it into a question.

**Work order 1, coordinator → analyst** (NLIP `work_order`):

| Field | Value |
|---|---|
| question | `slot_property`: can `shop.discount.resolve_rate` **return** be None, and when? |
| pack `CB-1` (budget 3K tokens) | **anchor:** trace digest `EV-trace01` · **essential, full code:** `resolve_rate` (lines 22–25) · **supporting, signatures only:** `config.load(text)`, `discount.lookup_rate(settings)` · **unresolved:** `settings.get` |
| assumptions | `EV-trace01` (reproduced) |

**Analyst finding `FND-1`** (NLIP `result`):

| Field | Value |
|---|---|
| claim | `resolve_rate.return` may be None **when** `lookup_rate(settings)` returns None |
| cites | `py:shop.discount.resolve_rate@…`, slice lines 23–24 (both in `CB-1`) |
| needs | Can `lookup_rate.return` be None? Can `config.load.return` lack `"discount"`? |

The **gate** checks the finding:
- Is every citation in `CB-1`? Yes.
- Is the order along the code consistent? Yes.
- Is the assumption `EV-trace01` accepted? Yes.

It is accepted and stored as a summary. Both `needs` become new questions. Before spawning anyone, the coordinator checks for an existing answer:

```
$ repobridge query slice lookup_rate
shop/discount.py:18    def lookup_rate(settings):
shop/discount.py:19        return settings.get("discount")
```

**Work order 2:** can `lookup_rate.return` be None? The pack holds `lookup_rate` in full, plus `load` and `parse` as signatures.

**Finding `FND-2`:** yes. `dict.get("discount")` returns None **when the key `"discount"` is missing**. The finding cites line 19 and passes the gate.

The question about `config.load` gets answered from the slice of `parse` (built). `load` returns whatever JSON was given, so `{"currency": "EUR"}` has no `"discount"` key. A tool answered it, so **no agent was spawned**.

The coordinator's prompt is rebuilt from the ledger at each step. It never sees chat history, only:
- the open questions,
- the accepted findings `FND-1` and `FND-2`,
- the budget left.

### Step 4: Confirm with execution [to build: Stage G debugging overlay]

| Check | Result stored |
|---|---|
| Trace of the failing test, with values | `observed`: `lookup_rate` returned `None`, then `resolve_rate` returned `None`, then `apply_rate(rate=None)`, stored as `EV-trace02` |
| Probe: the same input with `"discount": 0.0` | The test passes, which confirms the missing key is the cause |

Hypothesis status moves from `proposed` to **`reproduced`**. The root cause is `shop.discount.lookup_rate`. The crash site is `apply_rate`, 3 calls away.

### Step 5: Repair [to build: Stage E fixer]

The **fixer** (the only agent that writes, in a sandbox copy) gets:
- the diagnosis (`FND-1`, `FND-2`, `EV-trace02`),
- a pack with `lookup_rate` in full, and `resolve_rate`, `apply_rate` and the tests as signatures.

It returns 5 candidate patches as search/replace edits. Three representative ones:

| Patch | Change | Touches the root cause? |
|---|---|---|
| P1 | `return settings.get("discount", 0.0)` in `lookup_rate` | yes |
| P2 | `if rate is None: rate = 0.0` in `apply_rate` | no (patches the crash site) |
| P3 | `rate = lookup_rate(settings) or 0.0` in `resolve_rate` | partly |

### Step 6: Verify and choose [to build: Stage E verifier]

| Patch | Failing test | Regression tests (`test_checkout_with_discount`, `TestEngine.test_quote`) | Rank |
|---|---|---|---|
| P1 | pass | pass | **1st**: passes everything and fixes the reproduced root cause |
| P3 | pass | pass | 2nd |
| P2 | pass | pass | 3rd: fixes the symptom only |

Tests can't tell these three apart. The tie-break is the confirmed diagnosis: prefer the patch at the **reproduced** root-cause entity. P2 is stored as a lesson ("a None guard at the crash site hides an upstream missing default"), so later runs don't repeat it.

### Step 7: Record and update state [to build: Stages D, F; invalidation rule built]

- A new snapshot is created for the patched tree (`a1b2c3d4e5f6+dirty…`), and only `shop/discount.py` is re-indexed.
- `lookup_rate`'s fingerprint changed, so its summary "return may be None" is reset to `proposed` (rule built in `core/rules.py`). Re-checking it gives `refuted`, because the function now defaults to `0.0`.
- The ledger now holds the full story: anchors, 2 work orders, 2 accepted findings, 1 reproduced trace, 5 patches, the chosen patch and 1 lesson.

### Messages exchanged in this run (all NLIP in-process)

| # | Kind | From → to | Carries |
|---|---|---|---|
| 1 | `work_order` | coordinator → localizer | Anchors |
| 2 | `result` | localizer → coordinator | Ranked suspects: `resolve_rate`, `lookup_rate`, `config.load` |
| 3–4 | `evidence_request` / `evidence_response` | analyst ↔ store | Pack `CB-1` by reference |
| 5–6 | `work_order` / `result` | coordinator ↔ analyst | WO-1 → FND-1 |
| 7–8 | `work_order` / `result` | coordinator ↔ analyst | WO-2 → FND-2 |
| 9–10 | `work_order` / `result` | coordinator ↔ fixer | Diagnosis → 5 patches |
| 11 | `invalidate` | store → agents | Stale summary for `lookup_rate` |

### Variant: bug hunting with no failing test (Mode B)

Same loop, different start:
- **Seeds** come from risky sources. Here, every `dict.get(...)` result that flows into arithmetic.
- The search runs **forward**: from `lookup_rate.return`, through `resolve_rate` and `total_price`, to the subtraction in `apply_rate`.
- A finding counts as a bug only after a generated input reproduces it. This one would be the settings text `'{}'`.

---

## Part 2: Optimization (designed fixture `optimization_slow_report`, to build)

**Repository (planned fixture):**
- `reports/build.py`: `build_report(users)` loops over users and calls `orders.find_orders(user)`.
- `orders/store.py`: `find_orders(user)` scans `all_orders()`, the full list, on every call. The cost is O(users × orders).
- `tests/test_report.py`: a correctness test.
- `bench/bench_report.py`: a workload with 2,000 users and 50,000 orders.

**Symptom:** the benchmark is slow. There is no failing test.

| Step | What happens | Differs from debugging |
|---|---|---|
| 0 Ingest | Same graph | — |
| 1 Anchor | Run the benchmark under cProfile. Map the top frames with `entity_at`, and attach cost attributes to entities through the **profile overlay** (self time, cumulative time, call count). Anchors: `find_orders` (high self time, 2,000 calls) and `all_orders` | Anchors come from a profile, not a traceback |
| 2 Localize | `call_chains(bench entry → find_orders)` shows the hot path `bench → build_report → find_orders → all_orders`. The slice of the loop in `find_orders` shows a full scan per call | Same queries |
| 3 Investigate | **WO-1** (`cost_property`): what in `find_orders` grows with input size, and what must an optimization preserve? **FND-1:** a linear scan of all orders per user (cites the loop lines); it must preserve result order and include duplicates. **needs:** does anything mutate `all_orders()` between calls? **WO-2 → FND-2:** no; `all_orders` is read-only during `build_report` (cites that it has no writers in the hot path). | Question kind is `cost_property`; findings are cost contracts |
| 4 Confirm | The profile already shows the hotspot with numbers: `find_orders` is most of the runtime | Evidence is a measured profile |
| 5 Repair | The fixer proposes building an index (`user → orders`) once in `build_report` and passing it down | Same fixer |
| 6 Verify | Correctness tests pass; the benchmark is repeated 10 times and the median compared, and the speed-up must exceed the run-to-run noise; re-profiling confirms `find_orders` is no longer hot | Verifier is a benchmark plus re-profile, not only tests |
| 7 Record | Cost summary for `find_orders` stored; reset when its code changes | Same |

---

## Part 3: Concurrency (designed fixture `concurrency_stock_race`, to build)

**Repository (planned fixture):**
- `inventory/stock.py`: class `Stock` with `reserve(n)`. It checks `if self.available >= n:` and then does `self.available -= n`, **without** the lock. `restock(n)` does use `self._lock`.
- `orders/workers.py`: `process_batch()` starts 8 worker threads that each call `stock.reserve(1)`.
- `tests/test_stock.py`: a stress test asserting `available >= 0`. It fails intermittently (overselling).

**Symptom:** an intermittent test failure, or a race report.

| Step | What happens | Differs from debugging |
|---|---|---|
| 0 Ingest | Same graph, plus the **conflict overlay** (Stage G): `variable` entity `Stock.available`; `ACCESSES` edges with read/write from `reserve` and `restock`; thread entry = the worker target in `process_batch`; `GUARDED_BY` on `restock`'s accesses | New overlay on the same graph |
| 1 Anchor | Conflicting pairs: two accesses to `Stock.available` from different threads, at least one a write, with no guaranteed ordering. Found: `reserve` read (check) vs. `reserve` write (decrement) in another thread | Anchors are conflict pairs |
| 2 Localize | `callers(reserve)` gives the worker target and `process_batch` (the thread entry). Lock annotation: `restock` holds `_lock`, `reserve` holds nothing. **Locks are recorded, never used to drop code** | Locks annotate, never filter |
| 3 Investigate | **WO-1** (`access_property`): can the check at line *k* and the write at line *k+1* in `reserve` interleave with another thread's `reserve`? **FND-1:** yes. Check-then-act with no lock; two threads can both pass the check with `available = 1` and both decrement. Cites both lines and the missing `GUARDED_BY` | Question kind is `access_property` |
| 4 Confirm | Run under a controlled schedule: force thread A to pause after the check, run thread B, then resume A. `available` goes to −1. For Python this uses a small scheduling shim (weaker evidence than Fray); for Java benchmarks, **Fray** records a failing schedule that can be replayed | Confirmation is a replayable interleaving |
| 5 Repair | The fixer proposes `with self._lock:` around the check and the decrement in `reserve` | Same fixer |
| 6 Verify | The recorded bad schedule no longer fails; 1,000 stress runs pass; regression tests pass | Verifier replays schedules |
| 7 Record | Synchronization summary for `reserve` ("holds `_lock` across check and write") stored; reset when its code changes | Same |

---

## What is shared and what each area adds

| Pipeline step | Shared core (same code for all three) | Debugging adds | Optimization adds | Concurrency adds |
|---|---|---|---|---|
| 0 Ingest | Graph, snapshots, fingerprints **[built]** | Trace overlay | Profile overlay | Conflict overlay |
| 1 Anchor | `entity_at`, ranking | Traceback parser | Profile parser | Conflict-pair finder |
| 2 Localize | Callers/callees/chains/slices **[built]**, localizer | — | Hot-path chains | Thread-entry callers |
| 3 Investigate | Coordinator, packs, analyst, gate, summaries | `slot_property` | `cost_property` | `access_property` |
| 4 Confirm | Evidence store | Trace + probe | Profile | Controlled schedule |
| 5 Repair | Fixer | — | — | — |
| 6 Verify | Verifier interface | Tests | Benchmark + re-profile | Schedule replay + stress |
| 7 Record | Ledger, invalidation **[rule built]** | — | — | — |
| Messages | NLIP in-process **[built]** | — | — | — |

The optimization and concurrency fixtures in Parts 2 and 3 are the first deliverables for the task branches (`team_guide.md`, work packages O4 and X4).

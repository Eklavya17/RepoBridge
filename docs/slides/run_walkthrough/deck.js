// Builds repobridge_run_walkthrough.pptx from figs/*.png (run make_figures.py first).
//   node deck.js <path-to-pptx-skill-scripts/apply_theme.js>
const fs = require("fs");
const path = require("path");
const pptxgen = require("pptxgenjs");
const { applyTheme } = require(process.argv[2]);

const HERE = __dirname;
const FIG = (n) => path.join(HERE, "figs", n + ".png");
const OUT = path.join(HERE, "repobridge_run_walkthrough.pptx");

const THEME = {
  name: "RepoBridge",
  headFontFace: "Calibri",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "1F2A37", lt1: "FFFFFF", dk2: "0F3D3A", lt2: "F3F4F6",
    accent1: "0F766E", accent2: "B45309", accent3: "B91C1C", accent4: "6D28D9",
    accent5: "1D4ED8", accent6: "6B7280", hlink: "0F766E", folHlink: "6D28D9",
  },
};

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.33 x 7.5
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "How a RepoBridge run works";
pres.author = "CS527 Group 14";
const C = pres.SchemeColor;
const W = 13.333, H = 7.5;

pres.defineSlideMaster({
  title: "DARK",
  background: { color: C.text2 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 2.2, w: 11.7, h: 1.4,
      fontSize: 44, bold: true, color: C.background1, valign: "bottom", align: "left" },
      text: "Title" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.8, y: 3.75, w: 11.7, h: 1.6,
      fontSize: 20, color: C.background2, valign: "top", align: "left" }, text: "Subtitle" } },
  ],
});

pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: C.background1 },
  margin: [0.5, 0.5, 0.6, 0.5],
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.5, y: 0.3, w: 9.6, h: 0.8,
      fontSize: 32, bold: true, color: C.text1, valign: "middle", align: "left" },
      text: "Title" } },
    { text: { text: "RepoBridge · example run", options: { x: 0.5, y: 7.05, w: 6, h: 0.3,
      fontSize: 10, color: C.accent6, isTextBox: true } } },
  ],
  slideNumber: { x: 12.3, y: 7.05, w: 0.6, h: 0.3, fontSize: 10, color: C.accent6, align: "right" },
});

function pngSize(file) {
  const b = fs.readFileSync(file);
  return { w: b.readUInt32BE(16), h: b.readUInt32BE(20) };
}

// Fit an image inside a box, keeping its aspect ratio, centered.
function addFig(slide, name, box, alt) {
  const { w, h } = pngSize(FIG(name));
  const scale = Math.min(box.w / w, box.h / h);
  const iw = w * scale, ih = h * scale;
  slide.addImage({ path: FIG(name), x: box.x + (box.w - iw) / 2, y: box.y + (box.h - ih) / 2,
    w: iw, h: ih, altText: alt, objectName: "figure-" + name });
}

// Status chip in the top-right corner: what is real vs designed.
function chip(slide, kind) {
  const real = kind === "real";
  slide.addText(real ? "Real output" : kind === "mixed" ? "Real data · designed step" : "Designed (to build)", {
    shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: 0.12, x: 10.35, y: 0.45, w: 2.5, h: 0.45,
    fill: { color: real ? C.accent1 : kind === "mixed" ? C.accent5 : C.accent2 },
    color: C.background1, fontSize: 12, bold: true, align: "center", valign: "middle",
    isTextBox: true, objectName: "status-chip",
  });
}

function caption(slide, text, y = 6.45) {
  slide.addText(text, { x: 0.5, y, w: 12.3, h: 0.5, fontSize: 13, color: C.accent6,
    isTextBox: true, valign: "top", objectName: "caption" });
}

function content(title, section) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: section });
  s.addText(title, { placeholder: "title" });
  return s;
}

// ------------------------------------------------------------------- 1 title
pres.addSection({ title: "Overview" });
let s = pres.addSlide({ masterName: "DARK", sectionTitle: "Overview" });
s.addText("How a RepoBridge run works", { placeholder: "title" });
s.addText("Bug detection on an ingested repository, step by step, then the same pipeline for optimization and concurrency", { placeholder: "body" });
s.addNotes("Walkthrough of one run. Slides marked 'Real output' show the current code's output on the cross_file_none fixture. 'Designed' slides show stages still to build, following docs/example_runs.md.");

// ------------------------------------------------------------------- 2 pipeline
s = content("The pipeline: eight steps, one loop", "Overview");
chip(s, "mixed");
addFig(s, "pipeline", { x: 0.5, y: 1.35, w: 12.3, h: 4.9 }, "Pipeline: ingest, anchor, localize, investigate, confirm, repair, verify, record");
caption(s, "Steps 2 to 4 repeat until a hypothesis is confirmed by running the code, the question list is empty, or the budget runs out. Teal = built today.");
s.addNotes("Ingest and the graph queries used in Localize are built (Stage B). Everything else follows architecture_v1.md.");

// ------------------------------------------------------------------- 3 call graph
pres.addSection({ title: "Debugging run" });
s = content("The ingested repo as a call graph", "Debugging run");
chip(s, "real");
addFig(s, "callgraph", { x: 0.4, y: 1.3, w: 12.5, h: 4.75 }, "Call graph of the shop fixture, grouped by file");
caption(s, "From `repobridge index`: 7 modules, 28 entities, 51 edges, 6 unresolved calls (shown as '?'). Teal path = the 5-hop chain from the failing test to the parser. Orange = crash site, red = root cause, grey = text-similar decoy with no connection.", 6.15);
s.addNotes("Generated from the real graph store by make_figures.py. Unresolved calls (settings.get, json.loads, hook, PriceEngine().quote) are kept explicit, never guessed.");

// ------------------------------------------------------------------- 4 localize
s = content("Localize with graph queries before any LLM call", "Debugging run");
chip(s, "real");
const code = (txt, x, y, w, h) => s.addText(txt, { x, y, w, h, fontFace: "Courier New", fontSize: 12,
  color: C.text1, fill: { color: C.background2 }, valign: "top", margin: 0.15, isTextBox: true,
  objectName: "query-output" });
s.addText("Traceback (symptom)", { x: 0.5, y: 1.3, w: 6, h: 0.4, fontSize: 16, bold: true, color: C.accent2, isTextBox: true });
code("tests/test_checkout.py:6  test_checkout_without_discount\nshop/checkout.py:7        run_checkout\nshop/pricing.py:17        total_price\nshop/pricing.py:11        apply_rate\nTypeError: unsupported operand type(s)\n           for -: 'int' and 'NoneType'", 0.5, 1.75, 6.0, 2.3);
s.addText("Queries (real output)", { x: 6.85, y: 1.3, w: 6, h: 0.4, fontSize: 16, bold: true, color: C.accent1, isTextBox: true });
code("$ query callers apply_rate\nshop.pricing.total_price\n\n$ query slice total_price --criterion rate\n14  def total_price(items, settings_text):\n15      rate = discount.resolve_rate(settings_text)\ncalls on slice lines: shop.discount.resolve_rate\n\n$ query slice lookup_rate\n18  def lookup_rate(settings):\n19      return settings.get(\"discount\")", 6.85, 1.75, 6.0, 4.0);
s.addText([
  { text: "Result: ", options: { bold: true } },
  { text: "the None comes from resolve_rate, then lookup_rate, 3 calls from the crash, found without reading any whole file." },
], { x: 0.5, y: 4.3, w: 6.0, h: 1.4, fontSize: 15, color: C.text1, valign: "top", isTextBox: true });
s.addNotes("ARISE's slices stop at the call to resolve_rate. Our coordinator turns that boundary into the next question instead.");

// ------------------------------------------------------------------- 5 records
s = content("Structured representation: graph records", "Debugging run");
chip(s, "real");
addFig(s, "records", { x: 0.6, y: 1.3, w: 12.1, h: 4.95 }, "ProgramEntity and two GraphEdge records for lookup_rate");
caption(s, "Every node and edge is a typed contract record, tied to a commit (snapshot) and carrying a fingerprint of its source. Unresolved calls are edges too, marked resolved = false with a reason.");
s.addNotes("These values come straight from the SQLite graph store.");

// ------------------------------------------------------------------- 6 pack
s = content("A context pack for one question", "Debugging run");
chip(s, "mixed");
addFig(s, "pack", { x: 0.5, y: 1.4, w: 12.3, h: 4.6 }, "ContextBundle CB-1 with tiers, fidelity, pins and exclusions");
caption(s, "The analyst never sees whole files: anchor and essential code first, signatures for neighbours, the question last. Token counts are real (chars/4) for this tiny fixture; real repositories fill the budget.");
s.addNotes("Pack builder is Stage C. Pinned items cannot be dropped; the completeness check would list missing callers or tests.");

// ------------------------------------------------------------------- 7 finding + gate
s = content("Question, finding, gate, next question", "Debugging run");
chip(s, "mixed");
addFig(s, "finding_gate", { x: 0.4, y: 1.3, w: 12.5, h: 4.9 }, "ScoutRequest, ScoutFinding, gate checks, stored summary and next request");
caption(s, "The gate accepts a finding only if every citation was in its pack, the order along the code holds and its assumptions are already accepted. The finding's needs become the next questions, which is how exploration crosses function calls.");
s.addNotes("Gate rules already exist in core/rules.py; the agents that produce findings are Stage E.");

// ------------------------------------------------------------------- 8 NLIP
s = content("What travels between agents: one NLIP message", "Debugging run");
chip(s, "real");
addFig(s, "nlip", { x: 1.5, y: 1.3, w: 10.3, h: 4.95 }, "NLIP work_order message with envelope, record, tokens and intent");
caption(s, "Produced by to_nlip() for work order WO-1. Option B sends this in-process; option A sends the same bytes over localhost HTTP.");
s.addNotes("The investigation ID rides in NLIP's conversation token, so every reply is matched to its request automatically.");

// ------------------------------------------------------------------- 9 sequence
s = content("The whole run as messages", "Debugging run");
chip(s, "mixed");
addFig(s, "sequence", { x: 2.2, y: 1.2, w: 8.9, h: 5.25 }, "Sequence diagram of 13 messages between coordinator, localizer, store, analyst, gate, fixer and verifier");
caption(s, "13 NLIP messages. Only the fixer writes code; analysts and the localizer are read-only. Message 13 tells agents a stored summary is out of date.", 6.5);

// ------------------------------------------------------------------- 10 snapshot
s = content("After the patch: new snapshot, stale facts reset", "Debugging run");
chip(s, "mixed");
addFig(s, "snapshot", { x: 0.6, y: 1.3, w: 12.1, h: 4.95 }, "Snapshot before and after patch P1 and the invalidated summary");
caption(s, "Fingerprints are real (computed from the source before and after P1). The changed fingerprint resets the summary for lookup_rate, so no agent reuses a fact about old code.");

// ------------------------------------------------------------------- 11 optimization
pres.addSection({ title: "Other use cases" });
s = content("Optimization: same pipeline, profile overlay", "Other use cases");
chip(s, "designed");
addFig(s, "optimization", { x: 0.4, y: 1.3, w: 12.5, h: 3.6 }, "Hot path from the benchmark to find_orders with cost attributes");
s.addText([
  { text: "Anchor: ", options: { bold: true } }, { text: "profiler frames, mapped to entities with cost attributes", options: { breakLine: true } },
  { text: "Question: ", options: { bold: true } }, { text: "cost_property: what grows with input size, what must stay the same", options: { breakLine: true } },
  { text: "Verify: ", options: { bold: true } }, { text: "tests pass, 10 benchmark repeats beat the noise, re-profile shows the hotspot gone" },
], { x: 0.5, y: 5.05, w: 12.3, h: 1.3, fontSize: 15, color: C.text1, valign: "top", isTextBox: true, paraSpaceAfter: 4 });
caption(s, "Planned fixture optimization_slow_report; numbers are illustrative.", 6.45);

// ------------------------------------------------------------------- 12 concurrency
s = content("Concurrency: same pipeline, shared-state overlay", "Other use cases");
chip(s, "designed");
addFig(s, "concurrency", { x: 0.4, y: 1.3, w: 12.5, h: 3.6 }, "Two workers calling Stock.reserve, read and write on Stock.available, lock only on restock");
s.addText([
  { text: "Anchor: ", options: { bold: true } }, { text: "accesses to the same variable from different threads, at least one a write, with no ordering between them", options: { breakLine: true } },
  { text: "Question: ", options: { bold: true } }, { text: "access_property: can the check and the decrement interleave with another reserve?", options: { breakLine: true } },
  { text: "Verify: ", options: { bold: true } }, { text: "the recorded bad schedule no longer fails (Fray for Java), 1,000 stress runs pass" },
], { x: 0.5, y: 5.05, w: 12.3, h: 1.3, fontSize: 15, color: C.text1, valign: "top", isTextBox: true, paraSpaceAfter: 4 });
caption(s, "Planned fixture concurrency_stock_race. Locks are recorded as annotations and never used to drop code.", 6.45);

// ------------------------------------------------------------------- 13 shared vs area
s = content("One core, three plug-ins", "Other use cases");
const hdr = (t) => ({ text: t, options: { bold: true, color: C.background1, fill: { color: C.text2 } } });
const rows = [
  [hdr("Step"), hdr("Shared core"), hdr("Debugging"), hdr("Optimization"), hdr("Concurrency")],
  ["Ingest", "Graph, snapshots, fingerprints (built)", "Trace overlay", "Profile overlay", "Shared-state overlay"],
  ["Anchor", "entity_at, ranking", "Traceback", "Profile frames", "Conflicting accesses"],
  ["Localize", "Callers, callees, chains, slices (built)", "—", "Hot-path chains", "Thread-entry callers"],
  ["Investigate", "Coordinator, packs, analysts, gate", "slot question", "cost question", "access question"],
  ["Confirm", "Evidence store", "Trace + probe", "Profile", "Controlled schedule"],
  ["Verify", "Verifier interface", "Tests", "Benchmark + re-profile", "Schedule replay + stress"],
  ["Messages", "NLIP in-process (built)", "—", "—", "—"],
];
s.addTable(rows, { x: 0.5, y: 1.35, w: 12.3, colW: [1.6, 3.7, 2.2, 2.4, 2.4], fontSize: 13,
  color: C.text1, border: { type: "solid", pt: 0.75, color: "D1D5DB" }, valign: "middle",
  rowH: 0.55, autoPage: false, objectName: "core-vs-areas" });
caption(s, "Each area adds an overlay, an anchor parser, one question kind and a verifier. Everything else is shared, and we report how much of the core each area reuses unchanged.", 6.0);

// ------------------------------------------------------------------- 14 status
s = pres.addSlide({ masterName: "DARK", sectionTitle: "Other use cases" });
s.addText("Built today vs. next", { placeholder: "title" });
s.addText([
  { text: "Built: contracts, graph and slices, change detection rules, NLIP in-process and over HTTP", options: { bullet: true, breakLine: true } },
  { text: "Next: context packs and anchors (Stage C), then ledger, analysts, gate and coordinator", options: { bullet: true, breakLine: true } },
  { text: "Area overlays and fixtures: trace, profile, shared state", options: { bullet: true } },
], { placeholder: "body" });

(async () => {
  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  console.log("wrote", OUT);
})();

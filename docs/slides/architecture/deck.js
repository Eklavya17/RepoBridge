// Two-slide architecture deck. Run make_callgraph.py first, then:
//   node deck.js <path-to-pptx-skill>/scripts/apply_theme.js
const fs = require("fs");
const path = require("path");
const pptxgen = require("pptxgenjs");
const { applyTheme } = require(process.argv[2]);

const OUT = path.join(__dirname, "repobridge_architecture.pptx");
const GRAPH = path.join(__dirname, "callgraph.png");

const THEME = {
  name: "RepoBridge",
  headFontFace: "Calibri",
  bodyFontFace: "Calibri",
  colors: {
    dk1: "1F2A37", lt1: "FFFFFF", dk2: "0F3D3A", lt2: "F3F4F6",
    accent1: "0F766E", accent2: "B45309", accent3: "D5F0EC", accent4: "6D28D9",
    accent5: "1D4ED8", accent6: "6B7280", hlink: "0F766E", folHlink: "6D28D9",
  },
};

const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.33 x 7.5 in
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "RepoBridge architecture";
pres.author = "CS527 Group 14";
const C = pres.SchemeColor;

pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: C.background1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.5, y: 0.3, w: 12.3, h: 0.75,
      fontSize: 32, bold: true, color: C.text1, valign: "middle", align: "left" }, text: "Title" } },
    { text: { text: "RepoBridge · CS527 Group 14", options: { x: 0.5, y: 7.05, w: 6, h: 0.3,
      fontSize: 10, color: C.accent6, isTextBox: true } } },
  ],
  slideNumber: { x: 12.3, y: 7.05, w: 0.6, h: 0.3, fontSize: 10, color: C.accent6, align: "right" },
});

function box(slide, x, y, w, h, runs, opts = {}) {
  slide.addText(runs, {
    shape: pres.shapes.ROUNDED_RECTANGLE, rectRadius: 0.08, x, y, w, h,
    fill: { color: opts.fill || C.background1 }, line: { color: opts.line || C.text1, width: 1.25 },
    color: C.text1, fontSize: opts.fontSize || 13, valign: opts.valign || "top", align: "left",
    margin: 0.12, isTextBox: true, objectName: opts.name || "box", paraSpaceAfter: 2,
  });
}

function arrow(slide, x1, y1, x2, y2, opts = {}) {
  slide.addShape(pres.shapes.LINE, {
    x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1) || 0.001, h: Math.abs(y2 - y1) || 0.001,
    flipH: x2 < x1, flipV: y2 < y1,
    line: { color: opts.color || C.text1, width: 1.5, endArrowType: "triangle", dashType: opts.dash || "solid" },
    objectName: "arrow",
  });
}

// ------------------------------------------------------------------ slide 1: the pipeline
let s = pres.addSlide({ masterName: "CONTENT" });
s.addText("RepoBridge: how a run works", { placeholder: "title" });

const steps = [
  ["1  Ingest", "Parse the repo into a graph of functions, classes, tests and their calls", true],
  ["2  Find starting points", "Mode A: a failing test or issue\nMode B: risky spots we pick, to find new bugs", false],
  ["3  Narrow with the graph", "Callers, callees, call chains, slices: a few relevant functions, no LLM yet", true],
  ["4  Ask small questions", "An LLM gets only the selected code; every answer must cite that code", false],
  ["5  Confirm by running", "Test, benchmark or thread schedule shows the problem is real", false],
  ["6  Fix and verify", "Write a patch, rerun tests, record what was learned", false],
];
const bw = 1.92, gap = 0.16, top = 1.35, bh = 1.7;
steps.forEach(([title, body, built], i) => {
  const x = 0.5 + i * (bw + gap);
  box(s, x, top, bw, bh, [
    { text: title, options: { bold: true, fontSize: 15, breakLine: true } },
    { text: body, options: { fontSize: 12.5, color: C.text1 } },
  ], { fill: built ? C.accent3 : C.background1, line: built ? C.accent1 : C.text1, name: "step-" + (i + 1) });
  if (i < steps.length - 1) arrow(s, x + bw, top + bh / 2, x + bw + gap, top + bh / 2);
});
// loop back: confirm (5) -> narrow (3)
const x3 = 0.5 + 2 * (bw + gap) + bw / 2, x5 = 0.5 + 4 * (bw + gap) + bw / 2;
s.addShape(pres.shapes.LINE, { x: x3, y: top + bh + 0.25, w: x5 - x3, h: 0.001,
  line: { color: C.accent2, width: 1.5, dashType: "dash", beginArrowType: "triangle" }, objectName: "loop" });
arrow(s, x5, top + bh, x5, top + bh + 0.25, { color: C.accent2, dash: "dash" });
s.addShape(pres.shapes.LINE, { x: x3, y: top + bh, w: 0.001, h: 0.25,
  line: { color: C.accent2, width: 1.5, dashType: "dash" }, objectName: "loop" });
s.addText("not confirmed: look again", { x: x3 + 0.2, y: top + bh + 0.27, w: 3.6, h: 0.3,
  fontSize: 12, color: C.accent2, isTextBox: true, margin: 0 });

// shared store
box(s, 0.5, 4.0, 6.0, 2.2, [
  { text: "Shared store, one version per commit", options: { bold: true, fontSize: 15, breakLine: true } },
  { text: "Repo graph (step 1) and results from running code (step 5)", options: { bullet: true, breakLine: true } },
  { text: "Answers to questions, reused instead of asked again", options: { bullet: true, breakLine: true } },
  { text: "Log of each investigation: what was asked, found, rejected", options: { bullet: true, breakLine: true } },
  { text: "When code changes, only changed files are re-parsed and old answers about them are reset", options: { bullet: true } },
], { fill: C.background2, line: C.accent6, fontSize: 13, name: "shared-store" });

// base and additions
box(s, 6.8, 4.0, 6.0, 2.2, [
  { text: "Base: ARISE", options: { bold: true, fontSize: 15 } },
  { text: "  (repo graph + slicing tools for SWE-agent)", options: { fontSize: 13, color: C.accent6, breakLine: true } },
  { text: "What we add on top:", options: { bold: true, fontSize: 13, breakLine: true } },
  { text: "Follow a bad value across function calls (ARISE stops at calls)", options: { bullet: true, breakLine: true } },
  { text: "Context packs that cannot drop required code", options: { bullet: true, breakLine: true } },
  { text: "Answers rejected unless they cite code the LLM was shown", options: { bullet: true, breakLine: true } },
  { text: "One core for debugging, optimization and concurrency", options: { bullet: true } },
], { fill: C.background1, line: C.accent1, fontSize: 13, name: "base-and-additions" });

s.addText([
  { text: "■ ", options: { color: C.accent1 } }, { text: "built today   " },
  { text: "□ ", options: { color: C.text1 } }, { text: "to build" },
], { x: 9.9, y: 0.95, w: 2.9, h: 0.3, fontSize: 12, color: C.accent6, align: "right", isTextBox: true, margin: 0 });
s.addNotes("Steps 3-5 repeat until a problem is confirmed by running the code or the budget runs out. Mode A starts from a known failure; Mode B starts from risky spots chosen by the system and turns into Mode A once a generated input reproduces a bug. Agents talk over NLIP; that detail is in docs/architecture_v1.md section 6.");

// ------------------------------------------------------------------ slide 2: the representation
s = pres.addSlide({ masterName: "CONTENT" });
s.addText("How a repository is broken down", { placeholder: "title" });

s.addText("Example: our test repo", { x: 0.5, y: 1.2, w: 3.3, h: 0.35, fontSize: 15, bold: true,
  color: C.accent1, isTextBox: true, margin: 0 });
s.addText("shop/__init__.py\nshop/checkout.py\nshop/config.py\nshop/discount.py\nshop/legacy_pricing.py\nshop/pricing.py\ntests/test_checkout.py",
  { x: 0.5, y: 1.6, w: 3.3, h: 1.85, fontFace: "Courier New", fontSize: 12, color: C.text1,
    fill: { color: C.background2 }, valign: "top", margin: 0.12, isTextBox: true, objectName: "repo-files" });
s.addText("testing/fixtures/cross_file_none: 7 files, one planted bug", { x: 0.5, y: 3.5, w: 3.3, h: 0.5,
  fontSize: 11, color: C.accent6, isTextBox: true, margin: 0 });

s.addText("What ingestion does", { x: 4.05, y: 1.2, w: 3.9, h: 0.35, fontSize: 15, bold: true,
  color: C.accent1, isTextBox: true, margin: 0 });
s.addText([
  { text: "Each .py file becomes a module", options: { bullet: { type: "number" }, breakLine: true } },
  { text: "Parse it: classes, functions, methods, tests, each with file, lines and a code fingerprint", options: { bullet: { type: "number" }, breakLine: true } },
  { text: "Resolve imports and calls into edges; calls it cannot resolve are kept as \"?\"", options: { bullet: { type: "number" }, breakLine: true } },
  { text: "Add inheritance, which test calls what, and nesting", options: { bullet: { type: "number" }, breakLine: true } },
  { text: "Save it all under the commit ID (SQLite)", options: { bullet: { type: "number" } } },
], { x: 4.05, y: 1.6, w: 3.9, h: 2.7, fontSize: 13, color: C.text1, valign: "top", margin: 0.05,
  paraSpaceAfter: 4, isTextBox: true, objectName: "ingestion-steps" });

const hdr = (t) => ({ text: t, options: { bold: true, color: C.background1, fill: { color: C.text2 } } });
s.addText("What is recorded (real rows)", { x: 8.2, y: 1.2, w: 4.6, h: 0.35, fontSize: 15, bold: true,
  color: C.accent1, isTextBox: true, margin: 0 });
s.addTable([
  [hdr("Entity"), hdr("Kind"), hdr("Where")],
  ["pricing.total_price", "function", "pricing.py 14-17"],
  ["discount.lookup_rate", "function", "discount.py 18-19"],
  ["pricing.PriceEngine", "class", "pricing.py 20-32"],
], { x: 8.2, y: 1.6, w: 4.6, colW: [2.0, 0.95, 1.65], fontSize: 11.5, color: C.text1, rowH: 0.3,
  border: { type: "solid", pt: 0.75, color: "D1D5DB" }, autoPage: false, objectName: "entities-table" });
s.addTable([
  [hdr("From"), hdr("Edge"), hdr("To")],
  ["total_price", "CALLS (line 15)", "resolve_rate"],
  ["total_price", "CALLS (line 17)", "apply_rate"],
  ["shop.pricing", "IMPORTS", "shop.discount"],
  ["lookup_rate", "CALLS, unresolved", "? settings.get"],
], { x: 8.2, y: 2.95, w: 4.6, colW: [1.35, 1.75, 1.5], fontSize: 11.5, color: C.text1, rowH: 0.3,
  border: { type: "solid", pt: 0.75, color: "D1D5DB" }, autoPage: false, objectName: "edges-table" });
s.addText("Totals: 28 entities, 51 edges (19 calls, 21 contains, 7 imports, 3 tests, 1 inherits), 6 calls unresolved",
  { x: 4.05, y: 3.6, w: 3.9, h: 0.6, fontSize: 11, color: C.accent6, isTextBox: true, margin: 0 });

// call graph, full width
s.addText("The resulting call graph (functions grouped by file; dashed = unresolved call)", {
  x: 0.5, y: 4.3, w: 7.5, h: 0.35, fontSize: 13, bold: true, color: C.accent1, isTextBox: true, margin: 0 });
const b = fs.readFileSync(GRAPH);
const gw = b.readUInt32BE(16), gh = b.readUInt32BE(20);
const maxW = 12.3, maxH = 2.25;
const sc = Math.min(maxW / gw, maxH / gh);
s.addImage({ path: GRAPH, x: 0.5 + (maxW - gw * sc) / 2, y: 4.7, w: gw * sc, h: gh * sc,
  altText: "Call graph of the test repo", objectName: "call-graph" });
s.addNotes("All values come from running repobridge index on testing/fixtures/cross_file_none. Slices (which lines affect a variable inside one function) are computed on demand, not stored. Full details: docs/graph.md and docs/contracts.md.");

(async () => {
  await pres.writeFile({ fileName: OUT });
  await applyTheme(OUT, THEME);
  console.log("wrote", OUT);
})();

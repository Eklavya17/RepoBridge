"""Render the diagrams for the run-walkthrough deck with Graphviz.

The call graph, records, NLIP message and fingerprints come from the real code and the
cross_file_none fixture. Values for stages not built yet (packs, findings, ledger) follow
docs/example_runs.md and are labelled as designed on the slides.

    uv run python docs/slides/run_walkthrough/make_figures.py
Writes figs/*.dot and figs/*.png next to this file. Needs Graphviz `dot` on PATH.
"""

import json
import subprocess
from pathlib import Path

from repobridge.communication.envelope import Envelope, MessageKind
from repobridge.communication.nlip.codec import to_nlip
from repobridge.core import ids
from repobridge.core import schemas as s
from repobridge.core.schemas import EntityKind, Relation
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = HERE / "figs"
REPO = ROOT / "testing" / "fixtures" / "cross_file_none" / "repo"
SNAP = ids.make_snapshot("a1b2c3d4e5f6" + "0" * 28)

# Palette (matches deck.js)
INK, MUTED, TEAL, TEAL_L, AMBER, AMBER_L, RED, RED_L, GREY, GREY_L, PURPLE, BLUE, BLUE_L = (
    "#1F2A37",
    "#6B7280",
    "#0F766E",
    "#D5F0EC",
    "#B45309",
    "#FDE9C8",
    "#B91C1C",
    "#FBD5D5",
    "#9CA3AF",
    "#F3F4F6",
    "#6D28D9",
    "#1D4ED8",
    "#DCE6FB",
)
FONT = "Arial"
BASE = (
    f'graph [fontname="{FONT}", fontsize=14, bgcolor="white", pad=0.25]\n'
    f'node [fontname="{FONT}", fontsize=13, color="{INK}", fontcolor="{INK}"]\n'
    f'edge [fontname="{FONT}", fontsize=11, color="{MUTED}", fontcolor="{MUTED}"]\n'
)


def render(name: str, dot: str, engine: str = "dot") -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.dot").write_text(dot, encoding="utf-8")
    subprocess.run(
        [engine, "-Tpng", "-Gdpi=200", "-o", str(OUT / f"{name}.png"), str(OUT / f"{name}.dot")],
        check=True,
    )


def esc(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def record(title: str, rows: list[tuple[str, str]], color: str, fill: str) -> str:
    """Graphviz HTML-table label for a contract record."""
    body = "".join(
        f'<TR><TD ALIGN="LEFT"><FONT COLOR="{MUTED}">{esc(k)}</FONT></TD>'
        f'<TD ALIGN="LEFT"><FONT FACE="Courier New">{esc(v)}</FONT></TD></TR>'
        for k, v in rows
    )
    return (
        f'<<TABLE BORDER="1" CELLBORDER="0" CELLSPACING="0" CELLPADDING="5" COLOR="{color}" '
        f'BGCOLOR="white"><TR><TD COLSPAN="2" BGCOLOR="{fill}" ALIGN="LEFT">'
        f"<B>{esc(title)}</B></TD></TR>{body}</TABLE>>"
    )


# ---------------------------------------------------------------------------------------
def pipeline() -> None:
    steps = [
        ("s0", "0  Ingest", "repo@commit → graph", True),
        ("s1", "1  Anchor", "symptom → entities", False),
        ("s2", "2  Localize", "graph queries,\nlocalizer walk", True),
        ("s3", "3  Investigate", "narrow questions,\nanalysts + gate", False),
        ("s4", "4  Confirm", "trace / benchmark /\nschedule", False),
        ("s5", "5  Repair", "fixer (only writer)", False),
        ("s6", "6  Verify", "tests + area check", False),
        ("s7", "7  Record", "ledger, new snapshot,\ninvalidation", False),
    ]
    nodes = []
    for nid, title, sub, built in steps:
        fill, border = (TEAL_L, TEAL) if built else ("white", INK)
        nodes.append(
            f'{nid} [shape=box, style="rounded,filled", fillcolor="{fill}", '
            f'color="{border}", penwidth=2, width=2.1, height=1.0, '
            f'label=<<B>{esc(title)}</B><BR/><FONT POINT-SIZE="11" COLOR="{MUTED}">'
            f"{esc(sub).replace(chr(10), '<BR/>')}</FONT>>]"
        )
    dot = f"""digraph G {{ {BASE} rankdir=TB; nodesep=0.6; ranksep=0.7;
{chr(10).join(nodes)}
{{rank=same; s0; s1; s2; s3}} {{rank=same; s7; s6; s5; s4}}
s0 -> s1 -> s2 -> s3 [color="{INK}", penwidth=1.6];
s3 -> s4 [color="{INK}", penwidth=1.6];
s4 -> s5 -> s6 -> s7 [color="{INK}", penwidth=1.6];
s4 -> s2 [constraint=false, color="{AMBER}", fontcolor="{AMBER}", style=dashed, penwidth=1.6,
          label="  not confirmed: loop  "];
legend [shape=plaintext, label=<<TABLE BORDER="0" CELLSPACING="4">
<TR><TD BGCOLOR="{TEAL_L}" BORDER="1" COLOR="{TEAL}" WIDTH="22"> </TD><TD ALIGN="LEFT">built</TD>
<TD BORDER="1" COLOR="{INK}" WIDTH="22"> </TD><TD ALIGN="LEFT">to build</TD></TR></TABLE>>];
{{rank=same; s4; legend}} s3 -> legend [style=invis];
}}"""
    render("pipeline", dot)


# ---------------------------------------------------------------------------------------
def callgraph(graph: Graph, result) -> None:
    ents = {e.entity_id: e for e in result.entities}
    qn = {e.entity_id: e.qualified_name for e in result.entities}
    chain = [
        "tests.test_checkout.test_checkout_without_discount",
        "shop.checkout.run_checkout",
        "shop.pricing.total_price",
        "shop.discount.resolve_rate",
        "shop.config.load",
        "shop.config.parse",
    ]
    crash, root, decoy = (
        "shop.pricing.apply_rate",
        "shop.discount.lookup_rate",
        "shop.legacy_pricing.apply_rate_legacy",
    )
    chain_edges = set(zip(chain, chain[1:], strict=False))

    def nid(q: str) -> str:
        return q.replace(".", "_")

    clusters: dict[str, list[str]] = {}
    for e in result.entities:
        if e.kind in (EntityKind.MODULE, EntityKind.CLASS):
            continue
        clusters.setdefault(e.path, []).append(e.qualified_name)
    lines = []
    for path, members in sorted(clusters.items()):
        lines.append(
            f'subgraph "cluster_{path}" {{ label=<<B>{esc(path)}</B>>; labeljust=l; '
            f'style="rounded,filled"; fillcolor="{GREY_L}"; color="{GREY}"; '
            f'fontcolor="{MUTED}";'
        )
        for q in sorted(members):
            e = graph.entity(q)
            short = q.split(".", 1)[1] if q.count(".") else q
            short = short.replace("test_checkout.", "")
            fill, border, extra = "white", INK, ""
            if q == crash:
                fill, border, extra = AMBER_L, AMBER, "\ncrash site"
            elif q == root:
                fill, border, extra = RED_L, RED, "\nroot cause"
            elif q == decoy:
                fill, border, extra = GREY_L, GREY, "\ndecoy (not connected)"
            elif e.kind is EntityKind.TEST:
                border = PURPLE
            label = esc(short + extra).replace("\n", "<BR/>")
            pen = 2.4 if q in (crash, root) or q in chain else 1.2
            lines.append(
                f'{nid(q)} [shape=box, style="rounded,filled", fillcolor="{fill}", '
                f'color="{border}", penwidth={pen}, label=<{label}>];'
            )
        lines.append("}")
    unresolved = []
    for g in result.edges:
        src = qn.get(g.src)
        if src is None or g.relation not in (Relation.CALLS, Relation.TESTS, Relation.INHERITS):
            continue
        if not g.resolved:
            name = g.dst.removeprefix(ids.UNRESOLVED_PREFIX)
            u = "u_" + nid(src) + "_" + "".join(c if c.isalnum() else "_" for c in name)
            unresolved.append(
                f'{u} [shape=plaintext, fontcolor="{MUTED}", fontsize=11, '
                f'label="? {esc(name)}"]; {nid(src)} -> {u} [style=dashed, '
                f'color="{GREY}", arrowsize=0.6];'
            )
            continue
        dst = qn[g.dst]
        if g.relation is Relation.CALLS:
            on_chain = (src, dst) in chain_edges or (src, dst) == (
                "shop.pricing.total_price",
                crash,
            )
            style = f'color="{TEAL}", penwidth=3' if on_chain else f'color="{INK}", penwidth=1.2'
            lines.append(f"{nid(src)} -> {nid(dst)} [{style}];")
        elif g.relation is Relation.INHERITS:
            lines.append(
                f'{nid(src)} -> {nid(dst)} [arrowhead=empty, style=dashed, color="{BLUE}"];'
            )
    # classes as nodes too (for INHERITS / constructor edges)
    for e in result.entities:
        if e.kind is EntityKind.CLASS and e.qualified_name in (
            "shop.discount.SeasonalPolicy",
            "shop.discount.BasePolicy",
        ):
            pass
    dot = f"""digraph G {{ {BASE} rankdir=LR; nodesep=0.22; ranksep=0.55; compound=true;
{chr(10).join(lines)}
{chr(10).join(unresolved)}
}}"""
    # classes referenced by edges must exist: give them nodes inside their cluster
    missing = {
        qn[g.dst]
        for g in result.edges
        if g.resolved
        and g.dst in ents
        and ents[g.dst].kind is EntityKind.CLASS
        and g.relation is Relation.CALLS
    }
    missing |= {qn[g.src] for g in result.edges if g.relation is Relation.INHERITS}
    missing |= {qn[g.dst] for g in result.edges if g.relation is Relation.INHERITS}
    extra = "".join(
        f'{nid(q)} [shape=box, style="rounded,dashed", color="{BLUE}", '
        f'label=<{esc(q.split(".", 1)[1])}<BR/><FONT POINT-SIZE="10" '
        f'COLOR="{MUTED}">class</FONT>>];\n'
        for q in sorted(missing)
    )
    dot = dot.replace(f"{chr(10).join(unresolved)}", extra + chr(10).join(unresolved))
    render("callgraph", dot)


# ---------------------------------------------------------------------------------------
def records(graph: Graph, result) -> None:
    e = graph.entity("shop.discount.lookup_rate")
    edge = next(
        g
        for g in result.edges
        if g.relation is Relation.CALLS
        and g.src.startswith("py:shop.discount.resolve_rate@")
        and g.dst.startswith("py:shop.discount.lookup_rate@")
    )
    unres = next(g for g in result.edges if not g.resolved and "settings.get" in g.dst)
    ent_rows = [
        ("entity_id", e.entity_id),
        ("kind", e.kind.value),
        ("path", e.path),
        ("span", f"{e.span.start_line}-{e.span.end_line}"),
        ("fingerprint", e.fingerprint),
        ("snapshot", e.snapshot[:12] + "…"),
    ]
    edge_rows = [
        ("edge_id", edge.edge_id),
        ("src", edge.src),
        ("dst", edge.dst),
        ("relation", edge.relation.value),
        ("resolved", str(edge.resolved).lower()),
        ("provenance", edge.provenance.value),
        ("attrs", json.dumps(edge.attrs)),
    ]
    unres_rows = [
        ("src", unres.src),
        ("dst", unres.dst),
        ("relation", unres.relation.value),
        ("resolved", "false"),
        ("attrs", json.dumps(unres.attrs)),
    ]
    dot = f"""digraph G {{ {BASE} rankdir=LR; nodesep=0.5; ranksep=0.9;
ent [shape=plaintext, label={record("ProgramEntity  (lookup_rate)", ent_rows, TEAL, TEAL_L)}];
edge1 [shape=plaintext, label={record("GraphEdge  CALLS  resolve_rate → lookup_rate", edge_rows, INK, GREY_L)}];
edge2 [shape=plaintext, label={record("GraphEdge  unresolved call", unres_rows, GREY, GREY_L)}];
edge1 -> ent [label="  dst  ", color="{TEAL}"];
edge2 -> ent [label="  src  ", color="{GREY}", style=dashed];
}}"""
    render("records", dot)


# ---------------------------------------------------------------------------------------
def pack(graph: Graph) -> None:
    def tokens(q: str, full: bool) -> int:
        ent = graph.entity(q)
        src = graph.source_lines(ent)
        text = (
            "\n".join(src[ent.span.start_line - 1 : ent.span.end_line])
            if full
            else src[ent.span.start_line - 1]
        )
        return max(1, round(len(text) / 4))

    digest = "TypeError at pricing.py:11: rate is None (EV-trace01)"
    rows = [
        ("anchor", "EV-trace01", "summary", round(len(digest) / 4), True),
        ("essential", "resolve_rate", "full", tokens("shop.discount.resolve_rate", True), True),
        ("supporting", "config.load", "signature", tokens("shop.config.load", False), False),
        (
            "supporting",
            "lookup_rate",
            "signature",
            tokens("shop.discount.lookup_rate", False),
            False,
        ),
    ]
    tier_color = {"anchor": AMBER_L, "essential": TEAL_L, "supporting": "white"}
    body = "".join(
        f'<TR><TD BGCOLOR="{tier_color[r]}" ALIGN="LEFT">{r}</TD>'
        f'<TD ALIGN="LEFT"><FONT FACE="Courier New">{esc(ref)}</FONT></TD>'
        f'<TD ALIGN="LEFT">{fid}</TD><TD ALIGN="RIGHT">≈{tok}</TD>'
        f"<TD>{'pinned' if pin else ''}</TD></TR>"
        for r, ref, fid, tok, pin in rows
    )
    used = sum(r[3] for r in rows)
    table = (
        f'<<TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0" CELLPADDING="6" COLOR="{GREY}">'
        f'<TR><TD COLSPAN="5" BGCOLOR="{INK}" ALIGN="LEFT"><FONT COLOR="white"><B>'
        f"ContextBundle CB-1  ·  question: can resolve_rate.return be None?  ·  budget 3000"
        f"</B></FONT></TD></TR>"
        f"<TR><TD><B>tier</B></TD><TD><B>ref</B></TD><TD><B>fidelity</B></TD>"
        f"<TD><B>tokens</B></TD><TD><B>pin</B></TD></TR>{body}"
        f'<TR><TD COLSPAN="3" ALIGN="LEFT">used (chars/4 estimate)</TD>'
        f'<TD ALIGN="RIGHT"><B>≈{used}</B></TD><TD></TD></TR>'
        f'<TR><TD COLSPAN="5" ALIGN="LEFT"><FONT COLOR="{MUTED}">excluded: '
        f"tests.test_checkout.* (not on this question)   ·   unresolved: settings.get   ·   "
        f"missing_requirements: none</FONT></TD></TR></TABLE>>"
    )
    ladder = (
        f'<<TABLE BORDER="0" CELLSPACING="6"><TR><TD COLSPAN="4" ALIGN="LEFT"><B>'
        f"Fidelity ladder: shrink before dropping</B></TD></TR><TR>"
        f'<TD BGCOLOR="{TEAL_L}" BORDER="1" COLOR="{TEAL}">full code</TD><TD>→</TD>'
        f'<TD BORDER="1">signature</TD><TD>→</TD></TR><TR>'
        f'<TD BORDER="1">summary</TD><TD>→</TD><TD BORDER="1" COLOR="{GREY}">'
        f'<FONT COLOR="{MUTED}">reference (EV-id)</FONT></TD><TD></TD></TR></TABLE>>'
    )
    order = (
        f'<<TABLE BORDER="0" CELLSPACING="4"><TR><TD ALIGN="LEFT"><B>Placement in the prompt'
        f'</B></TD></TR><TR><TD BGCOLOR="{AMBER_L}" BORDER="1" COLOR="{AMBER}">1. anchor '
        f'+ essential code</TD></TR><TR><TD BORDER="1">2. supporting signatures</TD></TR>'
        f'<TR><TD BORDER="1" COLOR="{INK}" BGCOLOR="{GREY_L}">3. the question (last)</TD>'
        f"</TR></TABLE>>"
    )
    dot = f"""digraph G {{ {BASE} rankdir=LR; nodesep=0.4;
t [shape=plaintext, label={table}];
side [shape=plaintext, label=<<TABLE BORDER="0"><TR><TD>{ladder[1:-1]}</TD></TR><TR><TD>{order[1:-1]}</TD></TR></TABLE>>];
t -> side [style=invis];
}}"""
    render("pack", dot)


# ---------------------------------------------------------------------------------------
def finding_gate(graph: Graph) -> None:
    rd = graph.entity("shop.discount.resolve_rate").entity_id
    lr = graph.entity("shop.discount.lookup_rate").entity_id
    req = [
        ("order_id", "WO-1"),
        ("question.kind", "slot_property"),
        ("question.entity", rd),
        ("question.slot", "return"),
        ("question.property", "may_be_none"),
        ("bundle_ref", "CB-1"),
        ("assumptions", "EV-trace01"),
        ("budget", "input 6000 / output 600"),
    ]
    fnd = [
        ("finding_id", "FND-1"),
        ("order_id", "WO-1"),
        ("claim", "resolve_rate.return may_be_none"),
        ("condition", "lookup_rate(settings) is None"),
        ("cites", f"{rd}, slice lines 23-24"),
        ("confidence", "medium"),
        ("needs[0]", "lookup_rate.return may_be_none?"),
        ("needs[1]", "config.load lacks 'discount'?"),
    ]
    checks = (
        f'<<TABLE BORDER="1" CELLBORDER="0" CELLSPACING="0" CELLPADDING="6" COLOR="{TEAL}">'
        f'<TR><TD BGCOLOR="{TEAL_L}" ALIGN="LEFT"><B>Gate (core/rules.py)</B></TD></TR>'
        f'<TR><TD ALIGN="LEFT">pass: schema valid</TD></TR>'
        f'<TR><TD ALIGN="LEFT">pass: every cite is in CB-1</TD></TR>'
        f'<TR><TD ALIGN="LEFT">pass: order along the code</TD></TR>'
        f'<TR><TD ALIGN="LEFT">pass: assumption EV-trace01 accepted</TD></TR></TABLE>>'
    )
    summ = [
        ("summary_id", "SUM-1"),
        ("entity", rd),
        ("slot / property", "return / may_be_none"),
        ("status", "checked"),
        ("fingerprints", "resolve_rate, lookup_rate"),
    ]
    wo2 = [("order_id", "WO-2"), ("question.entity", lr), ("question.property", "may_be_none")]
    dot = f"""digraph G {{ {BASE} rankdir=TB; nodesep=0.5; ranksep=0.5;
{{rank=same; req; fnd}} {{rank=same; summ; wo2}}
req [shape=plaintext, label={record("ScoutRequest (coordinator → analyst)", req, INK, GREY_L)}];
fnd [shape=plaintext, label={record("ScoutFinding (analyst → gate)", fnd, AMBER, AMBER_L)}];
gate [shape=plaintext, label={checks}];
summ [shape=plaintext, label={record("Summary stored", summ, TEAL, TEAL_L)}];
wo2 [shape=plaintext, label={record("next ScoutRequest from needs[0]", wo2, INK, GREY_L)}];
req -> fnd [label="  answers  "]; fnd -> gate; gate -> summ [label="  accept  ", color="{TEAL}"];
gate -> wo2 [label="  needs → frontier  ", color="{INK}"];
fnd -> gate [style=invis];
}}"""
    render("finding_gate", dot)


# ---------------------------------------------------------------------------------------
def nlip_message(graph: Graph) -> None:
    rd = graph.entity("shop.discount.resolve_rate")
    req = s.ScoutRequest(
        order_id="WO-1",
        investigation_id="INV-shop001",
        question=s.Question(
            kind=s.QuestionKind.SLOT_PROPERTY,
            entity=rd.entity_id,
            slot="return",
            property="may_be_none",
        ),
        budget=s.Budget(input_tokens=6000, output_tokens=600),
        bundle_ref="CB-1",
        assumptions=("EV-trace01",),
    )
    env = Envelope(
        kind=MessageKind.WORK_ORDER,
        investigation_id=req.investigation_id,
        order_id=req.order_id,
        records=(req,),
        intent="Can resolve_rate return None?",
    )
    msg = to_nlip(env).to_dict()

    def row(fmt: str, sub: str, label: str, content: str, fill: str) -> str:
        return (
            f'<TR><TD BGCOLOR="{fill}" ALIGN="LEFT">{esc(fmt)}/{esc(sub)}</TD>'
            f'<TD ALIGN="LEFT">{esc(label)}</TD><TD ALIGN="LEFT"><FONT FACE="Courier New">'
            f"{esc(content)}</FONT></TD></TR>"
        )

    rows = [row(msg["format"], msg["subformat"], msg["label"], json.dumps(msg["content"]), GREY_L)]
    for sm in msg["submessages"]:
        content = sm["content"]
        if isinstance(content, dict):
            content = f'{{"schema": "{content["schema"]}", "order_id": "{content["order_id"]}", …}}'
        fill = {"record": TEAL_L, "intent": "white"}.get(sm.get("label", ""), AMBER_L)
        rows.append(row(sm["format"], sm["subformat"], sm.get("label", "—"), str(content), fill))
    table = (
        f'<<TABLE BORDER="1" CELLBORDER="1" CELLSPACING="0" CELLPADDING="6" COLOR="{GREY}">'
        f'<TR><TD COLSPAN="3" BGCOLOR="{INK}" ALIGN="LEFT"><FONT COLOR="white"><B>'
        f"NLIP message  ·  messagetype = {esc(msg['messagetype'])}</B></FONT></TD></TR>"
        f"<TR><TD><B>format/subformat</B></TD><TD><B>label</B></TD><TD><B>content</B></TD></TR>"
        f"{''.join(rows)}</TABLE>>"
    )
    notes = (
        f'<<TABLE BORDER="0" CELLSPACING="4">'
        f'<TR><TD BGCOLOR="{TEAL_L}" BORDER="1" COLOR="{TEAL}">record</TD><TD ALIGN="LEFT">'
        f"typed contract (ScoutRequest)</TD></TR>"
        f'<TR><TD BGCOLOR="{AMBER_L}" BORDER="1" COLOR="{AMBER}">token</TD><TD ALIGN="LEFT">'
        f"conversation = investigation ID, echoed in every reply</TD></TR>"
        f'<TR><TD BORDER="1">text</TD><TD ALIGN="LEFT">one-line intent, logs only</TD></TR>'
        f"</TABLE>>"
    )
    dot = f"""digraph G {{ {BASE} rankdir=TB; nodesep=0.3;
m [shape=plaintext, label={table}]; n [shape=plaintext, label={notes}]; m -> n [style=invis];
}}"""
    render("nlip", dot)


# ---------------------------------------------------------------------------------------
def sequence() -> None:
    actors = ["Coordinator", "Localizer", "Store", "Analyst", "Gate", "Fixer", "Verifier"]
    xs = {a: i * 2.3 for i, a in enumerate(actors)}
    msgs = [
        ("Coordinator", "Localizer", "work_order: anchors"),
        ("Localizer", "Coordinator", "result: suspects"),
        ("Coordinator", "Analyst", "work_order WO-1"),
        ("Analyst", "Store", "evidence_request CB-1"),
        ("Store", "Analyst", "evidence_response"),
        ("Analyst", "Gate", "result FND-1"),
        ("Gate", "Coordinator", "accepted + needs"),
        ("Coordinator", "Analyst", "work_order WO-2"),
        ("Analyst", "Gate", "result FND-2"),
        ("Coordinator", "Fixer", "work_order: diagnosis"),
        ("Fixer", "Verifier", "5 patches"),
        ("Verifier", "Coordinator", "ranked: P1 first"),
        ("Store", "Coordinator", "invalidate SUM(lookup_rate)"),
    ]
    top, step = 0.0, -0.7
    parts = [
        "graph [splines=line, outputorder=edgesfirst]",
        f'node [fontname="{FONT}", fontsize=15]',
        f'edge [fontname="{FONT}", fontsize=13]',
    ]
    bottom = top + step * (len(msgs) + 1)
    for a, x in xs.items():
        parts.append(
            f'h_{a} [shape=box, style="rounded,filled", fillcolor="{TEAL_L}", '
            f'color="{TEAL}", label="{a}", pos="{x},{top + 0.6}!", '
            f"width=1.6, height=0.4];"
        )
        parts.append(f'b_{a} [shape=point, width=0.01, pos="{x},{bottom}!"];')
        parts.append(f'h_{a} -> b_{a} [arrowhead=none, style=dashed, color="{GREY}"];')
    for i, (a, b, label) in enumerate(msgs, start=1):
        y = top + step * i
        color = AMBER if "invalidate" in label else (TEAL if a == "Gate" else INK)
        parts.append(f'm{i}a [shape=point, width=0.05, color="{color}", pos="{xs[a]},{y}!"];')
        parts.append(f'm{i}b [shape=point, width=0.01, style=invis, pos="{xs[b]},{y}!"];')
        parts.append(f'm{i}a -> m{i}b [color="{color}", penwidth=1.4];')
        mid = (xs[a] + xs[b]) / 2
        parts.append(
            f'l{i} [shape=plaintext, height=0.2, margin=0, fontsize=14, fontcolor="{color}", '
            f'label="{i}. {esc(label)}", pos="{mid},{y + 0.16}!"];'
        )
    render("sequence", "digraph G {\n" + "\n".join(parts) + "\n}", engine="neato")


# ---------------------------------------------------------------------------------------
def snapshot_invalidation(graph: Graph) -> None:
    e = graph.entity("shop.discount.lookup_rate")
    src = graph.source_lines(e)
    before = "\n".join(src[e.span.start_line - 1 : e.span.end_line])
    after = before.replace('settings.get("discount")', 'settings.get("discount", 0.0)')
    fp_before, fp_after = ids.fingerprint(before), ids.fingerprint(after)
    snap2 = ids.make_snapshot("a1b2c3d4e5f6" + "0" * 28, dirty_diff=after)

    def box(title: str, rows: list[tuple[str, str]], color: str, fill: str) -> str:
        return record(title, rows, color, fill)

    dot = f"""digraph G {{ {BASE} rankdir=TB; nodesep=0.6; ranksep=0.6;
s1 [shape=plaintext, label={box("Snapshot 1  (before patch)", [("snapshot", "a1b2c3d4e5f6"), ("lookup_rate code", 'return settings.get("discount")'), ("fingerprint", fp_before), ("SUM-2 lookup_rate.return may_be_none", "status: reproduced")], INK, GREY_L)}];
p [shape=box, style="rounded,filled", fillcolor="{AMBER_L}", color="{AMBER}", label=<<B>Patch P1</B><BR/>fixer, in sandbox>];
s2 [shape=plaintext, label={box("Snapshot 2  (after patch)", [("snapshot", ids.rev_tag(snap2)), ("lookup_rate code", 'return settings.get("discount", 0.0)'), ("fingerprint", fp_after), ("re-indexed", "shop/discount.py only")], TEAL, TEAL_L)}];
inv [shape=plaintext, label={box("Invalidation (core/rules.py)", [("fingerprint changed", f"{fp_before} → {fp_after}"), ("SUM-2 status", "reproduced → proposed"), ("re-check", "→ refuted (now defaults to 0.0)")], RED, RED_L)}];
{{rank=same; s1; p}} {{rank=same; inv; s2}}
s1 -> p; p -> s2; s2 -> inv [label="  fingerprint diff  ", color="{RED}", dir=back];
}}"""
    render("snapshot", dot)


# ---------------------------------------------------------------------------------------
def optimization() -> None:
    dot = f"""digraph G {{ {BASE} rankdir=LR; nodesep=0.35; ranksep=0.7;
bench [shape=box, style="rounded", color="{PURPLE}", label=<bench_report<BR/><FONT POINT-SIZE="10" COLOR="{MUTED}">workload: 2,000 users</FONT>>];
build [shape=box, style="rounded,filled", fillcolor="{AMBER_L}", color="{AMBER}", label=<build_report<BR/><FONT POINT-SIZE="10">cum 96%  ·  self 2%</FONT>>];
find [shape=box, style="rounded,filled", fillcolor="{RED_L}", color="{RED}", penwidth=2.4, label=<<B>find_orders</B><BR/><FONT POINT-SIZE="10">cum 93%  ·  self 71%  ·  2,000 calls</FONT>>];
allo [shape=box, style="rounded,filled", fillcolor="{AMBER_L}", color="{AMBER}", label=<all_orders<BR/><FONT POINT-SIZE="10">cum 22%  ·  2,000 calls</FONT>>];
fmt [shape=box, style="rounded", label=<format_rows<BR/><FONT POINT-SIZE="10">cum 3%</FONT>>];
test [shape=box, style="rounded", color="{PURPLE}", label="test_report"];
bench -> build [color="{RED}", penwidth=3]; build -> find [color="{RED}", penwidth=3, label="  per user  "];
find -> allo [color="{RED}", penwidth=3, label="  full scan each call  "]; build -> fmt; test -> build [style=dotted, color="{PURPLE}"];
q [shape=plaintext, label={record("Question (cost_property)", [("entity", "find_orders"), ("ask", "what grows with input size?"), ("must keep", "result order, duplicates")], INK, GREY_L)}];
find -> q [style=dashed, arrowhead=none, color="{GREY}"];
}}"""
    render("optimization", dot)


def concurrency() -> None:
    dot = f"""digraph G {{ {BASE} rankdir=LR; nodesep=0.4; ranksep=0.8;
subgraph cluster_t {{ label=<<B>thread entries</B>>; style="rounded"; color="{GREY}"; fontcolor="{MUTED}";
  t1 [shape=box, style=rounded, color="{BLUE}", label="worker #1  (process_batch)"];
  t2 [shape=box, style=rounded, color="{BLUE}", label="worker #2  (process_batch)"]; }}
reserve [shape=box, style="rounded,filled", fillcolor="{RED_L}", color="{RED}", penwidth=2.2, label=<<B>Stock.reserve(n)</B><BR/><FONT POINT-SIZE="10">no lock held</FONT>>];
restock [shape=box, style="rounded,filled", fillcolor="{TEAL_L}", color="{TEAL}", label=<Stock.restock(n)<BR/><FONT POINT-SIZE="10">holds _lock</FONT>>];
avail [shape=cylinder, style=filled, fillcolor="{AMBER_L}", color="{AMBER}", label=<<B>Stock.available</B><BR/><FONT POINT-SIZE="10">variable entity</FONT>>];
lock [shape=octagon, color="{TEAL}", label="Stock._lock"];
t1 -> reserve; t2 -> reserve;
reserve -> avail [label="  R  (check, line k)  ", color="{RED}", penwidth=2];
reserve -> avail [label="  W  (decrement, line k+1)  ", color="{RED}", penwidth=2];
restock -> avail [label="  W  ", color="{TEAL}"];
restock -> lock [label="  GUARDED_BY  ", style=dashed, color="{TEAL}", fontcolor="{TEAL}"];
pair [shape=plaintext, label={record("Conflicting pair (no happens-before path)", [("A", "worker #1: R available (check)"), ("B", "worker #2: W available (decrement)"), ("lock in common", "none"), ("note", "locks annotate, never filter")], RED, RED_L)}];
avail -> pair [style=dashed, arrowhead=none, color="{GREY}"];
}}"""
    render("concurrency", dot)


def main() -> None:
    result = index_repository(REPO, SNAP)
    store = GraphStore()
    store.save(result)
    graph = Graph(store)
    pipeline()
    callgraph(graph, result)
    records(graph, result)
    pack(graph)
    finding_gate(graph)
    nlip_message(graph)
    sequence()
    snapshot_invalidation(graph)
    optimization()
    concurrency()
    print("wrote", sorted(p.name for p in OUT.glob("*.png")))


if __name__ == "__main__":
    main()

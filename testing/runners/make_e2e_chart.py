"""Results chart for the slides: bugs located, by method, on the six fixtures.

    python testing/runners/make_e2e_chart.py \
        testing/results/e2e/i2_i3/summary_merged.json testing/results/hunt/hunt_model.json \
        docs/results/fig_e2e_fixtures.svg

Left: with the failing test given, the same model and the same code budget (60% of the
repository), three ways of choosing the code shown to the model. For each: the buggy function was
shown, the model named it, and the fix changed it with the test passing.
Right: Mode B (no failing test) on the fixtures whose bug is a value that can be None.

Plain SVG, no plotting library. Palette: slots 1-3 of the dataviz reference palette, validated
(orange and aqua are below 3:1 on white, so every bar carries its value). Also writes a .md table.
"""

import json
import sys
from pathlib import Path

BUDGET = "frac:0.6"
METHODS = [
    ("C2", "RepoBridge", "graph context"),
    ("C2T", "RepoBridge graph", "context + tracer"),
    ("ARISE", "ARISE", "(not run yet)"),
]
STEPS = [
    ("root_cause_in_pack", "Buggy function shown to the model", "#257de0"),
    ("root_cause_named", "Model named the buggy function", "#f47230"),
    ("fixed", "Fixed in the buggy function (test passes)", "#00b894"),
]
NONE_FIXTURES = ["cross_file_none", "deep_chain_none", "method_on_object", "sibling_branch_none"]
INK, INK2, GRID, TILE = "#191919", "#666666", "#e6e6e6", "#f3f3f3"
W, H = 1120, 600
TOP, BOTTOM = 175, 470
N = 6


def counts(rows: list[dict], budget: str) -> dict[str, dict[str, int] | None]:
    """None for a method with no runs: it is drawn as pending, never as zero."""
    out: dict[str, dict[str, int] | None] = {}
    for ctx, *_ in METHODS:
        sel = [r for r in rows if r["context"] == ctx and r["budget"] == budget]
        if not sel:
            out[ctx] = None
            continue
        c = {k: sum(bool(r[k]) for r in sel) for k, *_ in STEPS if k != "fixed"}
        c["fixed"] = sum(bool(r["resolved"] and r["root_cause_touched"]) for r in sel)
        c["n"] = len(sel)
        out[ctx] = c
    return out


def mode_b(hunt: list[dict]) -> dict[str, int]:
    rows = {r["fixture"]: r for r in hunt}
    applicable = [rows[f] for f in NONE_FIXTURES if f in rows]
    false_alarms = sum(len(r["other_confirmed"]) for r in hunt) + sum(
        r["suspects"] for r in hunt if r["fixture"] not in NONE_FIXTURES
    )
    return {
        "applicable": len(applicable),
        "flagged": sum(r["hit_rank"] == 1 for r in applicable),
        "proved": sum(r["confirmed"] for r in applicable),
        "false_alarms": false_alarms,
    }


def column(x: float, h: float, w: float, color: str) -> str:
    """Bar with a 4px rounded top, square at the baseline; a 1px stub for zero."""
    if h <= 0:
        return f'<rect x="{x}" y="{BOTTOM - 1}" width="{w}" height="1" fill="{color}"/>'
    y, r = BOTTOM - h, min(4, h)
    return (
        f'<path d="M{x},{BOTTOM} V{y + r} Q{x},{y} {x + r},{y} H{x + w - r} '
        f'Q{x + w},{y} {x + w},{y + r} V{BOTTOM} Z" fill="{color}"/>'
    )


def text(x, y, s, size=13, color=INK, anchor="start", weight="normal") -> str:
    return (
        f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}" '
        f'font-weight="{weight}">{s}</text>'
    )


def render(c: dict, b: dict, low: dict) -> str:
    p = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        'font-family="Segoe UI, Helvetica, Arial, sans-serif">',
        f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
        text(40, 44, "Bugs located, by method: 6 planted bugs in small test repositories", 22,
             weight="600"),
        text(40, 70, "Same model (gemma4:e4b), same bugs, same amount of code shown (60% of the "
             "repository); only the way the code is chosen differs. One run each.", 14, INK2),
    ]  # fmt: skip
    lx = 40
    for _, label, color in STEPS:
        p.append(f'<rect x="{lx}" y="96" width="14" height="14" rx="3" fill="{color}"/>')
        p.append(text(lx + 22, 108, label, 14))
        lx += 44 + len(label) * 7.2
    # left panel: grouped columns
    x0, x1 = 60, 760
    p.append(text(x0, TOP - 30, "With the failing test given", 15, weight="600"))
    scale = (BOTTOM - TOP) / N
    for v in range(0, N + 1, 2):
        y = BOTTOM - v * scale
        p.append(
            f'<line x1="{x0}" x2="{x1}" y1="{y}" y2="{y}" stroke="{GRID if v else INK2}" '
            'stroke-width="1"/>'
        )
        p.append(text(x0 - 8, y + 4, v, 12, INK2, "end"))
    group = (x1 - x0) / len(METHODS)
    bw, gap = 24, 2
    for g, (ctx, l1, l2) in enumerate(METHODS):
        cx = x0 + group * g + group / 2
        start = cx - (len(STEPS) * bw + (len(STEPS) - 1) * gap) / 2
        if c[ctx] is None:
            span = len(STEPS) * bw + (len(STEPS) - 1) * gap
            p.append(
                f'<rect x="{start}" y="{BOTTOM - 3 * scale}" width="{span}" height="{3 * scale}" '
                f'fill="none" stroke="{INK2}" stroke-width="1.5" stroke-dasharray="5 4" rx="4"/>'
            )
            p.append(text(cx, BOTTOM - 1.5 * scale + 4, "not run yet", 13, INK2, "middle"))
            p.append(text(cx, BOTTOM + 22, l1, 13, INK, "middle", "600"))
            p.append(text(cx, BOTTOM + 39, l2, 13, INK2, "middle"))
            continue
        for s, (key, _, color) in enumerate(STEPS):
            bx = start + s * (bw + gap)
            h = c[ctx][key] * scale
            p.append(column(bx, h, bw, color))
            p.append(text(bx + bw / 2, BOTTOM - h - 6, c[ctx][key], 13, INK, "middle"))
        p.append(text(cx, BOTTOM + 22, l1, 13, INK, "middle", "600"))
        p.append(text(cx, BOTTOM + 39, l2, 13, INK2, "middle"))
    # right panel: Mode B tiles
    rx = 810
    p.append(text(rx, TOP - 30, "Without a failing test (bug hunting)", 15, weight="600"))
    p.append(
        text(rx, TOP - 10, f"{b['applicable']} of the 6 bugs are the kind it looks for:", 12, INK2)
    )
    p.append(text(rx, TOP + 6, "a value that can be None", 12, INK2))
    tiles = [
        (f"{b['flagged']} / {b['applicable']}", "bugs flagged in the right function"),
        (f"{b['proved']} / {b['applicable']}", "proved by a test the model wrote"),
        (f"{b['false_alarms']}", "false alarms"),
    ]
    for i, (big, small) in enumerate(tiles):
        ty = TOP + 20 + i * 92
        p.append(f'<rect x="{rx}" y="{ty}" width="270" height="84" rx="6" fill="{TILE}"/>')
        p.append(text(rx + 18, ty + 46, big, 32, weight="600"))
        p.append(text(rx + 18, ty + 70, small, 13, INK2))
    note = (
        f"At a 40% budget: graph context {low['C2']['fixed']}, graph context + tracer "
        f"{low['C2T']['fixed']} fixed in the buggy function. Test bugs and rules written by us. "
        "ARISE runs on the test VM; its bars are added from that run."
    )
    p.append(text(40, H - 28, note, 12, INK2))
    p.append("</svg>")
    return "\n".join(p) + "\n"


def main() -> None:
    rows = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    hunt = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    hunt = hunt["rows"] if isinstance(hunt, dict) else hunt  # summary file or run_hunt output
    out = Path(sys.argv[3])
    c, low, b = counts(rows, BUDGET), counts(rows, "frac:0.4"), mode_b(hunt)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(c, b, low), encoding="utf-8")
    md = [
        "With the failing test given (60% budget; 40% in brackets), out of 6:",
        "",
        "| Method | " + " | ".join(label for _, label, _ in STEPS) + " |",
        "|---|---|---|---|",
    ]
    for ctx, l1, l2 in METHODS:
        if c[ctx] is None:
            md.append(f"| {l1} {l2} | " + " | ".join("not run" for _ in STEPS) + " |")
            continue
        cells = [f"{c[ctx][k]} ({low[ctx][k]})" for k, *_ in STEPS]
        md.append(f"| {l1} {l2} | " + " | ".join(cells) + " |")
    md += [
        "",
        f"Without a failing test (Mode B): {b['applicable']} applicable bugs; flagged "
        f"{b['flagged']}, proved {b['proved']}, false alarms {b['false_alarms']}.",
    ]
    out.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

"""Results chart for the slides: end-to-end runs on the six fixtures, per context and budget.

    python testing/runners/make_e2e_chart.py testing/results/e2e/i2_i3/summary_merged.json \
        docs/results/fig_e2e_fixtures.svg

Plain SVG, no plotting library. Two bars per context: the failing test passes, and it passes
with the root-cause function changed (a crash-site-only patch counts in the first, not the
second). Palette: slots 1-2 of the dataviz reference palette, validated (orange is below 3:1 on
white, so every bar carries its value).
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

CONTEXTS = [("C0p", "File search (C0′)"), ("C2", "Graph pack (C2)"), ("C2T", "Traced pack (C2T)")]
SERIES = [
    ("resolved", "Test passes", "#f47230"),
    ("fixed", "Test passes and the root-cause function is changed", "#257de0"),
]
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
W, H = 1000, 560
TOP, BOTTOM = 180, 470
N = 6


def tallies(rows: list[dict]) -> dict:
    out: dict = defaultdict(lambda: {"resolved": 0, "fixed": 0, "n": 0})
    for r in rows:
        t = out[(r["context"], str(r["budget"]).removeprefix("frac:"))]
        t["n"] += 1
        t["resolved"] += bool(r["resolved"])
        t["fixed"] += bool(r["resolved"] and r["root_cause_touched"])
    return out


def bar(x: float, y: float, w: float, h: float, color: str) -> str:
    """Column with a 4px rounded top, square at the baseline."""
    if h <= 0:
        return f'<rect x="{x}" y="{BOTTOM - 1}" width="{w}" height="1" fill="{color}"/>'
    r = min(4, h)
    return (
        f'<path d="M{x},{BOTTOM} V{y + r} Q{x},{y} {x + r},{y} H{x + w - r} '
        f'Q{x + w},{y} {x + w},{y + r} V{BOTTOM} Z" fill="{color}"/>'
    )


def render(t: dict) -> str:
    budgets = sorted({b for _, b in t})
    scale = (BOTTOM - TOP) / N
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        'font-family="Segoe UI, Helvetica, Arial, sans-serif">',
        f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
        f'<text x="40" y="44" font-size="22" font-weight="600" fill="{INK}">'
        "Fixing planted bugs: 6 small test repositories</text>",
        f'<text x="40" y="70" font-size="14" fill="{INK2}">gemma4:e4b with a qwen2.5:1.5b '
        "diagnosis handed up; one run per setting; bugs fixed out of 6</text>",
    ]
    lx = 40
    for _, label, color in SERIES:
        parts.append(f'<rect x="{lx}" y="96" width="14" height="14" rx="3" fill="{color}"/>')
        parts.append(f'<text x="{lx + 22}" y="108" font-size="14" fill="{INK}">{label}</text>')
        lx += 40 + len(label) * 7.4
    panel_w = (W - 80) / len(budgets)
    for p, b in enumerate(budgets):
        x0 = 40 + p * panel_w
        pct = f"{float(b) * 100:.0f}%"
        parts.append(
            f'<text x="{x0 + panel_w / 2}" y="{TOP - 36}" font-size="15" font-weight="600" '
            f'fill="{INK}" text-anchor="middle">Context budget {pct} of the repository</text>'
        )
        for v in range(0, N + 1, 2):
            y = BOTTOM - v * scale
            parts.append(
                f'<line x1="{x0 + 30}" x2="{x0 + panel_w - 20}" y1="{y}" y2="{y}" '
                f'stroke="{GRID if v else INK2}" stroke-width="1"/>'
            )
            if p == 0:
                parts.append(
                    f'<text x="{x0 + 22}" y="{y + 4}" font-size="12" fill="{INK2}" '
                    f'text-anchor="end">{v}</text>'
                )
        group_w = (panel_w - 60) / len(CONTEXTS)
        bw = 24
        for g, (ctx, label) in enumerate(CONTEXTS):
            cell = t.get((ctx, b), {"resolved": 0, "fixed": 0, "n": 0})
            cx = x0 + 35 + g * group_w + group_w / 2
            for s, (key, _, color) in enumerate(SERIES):
                bx = cx - bw - 1 + s * (bw + 2)  # 2px surface gap between the pair
                h = cell[key] * scale
                parts.append(bar(bx, BOTTOM - h, bw, h, color))
                parts.append(
                    f'<text x="{bx + bw / 2}" y="{BOTTOM - h - 6}" font-size="13" '
                    f'fill="{INK}" text-anchor="middle">{cell[key]}</text>'
                )
            parts.append(
                f'<text x="{cx}" y="{BOTTOM + 22}" font-size="13" fill="{INK}" '
                f'text-anchor="middle">{label}</text>'
            )
    parts.append(
        f'<text x="40" y="{H - 30}" font-size="12" fill="{INK2}">Fixtures written by us; tracer '
        "and pack rules were developed on them. Placeholder until the SWE-bench Lite comparison "
        "against ARISE runs.</text>"
    )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def main() -> None:
    rows = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    t = tallies(rows)
    out = Path(sys.argv[2])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(t), encoding="utf-8")
    md = ["| Context | Budget | Test passes | Passes and root cause changed |", "|---|---|---|---|"]
    for ctx, label in CONTEXTS:
        for b in sorted({b for _, b in t}):
            c = t[(ctx, b)]
            md.append(
                f"| {label} | {float(b):.0%} | {c['resolved']}/{c['n']} | {c['fixed']}/{c['n']} |"
            )
    out.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()

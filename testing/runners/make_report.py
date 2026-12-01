"""Turn a ladder results directory into a markdown table and a bar chart for the slides.

    uv run python testing/runners/make_report.py testing/results/ladder/<run-id>

Writes report.md and, if matplotlib is installed, ladder.png into the same directory.
"""

import json
import sys
from pathlib import Path

COLUMNS = [
    ("fixture", "Fixture"),
    ("run", "Run"),
    ("recall", "Recall"),
    ("precision", "Precision"),
    ("root_cause_bucket", "Root cause"),
    ("tokens_used", "Tokens"),
    ("budget", "Budget"),
    ("missed", "Missed"),
]


def load_rows(results: Path) -> list[dict]:
    rows = [json.loads(p.read_text()) for p in sorted(results.glob("*__*.json"))]
    return sorted(rows, key=lambda r: (r["fixture"], r["run"]))


def markdown(rows: list[dict]) -> str:
    head = "| " + " | ".join(h for _, h in COLUMNS) + " |"
    sep = "|" + "|".join("---" for _ in COLUMNS) + "|"
    body = []
    for r in rows:
        cells = []
        for key, _ in COLUMNS:
            v = r.get(key)
            if key == "root_cause_bucket":
                v = v or "missing"
            elif key == "missed":
                v = ", ".join(n.rsplit(".", 1)[-1] for n in v) or "—"
            cells.append(str(v))
        body.append("| " + " | ".join(cells) + " |")
    return "\n".join([head, sep, *body]) + "\n"


def chart(rows: list[dict], path: Path) -> bool:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    fixtures = sorted({r["fixture"] for r in rows})
    runs = sorted({r["run"] for r in rows})
    fig, axes = plt.subplots(1, len(fixtures), figsize=(4.5 * len(fixtures), 3.2), squeeze=False)
    width = 0.38
    for ax, fx in zip(axes[0], fixtures, strict=True):
        sub = {r["run"]: r for r in rows if r["fixture"] == fx}
        xs = range(len(runs))
        rec = [sub[r]["recall"] if r in sub else 0 for r in runs]
        pre = [sub[r]["precision"] if r in sub else 0 for r in runs]
        ax.bar([x - width / 2 for x in xs], rec, width, label="Recall", color="#2a6f97")
        ax.bar([x + width / 2 for x in xs], pre, width, label="Precision", color="#a9c5d9")
        ax.set_xticks(list(xs), runs)
        ax.set_ylim(0, 1.05)
        ax.set_title(fx, fontsize=10)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0][0].legend(frameon=False, fontsize=8, loc="lower right")
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    return True


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 1
    results = Path(argv[0])
    rows = load_rows(results)
    md = markdown(rows)
    (results / "report.md").write_text(md)
    print(md)
    if chart(rows, results / "ladder.png"):
        print(f"chart: {results / 'ladder.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

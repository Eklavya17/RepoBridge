"""Summarize an end-to-end run (``run_end_to_end.py`` ``summary.json``) per context and budget,
split by how far the root cause is from the crash site.

    python testing/runners/summarize_e2e.py testing/results/e2e/i2_i3/summary.json

Distance: the fewest calls between crash site and root cause, following calls in either
direction (``apply_rate`` -> ``total_price`` -> ``resolve_rate`` -> ``lookup_rate`` is 3).
When the crash site is the test, its first in-repo callee is used.
"""

import json
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

from repobridge.evaluation import load_fixture

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "testing" / "fixtures"


def distance(fixture: str) -> int:
    fx = load_fixture(FIXTURES / fixture)
    gt = tomllib.loads((FIXTURES / fixture / "ground_truth.toml").read_text(encoding="utf-8"))
    g = fx.graph
    start = g.entity(gt["task"]["crash_site"]).entity_id
    goal = g.entity(gt["root_cause"]["entity"]).entity_id
    seen, frontier, d = {start}, [start], 0
    while frontier:
        if goal in frontier:
            return d
        nxt = []
        for e in frontier:
            for n in [*g.callers(e), *g.callees(e)]:
                if n.entity_id not in seen:
                    seen.add(n.entity_id)
                    nxt.append(n.entity_id)
        frontier, d = nxt, d + 1
    return -1


METRICS = [
    ("resolved", "resolved"),
    ("root cause in pack", "root_cause_in_pack"),
    ("named root cause", "root_cause_named"),
    ("changed root cause", "root_cause_touched"),
    ("resolved and changed root cause", "fixed"),
]


def main() -> None:
    rows = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    dist = {f: distance(f) for f in sorted({r["fixture"] for r in rows})}
    print("distance (calls):", dist)
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        r = {**r, "fixed": r["resolved"] and r["root_cause_touched"]}
        far = "3+" if dist[r["fixture"]] >= 3 else "0-2"
        groups[(r["context"], r["budget"], "all")].append(r)
        groups[(r["context"], r["budget"], far)].append(r)
    contexts = sorted({k[0] for k in groups}, key=["C0p", "C2", "C2T"].index)
    for budget in sorted({k[1] for k in groups}):
        for split in ("all", "0-2", "3+"):
            print(f"\n## budget {budget}, fixtures: {split}")
            print("| | " + " | ".join(contexts) + " |")
            print("|---" * (len(contexts) + 1) + "|")
            for label, key in METRICS:
                cells = []
                for c in contexts:
                    g = groups.get((c, budget, split), [])
                    cells.append(f"{sum(bool(x[key]) for x in g)}/{len(g)}")
                print(f"| {label} | " + " | ".join(cells) + " |")
            for label, key in [
                ("prompt tokens", "prompt_tokens"),
                ("model seconds", "model_seconds"),
            ]:
                cells = [
                    str(round(sum(x[key] for x in groups.get((c, budget, split), []))))
                    for c in contexts
                ]
                print(f"| {label} (sum) | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()

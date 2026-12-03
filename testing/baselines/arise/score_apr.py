"""Score repair runs: resolved (SWE-bench harness) and whether the patch changed a gold function.

    python testing/baselines/arise/score_apr.py --gold <instances dir>/gold.json \
        S1=out/S1-apr/preds.json:S1.<run_id>.json S2=out/S2-apr/preds.json:S2.<run_id>.json

``preds.json`` comes from ``sweagent.run.merge_predictions``; the second file is the report
``swebench.harness.run_evaluation`` writes (it holds ``resolved_ids``). "Root changed" means a
line the model's patch touches lies inside a function the gold patch changes. A task missing from
``preds.json`` or with an empty patch counts as unresolved.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from repobridge.evaluation.end_to_end import changed_lines

sys.path.insert(0, str(Path(__file__).resolve().parent))
from score_fl import mcnemar  # noqa: E402


def touches_gold(patch: str, gold: dict) -> bool:
    for path, lines in changed_lines(patch or "").items():
        for g in gold["functions"]:
            start, end = g["lines"]
            if g["path"] == path and any(start <= n <= end for n in lines):
                return True
    return False


def score(preds: dict, resolved: set[str], gold: dict[str, dict]) -> dict[str, dict]:
    out = {}
    for t, g in gold.items():
        patch = (preds.get(t) or {}).get("model_patch") or ""
        out[t] = {
            "patched": bool(patch.strip()),
            "resolved": t in resolved,
            "root_changed": touches_gold(patch, g),
        }
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--gold", required=True)
    ap.add_argument("runs", nargs="+", help="NAME=preds.json:harness_report.json")
    ap.add_argument("--out")
    ap.add_argument("--only", default=".*", help="score only task IDs matching this regex")
    args = ap.parse_args()
    gold = json.loads(Path(args.gold).read_text(encoding="utf-8"))
    tasks = sorted(t for t in gold if re.fullmatch(f"(?:{args.only})", t))
    gold = {t: gold[t] for t in tasks}
    systems = {}
    for spec in args.runs:
        name, _, files = spec.partition("=")
        preds_path, _, report_path = files.rpartition(":")
        preds = json.loads(Path(preds_path).read_text(encoding="utf-8"))
        report = json.loads(Path(report_path).read_text(encoding="utf-8"))
        systems[name] = score(preds, set(report.get("resolved_ids", [])), gold)

    print(f"{len(tasks)} tasks\n")
    print("| System | Patched | Resolved | Changed a gold function | Resolved and changed it |")
    print("|---|---|---|---|---|")
    for name, rows in systems.items():
        r = list(rows.values())
        both = sum(x["resolved"] and x["root_changed"] for x in r)
        print(
            f"| {name} | {sum(x['patched'] for x in r)}/{len(r)} | "
            f"{sum(x['resolved'] for x in r)}/{len(r)} | "
            f"{sum(x['root_changed'] for x in r)}/{len(r)} | {both}/{len(r)} |"
        )
    names, pairs = list(systems), {}
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            pairs[f"{a} vs {b}"] = mcnemar(
                [systems[a][t]["resolved"] for t in tasks],
                [systems[b][t]["resolved"] for t in tasks],
            )
            res = pairs[f"{a} vs {b}"]
            print(
                f"- {a} vs {b}, resolved: only {a} {res['only_first']}, only {b} "
                f"{res['only_second']} (exact McNemar p={res['p']})"
            )
    if args.out:
        Path(args.out).write_text(
            json.dumps({"systems": systems, "pairs": pairs}, indent=1) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()

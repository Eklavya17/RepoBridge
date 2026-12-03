"""Score fault-localization runs (SWE-agent trajectories) with the RepoBridge rule.

    python testing/baselines/arise/score_fl.py --gold <instances dir>/gold.json \
        S1=out/S1-gemma S2=out/S2-gemma [--out scores.json]

Gold functions are the functions the gold patch changes (``patched_entities``), not ARISE's
hunk-header rule, which can name the function before the edit. A prediction
``file: a/b.py, function: m`` hits a gold function if the paths are equal and ``m`` is its name
or the end of its qualified name (``C.m``).

Per system: hit@1, hit@5 (any gold function among the first k predictions), file hit@1, tasks
with no trajectory (errors, scored as misses), tasks with no LOCATIONS answer, ARISE tool calls,
model calls and tokens. Each pair of systems also gets the exact McNemar test on hit@1 and hit@5.
"""

import argparse
import json
import math
import re
from pathlib import Path

BLOCK = re.compile(r"LOCATIONS\s*\n(.*?)\nEND_LOCATIONS", re.S | re.I)
LINE = re.compile(
    r"file\s*:\s*(.+?)\s*,\s*function\s*:\s*(.+?)\s*(?:,\s*line\s*:\s*(\d+))?\s*$", re.I
)


def parse_locations(text: str) -> list[tuple[str, str]]:
    m = BLOCK.search(text)
    if not m:
        return []
    out: list[tuple[str, str]] = []
    for raw in m.group(1).splitlines():
        lm = LINE.search(raw.strip().strip("\"'"))
        if lm:
            pair = (lm.group(1).strip(), lm.group(2).strip())
            if pair not in out:
                out.append(pair)
    return out


def read_traj(path: Path) -> dict:
    t = json.loads(path.read_text(encoding="utf-8"))
    preds: list[tuple[str, str]] = []
    for entry in reversed(t.get("history", [])):
        content = entry.get("content") or ""
        if isinstance(content, list):  # message parts
            content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
        if entry.get("role") == "assistant" and "LOCATIONS" in content.upper():
            preds = parse_locations(content)
            if preds:
                break
    actions = [s.get("action") or "" for s in t.get("trajectory", [])]
    stats = t.get("info", {}).get("model_stats", {})
    return {
        "predictions": preds,
        "exit_status": t.get("info", {}).get("exit_status"),
        "arise_calls": sum("arise_" in a for a in actions),
        "model_calls": stats.get("api_calls", 0),
        "tokens": stats.get("tokens_sent", 0) + stats.get("tokens_received", 0),
    }


def _path(p: str) -> str:
    p = p.strip().replace("\\", "/")
    for prefix in ("/testbed/", "testbed/", "./", "/"):
        p = p.removeprefix(prefix)
    return p


def hits(pred: tuple[str, str], gold: dict) -> bool:
    file, fn = _path(pred[0]), pred[1].strip().removesuffix("()")
    fn = fn.replace("::", ".")
    for g in gold["functions"]:
        if g["path"] == file and (fn == g["short"] or g["name"].endswith("." + fn)):
            return True
    return False


def score_task(run: dict | None, gold: dict) -> dict:
    if run is None:
        return {"error": True, "answered": False, "hit1": False, "hit5": False, "file1": False}
    preds = run["predictions"]
    return {
        "error": False,
        "answered": bool(preds),
        "hit1": any(hits(p, gold) for p in preds[:1]),
        "hit5": any(hits(p, gold) for p in preds[:5]),
        "file1": bool(preds) and _path(preds[0][0]) in gold["files"],
        **{k: run[k] for k in ("arise_calls", "model_calls", "tokens", "exit_status")},
    }


def mcnemar(a: list[bool], b: list[bool]) -> dict:
    """Exact two-sided McNemar test: tasks only A got vs. tasks only B got."""
    only_a = sum(x and not y for x, y in zip(a, b, strict=True))
    only_b = sum(y and not x for x, y in zip(a, b, strict=True))
    n, k = only_a + only_b, min(only_a, only_b)
    p = 1.0 if n == 0 else min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2**n)
    return {"only_first": only_a, "only_second": only_b, "p": round(p, 4)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--gold", required=True)
    ap.add_argument("runs", nargs="+", help="NAME=directory with .traj files")
    ap.add_argument("--out")
    ap.add_argument("--only", default=".*", help="score only task IDs matching this regex")
    args = ap.parse_args()

    gold = json.loads(Path(args.gold).read_text(encoding="utf-8"))
    tasks = sorted(t for t in gold if re.fullmatch(f"(?:{args.only})", t))
    gold = {t: gold[t] for t in tasks}
    systems: dict[str, dict[str, dict]] = {}
    for spec in args.runs:
        name, _, folder = spec.partition("=")
        trajs = {p.stem: read_traj(p) for p in Path(folder).rglob("*.traj")}
        systems[name] = {t: score_task(trajs.get(t), gold[t]) for t in tasks}

    print(f"{len(tasks)} tasks\n")
    print(
        "| System | Hit@1 | Hit@5 | File@1 | Errors | No answer | ARISE calls (mean) | Model calls (mean) | Tokens (mean) |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    for name, rows in systems.items():
        r = list(rows.values())
        ran = [x for x in r if not x["error"]] or [{}]

        def mean(k, ran=ran):
            return round(sum(x.get(k, 0) for x in ran) / len(ran), 1)

        print(
            f"| {name} | {sum(x['hit1'] for x in r)}/{len(r)} | {sum(x['hit5'] for x in r)}/{len(r)} "
            f"| {sum(x['file1'] for x in r)}/{len(r)} | {sum(x['error'] for x in r)} "
            f"| {sum(not x['answered'] and not x['error'] for x in r)} | {mean('arise_calls')} "
            f"| {mean('model_calls')} | {mean('tokens')} |"
        )
    names = list(systems)
    pairs = {}
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            pairs[f"{a} vs {b}"] = {
                k: mcnemar([systems[a][t][k] for t in tasks], [systems[b][t][k] for t in tasks])
                for k in ("hit1", "hit5")
            }
    if pairs:
        print("\nPaired (exact McNemar): tasks only the first / only the second system got")
        for pair, res in pairs.items():
            print(
                f"- {pair}: hit@1 {res['hit1']['only_first']}/{res['hit1']['only_second']} "
                f"(p={res['hit1']['p']}), hit@5 {res['hit5']['only_first']}/"
                f"{res['hit5']['only_second']} (p={res['hit5']['p']})"
            )
    if args.out:
        Path(args.out).write_text(
            json.dumps({"systems": systems, "pairs": pairs}, indent=1) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()

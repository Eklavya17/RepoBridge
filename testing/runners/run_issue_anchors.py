"""Localization from issue text alone on a SWE-bench task list (docs/evaluation.md §6.8).

For each task: check out the base commit, index it, take anchors from the issue text, and build
the issue-only packs. No model is called. Reports whether the gold-patch functions and files
are among the anchors and inside each pack.

    python testing/runners/run_issue_anchors.py \
        --tasks testing/benchmarks/debugging/swe-bench-lite-pilot.toml \
        --data testing/benchmarks/debugging/data/princeton-nlp__SWE-bench_Lite.jsonl \
        --repos testing/benchmarks/debugging/data/repos --out testing/results/issue_anchors

Repos are clones named after the repository (``repos/django``); the base commit is checked out
in place with ``git checkout -f``, so do not keep work in them.
"""

import argparse
import json
import re
import subprocess
import time
import tomllib
from pathlib import Path

from repobridge.context.issue import is_test_path, issue_anchors
from repobridge.context.prompt import issue_files_context, issue_graph_context
from repobridge.context.tokens import count_tokens
from repobridge.core.schemas import EntityKind
from repobridge.evaluation.builders import bm25_rank
from repobridge.evaluation.end_to_end import changed_lines, patched_entities
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import discover_modules, index_repository


def checkout(repo: Path, commit: str) -> None:
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-f", commit], check=True)


def bm25_files(repo: Path, issue: str, gold_files: list[str]) -> dict:
    """Rank of the first gold file, and whether any gold file fits the budget at all. The rank
    does not depend on the budget; a whole-file pack cannot hold a file larger than it."""
    files, _ = discover_modules(repo)
    docs = {
        rel.as_posix(): (repo / rel).read_text(encoding="utf-8", errors="replace")
        for rel, _ in files
        if not is_test_path(rel.as_posix())
    }
    ranked = bm25_rank(issue, docs)
    return {
        "gold_rank": min((ranked.index(f) + 1 for f in gold_files if f in docs), default=None),
        "gold_tokens": [count_tokens(docs[f]) for f in gold_files if f in docs],
        "n_files": len(docs),
    }


def bm25_functions(graph: Graph, issue: str, gold_fns: set[str], budget: int) -> dict:
    """Function-level BM25, packed as full source until the budget is used: the same
    granularity as the graph pack, without the graph."""
    lines: dict[str, list[str]] = {}
    docs: dict[str, str] = {}
    for e in graph.store.entities(graph.snapshot):
        if e.kind not in (EntityKind.FUNCTION, EntityKind.METHOD) or is_test_path(e.path):
            continue
        if e.path not in lines:
            text = (graph.root / e.path).read_text(encoding="utf-8", errors="replace")
            lines[e.path] = text.splitlines()
        body = lines[e.path][e.span.start_line - 1 : e.span.end_line]
        docs[e.qualified_name] = "\n".join([e.qualified_name, *body])
    ranked = bm25_rank(issue, docs)
    chosen, used = [], 0
    for name in ranked:
        cost = count_tokens(docs[name])
        if used + cost > budget:
            continue
        chosen.append(name)
        used += cost
    return {
        "gold_rank": min((ranked.index(g) + 1 for g in gold_fns if g in docs), default=None),
        "gold_in_pack": any(g in chosen for g in gold_fns),
        "items": len(chosen),
        "tokens": used,
    }


def run_task(row: dict, repo: Path, budget: int) -> dict:
    t0 = time.perf_counter()
    checkout(repo, row["base_commit"])
    t1 = time.perf_counter()
    store = GraphStore()
    store.save(index_repository(repo, row["base_commit"]))
    graph = Graph(store)
    t2 = time.perf_counter()

    issue = row["problem_statement"]
    gold_files = sorted(changed_lines(row["patch"]))
    gold_fns = set(patched_entities(graph, row["patch"]))
    found = issue_anchors(graph, issue)
    anchors = [a.entity.qualified_name for a in found.anchors]
    t3 = time.perf_counter()
    gpack = issue_graph_context(graph, issue, budget=budget)
    t4 = time.perf_counter()
    c0 = issue_files_context(repo, issue, budget=budget)
    c0n = issue_files_context(repo, issue, budget=budget, named_first=found.files)

    full = set(re.findall(r"^### (\S+)  \(.*; full\)$", gpack.text, re.MULTILINE))
    bm25_file = bm25_files(repo, issue, gold_files)
    bm25_fn = bm25_functions(graph, issue, gold_fns, budget)

    def first_rank(names):
        ranks = [i + 1 for i, n in enumerate(names) if n in gold_fns]
        return ranks[0] if ranks else None

    lower = issue.lower()
    result = {
        "instance_id": row["instance_id"],
        "gold_files": gold_files,
        "gold_functions": sorted(gold_fns),
        "gold_function_named_in_issue": any(
            g.rsplit(".", 1)[-1].lower() in lower for g in gold_fns
        ),
        "anchors": [
            {
                "name": a.entity.qualified_name,
                "source": a.source,
                "evidence": a.evidence[:80],
                "hits": a.hits,
            }
            for a in found.anchors
        ],
        "anchor_files": found.files,
        "ambiguous": len(found.ambiguous),
        "gold_fn_anchor_rank": first_rank(anchors),
        "gold_file_in_anchor_files": any(f in found.files for f in gold_files),
        "graph_pack": {
            "items": len(gpack.items),
            "tokens": gpack.tokens,
            "gold_fn_rank": first_rank(list(gpack.items)),
            "gold_file": any(f in {graph.entity(n).path for n in gpack.items} for f in gold_files)
            if gpack.items
            else False,
        },
        "gold_fn_full_source": bool(full & gold_fns),
        "bm25_files": bm25_file,
        "bm25_functions": bm25_fn,
        "c0": {"files": list(c0.items), "gold_file": any(f in c0.items for f in gold_files)},
        "c0_named": {
            "files": list(c0n.items),
            "gold_file": any(f in c0n.items for f in gold_files),
        },
        "seconds": {
            "checkout": round(t1 - t0, 1),
            "index": round(t2 - t1, 1),
            "anchors": round(t3 - t2, 1),
            "graph_pack": round(t4 - t3, 1),
        },
        "graph_entities": len(store.entities(graph.snapshot)),
    }
    store.close()
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--repos", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--budget", type=int, default=6000)
    ap.add_argument(
        "--resume",
        action="store_true",
        help="keep the rows already in results.json (only if made by the same code and budget)",
    )
    args = ap.parse_args()

    wanted = [t["instance_id"] for t in tomllib.loads(Path(args.tasks).read_text())["task"]]
    rows = {}
    for line in Path(args.data).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        rows[r["instance_id"]] = r
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    saved = out / "results.json"
    results = json.loads(saved.read_text(encoding="utf-8")) if args.resume else []
    done = {r["instance_id"] for r in results}
    for iid in wanted:
        if iid in done:
            continue
        row = rows[iid]
        repo = Path(args.repos) / row["repo"].split("/")[1]
        res = run_task(row, repo, args.budget)
        results.append(res)
        print(
            iid,
            "anchor_rank",
            res["gold_fn_anchor_rank"],
            "pack_rank",
            res["graph_pack"]["gold_fn_rank"],
            "c0",
            res["c0"]["gold_file"],
            "c0_named",
            res["c0_named"]["gold_file"],
            res["seconds"],
            flush=True,
        )
        saved.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

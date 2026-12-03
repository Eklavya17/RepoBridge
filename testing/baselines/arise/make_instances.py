"""Build the SWE-agent instance file for the ARISE comparison, with RepoBridge's context attached.

For each task: check out the base commit, index it, and build RepoBridge's issue-only graph pack
(the issue text is the only input; no test, no gold patch). The pack goes into the instance's
``extra_fields.repobridge_context``. Every system reads the same file, so the tasks, issue text
and Docker images are identical. Only the ``*_repobridge`` prompt overlays (``make_overlays.py``)
show the pack to the model.

    python testing/baselines/arise/make_instances.py \
        --tasks testing/benchmarks/debugging/swe-bench-lite-pilot.toml \
        --data testing/benchmarks/debugging/data/princeton-nlp__SWE-bench_Lite.jsonl \
        --repos testing/benchmarks/debugging/data/repos \
        --out testing/results/arise_compare/instances

Writes ``instances.jsonl`` (for ``--instances.type file``) and ``gold.json`` (gold files and
functions from the gold patch, used only by ``score_fl.py``; never shown to a model).
``--only REGEX`` builds just the matching task IDs. Tasks already in ``instances.jsonl`` are kept
and skipped, and both files are rewritten after every task, so an interrupted build resumes.
Repos are clones named after the repository (``repos/django``); the base commit is checked out in
place with ``git checkout -f``, so do not keep work in them.
"""

import argparse
import json
import re
import subprocess
import tomllib
from pathlib import Path

from repobridge.context.prompt import issue_graph_context
from repobridge.evaluation.end_to_end import changed_lines, patched_entities
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository

EMPTY = "(RepoBridge found no function in the repository that matches names in the issue.)"


def image_name(instance_id: str) -> str:
    """The SWE-bench evaluation image, named as SWE-agent names it (``from_swe_bench``)."""
    return (
        f"docker.io/swebench/sweb.eval.x86_64.{instance_id.replace('__', '_1776_')}:latest".lower()
    )


def build_one(row: dict, repo: Path, budget: int) -> tuple[dict, dict]:
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-f", row["base_commit"]], check=True)
    store = GraphStore()
    store.save(index_repository(repo, row["base_commit"]))
    graph = Graph(store)
    pack = issue_graph_context(graph, row["problem_statement"], budget=budget)
    gold_fns = patched_entities(graph, row["patch"])
    gold = {
        "files": sorted(changed_lines(row["patch"])),
        "functions": [
            {
                "name": n,
                "path": e.path,
                "short": n.rsplit(".", 1)[-1],
                "lines": [e.span.start_line, e.span.end_line],
            }
            for n in gold_fns
            if (e := graph.entity(n))
        ],
        "pack_items": list(pack.items),
        "pack_tokens": pack.tokens,
        "gold_in_pack": any(n in pack.items for n in gold_fns),
    }
    store.close()
    instance = {
        "instance_id": row["instance_id"],
        "image_name": image_name(row["instance_id"]),
        "problem_statement": row["problem_statement"],
        "repo_name": "testbed",
        "base_commit": row["base_commit"],
        "extra_fields": {"repobridge_context": pack.text.strip() or EMPTY},
    }
    return instance, gold


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--repos", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument(
        "--budget", type=int, default=3000, help="pack tokens; ARISE prompt + pack must fit"
    )
    ap.add_argument("--only", default="", help="regex; build only matching task IDs")
    args = ap.parse_args()

    wanted = [t["instance_id"] for t in tomllib.loads(Path(args.tasks).read_text())["task"]]
    if args.only:
        wanted = [i for i in wanted if re.fullmatch(args.only, i)]
    rows = {}
    for line in Path(args.data).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        rows[r["instance_id"]] = r
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    inst_path, gold_path = out / "instances.jsonl", out / "gold.json"
    instances, golds = {}, {}
    if inst_path.exists() and gold_path.exists():
        for line in inst_path.read_text(encoding="utf-8").splitlines():
            i = json.loads(line)
            instances[i["instance_id"]] = i
        golds = json.loads(gold_path.read_text(encoding="utf-8"))
    for iid in wanted:
        if iid in instances and iid in golds:
            print(iid, "already built")
            continue
        row = rows[iid]
        repo = Path(args.repos) / row["repo"].split("/")[1]
        inst, gold = build_one(row, repo, args.budget)
        instances[iid], golds[iid] = inst, gold
        print(
            iid,
            "pack items",
            len(gold["pack_items"]),
            "gold in pack",
            gold["gold_in_pack"],
            flush=True,
        )
        inst_path.write_text(
            "".join(json.dumps(i) + "\n" for i in instances.values()), encoding="utf-8"
        )
        gold_path.write_text(json.dumps(golds, indent=1) + "\n", encoding="utf-8")
    hit = sum(golds[i]["gold_in_pack"] for i in wanted)
    print(f"{len(wanted)} selected tasks built; gold function in the RepoBridge pack: {hit}")


if __name__ == "__main__":
    main()

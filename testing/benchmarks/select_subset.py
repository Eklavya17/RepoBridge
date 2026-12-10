"""Pick a small, reproducible subset of a SWE-bench-style benchmark and write it as a pinned task
list (docs/evaluation.md §6.2-6.3).

    # 1. download the task metadata once (needs network; ~300 rows for Lite)
    uv run python testing/benchmarks/select_subset.py fetch --dataset princeton-nlp/SWE-bench_Lite

    # 2. select from the local copy (no network) and write the task list
    uv run python testing/benchmarks/select_subset.py select --name swe-bench-lite-pilot \\
        --data testing/benchmarks/debugging/data/princeton-nlp__SWE-bench_Lite.jsonl \\
        --envs 3 --n 20 --seed 527

Selection rule (fixed, so another machine reproduces it, and the same for every system):

1. Group tasks by environment: ``(repo, version)``. The SWE-bench harness builds one environment
   image per group, which is most of the disk cost; task images on top are thin.
2. Take the ``--envs`` largest groups, at most one per repository (more repos, fewer images).
   Ties are broken by name.
3. Draw ``--n`` tasks at random (``--seed``) from those groups, spread as evenly as the groups
   allow.

Nothing is chosen by hand or by how well RepoBridge does. Each task is tagged with facts from
the metadata (traceback in the issue, files and functions the gold patch changes, number of
FAIL_TO_PASS tests) so results can be split by them later. The crash-to-fix graph distance
(docs/evaluation.md §6.5) needs the repository checked out and is added by a later step.

Held-out sets: ``--exclude <task list.toml> ...`` drops every task already in those lists. The
environment groups are still chosen from all rows, so a held-out set uses the same repositories
and images as the list it is held out from:

    uv run python testing/benchmarks/select_subset.py select --name swe-bench-lite-heldout \\
        --data testing/benchmarks/debugging/data/princeton-nlp__SWE-bench_Lite.jsonl \\
        --envs 3 --n 10 --seed 528 --exclude testing/benchmarks/debugging/swe-bench-lite-pilot.toml

Moving to a bigger machine: copy the task list file and run the same tasks there. To grow the
subset, rerun ``select`` with a larger ``--envs`` or ``--n`` on the same data file. The task
list file, not the seed, is the record of what was run.
"""

import argparse
import hashlib
import json
import random
import re
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "debugging" / "data"
ROWS_API = "https://datasets-server.huggingface.co/rows"
INFO_API = "https://huggingface.co/api/datasets/"
PAGE = 100

_TRACEBACK = re.compile(r"Traceback \(most recent call last\)")
_DIFF_FILE = re.compile(r"^diff --git a/(\S+) b/", re.M)
# Hunk headers name the enclosing def/class: "@@ -10,7 +10,7 @@ def lookup_rate(settings):"
_HUNK_SCOPE = re.compile(r"^@@ [^@]+ @@ ?(?:async )?(?:def|class) (\w+)", re.M)


# ------------------------------------------------------------------------------------ fetch


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"user-agent": "repobridge-benchmark-select"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read())


def fetch(dataset: str, split: str, config: str, out_dir: Path) -> Path:
    """Download every row of ``dataset`` (one split) to a local JSONL file, plus a .meta.json
    with the dataset revision and the file's sha256."""
    rows, offset, total = [], 0, None
    while total is None or offset < total:
        query = urllib.parse.urlencode(
            {"dataset": dataset, "config": config, "split": split, "offset": offset, "length": PAGE}
        )
        page = _get_json(f"{ROWS_API}?{query}")
        total = page["num_rows_total"]
        rows += [r["row"] for r in page["rows"]]
        offset += PAGE
        print(f"  {len(rows)}/{total} rows", file=sys.stderr)
    revision = _get_json(INFO_API + dataset).get("sha", "unknown")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{dataset.replace('/', '__')}.jsonl"
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    meta = {
        "dataset": dataset,
        "split": split,
        "config": config,
        "revision": revision,
        "rows": len(rows),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "fetched_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    path.with_suffix(".meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    return path


# ----------------------------------------------------------------------------------- select


def load_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def env_key(row: dict) -> tuple[str, str]:
    return row["repo"], str(row.get("version") or "")


def _test_list(value) -> list[str]:
    return json.loads(value) if isinstance(value, str) else list(value or [])


def tags(row: dict) -> dict:
    patch = row.get("patch", "")
    return {
        "traceback_in_issue": bool(_TRACEBACK.search(row.get("problem_statement", ""))),
        "gold_files": sorted(set(_DIFF_FILE.findall(patch))),
        "gold_scopes": sorted(set(_HUNK_SCOPE.findall(patch))),
        "fail_to_pass": len(_test_list(row.get("FAIL_TO_PASS"))),
    }


def choose_envs(rows: list[dict], envs: int) -> list[tuple[str, str]]:
    """The ``envs`` largest (repo, version) groups, at most one per repository."""
    sizes: dict[tuple[str, str], int] = defaultdict(int)
    for r in rows:
        sizes[env_key(r)] += 1
    chosen, repos = [], set()
    for key in sorted(sizes, key=lambda k: (-sizes[k], k)):
        if key[0] in repos:
            continue
        chosen.append(key)
        repos.add(key[0])
        if len(chosen) == envs:
            break
    return chosen


def excluded_ids(task_lists: list[Path]) -> set[str]:
    """Instance IDs in earlier task lists (``[[task]] instance_id``)."""
    import tomllib

    out: set[str] = set()
    for p in task_lists:
        out |= {t["instance_id"] for t in tomllib.loads(p.read_text(encoding="utf-8"))["task"]}
    return out


def select(
    rows: list[dict], envs: int, n: int, seed: int, exclude: set[str] | frozenset = frozenset()
) -> list[dict]:
    """Pick ``n`` tasks from the chosen environment groups: shuffle each group with ``seed``,
    then take tasks round-robin across groups so they are spread as evenly as possible.
    Groups are chosen from all rows; tasks in ``exclude`` are then left out (held-out sets)."""
    rng = random.Random(seed)
    groups = {}
    for key in choose_envs(rows, envs):
        members = sorted(
            (r for r in rows if env_key(r) == key and r["instance_id"] not in exclude),
            key=lambda r: r["instance_id"],
        )
        rng.shuffle(members)
        groups[key] = members
    picked: list[dict] = []
    while len(picked) < n and any(groups.values()):
        for key in list(groups):
            if groups[key] and len(picked) < n:
                picked.append(groups[key].pop(0))
    return sorted(picked, key=lambda r: r["instance_id"])


def _toml_str(s: str) -> str:
    return json.dumps(s)  # JSON string escapes are valid TOML basic strings


def _toml_list(items: list[str]) -> str:
    return "[" + ", ".join(_toml_str(i) for i in items) + "]"


def render_task_list(name: str, data: Path, meta: dict, args: dict, picked: list[dict]) -> str:
    envs = sorted({env_key(r) for r in picked})
    lines = [
        "# Pinned task list, written by testing/benchmarks/select_subset.py. Do not edit by hand:",
        "# rerun the script. This file, not the seed, is the record of what was run.",
        "",
        f"name = {_toml_str(name)}",
        f"dataset = {_toml_str(meta.get('dataset', ''))}",
        f"split = {_toml_str(meta.get('split', ''))}",
        f"revision = {_toml_str(meta.get('revision', ''))}",
        f"data_sha256 = {_toml_str(meta.get('sha256', ''))}",
        f"data_file = {_toml_str(data.name)}",
        f"selected_at = {_toml_str(datetime.now(UTC).strftime('%Y-%m-%d'))}",
        "",
        "[selection]",
        'rule = "largest (repo, version) groups, one per repo; seeded random, round-robin"',
        f"envs = {args['envs']}",
        f"n = {args['n']}",
        f"seed = {args['seed']}",
        f"excluded_lists = {_toml_list([Path(p).name for p in args.get('exclude') or []])}",
        f"environments = {_toml_list([f'{r}@{v}' for r, v in envs])}",
        f"tasks_with_traceback = {sum(tags(r)['traceback_in_issue'] for r in picked)}",
        "",
    ]
    for r in picked:
        t = tags(r)
        lines += [
            "[[task]]",
            f"instance_id = {_toml_str(r['instance_id'])}",
            f"repo = {_toml_str(r['repo'])}",
            f"version = {_toml_str(str(r.get('version') or ''))}",
            f"base_commit = {_toml_str(r.get('base_commit', ''))}",
            f"traceback_in_issue = {'true' if t['traceback_in_issue'] else 'false'}",
            f"gold_files = {_toml_list(t['gold_files'])}",
            f"gold_scopes = {_toml_list(t['gold_scopes'])}",
            f"fail_to_pass = {t['fail_to_pass']}",
            "",
        ]
    return "\n".join(lines)


# -------------------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="download task metadata to a local JSONL file")
    f.add_argument("--dataset", default="princeton-nlp/SWE-bench_Lite")
    f.add_argument("--split", default="test")
    f.add_argument("--config", default="default")
    f.add_argument("--out", type=Path, default=DATA)

    s = sub.add_parser("select", help="pick a subset from a local JSONL file")
    s.add_argument("--data", type=Path, required=True)
    s.add_argument("--name", required=True, help="task list name, e.g. swe-bench-lite-pilot")
    s.add_argument("--envs", type=int, default=3, help="environment groups (repo, version)")
    s.add_argument("--n", type=int, default=20)
    s.add_argument("--seed", type=int, default=527)
    s.add_argument("--out", type=Path, default=HERE / "debugging")
    s.add_argument(
        "--exclude", type=Path, nargs="*", default=[], help="task lists whose tasks are left out"
    )

    args = ap.parse_args(argv)
    if args.cmd == "fetch":
        path = fetch(args.dataset, args.split, args.config, args.out)
        print(f"wrote {path}")
        return 0

    rows = load_rows(args.data)
    meta_path = args.data.with_suffix(".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    picked = select(rows, args.envs, args.n, args.seed, excluded_ids(args.exclude))
    text = render_task_list(args.name, args.data, meta, vars(args), picked)
    out = args.out / f"{args.name}.toml"
    out.write_text(text, encoding="utf-8")
    for r in picked:
        t = tags(r)
        print(
            f"{r['instance_id']:<40} {r['repo']}@{r.get('version')} "
            f"traceback={'Y' if t['traceback_in_issue'] else 'n'} files={len(t['gold_files'])}"
        )
    print(f"wrote {out} ({len(picked)} tasks, {len({env_key(r) for r in picked})} environments)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

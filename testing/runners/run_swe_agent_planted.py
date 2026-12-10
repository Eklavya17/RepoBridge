"""Baseline: SWE-agent (no RepoBridge) on the planted bugs, scored like run_end_to_end.py.

    ~/rb-work/rb-venv/bin/python testing/runners/run_swe_agent_planted.py \\
        --cases testing/planted/cases --model openai/gpt-4o-mini \\
        --out testing/results/planted/swe-agent-gpt-4o-mini

For each case the agent gets the repository (committed to a fresh git repo, which SWE-agent
needs) in a ``python:3.11`` container with pytest and the package installed, and a task made
from the same failing-test output our pipeline starts from. It uses SWE-agent's own
``config/default.yaml`` (file viewer/editor, bash, submit; function calling): the agent
finds its own context. Its submitted patch is then scored here, outside the container,
exactly as an attempt of ours is (``pipeline/thin_slice.py``):

- resolved: the failing test passes and no other test fails that passed before;
- root_cause_touched: the patch changes the planted root-cause function;
- crash_site_only: it changes the crash site but not the root cause.

Changes to test files (and leftover reproduction scripts named like tests) are dropped
before scoring, as SWE-bench does. The agent states no root cause, so ``root_cause_named``
is not scored. Tokens, API calls and dollar cost come from SWE-agent's trajectory.
Finished cases are skipped on a rerun; results go to ``<out>/summary.json``.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any

from repobridge.core import ids
from repobridge.evaluation.end_to_end import score_attempt
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository
from repobridge.pipeline.thin_slice import failed_tests
from repobridge.verification.runners import Sandbox

ROOT = Path(__file__).resolve().parents[2]
SWE = ROOT / "testing" / "prior_work" / "_upstream" / "debugging" / "swe-agent"
SNAP = ids.make_snapshot("a" * 40)
MAX_OUTPUT = 6000  # characters of failing-test output put in the task


def is_test_path(path: str) -> bool:
    """Same rule as testing/planted/make_planted.py."""
    parts = path.removesuffix(".py").split("/")
    return parts[-1].startswith("test_") or parts[-1].endswith("_test") or "tests" in parts[:-1]


def node_id(test_qualname: str) -> str:
    """``tests.test_x.test_y`` -> ``tests/test_x.py::test_y`` (as in run_end_to_end.py)."""
    parts = test_qualname.split(".")
    return "/".join(parts[:2]) + ".py::" + "::".join(parts[2:])


def problem_statement(test: str, output: str) -> str:
    out = output.strip()
    if len(out) > MAX_OUTPUT:
        out = "...\n" + out[-MAX_OUTPUT:]
    return (
        f"The test `{test}` fails.\n\n"
        f"Running `python -m pytest {test}` gives:\n\n```\n{out}\n```\n\n"
        "Find the root cause of this failure in the source code and fix it there. "
        "The test is correct: do not change any test."
    )


def split_diff(diff: str) -> list[tuple[str, str]]:
    """``[(path, file_diff), ...]`` for each ``diff --git`` section."""
    parts = re.split(r"(?m)^(?=diff --git )", diff)
    out = []
    for p in parts:
        m = re.match(r"diff --git a/(\S+) b/(\S+)", p)
        if m:
            out.append((m.group(2), p))
    return out


def source_only(diff: str) -> tuple[str, list[str]]:
    """The diff without test files; and the paths dropped."""
    keep, dropped = [], []
    for path, part in split_diff(diff):
        if is_test_path(path):
            dropped.append(path)
        else:
            keep.append(part)
    return "".join(keep), dropped


def read_traj(path: Path) -> dict[str, Any]:
    info = json.loads(path.read_text(encoding="utf-8")).get("info", {})
    stats = info.get("model_stats", {})
    return {
        "submission": info.get("submission") or "",
        "exit_status": info.get("exit_status"),
        "cost": stats.get("instance_cost", 0.0),
        "prompt_tokens": stats.get("tokens_sent", 0),
        "completion_tokens": stats.get("tokens_received", 0),
        "api_calls": stats.get("api_calls", 0),
    }


def make_git_repo(src: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    git = ["git", "-c", "user.name=rb", "-c", "user.email=rb@localhost", "-C", str(dest)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "planted case"], check=True)


def run_agent(
    repo: Path, task: Path, case: str, model: str, out: Path, swe_py: str, cost: float
) -> int:
    setup = f"cd /{repo.name} && pip install -q pytest && (pip install -q -e . || true)"
    cmd = [
        swe_py, "-m", "sweagent.run.run_single",
        "--config", "config/default.yaml",
        "--agent.model.name", model,
        "--agent.model.per_instance_cost_limit", str(cost),
        "--env.repo.path", str(repo),
        "--env.deployment.image", "python:3.11",
        "--env.post_startup_commands", json.dumps([setup]),
        "--problem_statement.path", str(task),
        "--problem_statement.id", case,
        "--output_dir", str(out),
    ]  # fmt: skip
    with open(out / "sweagent.log", "w", encoding="utf-8") as log:
        return subprocess.run(cmd, cwd=SWE, stdout=log, stderr=subprocess.STDOUT).returncode


def score(case_dir: Path, gt: dict, test: str, before_failing: list[str], diff: str) -> dict:
    repo = case_dir / "repo"
    index = index_repository(repo, SNAP)
    store = GraphStore()
    store.save(index)
    graph = Graph(store)
    src_diff, dropped = source_only(diff)
    row: dict[str, Any] = {"dropped_test_files": dropped, "resolved": False}
    if not src_diff.strip():
        return {**row, "status": "no_patch", **score_attempt(graph, gt, "", "")}
    with Sandbox(repo) as box:
        (box.root.parent / "agent.diff").write_text(src_diff, encoding="utf-8")
        ap = subprocess.run(
            ["git", "apply", "--whitespace=nowarn", str(box.root.parent / "agent.diff")],
            cwd=box.root,
            capture_output=True,
            text=True,
        )
        if ap.returncode != 0:
            return {**row, "status": "patch_failed", "error": ap.stderr[:300]}
        after = box.run_tests(test)
        regressions = sorted(set(failed_tests(box.run_tests())) - set(before_failing))
    resolved = after.passed and not regressions
    return {
        **row,
        **score_attempt(graph, gt, "", src_diff),
        "target_passed": after.passed,
        "regressions": regressions,
        "resolved": resolved,
        "status": "resolved" if resolved else "not_resolved",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--cases", type=Path, default=ROOT / "testing" / "planted" / "cases")
    ap.add_argument("--only", nargs="*", help="case names to run (default: all)")
    ap.add_argument("--model", default="openai/gpt-4o-mini", help="litellm model name")
    ap.add_argument("--cost-limit", type=float, default=0.50, help="dollars per case")
    ap.add_argument("--swe-python", default=str(Path.home() / "rb-work/swe-venv/bin/python"))
    ap.add_argument("--work", type=Path, default=Path.home() / "rb-work/swe-planted")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    # SWE-agent runs with its own folder as the working directory: every path it gets is absolute.
    args.out, args.cases, args.work = (p.resolve() for p in (args.out, args.cases, args.work))
    args.out.mkdir(parents=True, exist_ok=True)
    summary = args.out / "summary.json"
    rows = json.loads(summary.read_text(encoding="utf-8")) if summary.exists() else []
    done = {r["fixture"] for r in rows}

    for gt_path in sorted(args.cases.glob("*/ground_truth.toml")):
        case_dir, name = gt_path.parent, gt_path.parent.name
        if (args.only and name not in args.only) or name in done:
            continue
        gt = tomllib.loads(gt_path.read_text(encoding="utf-8"))
        test = gt["task"].get("node_id") or node_id(gt["task"]["test"])
        with Sandbox(case_dir / "repo") as box:
            before = box.run_tests(test)
            before_failing = failed_tests(box.run_tests())
        if before.passed:
            print(f"{name}: target test already passes, skipped", flush=True)
            continue
        run_dir = args.out / name
        run_dir.mkdir(parents=True, exist_ok=True)
        task = run_dir / "task.md"
        task.write_text(problem_statement(test, before.output), encoding="utf-8")
        repo = args.work / name.replace("_", "-") / name.replace("_", "-")
        make_git_repo(case_dir / "repo", repo)
        started = time.perf_counter()
        code = run_agent(repo, task, name, args.model, run_dir, args.swe_python, args.cost_limit)
        seconds = round(time.perf_counter() - started, 1)
        trajs = sorted(run_dir.rglob("*.traj"))
        traj = read_traj(trajs[0]) if trajs else {"submission": "", "exit_status": "no_traj"}
        (run_dir / "submission.diff").write_text(traj["submission"], encoding="utf-8")
        sc = score(case_dir, gt, test, before_failing, traj["submission"])
        row = {
            "fixture": name,
            "context": "SWE-agent",
            "model": args.model,
            "sweagent_exit": code,
            "exit_status": traj.get("exit_status"),
            "seconds": seconds,
            **{k: traj.get(k, 0) for k in ("cost", "prompt_tokens", "completion_tokens")},
            "api_calls": traj.get("api_calls", 0),
            **sc,
        }
        rows.append(row)
        summary.write_text(json.dumps(rows, indent=1), encoding="utf-8")
        print(
            f"{name:<34} resolved={'Y' if row['resolved'] else 'n'} "
            f"touched={'Y' if row.get('root_cause_touched') else 'n'} "
            f"calls={row['api_calls']} tokens={row['prompt_tokens']} "
            f"${row['cost']:.3f} ({row['exit_status']}, {row['status']})",
            flush=True,
        )
    total = sum(r.get("cost", 0) for r in rows)
    print(f"wrote {len(rows)} rows to {summary}; total ${total:.2f}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    raise SystemExit(main())

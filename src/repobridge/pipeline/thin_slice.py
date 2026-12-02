"""Iteration I1: the thin end-to-end slice (symptom-driven, Mode A).

    failing test → traceback → anchors on the graph → context pack → LLM proposes a fix
    → search/replace patch in a sandbox → rerun the test and the whole suite → run.json

``context="graph"`` uses the graph pack (our system). ``context="files"`` uses whole files from
the stack, a no-graph baseline with the same model, budget and prompt.

Model ladder: pass several clients, smallest first. Each one gets a fresh copy of the repo;
the first fix that makes the failing test pass without breaking other tests wins, so a
larger model is only used when a smaller one fails.
"""

import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from repobridge.agents.llm import LLMClient, LLMError
from repobridge.agents.repair import propose_repair
from repobridge.context.anchors import Failure, anchors_from_failure, parse_traceback
from repobridge.context.simple_pack import Pack, files_pack, graph_pack
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository
from repobridge.ingestion.snapshot import git_snapshot
from repobridge.verification.runners import Edit, EditError, Sandbox, TestResult

RUN_SCHEMA = "repobridge.run/v1"
_FAILED = re.compile(r"^FAILED (\S+)")


def failed_tests(result: TestResult) -> list[str]:
    return sorted({m.group(1) for line in result.output.splitlines() if (m := _FAILED.match(line))})


def resolve_edit_paths(graph: Graph, repo: Path, edits: list[Edit]) -> tuple[list[Edit], list[str]]:
    """Map edit paths that are not files onto files, using the graph.

    Models sometimes write a qualified name (``shop/discount.lookup_rate``) or a module name
    (``shop.discount``) where a file path belongs. Each fix is reported, never silent."""
    fixed, notes = [], []
    for e in edits:
        path = e.path.strip().removeprefix("./")
        if (repo / path).is_file():
            fixed.append(Edit(path, e.search, e.replace))
            continue
        name = path.removesuffix(".py").replace("/", ".")
        hits = graph.find_symbol(name)
        if len(hits) == 1:
            notes.append(f"path {e.path!r} -> {hits[0].path} (via {hits[0].qualified_name})")
            fixed.append(Edit(hits[0].path, e.search, e.replace))
        else:
            fixed.append(e)  # left as is; applying it will fail with a clear error
    return fixed, notes


def run_thin_slice(
    repo: str | Path,
    test: str,
    clients: LLMClient | list[LLMClient],
    *,
    context: str = "graph",
    budget: int = 6000,
    depth: int = 2,
    snapshot: str | None = None,
    out_dir: str | Path | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    ladder = clients if isinstance(clients, list) else [clients]
    repo = Path(repo).resolve()
    started = time.perf_counter()
    snapshot = snapshot or git_snapshot(repo)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_id = run_id or f"i1-{context}-{stamp}"
    record: dict[str, Any] = {
        "schema": RUN_SCHEMA,
        "run_id": run_id,
        "iteration": "I1",
        "system": f"repobridge-{context}",
        "repo": repo.name,
        "snapshot": snapshot,
        "test": test,
        "models": [c.model for c in ladder],
        "budget_tokens": budget,
        "started_at": stamp,
    }

    index = index_repository(repo, snapshot)
    store = GraphStore()
    store.save(index)
    graph = Graph(store)
    record["graph"] = {
        k: index.stats[k] for k in ("modules", "entities", "edges", "unresolved_edges")
    }

    artifacts: dict[str, str] = {}
    with Sandbox(repo) as box:
        before = box.run_tests(test)
        before_all = box.run_tests()
        failure = parse_traceback(before.output, box.root)
    record["before"] = {"target_passed": before.passed, "failing": failed_tests(before_all)}
    if before.passed:
        record.update(status="skipped", reason="target test already passes", resolved=False)
        return _finish(record, started, out_dir, artifacts)

    anchors = anchors_from_failure(graph, failure)
    record["failure"] = {
        "error": failure.summary,
        "frames": [f"{f.path}:{f.line} {f.function}" for f in failure.frames],
    }
    record["anchors"] = [a.entity.qualified_name if a.entity else None for a in anchors]
    pack = (
        graph_pack(graph, anchors, budget=budget, depth=depth)
        if context == "graph"
        else files_pack(graph, anchors, budget=budget)
    )
    record["pack"] = {
        "items": list(pack.entity_names),
        "tokens_est": pack.tokens,
        "excluded": len(pack.bundle.excluded),
    }

    attempts = []
    for n, client in enumerate(ladder, start=1):
        attempt = _attempt(repo, test, client, failure, pack, record["before"]["failing"], graph)
        attempt["n"] = n
        for name, text in attempt.pop("_artifacts").items():
            artifacts[f"attempt{n}-{name}"] = text
        attempts.append(attempt)
        if attempt["resolved"]:
            break
    record["attempts"] = attempts
    final = attempts[-1]
    record.update(
        status=final["status"],
        resolved=final["resolved"],
        model_used=final["model"],
        root_cause_predicted=final.get("root_cause_predicted", ""),
        explanation=final.get("explanation", ""),
        patch_files=final.get("patch_files", []),
        llm={
            "prompt_tokens": sum(a.get("prompt_tokens", 0) for a in attempts),
            "completion_tokens": sum(a.get("completion_tokens", 0) for a in attempts),
            "seconds": round(sum(a.get("seconds", 0) for a in attempts), 2),
        },
    )
    if final.get("error"):
        record["error"] = final["error"]
    return _finish(record, started, out_dir, artifacts)


def _attempt(
    repo: Path,
    test: str,
    client: LLMClient,
    failure: Failure,
    pack: Pack,
    failing_before: list,
    graph: Graph,
) -> dict[str, Any]:
    out: dict[str, Any] = {"model": client.model, "resolved": False, "_artifacts": {}}
    try:
        proposal = propose_repair(client, test, failure, pack)
    except LLMError as exc:
        out.update(status="llm_error", error=str(exc))
        return out
    reply = proposal.reply
    out["_artifacts"]["reply.json"] = reply.text
    out.update(
        prompt_tokens=reply.prompt_tokens,
        completion_tokens=reply.completion_tokens,
        seconds=reply.seconds,
        root_cause_predicted=proposal.root_cause_function,
        explanation=proposal.explanation,
    )
    if proposal.parse_error or not proposal.edits:
        out.update(status="no_patch", error=proposal.parse_error or "no edits proposed")
        return out
    if all(e.search == e.replace for e in proposal.edits):
        out.update(status="no_patch", error="the proposed edits change nothing")
        return out
    edits, notes = resolve_edit_paths(graph, repo, list(proposal.edits))
    if notes:
        out["path_fixes"] = notes
    with Sandbox(repo) as box:
        try:
            out["_artifacts"]["patch.diff"] = box.apply_edits(edits)
        except EditError as exc:
            out.update(status="patch_failed", error=str(exc))
            return out
        out["patch_files"] = sorted({e.path for e in edits})
        after = box.run_tests(test)
        failing_after = failed_tests(box.run_tests())
    regressions = sorted(set(failing_after) - set(failing_before))
    resolved = after.passed and not regressions
    out.update(
        target_passed=after.passed,
        regressions=regressions,
        status="resolved" if resolved else "not_resolved",
        resolved=resolved,
    )
    return out


def _finish(
    record: dict[str, Any], started: float, out_dir: str | Path | None, artifacts: dict[str, str]
) -> dict[str, Any]:
    record["seconds_total"] = round(time.perf_counter() - started, 2)
    if out_dir is not None:
        d = Path(out_dir) / record["run_id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        for name, text in artifacts.items():
            (d / name).write_text(text, encoding="utf-8")
        record["out_dir"] = str(d)
    return record

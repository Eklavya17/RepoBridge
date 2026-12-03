"""Iteration I1: the thin end-to-end slice (symptom-driven, Mode A).

    failing test → traceback → anchors on the graph → context pack → LLM proposes a fix
    → search/replace patch in a sandbox → rerun the test and the whole suite → run.json

``context="graph"`` uses the Stage C bundle (C2, our system). ``context="files"`` uses the C0
baseline: whole files ranked by keyword search, with the same model, budget and prompt.
``context="traced"`` (I3) first runs the tracer (``trace_origin``) with observed values and
the largest model, then uses the C2 pack with the traced chain pinned in full. The tracer's
calls and tokens are counted in the run's totals.

Model ladder: pass several clients, smallest first. Each one gets a fresh copy of the repo;
the first fix that makes the failing test pass without breaking other tests wins, so a
larger model is only used when a smaller one fails.

Handoff between ladder steps (``handoff``):

- ``"none"``: every model gets the same prompt and starts from scratch (I1/I2 runs).
- ``"diagnosis"`` (default since 2026-12-02): each failed attempt's root cause, explanation,
  edit and test outcome are added to the next model's prompt, with a note that the diagnosis
  may be wrong. On six fixtures it changed the root cause in 4/6 runs vs 1/6 for "none"
  (docs/results/iterations.md, I2 handoff).

``planted_prior`` puts a given (usually deliberately wrong) earlier attempt in front of the
first model. It exists only to measure how much a bad handoff misleads a model.
"""

import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from repobridge.agents.coordinator import trace_origin
from repobridge.agents.llm import LLMClient, LLMError
from repobridge.agents.repair import PriorAttempt, propose_repair
from repobridge.context.anchors import Failure, parse_traceback
from repobridge.context.prompt import PromptContext, files_context, graph_context
from repobridge.context.sources import ObservedFrame
from repobridge.evaluation.end_to_end import names_match, score_attempt
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository
from repobridge.ingestion.snapshot import git_snapshot
from repobridge.verification.runners import Edit, EditError, Sandbox, TestResult

HANDOFFS = ("none", "diagnosis")
CONTEXTS = ("graph", "traced", "files", "files_tb")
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
    depth: int = 6,
    snapshot: str | None = None,
    out_dir: str | Path | None = None,
    run_id: str | None = None,
    ground_truth: dict[str, Any] | None = None,
    name_match: bool = True,
    handoff: str = "diagnosis",
    planted_prior: PriorAttempt | None = None,
) -> dict[str, Any]:
    """Run the slice. If ``ground_truth`` is given (a fixture's ``ground_truth.toml``), each
    attempt is also scored on whether it named and patched the true root cause.
    ``name_match=False`` builds the graph with exact call resolution only (for ablations and for
    replaying runs recorded before name matching existed)."""
    if context not in CONTEXTS:
        raise ValueError(f"context must be one of {CONTEXTS}, not {context!r}")
    if handoff not in HANDOFFS:
        raise ValueError(f"handoff must be one of {HANDOFFS}, not {handoff!r}")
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
        "depth": depth,
        "name_match": name_match,
        "handoff": handoff,
        "planted_prior": planted_prior.root_cause if planted_prior else None,
        "started_at": stamp,
    }

    index = index_repository(repo, snapshot, name_match=name_match)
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
        observed = ()
        if context == "traced" and not before.passed:
            _, frames = box.run_with_values(test)
            observed = tuple(ObservedFrame(**f) for f in frames)
    record["before"] = {"target_passed": before.passed, "failing": failed_tests(before_all)}
    if before.passed:
        record.update(status="skipped", reason="target test already passes", resolved=False)
        return _finish(record, started, out_dir, artifacts)

    record["failure"] = {
        "error": failure.summary,
        "frames": [f"{f.path}:{f.line} {f.function}" for f in failure.frames],
    }
    pinned: tuple[str, ...] = ()
    tracer = {"prompt_tokens": 0, "completion_tokens": 0, "seconds": 0.0}
    if context == "traced":
        trace = trace_origin(graph, failure, ladder[-1], observed=observed)
        pinned = trace.pins
        tracer = {
            "model": ladder[-1].model,
            "chain": [graph.entity(i).qualified_name for i in trace.chain],
            "origin": graph.entity(trace.origin).qualified_name if trace.origin else "",
            "stopped": trace.stopped,
            "calls": trace.calls,
            "prompt_tokens": trace.prompt_tokens,
            "completion_tokens": trace.completion_tokens,
            "seconds": round(trace.seconds, 2),
        }
        record["trace"] = tracer
    pack = (
        graph_context(graph, test, before.output, budget=budget, depth=depth, pinned=pinned)
        if context in ("graph", "traced")
        else files_context(
            repo, failure, test, budget=budget, traceback_first=context == "files_tb"
        )
    )
    record["anchors"] = list(pack.anchors)
    record["pack"] = {
        "items": list(pack.items),
        "tokens_est": pack.tokens,
        "excluded": pack.excluded,
        "unresolved": list(pack.unresolved),
    }

    attempts = []
    failed: list[PriorAttempt] = []
    for n, client in enumerate(ladder, start=1):
        prior = tuple(failed) if handoff == "diagnosis" else ()
        if planted_prior is not None and n == 1:
            prior = (planted_prior, *prior)
        attempt = _attempt(
            repo, test, client, failure, pack, record["before"]["failing"], graph, prior
        )
        attempt["n"] = n
        produced = attempt.pop("_artifacts")
        shown = attempt.pop("_prior_attempt", None)
        if prior:
            attempt["given_prior"] = [p.root_cause for p in prior]
            attempt["followed_prior"] = any(
                p.root_cause and names_match(attempt.get("root_cause_predicted", ""), p.root_cause)
                for p in prior
            )
        if shown is not None and not attempt["resolved"]:
            failed.append(shown)
        if ground_truth is not None:
            attempt["score"] = score_attempt(
                graph,
                ground_truth,
                attempt.get("root_cause_predicted", ""),
                produced.get("patch.diff", "") if "patch_files" in attempt else "",
            )
        for name, text in produced.items():
            artifacts[f"attempt{n}-{name}"] = text
        attempts.append(attempt)
        if attempt["resolved"]:
            break
    record["attempts"] = attempts
    final = attempts[-1]
    if "score" in final:
        record["score"] = final["score"]
    record.update(
        status=final["status"],
        resolved=final["resolved"],
        model_used=final["model"],
        root_cause_predicted=final.get("root_cause_predicted", ""),
        explanation=final.get("explanation", ""),
        patch_files=final.get("patch_files", []),
        llm={
            "prompt_tokens": sum(a.get("prompt_tokens", 0) for a in attempts)
            + tracer["prompt_tokens"],
            "completion_tokens": sum(a.get("completion_tokens", 0) for a in attempts)
            + tracer["completion_tokens"],
            "seconds": round(sum(a.get("seconds", 0) for a in attempts) + tracer["seconds"], 2),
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
    pack: PromptContext,
    failing_before: list,
    graph: Graph,
    prior: tuple[PriorAttempt, ...] = (),
) -> dict[str, Any]:
    out: dict[str, Any] = {"model": client.model, "resolved": False, "_artifacts": {}}
    try:
        proposal = propose_repair(client, test, failure, pack, prior)
    except LLMError as exc:
        out.update(status="llm_error", error=str(exc))
        return out
    out = _attempt_after_reply(out, repo, test, proposal, failing_before, graph)
    # What the next model sees if this attempt fails (handoff="diagnosis").
    out["_prior_attempt"] = PriorAttempt(
        model=client.model,
        root_cause=proposal.root_cause_function,
        explanation=proposal.explanation,
        edits=proposal.edits,
        outcome=_outcome_line(out),
    )
    return out


def _outcome_line(attempt: dict[str, Any]) -> str:
    status = attempt.get("status")
    if status == "not_resolved":
        if not attempt.get("target_passed"):
            return "the edit applied, but the failing test still fails: " + attempt.get(
                "after_error", "(no error text)"
            )
        return "the failing test passed, but these tests broke: " + ", ".join(
            attempt.get("regressions", [])
        )
    if status in ("no_patch", "patch_failed"):
        return "the edit could not be applied: " + str(attempt.get("error", ""))[:200]
    return str(status)


def _attempt_after_reply(
    out: dict[str, Any],
    repo: Path,
    test: str,
    proposal,
    failing_before: list,
    graph: Graph,
) -> dict[str, Any]:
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
        if not after.passed:
            out["after_error"] = parse_traceback(after.output, box.root).summary[:200]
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

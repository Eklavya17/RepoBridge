"""Turn a failure into the code context an LLM sees in an end-to-end run.

- ``graph_context``: Stage C (C2). Anchors from the failing test and its traceback, expansion
  along the call chain and its feeders, then the budgeted bundle (signatures upgraded to full
  source while the budget allows).
- ``files_context``: the C0 baseline. Whole repository files ranked by BM25 against the error
  and test name, added until the budget is used. With ``traceback_first=True`` it is C0′: the
  files named in the traceback come first (innermost frame first), then BM25.
- ``issue_graph_context`` / ``issue_files_context``: the same two for the issue-only setting,
  where the input is issue text and no failing test (anchors from ``context.issue``).

Both render each item with its file path and lines, because patches must name a real file.
"""

from dataclasses import dataclass
from pathlib import Path

from repobridge.context.anchors import Failure, resolve_anchors
from repobridge.context.bundle import build_bundle
from repobridge.context.expansion import FEEDER, Node, expand
from repobridge.context.issue import is_test_path, issue_anchors
from repobridge.context.tokens import count_tokens
from repobridge.core import ids
from repobridge.evaluation.builders import bm25_rank
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import discover_modules


@dataclass(frozen=True)
class PromptContext:
    kind: str  # "graph" (C2) or "files" (C0)
    text: str
    items: tuple[str, ...]  # qualified names or file paths, in prompt order
    tokens: int
    excluded: int = 0
    unresolved: tuple[str, ...] = ()
    anchors: tuple[str, ...] = ()


def graph_context(
    graph: Graph,
    test: str,
    traceback: str,
    budget: int = 6000,
    depth: int = 6,
    pinned: tuple[str, ...] = (),
) -> PromptContext:
    """``pinned``: entity IDs to keep first and in full, e.g. ``Trace.pins`` (I3)."""
    anchors = resolve_anchors(graph, names=[test], traceback=traceback)
    return _graph_pack(graph, anchors.entities, budget, depth, pinned)


def issue_graph_context(
    graph: Graph, issue: str, budget: int = 6000, depth: int = 6
) -> PromptContext:
    """C2 from issue text alone. With no anchors the pack is empty; callers fall back to files."""
    return _graph_pack(graph, issue_anchors(graph, issue).entities, budget, depth)


def _graph_pack(
    graph: Graph, anchor_entities, budget: int, depth: int, pinned: tuple[str, ...] = ()
) -> PromptContext:
    expansion = expand(graph, anchor_entities, max_depth=depth)
    for eid in pinned:
        if eid not in expansion.nodes:
            expansion.nodes[eid] = Node(graph.store.entity(eid), FEEDER, 1)
    built = build_bundle(graph, expansion, token_budget=budget, pinned=pinned)
    parts, names = [], []
    for item in built.bundle.items:
        e = graph.store.entity(item.ref)
        names.append(e.qualified_name)
        parts.append(
            f"### {e.qualified_name}  ({e.path} lines {e.span.start_line}-{e.span.end_line}; "
            f"{item.fidelity.value})\n```python\n{built.texts[item.ref]}\n```"
        )
    unresolved = tuple(u.removeprefix(ids.UNRESOLVED_PREFIX) for u in built.bundle.unresolved)
    if unresolved:
        parts.append("Calls the analysis could not resolve: " + ", ".join(unresolved))
    return PromptContext(
        kind="graph",
        text="\n\n".join(parts) + "\n",
        items=tuple(names),
        tokens=built.bundle.tokens_used,
        excluded=len(built.bundle.excluded),
        unresolved=unresolved,
        anchors=tuple(e.qualified_name for e in anchor_entities),
    )


def files_context(
    repo: str | Path,
    failure: Failure,
    test: str,
    budget: int = 6000,
    traceback_first: bool = False,
) -> PromptContext:
    first = [f.path for f in reversed(failure.frames)] if traceback_first else []
    return _files_pack(Path(repo), f"{failure.summary} {test}", first, budget)


def issue_files_context(
    repo: str | Path,
    issue: str,
    budget: int = 6000,
    named_first: list[str] | None = None,
    skip_tests: bool = True,
) -> PromptContext:
    """C0 from issue text: BM25 over the issue. ``named_first`` (e.g. ``IssueAnchors.files``)
    puts the files the issue names first, as C0′ does with traceback files. Test files are
    skipped by default, as for the issue anchors: issues describe library behaviour."""
    return _files_pack(Path(repo), issue, list(named_first or []), budget, skip_tests)


def _files_pack(
    root: Path, query: str, first: list[str], budget: int, skip_tests: bool = False
) -> PromptContext:
    files, _ = discover_modules(root)
    docs = {
        rel.as_posix(): (root / rel).read_text(encoding="utf-8", errors="replace")
        for rel, _ in files
        if not (skip_tests and is_test_path(rel.as_posix()))
    }
    ranked = bm25_rank(query, docs)
    if first:
        ranked = list(dict.fromkeys([*(p for p in first if p in docs), *ranked]))
    parts, chosen, used, skipped = [], [], 0, 0
    for path in ranked:
        text = f"### {path}\n```python\n{docs[path]}\n```"
        cost = count_tokens(text)
        if used + cost > budget:
            skipped += 1
            continue
        parts.append(text)
        chosen.append(path)
        used += cost
    return PromptContext("files", "\n\n".join(parts) + "\n", tuple(chosen), used, skipped)

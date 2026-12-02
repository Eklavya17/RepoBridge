"""Turn a failure into the code context an LLM sees in an end-to-end run.

- ``graph_context``: Stage C (C2). Anchors from the failing test and its traceback, expansion
  along the call chain and its feeders, then the budgeted bundle (signatures upgraded to full
  source while the budget allows).
- ``files_context``: the C0 baseline. Whole repository files ranked by BM25 against the error
  and test name, added until the budget is used. With ``traceback_first=True`` it is C0′: the
  files named in the traceback come first (innermost frame first), then BM25.

Both render each item with its file path and lines, because patches must name a real file.
"""

from dataclasses import dataclass
from pathlib import Path

from repobridge.context.anchors import Failure, resolve_anchors
from repobridge.context.bundle import build_bundle
from repobridge.context.expansion import expand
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
    graph: Graph, test: str, traceback: str, budget: int = 6000, depth: int = 6
) -> PromptContext:
    anchors = resolve_anchors(graph, names=[test], traceback=traceback)
    expansion = expand(graph, anchors.entities, max_depth=depth)
    built = build_bundle(graph, expansion, token_budget=budget)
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
        anchors=tuple(e.qualified_name for e in anchors.entities),
    )


def files_context(
    repo: str | Path,
    failure: Failure,
    test: str,
    budget: int = 6000,
    traceback_first: bool = False,
) -> PromptContext:
    root = Path(repo)
    files, _ = discover_modules(root)
    docs = {rel.as_posix(): (root / rel).read_text(encoding="utf-8") for rel, _ in files}
    ranked = bm25_rank(f"{failure.summary} {test}", docs)
    if traceback_first:
        first = [f.path for f in reversed(failure.frames) if f.path in docs]
        ranked = list(dict.fromkeys([*first, *ranked]))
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

"""I1 context pack: the code around a failure, chosen from the graph, under a token budget.

Deliberately simple (Stage C replaces it with ranking, fidelity levels and pins):
1. the functions on the failing stack, crash site first;
2. functions they call, breadth-first up to ``depth`` calls away;
3. full source of each, until the budget is used.

The baseline ``files_pack`` instead includes whole files from the stack, which is roughly
what an agent reading files on its own would see.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from repobridge.context.anchors import Anchor
from repobridge.core.schemas import (
    BundleItem,
    ContextBundle,
    EntityKind,
    Fidelity,
    ItemRole,
    ProgramEntity,
)
from repobridge.graph.traversal import Graph

CHARS_PER_TOKEN = 4  # rough estimate; replaced by a real tokenizer in Stage C


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // CHARS_PER_TOKEN)


@dataclass(frozen=True)
class Pack:
    bundle: ContextBundle
    text: str
    entity_names: tuple[str, ...]

    @property
    def tokens(self) -> int:
        return self.bundle.tokens_used


def _code(graph: Graph, e: ProgramEntity) -> str:
    lines = graph.source_lines(e)
    return "\n".join(lines[e.span.start_line - 1 : e.span.end_line])


def _render(graph: Graph, e: ProgramEntity) -> str:
    return (
        f"### {e.qualified_name}  ({e.path} lines {e.span.start_line}-{e.span.end_line})\n"
        f"```python\n{_code(graph, e)}\n```\n"
    )


def _finish(
    graph: Graph,
    chosen: list[tuple[ProgramEntity, ItemRole, str]],
    skipped: list[str],
    budget: int,
    order_id: str,
) -> Pack:
    items = [
        BundleItem(ref=e.entity_id, fidelity=Fidelity.FULL, role=role, tokens=estimate_tokens(text))
        for e, role, text in chosen
    ]
    bundle = ContextBundle(
        bundle_id="CB-" + order_id.removeprefix("WO-"),
        order_id=order_id,
        token_budget=budget,
        snapshot=graph.snapshot,
        items=tuple(items),
        excluded=tuple(skipped),
    )
    return Pack(
        bundle, "\n".join(t for _, _, t in chosen), tuple(e.qualified_name for e, _, _ in chosen)
    )


def graph_pack(
    graph: Graph,
    anchors: Iterable[Anchor],
    budget: int = 6000,
    depth: int = 2,
    order_id: str = "WO-i1",
) -> Pack:
    stack = [a.entity for a in anchors if a.entity is not None]
    seen: set[str] = set()
    ordered: list[tuple[ProgramEntity, ItemRole]] = []
    for i, e in enumerate(reversed(stack)):  # crash site first
        if e.entity_id not in seen and e.kind is not EntityKind.MODULE:
            seen.add(e.entity_id)
            ordered.append((e, ItemRole.ANCHOR if i == 0 else ItemRole.ESSENTIAL))
    frontier = [e for e, _ in ordered]
    for _ in range(depth):
        nxt = []
        for e in frontier:
            for c in graph.callees(e.entity_id):
                if c.entity_id not in seen and c.kind in (EntityKind.FUNCTION, EntityKind.METHOD):
                    seen.add(c.entity_id)
                    ordered.append((c, ItemRole.SUPPORTING))
                    nxt.append(c)
        frontier = nxt
    chosen, skipped, used = [], [], 0
    for e, role in ordered:
        text = _render(graph, e)
        cost = estimate_tokens(text)
        if used + cost > budget:
            skipped.append(e.entity_id)
            continue
        chosen.append((e, role, text))
        used += cost
    return _finish(graph, chosen, skipped, budget, order_id)


def files_pack(
    graph: Graph,
    anchors: Iterable[Anchor],
    budget: int = 6000,
    order_id: str = "WO-i1",
) -> Pack:
    """Baseline: whole files from the stack (crash-site file first), no graph."""
    paths: list[str] = []
    for a in reversed(list(anchors)):
        if a.frame.path not in paths:
            paths.append(a.frame.path)
    modules = {e.path: e for e in graph.store.entities(graph.snapshot, EntityKind.MODULE)}
    chosen, skipped, used = [], [], 0
    for path in paths:
        m = modules.get(path)
        if m is None:
            continue
        text = _render(graph, m)
        cost = estimate_tokens(text)
        if used + cost > budget:
            skipped.append(m.entity_id)
            continue
        chosen.append((m, ItemRole.ESSENTIAL, text))
        used += cost
    return _finish(graph, chosen, skipped, budget, order_id)

"""Demand-driven graph expansion from anchors (L1 -> L3, docs/context_management.md).

Instead of a fixed-radius neighbourhood, expansion is shaped by what a debugger would follow:

1. **Spine**: the shortest call chain connecting the anchors (failing test -> crash site).
2. **Feeders**: callees of spine entities, followed up to ``max_depth`` hops (default 6). These
   produce the values the spine consumes, so a root cause far from the crash site is reached
   even when it is many hops from the test. The bundle's token budget, not the depth, decides
   how much of this is kept (nearest first).
3. **Context**: direct callers of spine entities that are not already included (other entry
   points and tests), kept for orientation only.

Unresolved calls on included entities are recorded, never guessed.
"""

from dataclasses import dataclass, field
from itertools import permutations

from repobridge.core import ids
from repobridge.core.schemas import EntityKind, ProgramEntity, Relation
from repobridge.graph.traversal import Graph

CODE_KINDS = (EntityKind.FUNCTION, EntityKind.METHOD, EntityKind.TEST)

ANCHOR, SPINE, FEEDER, CONTEXT = "anchor", "spine", "feeder", "context"


@dataclass
class Node:
    entity: ProgramEntity
    kind: str  # anchor | spine | feeder | context
    distance: int = 0  # hops from the spine (feeders, context)
    parent: str | None = None  # entity ID it was reached from
    call_line: int = 0  # line in the parent where it is called (for reading order)

    @property
    def priority(self) -> tuple[int, int]:
        rank = {ANCHOR: 0, SPINE: 1, FEEDER: 2, CONTEXT: 3}[self.kind]
        return rank, self.distance


@dataclass
class Expansion:
    nodes: dict[str, Node] = field(default_factory=dict)  # entity ID -> node
    spine: list[str] = field(default_factory=list)  # entity IDs in call order
    unresolved: list[str] = field(default_factory=list)  # "unresolved:<name>" per call site
    truncated: bool = False  # hit max_nodes

    def reading_order(self) -> list[str]:
        """Anchors, then the spine in call order with each entity's feeders right after it
        (depth first, in source order), then context entities."""
        order: list[str] = [i for i, n in self.nodes.items() if n.kind == ANCHOR]
        placed = set(order)

        def visit(eid: str) -> None:
            if eid not in placed:
                order.append(eid)
                placed.add(eid)
            children = [i for i, n in self.nodes.items() if n.parent == eid and n.kind == FEEDER]
            for child in sorted(children, key=lambda i: (self.nodes[i].call_line, i)):
                if child not in placed:
                    visit(child)

        for eid in self.spine:
            visit(eid)
        for eid in [i for i in self.nodes if i not in placed]:
            if self.nodes[eid].kind == FEEDER:
                visit(eid)
        order += [i for i, n in self.nodes.items() if i not in placed and n.kind == CONTEXT]
        return order


def _spine(graph: Graph, anchors: list[ProgramEntity], max_chain: int) -> list[str]:
    """The call chain from the first anchor (the failing test) to the last (the crash site).

    Anchors from a traceback arrive outermost first, so first -> last is the whole failing
    path. If no such chain exists, fall back to the pair chain that covers the most anchors
    (shorter on ties)."""
    if len(anchors) >= 2:
        chains = graph.call_chains(
            anchors[0].entity_id, anchors[-1].entity_id, max_depth=max_chain, max_paths=5
        )
        if chains:
            return [e.entity_id for e in chains[0]]
    anchor_ids = {a.entity_id for a in anchors}
    best: list[ProgramEntity] = []
    best_key = (0, 0)
    for a, b in permutations(anchors, 2):
        chains = graph.call_chains(a.entity_id, b.entity_id, max_depth=max_chain, max_paths=5)
        if chains:
            chain = chains[0]
            key = (len(anchor_ids & {e.entity_id for e in chain}), -len(chain))
            if not best or key > best_key:
                best, best_key = chain, key
    return [e.entity_id for e in best]


def expand(
    graph: Graph,
    anchors: list[ProgramEntity],
    max_depth: int = 6,
    max_nodes: int = 200,
    max_chain: int = 8,
) -> Expansion:
    out = Expansion()

    def add(
        e: ProgramEntity, kind: str, distance: int = 0, parent: str | None = None, line: int = 0
    ) -> bool:
        if e.kind not in CODE_KINDS or e.entity_id in out.nodes:
            return False
        if len(out.nodes) >= max_nodes:
            out.truncated = True
            return False
        out.nodes[e.entity_id] = Node(e, kind, distance, parent, line)
        return True

    for a in anchors:
        add(a, ANCHOR)
    out.spine = _spine(graph, anchors, max_chain)
    for eid in out.spine:
        add(graph.store.entity(eid), SPINE)

    # Feeders: breadth first over callees of the spine and of every anchor, so expansion
    # continues past anchors that are themselves callees (e.g. traceback frames).
    roots = list(dict.fromkeys([*out.spine, *(a.entity_id for a in anchors)]))
    frontier = [(eid, 0) for eid in roots]
    while frontier:
        nxt = []
        for eid, depth in frontier:
            if depth >= max_depth:
                continue
            for g in graph.store.edges_from(eid, Relation.CALLS, resolved=True):
                callee = graph.store.entity(g.dst)
                line = min(g.attrs.get("lines") or [0])
                if callee and add(callee, FEEDER, depth + 1, eid, line):
                    nxt.append((callee.entity_id, depth + 1))
        frontier = nxt

    # Context: direct callers of spine entities (other entry points, other tests).
    for eid in roots:
        for g in graph.store.edges_to(eid, Relation.CALLS, resolved=True):
            caller = graph.store.entity(g.src)
            if caller:
                add(caller, CONTEXT, 1, eid)

    for eid in out.nodes:
        for g in graph.store.edges_from(eid, Relation.CALLS, resolved=False):
            if g.dst.startswith(ids.UNRESOLVED_PREFIX) and g.dst not in out.unresolved:
                out.unresolved.append(g.dst)
    return out

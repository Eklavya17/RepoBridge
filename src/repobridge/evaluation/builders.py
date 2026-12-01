"""Context builders for the ladder runs (docs/evaluation.md §1).

Every builder has the signature ``build(fixture, budget) -> Pack`` and must respect the budget.

- C0: whole files ranked by BM25 against the error text (a plain agent's keyword search).
- C1: graph expansion from the anchors, packed naively (whole functions, nearest first).
- C2: the Stage C bundle builder (`repobridge.context`): expansion + budgeted bundle.
"""

import math
import re
from collections import Counter

from repobridge.core import ids
from repobridge.evaluation.fixture import Fixture
from repobridge.evaluation.pack import FILE_PREFIX, Pack, PackItem
from repobridge.evaluation.score import CODE_KINDS
from repobridge.evaluation.tokens import count_tokens

# ------------------------------------------------------------------------------------ C0: BM25

_WORD = re.compile(r"[A-Za-z][a-z]*|[0-9]+")


def bm25_terms(text: str) -> list[str]:
    """Lower-cased word pieces; identifiers split on '_', '.', and camelCase."""
    return [w.lower() for w in _WORD.findall(text) if len(w) > 1]


def bm25_rank(query: str, docs: dict[str, str], k1: float = 1.5, b: float = 0.75) -> list[str]:
    """Return doc keys ranked by Okapi BM25 score (ties broken by key, so runs are stable)."""
    terms = {k: Counter(bm25_terms(v)) for k, v in docs.items()}
    n = len(docs)
    avg_len = sum(sum(t.values()) for t in terms.values()) / max(n, 1)
    q = set(bm25_terms(query))
    df = {w: sum(1 for t in terms.values() if w in t) for w in q}
    scores = {}
    for key, tf in terms.items():
        length = sum(tf.values())
        s = 0.0
        for w in q:
            if not tf[w]:
                continue
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * length / avg_len))
        scores[key] = s
    return sorted(scores, key=lambda k: (-scores[k], k))


def build_c0(fx: Fixture, budget: int) -> Pack:
    pack = Pack("C0", budget)
    for path in bm25_rank(fx.query, fx.files):
        src = fx.files[path]
        pack.add(PackItem(FILE_PREFIX + path, src, count_tokens(src)))
    return pack


# ------------------------------------------------------------------- C1: naive graph expansion


def entity_source(fx: Fixture, entity) -> str:
    lines = fx.files[entity.path].splitlines()
    return "\n".join(lines[entity.span.start_line - 1 : entity.span.end_line])


def build_c1(fx: Fixture, budget: int, depth: int = 3) -> Pack:
    pack = Pack("C1", budget)
    distance: dict[str, int] = {}
    entities = {}
    for anchor in fx.anchors:
        start = fx.graph.entity(anchor)
        nodes, edges = fx.graph.ego_graph(anchor, k=depth)
        # Hop distance from this anchor, over the undirected call edges returned.
        adj: dict[str, set[str]] = {}
        for g in edges:
            adj.setdefault(g.src, set()).add(g.dst)
            adj.setdefault(g.dst, set()).add(g.src)
        frontier, dist = [start.entity_id], {start.entity_id: 0}
        while frontier:
            nxt = []
            for node in frontier:
                for other in adj.get(node, ()):
                    if other not in dist:
                        dist[other] = dist[node] + 1
                        nxt.append(other)
            frontier = nxt
        for e in nodes:
            if e.kind in CODE_KINDS:
                entities[e.qualified_name] = e
                d = dist.get(e.entity_id, depth + 1)
                distance[e.qualified_name] = min(distance.get(e.qualified_name, d), d)
    for name in sorted(entities, key=lambda n: (distance[n], n)):
        src = entity_source(fx, entities[name])
        pack.add(PackItem(name, src, count_tokens(src)))
    return pack


# ------------------------------------------------------------------------ C2: Stage C bundle


def build_c2(fx: Fixture, budget: int, depth: int = 3) -> Pack:
    """Stage C: demand-driven expansion + budgeted bundle with fidelity and placement."""
    from repobridge.context import build_bundle, expand, resolve_anchors

    anchors = resolve_anchors(fx.graph, names=fx.anchors)
    built = build_bundle(fx.graph, expand(fx.graph, anchors.entities, max_depth=depth), budget)
    pack = Pack("C2", budget, unresolved=list(built.bundle.unresolved))
    for item in built.bundle.items:
        name = ids.parse_entity_id(item.ref)[1]
        pack.items.append(
            PackItem(name, built.texts[item.ref], item.tokens, fidelity=item.fidelity.value)
        )
    pack.excluded = [ids.parse_entity_id(r)[1] for r in built.bundle.excluded]
    return pack


BUILDERS = {"C0": build_c0, "C1": build_c1, "C2": build_c2}

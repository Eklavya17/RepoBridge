"""L3: anchors, demand-driven expansion and the budgeted ContextBundle builder (Stage C).

    anchors = resolve_anchors(graph, names=["tests/test_checkout.py::test_x"], traceback=tb)
    expansion = expand(graph, anchors.entities, max_depth=3, max_nodes=200)
    built = build_bundle(graph, expansion, token_budget=6000, question="Why is rate None?")
    print(built.render())

Observation masking (`masking.py`) belongs to Stage D.
"""

from repobridge.context.anchors import Anchors, entity_at, resolve_anchors
from repobridge.context.bundle import BuiltBundle, build_bundle
from repobridge.context.expansion import Expansion, expand

__all__ = [
    "Anchors",
    "BuiltBundle",
    "Expansion",
    "build_bundle",
    "entity_at",
    "expand",
    "resolve_anchors",
]

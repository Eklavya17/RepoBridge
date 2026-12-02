"""Stage C: anchors, demand-driven expansion and the budgeted bundle on cross_file_none."""

from pathlib import Path

import pytest

from repobridge.context import build_bundle, entity_at, expand, resolve_anchors
from repobridge.context.anchors import frames
from repobridge.context.bundle import signature_text
from repobridge.context.expansion import ANCHOR, CONTEXT, FEEDER, SPINE
from repobridge.core import ids
from repobridge.core.schemas import ContextBundle, Fidelity, ItemRole
from repobridge.evaluation import load_fixture

FIXTURE = Path(__file__).resolve().parents[2] / "testing" / "fixtures" / "cross_file_none"
TEST = "tests.test_checkout.test_checkout_without_discount"
CRASH = "shop.pricing.apply_rate"


@pytest.fixture(scope="module")
def graph():
    return load_fixture(FIXTURE).graph


def names(eids):
    return [ids.parse_entity_id(e)[1] for e in eids]


# ------------------------------------------------------------------------------------ anchors


def test_entity_at_finds_innermost_function(graph):
    e = graph.entity(CRASH)
    assert entity_at(graph, "shop/pricing.py", e.span.start_line).qualified_name == CRASH
    assert (
        entity_at(graph, "/abs/checkout/shop/pricing.py", e.span.end_line).qualified_name == CRASH
    )
    assert entity_at(graph, "shop/pricing.py", 1) is None  # module docstring


def test_frames_parse_python_and_pytest_tracebacks():
    tb = 'File "shop/pricing.py", line 11, in apply_rate\nshop/config.py:4: TypeError'
    assert frames(tb) == [("shop/pricing.py", 11), ("shop/config.py", 4)]


def test_resolve_anchors_from_pytest_id_and_traceback(graph):
    line = graph.entity(CRASH).span.start_line + 1
    a = resolve_anchors(
        graph,
        names=["tests/test_checkout.py::test_checkout_without_discount", "no.such.thing"],
        traceback=f'File "shop/pricing.py", line {line}, in apply_rate',
    )
    assert [e.qualified_name for e in a.entities] == [TEST, CRASH]
    assert a.unresolved == ["no.such.thing"]


# ---------------------------------------------------------------------------------- expansion


@pytest.fixture(scope="module")
def expansion(graph):
    anchors = resolve_anchors(graph, names=[TEST, CRASH]).entities
    return expand(graph, anchors, max_depth=3)


def test_spine_is_test_to_crash_chain(expansion):
    assert names(expansion.spine) == [
        TEST,
        "shop.checkout.run_checkout",
        "shop.pricing.total_price",
        CRASH,
    ]


def test_feeders_reach_far_root_cause_and_parser(expansion):
    kinds = {ids.parse_entity_id(i)[1]: n.kind for i, n in expansion.nodes.items()}
    assert kinds[TEST] == ANCHOR and kinds["shop.pricing.total_price"] == SPINE
    assert kinds["shop.discount.lookup_rate"] == FEEDER
    assert kinds["shop.config.parse"] == FEEDER  # 5 hops from the test, 3 from the spine
    assert kinds["shop.pricing.PriceEngine.quote"] == CONTEXT
    assert "shop.legacy_pricing.apply_rate_legacy" not in kinds  # look-alike, not connected


def test_unresolved_calls_are_listed_not_guessed(expansion):
    assert "unresolved:settings.get" in expansion.unresolved
    assert "unresolved:json.loads" in expansion.unresolved


def test_reading_order_follows_the_value_path(expansion):
    order = names(expansion.reading_order())
    assert order[:2] == [TEST, CRASH]  # anchors first
    path = [
        "shop.discount.resolve_rate",
        "shop.config.load",
        "shop.config.parse",
        "shop.discount.lookup_rate",
    ]
    assert [order.index(n) for n in path] == sorted(order.index(n) for n in path)
    assert order[-1] == "shop.pricing.PriceEngine.quote"  # context last


def test_max_nodes_truncates(graph):
    anchors = resolve_anchors(graph, names=[TEST, CRASH]).entities
    small = expand(graph, anchors, max_nodes=5)
    assert len(small.nodes) == 5 and small.truncated


# ------------------------------------------------------------------------------------- bundle


def test_signature_text():
    assert (
        signature_text(["def f(a,", "      b):", "    return a"]) == "def f(a,\n      b):\n    ..."
    )


def test_bundle_is_a_valid_contract_within_budget(graph, expansion):
    built = build_bundle(graph, expansion, token_budget=300, question="Why is rate None?")
    b = built.bundle
    assert isinstance(b, ContextBundle) and b.tokens_used <= 300
    ContextBundle.from_dict(b.to_dict())  # round-trips through validation
    assert b.items[0].role is ItemRole.ANCHOR
    assert "unresolved:settings.get" in b.unresolved
    assert built.render().rstrip().endswith("Why is rate None?")  # question last


def test_tight_budget_degrades_to_signatures_before_excluding(graph, expansion):
    roomy = build_bundle(graph, expansion, token_budget=10_000).bundle
    tight = build_bundle(graph, expansion, token_budget=180).bundle
    assert all(i.fidelity is Fidelity.FULL for i in roomy.items) and not roomy.excluded
    assert any(i.fidelity is Fidelity.SIGNATURE for i in tight.items)
    assert len(tight.items) == len(roomy.items) and not tight.excluded
    tiny = build_bundle(graph, expansion, token_budget=40).bundle
    assert tiny.excluded and tiny.tokens_used <= 40
    assert tiny.items[0].role is ItemRole.ANCHOR  # highest priority survives

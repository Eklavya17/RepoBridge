"""Root-cause scoring for end-to-end runs, and the fixtures' own ground truth."""

import tomllib
from pathlib import Path

import pytest

from repobridge.context.anchors import parse_traceback
from repobridge.core import ids
from repobridge.evaluation.end_to_end import changed_lines, names_match, score_attempt
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository
from repobridge.pipeline.thin_slice import failed_tests
from repobridge.verification.runners import Edit, Sandbox

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = sorted((ROOT / "testing" / "fixtures").glob("*/ground_truth.toml"))

ROOT_FIX = """--- a/shop/discount.py
+++ b/shop/discount.py
@@ -16,7 +16,7 @@


 def lookup_rate(settings):
-    return settings.get("discount")
+    return settings.get("discount", 0)


 def resolve_rate(settings_text):
"""
CRASH_GUARD = """--- a/shop/pricing.py
+++ b/shop/pricing.py
@@ -8,6 +8,7 @@


 def apply_rate(amount, rate):
+    rate = rate if rate is not None else 0.0
     return round(amount * (1 - rate), 2)


"""


@pytest.fixture(scope="module")
def shop():
    store = GraphStore()
    store.save(
        index_repository(
            ROOT / "testing/fixtures/cross_file_none/repo", ids.make_snapshot("a" * 40)
        )
    )
    gt = tomllib.loads((ROOT / "testing/fixtures/cross_file_none/ground_truth.toml").read_text())
    return Graph(store), gt


def test_changed_lines_of_replacement_and_insertion():
    assert changed_lines(ROOT_FIX) == {"shop/discount.py": {19}}
    assert changed_lines(CRASH_GUARD) == {"shop/pricing.py": {10}}


@pytest.mark.parametrize(
    "predicted,ok",
    [
        ("shop.discount.lookup_rate", True),
        ("shop/discount.lookup_rate", True),
        ("shop/discount.py.lookup_rate", True),
        ("lookup_rate", True),
        ("shop/discount.py:lookup_rate", True),
        ("shop/discount.py::lookup_rate", True),
        ("shop.pricing.apply_rate", False),
        ("", False),
    ],
)
def test_names_match(predicted, ok):
    assert names_match(predicted, "shop.discount.lookup_rate") is ok


def test_root_cause_fix_vs_crash_site_guard(shop):
    graph, gt = shop
    good = score_attempt(graph, gt, "shop/discount.lookup_rate", ROOT_FIX)
    assert good["root_cause_named"] and good["root_cause_touched"] and not good["crash_site_only"]
    guard = score_attempt(graph, gt, "shop.pricing.apply_rate", CRASH_GUARD)
    assert not guard["root_cause_touched"] and guard["crash_site_only"]
    assert guard["patched_entities"] == ["shop.pricing.apply_rate"]


@pytest.mark.parametrize("gt_path", FIXTURES, ids=lambda p: p.parent.name)
def test_fixture_bug_and_recorded_fix(gt_path):
    """Each fixture's target test fails with the recorded error, and its recorded fix makes
    every test in the fixture pass."""
    gt = tomllib.loads(gt_path.read_text(encoding="utf-8"))
    parts = gt["task"]["test"].split(".")
    node = "/".join(parts[:2]) + ".py::" + "::".join(parts[2:])
    with Sandbox(gt_path.parent / "repo") as box:
        before = box.run_tests(node)
        assert not before.passed
        failure = parse_traceback(before.output, box.root)
        assert failure.error_type == gt["task"]["error"].split(":")[0]
        fix = gt["fix"]
        box.apply_edits([Edit(fix["path"], fix["search"], fix["replace"])])
        assert failed_tests(box.run_tests()) == []


# ------------------------------------------------- replay of the first fixture run (I1)

CASSETTE = ROOT / "tests" / "cassettes" / "e2e_fixtures.json"
# Recorded 2026-12-01 with depth 3, exact call resolution (no name matching), no handoff.
I1_EXPECTED = {
    # (fixture, context, budget): (resolved, root_cause_touched)
    ("cross_file_none", "graph", "6000"): (True, True),
    ("cross_file_none", "files", "6000"): (True, False),
    ("method_on_object", "graph", "6000"): (False, False),
    ("method_on_object", "files", "6000"): (True, False),
    ("off_by_one_page", "graph", "6000"): (False, False),
    ("off_by_one_page", "files", "6000"): (True, True),
    ("sibling_branch_none", "graph", "6000"): (True, True),
    ("deep_chain_none", "files", "frac:0.4"): (False, False),
}


@pytest.mark.parametrize("key", sorted(I1_EXPECTED), ids=lambda k: "-".join(k))
def test_i1_fixture_run_replays(key, tmp_path):
    import importlib.util

    from repobridge.agents.llm import ReplayClient
    from repobridge.pipeline.thin_slice import run_thin_slice

    spec = importlib.util.spec_from_file_location(
        "run_end_to_end", ROOT / "testing" / "runners" / "run_end_to_end.py"
    )
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)

    fixture, context, budget = key
    gt_path = ROOT / "testing" / "fixtures" / fixture / "ground_truth.toml"
    gt = tomllib.loads(gt_path.read_text(encoding="utf-8"))
    repo = gt_path.parent / "repo"
    clients = [ReplayClient(str(CASSETTE), model=m) for m in ("qwen2.5:1.5b", "gemma4:e4b")]
    rec = run_thin_slice(
        repo,
        runner.node_id(gt["task"]["test"]),
        clients,
        context=context,
        budget=runner.resolve_budget(budget, repo),
        depth=3,
        name_match=False,
        handoff="none",
        snapshot=runner.SNAP,
        ground_truth=gt,
    )
    assert rec["status"] != "llm_error", rec.get("error")
    assert (rec["resolved"], rec["score"]["root_cause_touched"]) == I1_EXPECTED[key]


# --------------------------------------- replay of the I2/I3 run with the traced pack (R2)

CASSETTE_I3 = ROOT / "tests" / "cassettes" / "e2e_i2_i3.json"
# Recorded 2026-12-02: depth 6, name matching, handoff "diagnosis".
I3_EXPECTED = {
    # (fixture, context, budget): (trace origin, resolved, root_cause_touched)
    ("method_on_object", "traced", "frac:0.6"): ("billing.catalog.Catalog.lookup", True, True),
    ("method_on_object", "graph", "frac:0.6"): ("", False, False),
    ("sibling_branch_none", "traced", "frac:0.6"): ("report.money.currency_of", True, True),
}


@pytest.mark.parametrize("key", sorted(I3_EXPECTED), ids=lambda k: "-".join(k))
def test_i3_traced_run_replays(key):
    import importlib.util

    from repobridge.agents.llm import ReplayClient
    from repobridge.pipeline.thin_slice import run_thin_slice

    spec = importlib.util.spec_from_file_location(
        "run_end_to_end", ROOT / "testing" / "runners" / "run_end_to_end.py"
    )
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)

    fixture, context, budget = key
    gt_path = ROOT / "testing" / "fixtures" / fixture / "ground_truth.toml"
    gt = tomllib.loads(gt_path.read_text(encoding="utf-8"))
    repo = gt_path.parent / "repo"
    clients = [ReplayClient(str(CASSETTE_I3), model=m) for m in ("qwen2.5:1.5b", "gemma4:e4b")]
    rec = run_thin_slice(
        repo,
        runner.node_id(gt["task"]["test"]),
        clients,
        context=context,
        budget=runner.resolve_budget(budget, repo),
        snapshot=runner.SNAP,
        ground_truth=gt,
        handoff="diagnosis",
    )
    assert rec["status"] != "llm_error", rec.get("error")
    origin = rec.get("trace", {}).get("origin", "")
    assert (origin, rec["resolved"], rec["score"]["root_cause_touched"]) == I3_EXPECTED[key]

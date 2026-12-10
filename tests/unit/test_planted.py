"""Planted-bug generator: mutation operators, the reverse fix, and line mapping (no test suites
are run; the search itself runs on the VM)."""

import ast
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "make_planted", ROOT / "testing/planted/make_planted.py"
)
mp = importlib.util.module_from_spec(spec)
sys.modules["make_planted"] = mp
spec.loader.exec_module(mp)

SOURCE = """\
def price(settings, items):
    rate = settings.get("discount", 0)
    label = settings["currency"]
    total = subtotal(items, rate)
    name = settings.get("name") or "guest"
    if rate is None:
        rate = 0
    if total < 10:
        return None
    if total > 100:
        return total * 2
    return total


def other(rate):
    if rate is None:
        rate = 0
    return rate
"""


def ops_for(source=SOURCE, callees=frozenset({"subtotal"})):
    tree = ast.parse(source)
    fn = tree.body[0]
    return mp.mutations_in(fn, source, "shop/price.py", "shop.price.price", set(callees))


def by_op(muts):
    out = {}
    for m in muts:
        out.setdefault(m.operator, []).append(m)
    return out


def test_every_operator_finds_its_pattern():
    found = by_op(ops_for())
    assert set(found) == {
        "get_no_default",
        "key_casing",
        "swapped_args",
        "or_default_removed",
        "none_check_removed",
        "off_by_one",
        "return_none",
    }
    assert found["get_no_default"][0].new == '    rate = settings.get("discount")\n'
    assert found["key_casing"][0].new == "    label = settings['Currency']\n"
    assert found["swapped_args"][0].new == "    total = subtotal(rate, items)\n"
    assert found["or_default_removed"][0].new == '    name = settings.get("name")\n'
    assert [m.new for m in found["off_by_one"]] == [
        "    if total <= 10:\n",
        "    if total >= 100:\n",
    ]
    rn = found["none_check_removed"][0]
    assert (rn.start, rn.end, rn.new) == (6, 7, "")
    # only value returns become None; `return None` itself is left alone
    assert {m.start for m in found["return_none"]} == {11, 12}


def test_swaps_only_calls_the_graph_resolves():
    assert "swapped_args" not in by_op(ops_for(callees=frozenset()))


def test_nested_functions_are_not_mutated_as_part_of_the_outer_one():
    src = "def outer(d):\n    def inner(x):\n        return x.get('k', 1)\n    return inner(d)\n"
    fn = ast.parse(src).body[0]
    assert mp.mutations_in(fn, src, "a.py", "a.outer", set()) == []


@pytest.mark.parametrize("op", ["get_no_default", "none_check_removed", "key_casing"])
def test_the_fix_reverses_the_mutation_and_is_unique(op):
    m = by_op(ops_for())[op][0]
    mutated = mp.apply_mutation(SOURCE, m)
    search, replace = mp.make_fix(SOURCE, m)
    assert mutated.count(search) == 1
    assert mutated.replace(search, replace, 1) == SOURCE


def test_fix_context_grows_until_unique():
    # `if rate is None:` / `rate = 0` appears twice; deleting the first needs context to locate
    m = by_op(ops_for())["none_check_removed"][0]
    search, _ = mp.make_fix(SOURCE, m)
    assert search.count("\n") >= 1 and SOURCE.count(search) <= 1


def test_apply_refuses_a_changed_file():
    m = by_op(ops_for())["key_casing"][0]
    with pytest.raises(ValueError):
        mp.apply_mutation(SOURCE.replace("currency", "money"), m)


def test_line_mapping_after_a_deletion():
    m = by_op(ops_for())["none_check_removed"][0]  # lines 6-7 deleted
    assert mp.line_in_original(m, "shop/price.py", 5) == 5
    assert mp.line_in_original(m, "shop/price.py", 6) == 8  # mutated line 6 was line 8
    assert mp.line_in_original(m, "other.py", 6) == 6


def test_node_id_from_a_test_entity():
    t = SimpleNamespace(
        path="toolz/tests/test_itertoolz.py",
        qualified_name="toolz.tests.test_itertoolz.TestX.test_y",
    )
    assert mp.node_id(t) == "toolz/tests/test_itertoolz.py::TestX::test_y"


def test_summary_lines():
    out = "PASSED tests/a.py::test_x\nFAILED tests/a.py::test_y[1-2] - assert 1 == 2\nERROR tests/b.py::t"
    s = mp.summary(out)
    assert s["PASSED"] == {"tests/a.py::test_x"}
    assert s["FAILED"] == {"tests/a.py::test_y[1-2]"}
    assert s["ERROR"] == {"tests/b.py::t"}


def test_ground_truth_parses_as_toml():
    import tomllib

    m = by_op(ops_for())["get_no_default"][0]
    search, replace = mp.make_fix(SOURCE, m)
    case = {
        "id": "01_shop_get_no_default",
        "repo": "shop",
        "url": "https://example.invalid/shop",
        "commit": "a" * 40,
        "mutation": mp.asdict(m),
        "depth": 3,
        "bucket": "deep",
        "failure_kind": "crash",
        "node_id": "tests/test_price.py::test_price",
        "test": "tests.test_price.test_price",
        "error": "TypeError: unsupported operand type(s) for -: 'int' and 'NoneType'",
        "crash_site": "shop.pricing.apply_rate",
        "failing_tests": 2,
        "tests_run": 5,
        "fix": {"path": m.path, "search": search, "replace": replace},
    }
    gt = tomllib.loads(mp.ground_truth(case, 527))
    assert gt["root_cause"]["entity"] == "shop.price.price"
    assert gt["task"]["node_id"] == "tests/test_price.py::test_price"
    assert gt["fix"]["search"] == search
    assert gt["required_entities"][0] == "shop.pricing.apply_rate"

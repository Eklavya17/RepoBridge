"""Observed values and deterministic narrowing for the I3 tracer (no LLM)."""

import ast
from pathlib import Path

import pytest

from repobridge.agents.coordinator import start_entity
from repobridge.agents.scout import CALLER, build_scout_pack
from repobridge.context.anchors import parse_traceback
from repobridge.context.sources import (
    RETURN,
    argument_criterion,
    crash_criterion,
    frames_of,
    sources,
)
from repobridge.core import ids
from repobridge.evaluation import load_fixture
from repobridge.graph.slicing import backward_slice
from repobridge.verification.runners import Sandbox

FIXTURES = Path(__file__).resolve().parents[2] / "testing" / "fixtures"


@pytest.fixture(scope="module")
def loaded():
    cache = {}

    def get(name):
        if name not in cache:
            fx = load_fixture(FIXTURES / name)
            failure = parse_traceback(fx.traceback, fx.root)
            cache[name] = (fx, failure, start_entity(fx.graph, failure), fx.observed())
        return cache[name]

    return get


def crash(loaded, name):
    fx, failure, entity, observed = loaded(name)
    return crash_criterion(fx.graph, entity, failure.summary, frames_of(entity, observed))


def qualified(fx, ids_):
    return sorted(fx.graph.entity(i).qualified_name for i in ids_)


def test_values_are_recorded_per_frame_and_the_repo_is_not_touched(loaded):
    fx, _, _, observed = loaded("deep_chain_none")
    assert observed[-1].function == "check"
    assert observed[-1].values == {"kind": "'payment'", "value": "20.0", "limit": "None"}
    with Sandbox(fx.root) as box:
        before = sorted(p.name for p in box.root.rglob("*.py"))
        result, frames = box.run_with_values(fx.node_id)
        assert not result.passed and frames
        assert sorted(p.name for p in box.root.rglob("*.py")) == before
        passing, none = box.run_with_values("tests/test_handlers.py::test_refund_within_limit")
        assert passing.passed and none == []


def test_object_addresses_are_removed(loaded):
    _, _, _, observed = loaded("method_on_object")
    assert " at 0x" not in str(observed)


def test_the_none_variable_is_found_and_its_source_is_the_only_callee(loaded):
    fx, _, entity, _ = loaded("deep_chain_none")
    criterion = crash(loaded, "deep_chain_none")
    assert criterion.names == {"limit"}
    assert qualified(fx, sources(fx.graph, entity, criterion).callees) == [
        "app.rules.threshold_for"
    ]


def test_no_none_variable_means_the_call_on_the_line(loaded):
    fx, _, entity, _ = loaded("method_on_object")
    criterion = crash(loaded, "method_on_object")
    assert criterion.names == frozenset() and criterion.call_lines
    got = sources(fx.graph, entity, criterion)
    assert qualified(fx, got.callees) == ["billing.pricer.Pricer.unit_price"]
    assert got.params == frozenset()  # so callers are not offered
    pack = build_scout_pack(fx.graph, entity, ids.new_id("WO", "x"), 2000, narrowed=got)
    assert all(o.answer != CALLER for o in pack.options.values())


def test_argument_in_the_caller_is_traced_to_its_source(loaded):
    fx, _, entity, observed = loaded("misleading_keyerror")
    caller = fx.graph.entity("sheets.report.build_report")
    criterion = argument_criterion(
        fx.graph, caller, entity, frozenset({"row"}), frames_of(caller, observed)
    )
    assert criterion.names == {"row"}
    assert "sheets.loader.read_rows" in qualified(fx, sources(fx.graph, caller, criterion).callees)


def test_return_criterion_and_unknown_slice(loaded):
    fx, _, _, _ = loaded("deep_chain_none")
    e = fx.graph.entity("app.config.limit")
    assert qualified(fx, sources(fx.graph, e, RETURN).callees) == ["app.config.settings"]
    leaf = fx.graph.entity("app.config.settings")
    assert sources(fx.graph, leaf, RETURN).callees == frozenset()


def test_changing_a_variable_in_place_defines_it(loaded):
    fx, _, _, _ = loaded("sibling_branch_none")
    e = fx.graph.entity("report.pipeline.summarize")  # totals[code] = ...
    got = sources(fx.graph, e, RETURN)
    assert "report.money.currency_of" in qualified(fx, got.callees)
    assert got.params == {"records"}


@pytest.mark.parametrize(
    "change", ["x[k] = v", "x.a = v", "x.a[k] = v", "x[k] += v", "x.append(v)", "x.a.add(v)"]
)
def test_in_place_changes(change):
    body = ["x = new()", "v = make()", change, "return x"]
    func = ast.parse("def f(k):" + "".join(f"{chr(10)}    {line}" for line in body))
    assert 3 in backward_slice(func.body[0], "return").lines


def test_unresolvable_arguments_give_no_criterion(loaded):
    fx, _, entity, _ = loaded("misleading_keyerror")
    caller = fx.graph.entity("sheets.report.build_report")
    assert argument_criterion(fx.graph, caller, entity, frozenset({"no_such_param"})) is None


def test_values_appear_in_the_pack(loaded):
    fx, _, entity, observed = loaded("deep_chain_none")
    values = dict(frames_of(entity, observed)[-1].values)
    pack = build_scout_pack(fx.graph, entity, ids.new_id("WO", "x"), 2000, values=values)
    assert "- limit = None" in pack.text

"""I3 first slice: backward value tracing with a scripted model (no LLM)."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from repobridge.agents.coordinator import start_entity, trace_origin
from repobridge.agents.llm import LLMReply, ReplayClient
from repobridge.agents.scout import CALLEE, CALLER, CREATED, UNKNOWN, build_scout_pack
from repobridge.context.anchors import parse_traceback
from repobridge.context.prompt import graph_context
from repobridge.core import ids
from repobridge.core.schemas import Status, Summary
from repobridge.evaluation import load_fixture
from repobridge.memory.summaries import SummaryStore

FIXTURES = Path(__file__).resolve().parents[2] / "testing" / "fixtures"


class Scripted:
    """Answers each call with the next reply and keeps the prompts."""

    model = "scripted"

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def complete(self, system, user, schema=None):
        self.prompts.append(user)
        return LLMReply(json.dumps(self.replies.pop(0)), self.model, 100, 20, 0.1)


@pytest.fixture(scope="module")
def fx():
    return load_fixture(FIXTURES / "cross_file_none")


@pytest.fixture(scope="module")
def failure(fx):
    return parse_traceback(fx.traceback, fx.root)


def line(fx, name):
    return fx.graph.entity(name).span.start_line


def reply(fx, name, answer, target=""):
    return {"why": "because", "lines": [line(fx, name)], "answer": answer, "target": target}


def full_chain(fx):
    return [
        reply(fx, "shop.pricing.apply_rate", CALLER, "shop.pricing.total_price"),
        reply(fx, "shop.pricing.total_price", CALLEE, "shop.discount.resolve_rate"),
        reply(fx, "shop.discount.resolve_rate", CALLEE, "lookup_rate"),  # a suffix is enough
        reply(fx, "shop.discount.lookup_rate", CREATED),
    ]


def names(fx, trace):
    return [fx.graph.entity(i).qualified_name for i in trace.chain]


def test_follows_the_value_to_its_origin(fx, failure):
    assert start_entity(fx.graph, failure).qualified_name == "shop.pricing.apply_rate"
    client = Scripted(*full_chain(fx))
    trace = trace_origin(fx.graph, failure, client)
    assert trace.stopped == CREATED
    assert fx.graph.entity(trace.origin).qualified_name == fx.root_cause
    assert names(fx, trace) == [
        "shop.pricing.apply_rate",
        "shop.pricing.total_price",
        "shop.discount.resolve_rate",
        "shop.discount.lookup_rate",
    ]
    assert trace.calls == 4 and trace.unsupported == []
    assert "shop.discount.lookup_rate" in client.prompts[2]


def test_prompt_does_not_contain_ground_truth_functions_before_they_are_reached(fx, failure):
    client = Scripted(*full_chain(fx))
    trace_origin(fx.graph, failure, client)
    assert "lookup_rate" not in client.prompts[0]


def test_bad_target_is_retried_once_with_the_reason(fx, failure):
    bad = reply(fx, "shop.pricing.apply_rate", CALLEE, "shop.made_up")
    client = Scripted(bad, *full_chain(fx))
    trace = trace_origin(fx.graph, failure, client)
    assert trace.stopped == CREATED and trace.calls == 5
    assert "shop.made_up" in trace.steps[0].rejected[0]
    assert "rejected" in client.prompts[1]


def test_lines_outside_the_function_twice_stop_the_trace_as_unsupported(fx, failure):
    bad = {"why": "x", "lines": [9999], "answer": CREATED, "target": ""}
    trace = trace_origin(fx.graph, failure, Scripted(bad, bad))
    assert trace.stopped == "rejected" and trace.origin is None
    assert len(trace.unsupported) == 1 and "9999" in trace.unsupported[0]


def test_a_function_is_not_examined_twice(fx, failure):
    back = reply(fx, "shop.pricing.total_price", CALLEE, "shop.pricing.apply_rate")
    trace = trace_origin(fx.graph, failure, Scripted(full_chain(fx)[0], back, back))
    assert trace.stopped == "rejected"
    assert len(trace.chain) == len(set(trace.chain))


def test_cannot_tell_and_step_limit_stop_without_an_origin(fx, failure):
    unknown = {"why": "", "lines": [], "answer": UNKNOWN, "target": ""}
    assert trace_origin(fx.graph, failure, Scripted(unknown)).stopped == UNKNOWN
    trace = trace_origin(fx.graph, failure, Scripted(*full_chain(fx)), max_steps=2)
    assert trace.stopped == "step_limit" and trace.origin is None and trace.calls == 2


def test_summaries_are_reused_on_the_same_snapshot(fx, failure):
    store = SummaryStore()
    first = trace_origin(fx.graph, failure, Scripted(*full_chain(fx)), summaries=store)
    again = trace_origin(fx.graph, failure, Scripted(), summaries=store)  # no replies left
    assert again.calls == 0 and again.origin == first.origin
    assert all(s.reused for s in again.steps)


def test_a_changed_fingerprint_or_low_status_blocks_reuse(fx, failure):
    store = SummaryStore()
    trace_origin(fx.graph, failure, Scripted(*full_chain(fx)), summaries=store)
    for key, s in list(store._by_key.items()):
        store.put(replace(s, fingerprints={e: ids.fingerprint("changed") for e in s.fingerprints}))
        assert store._by_key[key].status is Status.CHECKED
    trace = trace_origin(fx.graph, failure, Scripted(*full_chain(fx)), summaries=store)
    assert trace.calls == 4
    assert isinstance(next(iter(store._by_key.values())), Summary)


def test_scout_pack_respects_its_budget(fx):
    e = fx.graph.entity("shop.pricing.total_price")
    pack = build_scout_pack(fx.graph, e, ids.new_id("WO", "x"), 2000)
    assert "shop.discount.resolve_rate" in pack.callees
    assert build_scout_pack(fx.graph, e, ids.new_id("WO", "x"), 10) is None
    small = build_scout_pack(fx.graph, e, ids.new_id("WO", "x"), pack.bundle.tokens_used - 1)
    assert small.bundle.excluded and small.bundle.tokens_used < pack.bundle.tokens_used


def test_pinned_chain_is_in_full_source_under_a_tight_budget(fx, failure):
    trace = trace_origin(fx.graph, failure, Scripted(*full_chain(fx)))
    budget = round(fx.repo_tokens() * 0.4)
    plain = graph_context(fx.graph, fx.node_id, fx.traceback, budget=budget)
    pinned = graph_context(fx.graph, fx.node_id, fx.traceback, budget=budget, pinned=trace.pins)
    head = "### shop.discount.lookup_rate  ("
    assert "full)" in next(x for x in pinned.text.splitlines() if x.startswith(head))
    assert pinned.tokens <= budget and plain.tokens <= budget


def test_recorded_gemma_traces_replay():
    cassette = FIXTURES.parents[1] / "tests" / "cassettes" / "trace_fixtures.json"
    for name in ("cross_file_none", "method_on_object"):
        fx = load_fixture(FIXTURES / name)
        failure = parse_traceback(fx.traceback, fx.root)
        trace = trace_origin(fx.graph, failure, ReplayClient(cassette, "gemma4:e4b"))
        assert fx.graph.entity(trace.origin).qualified_name == fx.root_cause

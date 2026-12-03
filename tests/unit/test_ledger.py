"""I4 D.1–D.3: append-only ledger, evidence store, observation masking, prompt rendering."""

import json
import sqlite3
from pathlib import Path

import pytest

from repobridge.agents.coordinator import trace_origin
from repobridge.agents.llm import LLMReply
from repobridge.context.anchors import parse_traceback
from repobridge.context.masking import Observation, fit, mask
from repobridge.context.tokens import count_tokens
from repobridge.core import ids
from repobridge.core.schemas import MAX_DIGEST_CHARS, LedgerSection, Status
from repobridge.evaluation import load_fixture
from repobridge.memory.evidence import EvidenceStore, make_digest
from repobridge.memory.ledger import Ledger, render

FIXTURES = Path(__file__).resolve().parents[2] / "testing" / "fixtures"
INV = "INV-test"
TASK = "TASK-test"
SNAP = "a" * 40
P, S, X = LedgerSection.PLAN, LedgerSection.STRATEGY, LedgerSection.EXECUTION


# --------------------------------------------------------------------------- D.1 ledger


def test_events_round_trip_in_order_and_filter(tmp_path):
    path = tmp_path / "ledger.sqlite"
    led = Ledger(path)
    q = led.record(INV, P, "question_opened", "coord", payload={"question": "where?"})
    led.record(INV, X, "ran_test", "runner", refs=(q.event_id,))
    led.record("INV-other", P, "question_opened", "coord")
    led.close()

    led = Ledger(path)  # survives reopening
    got = led.events(INV)
    assert [e.type for e in got] == ["question_opened", "ran_test"]
    assert got[0] == q and got[1].refs == (q.event_id,)
    assert [e.type for e in led.events(INV, section=X)] == ["ran_test"]
    assert led.events(INV, type="question_opened") == [q]
    assert got[0].event_id == ids.new_id("LE", f"{INV}|0")  # fixed by position


@pytest.mark.parametrize(
    "sql", ["UPDATE ledger SET type = 'x'", "DELETE FROM ledger", "DELETE FROM ledger WHERE 1"]
)
def test_nothing_is_ever_changed_or_deleted(sql):
    led = Ledger()
    led.record(INV, P, "question_opened", "coord")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        with led.conn:
            led.conn.execute(sql)
    assert led.count(INV) == 1


def test_an_event_id_cannot_be_reused():
    led = Ledger()
    e = led.record(INV, P, "question_opened", "coord")
    with pytest.raises(sqlite3.IntegrityError):
        led.append(e)


# --------------------------------------------------------------------------- evidence


def test_evidence_is_stored_once_and_read_back_by_id():
    store = EvidenceStore()
    a = store.put(TASK, "tracer", "line one\nline two", SNAP)
    b = store.put(TASK, "tracer", "line one\nline two", SNAP)
    assert a == b and store.count(TASK) == 1
    assert store.content(a.evidence_id) == "line one\nline two"
    assert a.digest == "line one" and a.status is Status.OBSERVED
    assert store.put(TASK, "other", "line one\nline two", SNAP).evidence_id != a.evidence_id


def test_status_changes_add_a_row_and_the_latest_wins():
    store = EvidenceStore()
    ev = store.put(TASK, "runner", "FAILED test_x", SNAP)
    store.set_status(ev.evidence_id, Status.REPRODUCED)
    assert store.get(ev.evidence_id).status is Status.REPRODUCED
    n = store.conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
    assert n == 2 and store.count() == 1
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        with store.conn:
            store.conn.execute("DELETE FROM evidence_content")


def test_digest_is_one_short_line():
    d = make_digest("\n\n   " + "word " * 100 + "\nsecond")
    assert "\n" not in d and len(d) <= MAX_DIGEST_CHARS and d.startswith("word word")
    assert make_digest("") == "(empty)"


# --------------------------------------------------------------------------- D.3 masking


def obs(n: int, size: int = 50) -> list[Observation]:
    return [
        Observation(f"EV-{i:03d}", f"result {i}", f"result {i}\n" + "x" * size, f"act {i}")
        for i in range(n)
    ]


def test_only_the_last_keep_observations_are_raw():
    blocks = mask(obs(15), keep=10)
    assert len(blocks) == 15
    assert blocks[:5] == [f"act {i} -> EV-{i:03d}: result {i}" for i in range(5)]
    assert all("xxx" in b for b in blocks[5:])


def test_fit_drops_the_oldest_and_says_so():
    blocks = fit(obs(100, size=400), max_tokens=500, keep=10)
    assert sum(count_tokens(b) + 1 for b in blocks) <= 500
    assert blocks[0].endswith("older observations not shown)")
    assert "act 99 -> EV-099:\nresult 99" in blocks[-1]


def test_a_raw_block_too_big_for_the_room_is_masked_instead():
    blocks = fit(obs(1, size=10_000), max_tokens=100)
    assert blocks == ["act 0 -> EV-000: result 0"]


# --------------------------------------------------------------------------- D.2 rendering


def test_render_shows_only_open_questions_and_hypotheses():
    led = Ledger()
    q1 = led.record(INV, P, "question_opened", "c", payload={"question": "Q1", "entity": "a.f"})
    led.record(INV, P, "question_opened", "c", payload={"question": "Q2"})
    led.record(INV, P, "question_closed", "c", refs=(q1.event_id,), payload={"answer": "x"})
    h = led.record(INV, S, "hypothesis", "c", payload={"text": "H1 rate is None"})
    led.record(INV, S, "hypothesis", "c", payload={"text": "H2 off by one"})
    led.record(INV, S, "hypothesis_refuted", "c", refs=(h.event_id,))
    led.record(INV, LedgerSection.POSTMORTEM, "lesson", "c", payload={"text": "check defaults"})
    text = render(led, INV, task="fix test_x", budget_left=1234)
    assert "Q2" in text and "Q1" not in text
    assert "H2 off by one" in text and "H1" not in text
    assert "check defaults" in text and "budget left: 1234" in text
    assert "questions open 1, closed 1" in text and "refuted 1" in text


def test_prompt_size_stays_flat_as_the_investigation_grows():
    store = EvidenceStore()
    sizes = {}
    led = Ledger()
    for turn in range(1, 301):
        ev = store.put(TASK, "scout", f"reply {turn}\n" + "detail " * 120, SNAP)
        led.record(
            INV, X, "observation", "scout", refs=(ev.evidence_id,), payload={"action": "ask"}
        )
        if turn % 3 == 0:
            led.record(INV, P, "question_opened", "c", payload={"question": f"Q{turn}"})
        if turn in (10, 50, 100, 300):
            sizes[turn] = count_tokens(render(led, INV, store, task="fix it"))
    assert all(s <= 2000 for s in sizes.values())
    assert sizes[300] - sizes[50] <= 50  # flat once the cap is reached
    text = render(led, INV, store)
    assert "reply 300\ndetail" in text  # the newest observation is raw
    assert "reply 1\n" not in text


def test_tracer_writes_its_steps_to_the_ledger():
    fx = load_fixture(FIXTURES / "cross_file_none")
    failure = parse_traceback(fx.traceback, fx.root)

    class Scripted:
        model = "scripted"

        def __init__(self, picks):
            self.picks = list(picks)

        def complete(self, system, user, schema=None):
            pick, name = self.picks.pop(0)
            options = user.split("## Options\n")[1].split("\n\n")[0].splitlines()
            choice = next(x.split(":")[0] for x in options if pick in x)
            line = fx.graph.entity(name).span.start_line
            reply = {"why": "because", "lines": [line], "choice": choice}
            return LLMReply(json.dumps(reply), self.model, 100, 20, 0.1)

    client = Scripted(
        [
            ("shop.pricing.total_price passes", "shop.pricing.apply_rate"),
            ("shop.discount.resolve_rate returns", "shop.pricing.total_price"),
            ("shop.discount.lookup_rate returns", "shop.discount.resolve_rate"),
        ]
    )
    led, store = Ledger(), EvidenceStore()
    trace = trace_origin(fx.graph, failure, client, ledger=led, evidence=store)
    events = led.events(trace.investigation)
    types = [e.type for e in events]
    assert types.count("question_opened") == types.count("question_closed") == 4
    assert types.count("observation") == 3 and types[-1] == "trace_stopped"
    closed = [e.payload["by"] for e in events if e.type == "question_closed"]
    assert closed == ["scout", "scout", "scout", "elimination"]
    assert store.count() == 3
    text = render(led, trace.investigation, store)
    assert "questions open 0, closed 4" in text


def test_tracer_without_a_ledger_is_unchanged():
    fx = load_fixture(FIXTURES / "cross_file_none")
    failure = parse_traceback(fx.traceback, fx.root)

    class Never:
        model = "never"

        def complete(self, *a, **k):
            raise AssertionError("no call expected")

    trace = trace_origin(fx.graph, failure, Never(), max_steps=0)
    assert trace.stopped == "step_limit" and trace.investigation.startswith("INV-")

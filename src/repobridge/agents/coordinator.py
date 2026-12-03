"""Question frontier (I3, first slice): follow a wrong value backward, one function at a time.

Starts at the innermost in-repo frame of the failing test's traceback. Each step asks one scout
question about one function. An accepted answer either stops (``created_here``) or names the next
function. Plain code decides everything except the answer itself: choices offered, the gate, one
retry, no function examined twice, and a step limit. Accepted answers become summaries, so the
same question on the same snapshot is not asked again.

With ``ledger`` (and ``evidence``) given, every question, scout reply, gate rejection and answer
is appended to the investigation ledger (D.1), raw replies stored as evidence (D.3).

Not here yet: more than one open question, scouts in parallel.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from repobridge.agents.gate import check_finding
from repobridge.agents.llm import LLMClient, LLMError
from repobridge.agents.scout import CALLEE, CREATED, ask_scout, build_scout_pack
from repobridge.context.anchors import Failure, entity_at
from repobridge.context.sources import (
    RETURN,
    ObservedFrame,
    argument_criterion,
    crash_criterion,
    frames_of,
    sources,
)
from repobridge.core import ids
from repobridge.core.schemas import (
    Budget,
    Claim,
    Confidence,
    LedgerSection,
    ProgramEntity,
    Question,
    QuestionKind,
    ScoutFinding,
    ScoutRequest,
    Status,
    Summary,
)
from repobridge.graph.traversal import Graph
from repobridge.memory.evidence import EvidenceStore
from repobridge.memory.ledger import Ledger
from repobridge.memory.summaries import SummaryStore

MAX_STEPS = 8


@dataclass
class Step:
    entity: str  # qualified name
    answer: str
    target: str  # qualified name of the next function, or ""
    lines: tuple[int, ...]
    why: str
    eliminated: bool = False  # the only option left, no model call
    reused: bool = False  # served from a summary, no model call
    rejected: list[str] = field(default_factory=list)  # gate reasons, first try


@dataclass
class Trace:
    steps: list[Step] = field(default_factory=list)
    chain: list[str] = field(default_factory=list)  # entity IDs, crash site first
    origin: str | None = None  # entity ID, only if a scout said created_here
    stopped: str = ""  # created_here | rejected | step_limit | too_large | ...
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0
    unsupported: list[str] = field(default_factory=list)  # claims the gate refused twice
    investigation: str = ""

    @property
    def pins(self) -> tuple[str, ...]:
        """The functions to show in full to the repair model: the end of the chain first."""
        return tuple(reversed(self.chain))

    def to_dict(self) -> dict[str, Any]:
        return {
            "steps": [vars(s) for s in self.steps],
            "chain": self.chain,
            "origin": self.origin,
            "stopped": self.stopped,
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "seconds": round(self.seconds, 2),
            "unsupported": self.unsupported,
            "investigation": self.investigation,
        }


class _Log:
    """Writes the trace to the ledger; does nothing without one."""

    PRODUCER = "tracer"

    def __init__(self, ledger, evidence, investigation: str, snapshot: str) -> None:
        self.ledger, self.evidence = ledger, evidence
        self.inv, self.snapshot = investigation, snapshot
        self.task = ids.new_id("TASK", investigation)

    def _add(self, section, type, refs=(), payload=None) -> str:
        if self.ledger is None:
            return ""
        e = self.ledger.record(self.inv, section, type, self.PRODUCER, refs=refs, payload=payload)
        return e.event_id

    def open(self, question: str, entity: ProgramEntity) -> str:
        return self._add(
            LedgerSection.PLAN,
            "question_opened",
            (entity.entity_id,),
            {"question": question, "entity": entity.qualified_name},
        )

    def close(self, opened: str, step: "Step") -> None:
        if opened:
            payload = {"answer": step.answer, "target": step.target, "why": step.why[:200]}
            payload["by"] = (
                "summary" if step.reused else "elimination" if step.eliminated else "scout"
            )
            self._add(LedgerSection.PLAN, "question_closed", (opened,), payload)

    def observe(self, action: str, text: str, entity: ProgramEntity) -> None:
        if self.ledger is None:
            return
        if self.evidence is None:
            self._add(
                LedgerSection.EXECUTION, "scout_reply", (entity.entity_id,), {"action": action}
            )
            return
        ev = self.evidence.put(
            self.task, self.PRODUCER, text, self.snapshot, entity_ids=(entity.entity_id,)
        )
        self._add(LedgerSection.EXECUTION, "observation", (ev.evidence_id,), {"action": action})

    def act(self, type: str, payload: dict) -> None:
        self._add(LedgerSection.EXECUTION, type, (), payload)


def _snake(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def start_entity(graph: Graph, failure: Failure) -> ProgramEntity | None:
    for f in reversed(failure.frames):
        e = entity_at(graph, f.path, f.line)
        if e is not None:
            return e
    return None


def trace_origin(
    graph: Graph,
    failure: Failure,
    client: LLMClient,
    *,
    budget: int = 2000,
    max_steps: int = MAX_STEPS,
    summaries: SummaryStore | None = None,
    observed: tuple[ObservedFrame, ...] | None = None,
    ledger: Ledger | None = None,
    evidence: EvidenceStore | None = None,
) -> Trace:
    """``observed``: local values recorded when the test failed. With them, the wrong variable is
    worked out from the crash line and only functions that can feed it are offered. Without them
    every callee and caller is offered."""
    out = Trace()
    store = summaries if summaries is not None else SummaryStore()
    entity = start_entity(graph, failure)
    if entity is None:
        out.stopped = "no_start"
        return out
    path_ids = frozenset(
        e.entity_id for f in failure.frames if (e := entity_at(graph, f.path, f.line)) is not None
    )
    investigation = ids.new_id("INV", f"{graph.snapshot}|{entity.entity_id}|{failure.summary}")
    out.investigation = investigation
    log = _Log(ledger, evidence, investigation, graph.snapshot)
    ask = (
        f"The test fails in {entity.qualified_name}. Where does the wrong value that makes it "
        "fail come from?"
    )
    topic = _snake(f"origin_of_{failure.error_type or 'failure'}_{failure.message}")[:80]
    accepted: set[str] = set()
    criterion = None
    if observed:
        frames = frames_of(entity, observed)
        criterion = crash_criterion(graph, entity, failure.summary, frames)
        if criterion is not None and criterion.names:
            values = {k: v for f in frames for k, v in f.values.items()}
            shown = ", ".join(f"`{n}` is {values[n]}" for n in sorted(criterion.names))
            ask = (
                f"The test fails in {entity.qualified_name}, where {shown} (observed). Where does "
                "the wrong value come from?"
            )

    while True:
        out.chain.append(entity.entity_id)
        if len(out.steps) >= max_steps:
            out.stopped = "step_limit"
            log.act("trace_stopped", {"stopped": out.stopped})
            return out
        if criterion is not None:  # an answer found with narrowing is only reused with the same one
            names = ["return"] if criterion.names is None else sorted(criterion.names)
            topic = (topic + "_via_" + _snake("_".join(names) or "call"))[:120]
        question = Question(QuestionKind.SLOT_PROPERTY, entity.entity_id, "return", topic)
        narrowed = sources(graph, entity, criterion) if criterion is not None else None
        seen = {k: v for f in frames_of(entity, observed or ()) for k, v in f.values.items()}
        opened = log.open(ask, entity)
        step = _answer(
            graph, client, out, store, question, entity, failure, ask, budget,
            path_ids, frozenset(out.chain), investigation, accepted, narrowed, seen, log,
        )  # fmt: skip
        if step is None:
            log.act("trace_stopped", {"stopped": out.stopped})
            return out
        log.close(opened, step)
        out.steps.append(step)
        if step.answer == CREATED:
            out.origin = entity.entity_id
            out.stopped = CREATED
            log.act("trace_stopped", {"stopped": out.stopped, "origin": entity.qualified_name})
            return out
        came_from, entity = entity, graph.entity(step.target)
        if observed:
            if step.answer == CALLEE:
                criterion = RETURN
            else:
                params = narrowed.params if narrowed is not None else frozenset()
                criterion = argument_criterion(
                    graph, entity, came_from, params, frames_of(entity, observed)
                )
        how = "returned to" if step.answer == CALLEE else "passed to"
        ask = (
            f"A wrong value is {how} {came_from.qualified_name}. Reason given there: "
            f"{step.why[:200]} Where does that value come from?"
        )
        # The same function can be asked about for different reasons.
        topic = _snake(f"{how}_{came_from.qualified_name}_{failure.error_type}")[:80]
        if not topic[0].isalpha():
            topic = "q_" + topic


def _answer(
    graph, client, out, store, question, entity, failure, ask, budget,
    path_ids, skip, investigation, accepted, narrowed, seen, log,
) -> Step | None:  # fmt: skip
    hit = store.get(graph, question)
    if hit is not None:
        c = hit.conditions
        target = graph.store.entity(c["target"]) if c["target"] else None
        if target is None or target.entity_id not in skip:
            return Step(
                entity.qualified_name,
                c["answer"],
                target.qualified_name if target else "",
                tuple(c["lines"]),
                c["why"],
                reused=True,
            )
    order = ids.new_id("WO", f"{investigation}|{question.entity}|{question.property}")
    pack = build_scout_pack(graph, entity, order, budget, path_ids, skip, narrowed, seen)
    if pack is not None and narrowed is not None and len(pack.options) < 2:
        # The slice misses globals, object fields and aliases, so it may not decide alone.
        pack = build_scout_pack(graph, entity, order, budget, path_ids, skip, None, seen)
    if pack is None:
        out.stopped = "too_large"
        return None
    if not pack.options:
        out.stopped = "no_source"  # a test whose calls are all unresolved or already examined
        return None
    if len(pack.options) == 1:
        if pack.bundle.excluded:
            out.stopped = "too_large"  # functions were dropped for budget: nothing is eliminated
            return None
        only = next(iter(pack.options.values()))
        target = graph.store.entity(only.target) if only.target else None
        why = "the only function left"
        if pack.bundle.unresolved:
            why += "; calls the analysis could not resolve: " + ", ".join(
                u.removeprefix(ids.UNRESOLVED_PREFIX) for u in pack.bundle.unresolved
            )
        return Step(
            entity.qualified_name,
            only.answer,
            target.qualified_name if target else "",
            (),
            why,
            eliminated=True,
        )
    request = ScoutRequest(
        order_id=order,
        investigation_id=investigation,
        question=question,
        budget=Budget(budget, 400),
        bundle_ref=pack.bundle.bundle_id,
        anchors=(entity.entity_id,),
    )
    rejected: list[str] = []
    first: list[str] = []
    for attempt in (1, 2):
        try:
            got = ask_scout(client, failure.summary, pack, ask, rejected)
        except LLMError as exc:
            out.stopped = f"llm_error: {exc}"
            return None
        out.calls += 1
        out.prompt_tokens += got.reply.prompt_tokens
        out.completion_tokens += got.reply.completion_tokens
        out.seconds += got.reply.seconds
        log.observe(f"scout {entity.qualified_name} try {attempt}", got.reply.text, entity)
        problems = list(got.problems)
        target = graph.store.entity(got.target) if got.target else None
        if not problems:
            finding = ScoutFinding(
                finding_id=ids.new_id("FND", f"{order}|{attempt}"),
                order_id=order,
                claim=Claim(entity.entity_id, "return", question.property, {"answer": got.answer}),
                cites=tuple(x for x in (entity.entity_id, got.target) if x),
                confidence=Confidence.LOW,
            )
            problems = check_finding(request, finding, pack.bundle, accepted)
        if not problems:
            accepted.add(finding.finding_id)
            used = [entity, *([target] if target else [])]
            store.put(
                Summary(
                    summary_id=ids.new_id("SUM", f"{order}|{question.property}"),
                    entity=entity.entity_id,
                    slot="return",
                    property=question.property,
                    status=Status.CHECKED,
                    fingerprints={e.entity_id: e.fingerprint for e in used},
                    conditions={
                        "answer": got.answer,
                        "target": got.target,
                        "lines": list(got.lines),
                        "why": got.why,
                    },
                    depends_on=(finding.finding_id,),
                )
            )
            return Step(
                entity.qualified_name,
                got.answer,
                target.qualified_name if target else "",
                got.lines,
                got.why,
                rejected=first,
            )
        log.act("claim_rejected", {"entity": entity.qualified_name, "reasons": problems})
        rejected = problems
        first = first or problems
    out.unsupported.append(f"{entity.qualified_name}: {'; '.join(rejected)}")
    out.stopped = "rejected"
    return None

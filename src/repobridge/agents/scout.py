"""Single-question scout (I3): where does the wrong value in one function come from?

The pack holds one function in full with numbered lines, its direct callees (full source while the
budget allows, else the signature) and its direct callers (the lines that call it). The question
is multiple choice: each callee, each caller, then the function itself. The reply schema only
allows those options and lines of the function shown, and the gate checks the result again.

- There is no "cannot tell" option: a 1.5B model chose it at every first step (2026-12-02).
- A failing test is the specification, so it is never offered as the place that made the value.
- With one option left, no question is needed.
"""

import json
from dataclasses import dataclass
from typing import Any

from repobridge.agents.llm import LLMClient, LLMReply
from repobridge.context.bundle import signature_text
from repobridge.context.sources import Sources
from repobridge.context.tokens import count_tokens
from repobridge.core import ids
from repobridge.core.schemas import (
    BundleItem,
    ContextBundle,
    EntityKind,
    Fidelity,
    ItemRole,
    ProgramEntity,
    Relation,
)
from repobridge.graph.traversal import Graph

CREATED, CALLEE, CALLER, UNREADABLE = (
    "created_here",
    "returned_by_callee",
    "passed_by_caller",
    "unreadable",
)

SYSTEM = (
    "You trace a wrong value backward through Python code, one function at a time. You see one "
    "function and the functions directly around it. Decide where the wrong value comes from: a "
    "function it calls, a function that calls it, or this function itself. A function that only "
    "passes on, uses or crashes on a wrong value did not make it. Reply with JSON only."
)


@dataclass(frozen=True)
class Option:
    answer: str  # CREATED, CALLEE or CALLER
    target: str  # entity ID, "" for CREATED
    text: str


@dataclass(frozen=True)
class ScoutPack:
    entity: ProgramEntity
    bundle: ContextBundle
    text: str
    options: dict[str, Option]  # "A", "B", ... in the order shown


@dataclass(frozen=True)
class ScoutAnswer:
    answer: str
    target: str
    lines: tuple[int, ...]
    why: str
    reply: LLMReply
    problems: tuple[str, ...] = ()


def answer_schema(pack: ScoutPack) -> dict[str, Any]:
    span = pack.entity.span
    return {
        "type": "object",
        "properties": {
            "why": {"type": "string"},
            "lines": {
                "type": "array",
                "minItems": 1,
                "items": {"enum": list(range(span.start_line, span.end_line + 1))},
            },
            "choice": {"type": "string", "enum": list(pack.options)},
        },
        "required": ["why", "lines", "choice"],
    }


def _body(graph: Graph, e: ProgramEntity) -> list[str]:
    return graph.source_lines(e)[e.span.start_line - 1 : e.span.end_line]


def build_scout_pack(
    graph: Graph,
    entity: ProgramEntity,
    order_id: str,
    budget: int,
    path_ids: frozenset[str] = frozenset(),
    skip: frozenset[str] = frozenset(),
    narrowed: Sources | None = None,
    values: dict[str, str] | None = None,
) -> ScoutPack | None:
    """The pack for one question, or None if the function alone is over the budget.

    ``path_ids`` are the functions on the failing stack: if any caller is on it, only those
    callers are offered. ``skip`` are functions already examined; they are not offered again.
    ``narrowed`` limits the options to what can feed the wrong value; ``values`` are the local
    values observed in this function when the test failed."""
    body = _body(graph, entity)
    numbered = "\n".join(
        f"{n:>5}  {line}" for n, line in enumerate(body, start=entity.span.start_line)
    )
    head = f"### {entity.qualified_name}  ({entity.path})\n```python\n{numbered}\n```"
    if values:
        shown = "\n".join(f"- {k} = {v}" for k, v in values.items())
        head += f"\n\n## Values in this function when the test failed (observed)\n{shown}"
    used = count_tokens(head)
    if used > budget:
        return None
    items = [BundleItem(entity.entity_id, Fidelity.FULL, ItemRole.ANCHOR, used)]
    excluded: list[str] = []

    call_lines: dict[str, list[int]] = {}
    for g in graph.store.edges_from(entity.entity_id, Relation.CALLS, resolved=True):
        call_lines.setdefault(g.dst, []).extend(g.attrs.get("lines") or [])
    callee_entities = [graph.store.entity(i) for i in call_lines]
    caller_entities = graph.callers(entity.entity_id)
    on_path = [c for c in caller_entities if c.entity_id in path_ids]
    caller_entities = on_path or caller_entities
    if narrowed is not None and narrowed.known:
        callee_entities = [e for e in callee_entities if e and e.entity_id in narrowed.callees]
        caller_entities = caller_entities if narrowed.params else []

    sections = [head]
    chosen: list[tuple[str, ProgramEntity, str]] = []
    for title, found, answer, role in (
        ("Functions it calls", callee_entities, CALLEE, ItemRole.ESSENTIAL),
        ("Functions that call it", caller_entities, CALLER, ItemRole.SUPPORTING),
    ):
        rows = []
        for e in sorted((e for e in found if e), key=lambda e: e.qualified_name):
            if e.entity_id in skip or e.entity_id == entity.entity_id:
                continue
            src = _body(graph, e)
            if answer == CALLEE:
                at = sorted(call_lines.get(e.entity_id) or [])
                note = f"called on line {', '.join(map(str, at))}" if at else "called here"
                texts = [(Fidelity.FULL, "\n".join(src)), (Fidelity.SIGNATURE, signature_text(src))]
            else:
                at = _call_lines(graph, e, entity)
                note = "passes values in"
                shown = [graph.source_lines(e)[n - 1].strip() for n in at]
                texts = [(Fidelity.SIGNATURE, "\n".join([src[0], *(f"    {x}" for x in shown)]))]
            for fidelity, text in texts:
                row = f"- {e.qualified_name}  ({note})\n```python\n{text}\n```"
                cost = count_tokens(row)
                if used + cost <= budget:
                    used += cost
                    items.append(BundleItem(e.entity_id, fidelity, role, cost))
                    rows.append(row)
                    chosen.append((answer, e, note))
                    break
            else:
                excluded.append(e.entity_id)
        sections.append(f"## {title}\n" + ("\n".join(rows) or "- (none)"))

    unresolved = tuple(graph.unresolved_callees(entity.entity_id))
    if unresolved:
        sections.append(
            "## Calls the analysis could not resolve\n"
            + ", ".join(u.removeprefix(ids.UNRESOLVED_PREFIX) for u in unresolved)
        )
    options: dict[str, Option] = {}
    for n, (answer, e, note) in enumerate(chosen):
        verb = "returns it" if answer == CALLEE else "passes it in"
        options[_key(n)] = Option(answer, e.entity_id, f"{e.qualified_name} {verb} ({note})")
    if entity.kind is not EntityKind.TEST:
        name = entity.qualified_name
        options[_key(len(options))] = Option(CREATED, "", f"none of them: {name} itself makes it")
    # An entity that is both caller and callee appears once in the bundle.
    unique = {i.ref: i for i in reversed(items)}
    bundle = ContextBundle(
        bundle_id=ids.new_id("CB", f"{order_id}|{entity.entity_id}|{budget}"),
        order_id=order_id,
        token_budget=budget,
        snapshot=graph.snapshot,
        items=tuple(reversed(unique.values())),
        excluded=tuple(x for x in dict.fromkeys(excluded) if x not in unique),
        unresolved=unresolved,
    )
    return ScoutPack(entity, bundle, "\n\n".join(sections), options)


def _key(n: int) -> str:
    """A, B, ..., Z, A1, B1, ..."""
    return chr(ord("A") + n % 26) + (str(n // 26) if n >= 26 else "")


def _call_lines(graph: Graph, caller: ProgramEntity, callee: ProgramEntity) -> list[int]:
    return sorted(
        n
        for g in graph.store.edges_from(caller.entity_id, Relation.CALLS, resolved=True)
        if g.dst == callee.entity_id
        for n in g.attrs.get("lines") or []
    )


def build_question_prompt(error: str, pack: ScoutPack, ask: str, rejected: list[str]) -> str:
    again = (
        "## Your last answer was rejected\n" + "\n".join(f"- {r}" for r in rejected) + "\n\n"
        if rejected
        else ""
    )
    options = "\n".join(f"{k}: {o.text}" for k, o in pack.options.items())
    return (
        f"## Error in the failing test\n{error}\n\n{pack.text}\n\n## Question\n{ask}\n\n"
        f"## Options\n{options}\n\n{again}## Answer format\n"
        "JSON with:\n"
        "- why: one sentence\n"
        f"- lines: line numbers in {pack.entity.qualified_name} that support the answer\n"
        "- choice: the letter of one option\n"
    )


def ask_scout(
    client: LLMClient, error: str, pack: ScoutPack, ask: str, rejected: list[str]
) -> ScoutAnswer:
    reply = client.complete(
        SYSTEM, build_question_prompt(error, pack, ask, rejected), answer_schema(pack)
    )
    try:
        data = json.loads(reply.text)
        choice, why = str(data["choice"]), str(data["why"])
        lines = tuple(int(n) for n in data["lines"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return ScoutAnswer(UNREADABLE, "", (), "", reply, (f"unreadable reply: {exc}",))
    # The schema already forbids these, but not every client enforces a schema.
    problems = []
    option = pack.options.get(choice)
    if option is None:
        problems.append(f"choice {choice!r} is not one of {', '.join(pack.options)}")
    span = pack.entity.span
    outside = [n for n in lines if not span.start_line <= n <= span.end_line]
    if outside:
        problems.append(f"lines {outside} are not in the function shown")
    if not lines:
        problems.append("no supporting lines were given")
    if option is None:
        return ScoutAnswer(UNREADABLE, "", lines, why, reply, tuple(problems))
    return ScoutAnswer(option.answer, option.target, lines, why, reply, tuple(problems))

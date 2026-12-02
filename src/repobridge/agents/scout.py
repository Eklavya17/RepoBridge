"""Single-question scout (I3): where does the wrong value in one function come from?

The pack holds one function in full, with numbered lines, and the signatures of its direct
callees and callers. The model picks one answer:

- ``created_here``: this function makes the wrong value;
- ``returned_by_callee`` / ``passed_by_caller``: it comes from one of the listed functions;
- ``cannot_tell``.

It must cite line numbers of the function shown. Answers outside the listed choices or lines are
rejected here; the gate (``agents.gate``) checks the resulting finding against its bundle.
"""

import json
from dataclasses import dataclass
from typing import Any

from repobridge.agents.llm import LLMClient, LLMReply
from repobridge.context.bundle import signature_text
from repobridge.context.tokens import count_tokens
from repobridge.core import ids
from repobridge.core.schemas import (
    BundleItem,
    ContextBundle,
    Fidelity,
    ItemRole,
    ProgramEntity,
    Relation,
)
from repobridge.graph.traversal import Graph

CREATED, CALLEE, CALLER, UNKNOWN = (
    "created_here",
    "returned_by_callee",
    "passed_by_caller",
    "cannot_tell",
)

SYSTEM = (
    "You trace a wrong value backward through Python code, one function at a time. You see one "
    "function and the names of the functions around it. Decide only whether this function "
    "creates the wrong value, or receives it from one of the listed functions. A function that "
    "merely uses or crashes on a wrong value did not create it. Reply with JSON only."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "why": {"type": "string"},
        "lines": {"type": "array", "items": {"type": "integer"}},
        "answer": {"type": "string", "enum": [CREATED, CALLEE, CALLER, UNKNOWN]},
        "target": {"type": "string"},
    },
    "required": ["why", "lines", "answer", "target"],
}


@dataclass(frozen=True)
class ScoutPack:
    entity: ProgramEntity
    bundle: ContextBundle
    text: str
    callees: dict[str, str]  # qualified name -> entity ID (only those that fit the budget)
    callers: dict[str, str]


@dataclass(frozen=True)
class ScoutAnswer:
    answer: str
    target: str  # entity ID of the chosen function, "" for created_here / cannot_tell
    lines: tuple[int, ...]
    why: str
    reply: LLMReply
    problems: tuple[str, ...] = ()


def _body(graph: Graph, e: ProgramEntity) -> list[str]:
    return graph.source_lines(e)[e.span.start_line - 1 : e.span.end_line]


def build_scout_pack(
    graph: Graph,
    entity: ProgramEntity,
    order_id: str,
    budget: int,
    path_ids: frozenset[str] = frozenset(),
    skip: frozenset[str] = frozenset(),
) -> ScoutPack | None:
    """The pack for one question, or None if the function alone is over the budget.

    ``path_ids`` are the functions on the failing stack: if any caller is on it, only those
    callers are offered. ``skip`` are functions already examined; they are not offered again."""
    body = _body(graph, entity)
    numbered = "\n".join(
        f"{n:>5}  {line}" for n, line in enumerate(body, start=entity.span.start_line)
    )
    head = f"### {entity.qualified_name}  ({entity.path})\n```python\n{numbered}\n```"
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

    sections, names = [], {}
    for title, found, role in (
        ("Functions it calls", callee_entities, ItemRole.ESSENTIAL),
        ("Functions that call it", caller_entities, ItemRole.SUPPORTING),
    ):
        chosen: dict[str, str] = {}
        rows = []
        for e in sorted((e for e in found if e), key=lambda e: e.qualified_name):
            if e.entity_id in skip or e.entity_id == entity.entity_id:
                continue
            sig = signature_text(_body(graph, e))
            where = call_lines.get(e.entity_id) if role is ItemRole.ESSENTIAL else None
            note = f"  (called on line {', '.join(map(str, sorted(where)))})" if where else ""
            row = f"- {e.qualified_name}{note}\n```python\n{sig}\n```"
            cost = count_tokens(row)
            if used + cost > budget:
                excluded.append(e.entity_id)
                continue
            used += cost
            items.append(BundleItem(e.entity_id, Fidelity.SIGNATURE, role, cost))
            chosen[e.qualified_name] = e.entity_id
            rows.append(row)
        names[title] = chosen
        sections.append(f"## {title}\n" + ("\n".join(rows) or "- (none)"))

    unresolved = tuple(graph.unresolved_callees(entity.entity_id))
    if unresolved:
        sections.append(
            "## Calls the analysis could not resolve\n"
            + ", ".join(u.removeprefix(ids.UNRESOLVED_PREFIX) for u in unresolved)
        )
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
    return ScoutPack(
        entity,
        bundle,
        "\n\n".join([head, *sections]),
        names["Functions it calls"],
        names["Functions that call it"],
    )


def build_question_prompt(error: str, pack: ScoutPack, ask: str, rejected: list[str]) -> str:
    again = (
        "## Your last answer was rejected\n" + "\n".join(f"- {r}" for r in rejected) + "\n\n"
        if rejected
        else ""
    )
    return (
        f"## Error in the failing test\n{error}\n\n{pack.text}\n\n## Question\n{ask}\n\n"
        f"{again}## Answer format\n"
        "JSON with:\n"
        "- why: one sentence\n"
        "- lines: line numbers in the function shown that support the answer\n"
        f'- answer: "{CREATED}" if this function makes the wrong value, "{CALLEE}" if a function '
        f'it calls returns it, "{CALLER}" if a caller passes it in, "{UNKNOWN}" otherwise\n'
        "- target: the full name of that function, copied from the list above; empty for "
        f"{CREATED} and {UNKNOWN}\n"
    )


def ask_scout(
    client: LLMClient, error: str, pack: ScoutPack, ask: str, rejected: list[str]
) -> ScoutAnswer:
    reply = client.complete(SYSTEM, build_question_prompt(error, pack, ask, rejected), SCHEMA)
    try:
        data = json.loads(reply.text)
        answer, name = str(data["answer"]), str(data.get("target", "")).strip()
        lines = tuple(int(n) for n in data["lines"])
        why = str(data["why"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return ScoutAnswer(UNKNOWN, "", (), "", reply, (f"unreadable reply: {exc}",))
    problems = []
    target = ""
    if answer not in (CREATED, CALLEE, CALLER, UNKNOWN):
        problems.append(f"answer {answer!r} is not one of the allowed answers")
    elif answer in (CALLEE, CALLER):
        offered = pack.callees if answer == CALLEE else pack.callers
        hits = (
            [i for q, i in offered.items() if q == name or q.endswith("." + name)] if name else []
        )
        if len(hits) == 1:
            target = hits[0]
        else:
            problems.append(f"target {name!r} is not one function in the list for {answer}")
    span = pack.entity.span
    outside = [n for n in lines if not span.start_line <= n <= span.end_line]
    if outside:
        problems.append(f"lines {outside} are not in the function shown")
    if not lines and answer != UNKNOWN:
        problems.append("no supporting lines were given")
    return ScoutAnswer(answer, target, lines, why, reply, tuple(problems))

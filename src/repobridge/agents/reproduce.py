"""Mode B confirmation: a model writes one pytest test that should trigger a suspect, and we run it.

A suspect (``context/seeds.py``) is confirmed only by execution:
- the test errors with ``TypeError``, ``AttributeError`` or ``KeyError``;
- the innermost frame inside the repository is in the predicted sink function.

An assertion in the test, or an error raised by the test's own code, does not count. The model
sees only the functions on the suspect chain and their direct callees, never the repository's
tests.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from repobridge.agents.llm import LLMClient, LLMReply
from repobridge.context.anchors import entity_at, parse_traceback
from repobridge.context.seeds import Suspect
from repobridge.context.tokens import count_tokens
from repobridge.core.schemas import Relation
from repobridge.graph.traversal import Graph
from repobridge.verification.runners import Sandbox

CONFIRMING = ("TypeError", "AttributeError", "KeyError")
TEST_PATH = "tests/test_repobridge_repro.py"

SYSTEM = (
    "You test Python code for bugs. You get a chain of functions through which a value that can "
    "be None may reach an operation that fails on None. Write one pytest test that calls the "
    "code with realistic inputs that make that value None, so that the failing operation is "
    "reached. Do not catch the error and do not use pytest.raises: the test must fail with the "
    "error. Use only functions shown. Reply with JSON only."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"why": {"type": "string"}, "test_code": {"type": "string"}},
    "required": ["why", "test_code"],
}


@dataclass(frozen=True)
class Attempt:
    test_code: str
    why: str
    confirmed: bool
    outcome: str  # one line
    error: str
    innermost: str  # qualified name of the innermost in-repo frame, "" if none
    reply: LLMReply | None = None


def build_prompt(graph: Graph, suspect: Suspect, budget: int = 3000, rejected: str = "") -> str:
    names = {e.entity_id: e for e in graph.store.entities(graph.snapshot)}
    shown: list[str] = []
    for eid in suspect.chain:
        for g in graph.store.edges_from(eid, Relation.CALLS, resolved=True):
            if g.dst not in shown and g.dst not in suspect.chain:
                shown.append(g.dst)
    sections, used = [], 0
    for i, eid in enumerate([*suspect.chain, *shown]):
        e = names.get(eid)
        if e is None:
            continue
        body = "\n".join(graph.source_lines(e)[e.span.start_line - 1 : e.span.end_line])
        role = "on the chain" if i < len(suspect.chain) else "called by the chain"
        text = f"### {e.qualified_name}  ({e.path}; {role})\n```python\n{body}\n```"
        cost = count_tokens(text)
        if used + cost > budget and i >= len(suspect.chain):
            continue
        sections.append(text)
        used += cost
    seed, sink = names[suspect.seed.entity], names[suspect.sink]
    sink_line = graph.source_lines(sink)[suspect.sink_line - 1].strip()
    again = f"\n## Your last test did not confirm it\n{rejected}\n" if rejected else ""
    return (
        "## Suspected path\n"
        f"{' -> '.join(names[c].qualified_name for c in suspect.chain)}\n"
        f"The value can be None in `{seed.qualified_name}` ({suspect.seed.kind}). It may reach "
        f"`{sink_line}` in `{sink.qualified_name}` (line {suspect.sink_line}, "
        f"{suspect.sink_kind}).\n\n"
        "## Code\n" + "\n\n".join(sections) + "\n" + again + "\n## Answer format\n"
        "JSON with:\n"
        "- why: one sentence on which input makes the value None\n"
        f"- test_code: a complete pytest file, saved as {TEST_PATH} and run from the repository "
        "root (import modules by their package path, e.g. `from pkg.mod import f`)\n"
    )


def try_suspect(
    graph: Graph,
    repo: Path,
    suspect: Suspect,
    client: LLMClient,
    tries: int = 2,
    budget: int = 3000,
) -> list[Attempt]:
    """Up to ``tries`` attempts; stops at the first confirmed one."""
    out: list[Attempt] = []
    rejected = ""
    for _ in range(tries):
        reply = client.complete(SYSTEM, build_prompt(graph, suspect, budget, rejected), SCHEMA)
        try:
            data = json.loads(reply.text)
            code, why = str(data["test_code"]), str(data["why"])
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            out.append(Attempt("", "", False, f"unreadable reply: {exc}", "", "", reply))
            rejected = "The reply was not valid JSON with why and test_code."
            continue
        attempt = run_test(graph, repo, suspect, code, why)
        out.append(Attempt(**{**attempt.__dict__, "reply": reply}))
        if attempt.confirmed:
            break
        rejected = attempt.outcome
    return out


def run_test(graph: Graph, repo: Path, suspect: Suspect, code: str, why: str = "") -> Attempt:
    with Sandbox(repo) as box:
        assert box.root is not None
        target = box.root / TEST_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(code, encoding="utf-8")
        result = box.run_tests(TEST_PATH, timeout=120)
        failure = parse_traceback(result.output, box.root)
    if result.passed:
        return Attempt(code, why, False, "the test passed: the suspect did not trigger", "", "")
    error = failure.summary
    in_repo = [f for f in failure.frames if not f.path.startswith("tests/")]
    inner = entity_at(graph, in_repo[-1].path, in_repo[-1].line) if in_repo else None
    innermost = inner.qualified_name if inner else ""
    sink = graph.store.entity(suspect.sink)
    sink_name = sink.qualified_name if sink else suspect.sink
    if failure.error_type not in CONFIRMING:
        outcome = f"the test failed with {error or 'no traceback'}, not a None error in the code"
        if not failure.error_type:
            outcome += ": " + " ".join(result.output.strip().splitlines()[-3:])[:300]
        return Attempt(code, why, False, outcome, error, innermost)
    if inner is None or inner.entity_id != suspect.sink:
        where = innermost or "the test file"
        return Attempt(
            code, why, False, f"{error} was raised in {where}, not in {sink_name}", error, innermost
        )
    return Attempt(code, why, True, f"{error} raised in {sink_name}", error, innermost)

"""Which functions can feed a wrong value: deterministic narrowing for the tracer (I3).

- ``ObservedFrame``: local values recorded when the failing test ran.
- ``crash_criterion``: the variables and calls on the crash line that may hold the wrong value. If
  the error is about ``None`` and the values show which variable is ``None``, only that one.
- ``argument_criterion``: in a caller, what is passed for given parameters.
- ``sources``: a backward slice from a criterion: callees on the slice, and whether it reaches a
  parameter (so callers can be the source).

Slices are within one function and over-include; they do not see globals or object fields. An
empty slice means "not known", and the caller of this module then keeps every option.
"""

import ast
from dataclasses import dataclass

from repobridge.core.schemas import EntityKind, ProgramEntity, Relation
from repobridge.graph.slicing import _header, _params, _walk, backward_slice, find_function
from repobridge.graph.traversal import Graph


@dataclass(frozen=True)
class ObservedFrame:
    path: str
    line: int
    function: str
    values: dict[str, str]  # variable -> short repr


@dataclass(frozen=True)
class Criterion:
    """``names`` at ``line`` plus calls on ``call_lines``; ``names=None`` means the return value."""

    names: frozenset[str] | None = None
    line: int | None = None
    call_lines: frozenset[int] = frozenset()


RETURN = Criterion()


@dataclass(frozen=True)
class Sources:
    callees: frozenset[str]  # entity IDs
    params: frozenset[str]
    known: bool  # False: the slice found nothing to go on


def frames_of(
    entity: ProgramEntity, observed: tuple[ObservedFrame, ...]
) -> tuple[ObservedFrame, ...]:
    """Frames inside this function, comprehensions included (innermost last)."""
    return tuple(
        f
        for f in observed
        if f.path == entity.path and entity.span.start_line <= f.line <= entity.span.end_line
    )


def _function(graph: Graph, entity: ProgramEntity):
    tree = ast.parse((graph.root / entity.path).read_text(encoding="utf-8"))
    node = find_function(tree, graph._def_path(entity))
    return node if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else None


def _statement_nodes(func, line: int) -> list[ast.AST]:
    """The nodes of the innermost statement covering ``line`` (headers only for blocks)."""
    best: ast.stmt | None = None
    for n in ast.walk(func):
        if isinstance(n, ast.stmt) and n is not func and n.lineno <= line <= (n.end_lineno or 0):
            if best is None or n.lineno >= best.lineno:
                best = n
    return list(_walk(_header(best))) if best is not None else []


def _loaded(nodes) -> set[str]:
    return {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}


def crash_criterion(
    graph: Graph, entity: ProgramEntity, error: str, frames: tuple[ObservedFrame, ...]
) -> Criterion | None:
    func = _function(graph, entity)
    if func is None or not frames:
        return None
    line = frames[-1].line
    nodes = _statement_nodes(func, line)
    values = {k: v for f in frames for k, v in f.values.items()}
    names = {n for n in _loaded(nodes) if n in values}
    calls = {n.lineno for n in nodes if isinstance(n, ast.Call)}
    if "NoneType" in error:
        none = {n for n in names if values[n] == "None"}
        # No variable is None: the None is the result of a call on the line.
        names, calls = (none, set()) if none else (set(), calls)
    if not names and not calls:
        return None
    return Criterion(frozenset(names), line + 1, frozenset(calls))


def argument_criterion(
    graph: Graph,
    caller: ProgramEntity,
    callee: ProgramEntity,
    params: frozenset[str],
    frames: tuple[ObservedFrame, ...] = (),
) -> Criterion | None:
    """What ``caller`` passes to ``callee`` for ``params``; None if it cannot be worked out."""
    func, target = _function(graph, caller), _function(graph, callee)
    if func is None or target is None:
        return None
    lines = {
        n
        for g in graph.store.edges_from(caller.entity_id, Relation.CALLS, resolved=True)
        if g.dst == callee.entity_id
        for n in g.attrs.get("lines") or []
    }
    seen = {f.line for f in frames} & lines
    lines = seen or lines  # the call on the failing stack, if there is one
    short = callee.qualified_name.rsplit(".", 1)[-1]
    order = _params(target)
    names: set[str] = set()
    call_lines: set[int] = set()
    found = False
    for call in (n for n in ast.walk(func) if isinstance(n, ast.Call) and n.lineno in lines):
        name = getattr(call.func, "attr", getattr(call.func, "id", ""))
        if name != short:
            continue
        if any(isinstance(a, ast.Starred) for a in call.args) or any(
            k.arg is None for k in call.keywords
        ):
            return None
        bound: dict[str, ast.AST] = {k.arg: k.value for k in call.keywords if k.arg}
        positional = list(order)
        if callee.kind is EntityKind.METHOD and isinstance(call.func, ast.Attribute):
            bound[positional.pop(0)] = call.func.value
        bound.update(zip(positional, call.args, strict=False))
        for p in params:
            if p not in bound:
                continue
            found = True
            nodes = list(ast.walk(bound[p]))
            names |= _loaded(nodes)
            call_lines |= {n.lineno for n in nodes if isinstance(n, ast.Call)}
    if not found or not lines:
        return None
    return Criterion(frozenset(names), max(lines) + 1, frozenset(call_lines))


def sources(graph: Graph, entity: ProgramEntity, criterion: Criterion) -> Sources:
    func = _function(graph, entity)
    if func is None:
        return Sources(frozenset(), frozenset(), False)
    wanted = ["return"] if criterion.names is None else sorted(criterion.names)
    lines: set[int] = set(criterion.call_lines)
    params: set[str] = set()
    for name in wanted:
        got = backward_slice(func, name, at_line=criterion.line)
        lines |= set(got.lines)
        params |= set(got.params)
        if name in _params(func):
            params.add(name)
    callees = {
        g.dst
        for g in graph.store.edges_from(entity.entity_id, Relation.CALLS, resolved=True)
        if lines & set(g.attrs.get("lines") or [])
    }
    return Sources(frozenset(callees), frozenset(params), bool(lines or params))

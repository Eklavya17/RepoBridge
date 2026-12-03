"""Mode B seeds: values that can be ``None``, followed forward to an operation that fails on them.

No failing test and no model. Each seed is a function where ``None`` can appear:

- ``get``: a one-argument ``x.get(k)`` (no default) anywhere in the function;
- ``none``: ``return None`` or a bare ``return`` in a function that also returns values;
- ``fall_through``: a function that returns values on some paths and can end without a return.

From a seed the value is followed forward, through at most ``MAX_CALLS`` functions:

- inside a function, through assignments, loops and comprehensions;
- up to the callers when it is returned;
- down into a callee when it is passed as an argument.

It stops at a **sink**:
- arithmetic;
- an ordering comparison;
- an attribute access or method call;
- indexing;
- iteration over it.

A value tested first (``if x is None``, ``if not x``, ``x or default``) is treated as guarded.

Two kinds of taint are tracked:
- ``NONE``: the value itself may be ``None``.
- ``HOLDS``: a container may hold ``None`` (``totals[code] = ...`` with ``code`` possibly ``None``).
  Reading an element back gives ``NONE``.

The analysis over-approximates:
- Plain assignments overwrite a name only at the top level of a function.
- Lambdas are not analysed.
- Object fields and globals are not followed.

A suspect is a hypothesis. It counts as a bug only after a generated test reproduces it
(``agents/reproduce.py``).
"""

import ast
from dataclasses import dataclass, field

from repobridge.core.schemas import EntityKind, ProgramEntity, Relation
from repobridge.graph.slicing import _params, find_function
from repobridge.graph.traversal import Graph

NONE, HOLDS = "none", "holds"
MAX_CALLS = 6
SEED_ORDER = {"get": 0, "none": 1, "fall_through": 2}
_CONTAINER_READS = {"items", "values", "keys", "copy"}
_PASS_THROUGH = {"sorted", "list", "tuple", "reversed", "set", "dict"}
_ORDERING = (ast.Lt, ast.LtE, ast.Gt, ast.GtE)
_CODE = (EntityKind.FUNCTION, EntityKind.METHOD)


@dataclass(frozen=True)
class Seed:
    entity: str  # entity ID
    kind: str  # get | none | fall_through
    line: int


@dataclass(frozen=True)
class Suspect:
    seed: Seed
    chain: tuple[str, ...]  # entity IDs, seed first, sink function last
    sink: str  # entity ID
    sink_line: int
    sink_kind: str  # arithmetic | comparison | attribute | index | iteration

    @property
    def calls(self) -> int:
        return len(self.chain) - 1


@dataclass
class _Task:
    entity: ProgramEntity
    chain: tuple[str, ...]
    env: dict[str, str] = field(default_factory=dict)  # parameter -> taint
    tainted_calls: frozenset[tuple[int, str, str]] = frozenset()  # (line, callee id, taint)
    get_seed: bool = False  # one-argument .get(k) calls in this function are NONE


def _func(graph: Graph, e: ProgramEntity):
    tree = ast.parse((graph.root / e.path).read_text(encoding="utf-8"))
    node = find_function(tree, graph._def_path(e))
    return node if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else None


def _own_nodes(func):
    """Nodes of ``func`` without nested defs, lambdas or classes."""
    stack = list(func.body)
    while stack:
        n = stack.pop()
        yield n
        for c in ast.iter_child_nodes(n):
            if not isinstance(
                c, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef
            ):
                stack.append(c)


def _is_get(call: ast.AST) -> bool:
    return (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "get"
        and len(call.args) == 1
        and not call.keywords
    )


def _ends_without_return(body: list[ast.stmt]) -> bool:
    if not body:
        return True
    last = body[-1]
    if isinstance(last, ast.Return | ast.Raise):
        return False
    if isinstance(last, ast.If):
        return _ends_without_return(last.body) or _ends_without_return(last.orelse)
    if isinstance(last, ast.Try):
        return _ends_without_return(last.body) or any(
            _ends_without_return(h.body) for h in last.handlers
        )
    if isinstance(last, ast.While) and isinstance(last.test, ast.Constant) and last.test.value:
        return False
    return True


def find_seeds(graph: Graph) -> list[Seed]:
    out: list[Seed] = []
    for e in graph.store.entities(graph.snapshot):
        if e.kind not in _CODE:
            continue
        func = _func(graph, e)
        if func is None:
            continue
        nodes = list(_own_nodes(func))
        gets = [n for n in nodes if _is_get(n)]
        if gets:
            out.append(Seed(e.entity_id, "get", min(n.lineno for n in gets)))
        returns = [n for n in nodes if isinstance(n, ast.Return)]
        valued = [r for r in returns if r.value is not None and not _is_none(r.value)]
        if not valued:
            continue
        nones = [r for r in returns if r.value is None or _is_none(r.value)]
        if nones:
            out.append(Seed(e.entity_id, "none", min(r.lineno for r in nones)))
        elif _ends_without_return(func.body):
            out.append(Seed(e.entity_id, "fall_through", func.end_lineno or func.lineno))
    return out


def _is_none(n: ast.AST) -> bool:
    return isinstance(n, ast.Constant) and n.value is None


def _guards(func) -> dict[str, int]:
    """Name -> first line where it is tested for None or truthiness."""
    found: dict[str, int] = {}

    def note(name: str, line: int) -> None:
        found[name] = min(found.get(name, line), line)

    for n in _own_nodes(func):
        tests = []
        if isinstance(n, ast.If | ast.While | ast.IfExp):
            tests.append(n.test)
        elif isinstance(n, ast.Assert):
            tests.append(n.test)
        elif isinstance(n, ast.BoolOp):
            tests.extend(n.values)
        for t in tests:
            for m in ast.walk(t):
                if isinstance(m, ast.Name):
                    parent_ok = t is m or (isinstance(t, ast.UnaryOp) and t.operand is m)
                    if parent_ok:
                        note(m.id, t.lineno)
                elif isinstance(m, ast.Compare) and isinstance(m.left, ast.Name):
                    if any(isinstance(op, ast.Is | ast.IsNot | ast.Eq | ast.NotEq) for op in m.ops):
                        if any(_is_none(c) for c in m.comparators):
                            note(m.left.id, m.lineno)
    return found


def _callee_of(graph: Graph, e: ProgramEntity, call: ast.Call) -> str | None:
    short = getattr(call.func, "attr", getattr(call.func, "id", ""))
    for g in graph.store.edges_from(e.entity_id, Relation.CALLS, resolved=True):
        if call.lineno in (g.attrs.get("lines") or []):
            dst = graph.store.entity(g.dst)
            if dst is not None and dst.qualified_name.rsplit(".", 1)[-1] == short:
                return dst.entity_id
    return None


class _Analysis:
    """One pass over one function for one task."""

    def __init__(self, graph: Graph, task: _Task, func) -> None:
        self.graph, self.task, self.func = graph, task, func
        self.env: dict[str, str] = dict(task.env)
        self.guards = _guards(func)
        self.sinks: list[tuple[int, str]] = []
        self.returns = False  # the return value may be None (or hold None)
        self.return_taint = ""
        self.passes: list[tuple[str, dict[str, str]]] = []  # (callee id, param env)

    def taint(self, n: ast.AST, env: dict[str, str]) -> str:
        if isinstance(n, ast.Name):
            t = env.get(n.id, "")
            if t and self.guards.get(n.id, 10**9) <= n.lineno:
                return ""
            return t
        if isinstance(n, ast.Call):
            if self.task.get_seed and _is_get(n) and self.taint(n.func.value, env) != NONE:
                return NONE
            callee = _callee_of(self.graph, self.task.entity, n)
            for line, cid, t in self.task.tainted_calls:
                if callee and (line, cid) == (n.lineno, callee):
                    return t
            if isinstance(n.func, ast.Attribute):
                base = self.taint(n.func.value, env)
                if base == HOLDS and n.func.attr in _CONTAINER_READS:
                    return HOLDS
                if base == HOLDS and n.func.attr in ("get", "pop"):
                    return NONE
            if isinstance(n.func, ast.Name) and n.func.id in _PASS_THROUGH:
                if any(self.taint(a, env) for a in n.args):
                    return HOLDS
            return ""
        if isinstance(n, ast.Subscript):
            return NONE if self.taint(n.value, env) == HOLDS else ""
        if isinstance(n, ast.List | ast.Tuple | ast.Set):
            return HOLDS if any(self.taint(x, env) for x in n.elts) else ""
        if isinstance(n, ast.Dict):
            parts = [x for x in [*n.keys, *n.values] if x is not None]
            return HOLDS if any(self.taint(x, env) for x in parts) else ""
        if isinstance(n, ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp):
            inner = self._comp_env(n, env)
            elts = [n.key, n.value] if isinstance(n, ast.DictComp) else [n.elt]
            return HOLDS if any(self.taint(x, inner) for x in elts) else ""
        if isinstance(n, ast.NamedExpr):
            return self.taint(n.value, env)
        return ""  # BoolOp, IfExp (guarded), constants, other expressions

    def _comp_env(self, comp, env: dict[str, str]) -> dict[str, str]:
        inner = dict(env)
        for gen in comp.generators:
            if self.taint(gen.iter, inner) == HOLDS:
                for t in ast.walk(gen.target):
                    if isinstance(t, ast.Name):
                        inner[t.id] = NONE
        return inner

    def check_expr(self, n: ast.AST, env: dict[str, str]) -> None:
        """Record sinks and calls that pass tainted values, in ``n`` and below."""
        if isinstance(n, ast.Lambda):
            return
        if isinstance(n, ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp):
            inner = self._comp_env(n, env)
            for gen in n.generators:
                self.check_expr(gen.iter, env)
                if self.taint(gen.iter, env) == NONE:
                    self.sinks.append((gen.iter.lineno, "iteration"))
                for cond in gen.ifs:
                    self.check_expr(cond, inner)
            for x in [n.key, n.value] if isinstance(n, ast.DictComp) else [n.elt]:
                self.check_expr(x, inner)
            return
        if isinstance(n, ast.BinOp):
            if NONE in (self.taint(n.left, env), self.taint(n.right, env)):
                self.sinks.append((n.lineno, "arithmetic"))
        elif isinstance(n, ast.Compare) and any(isinstance(o, _ORDERING) for o in n.ops):
            if NONE in [self.taint(x, env) for x in [n.left, *n.comparators]]:
                self.sinks.append((n.lineno, "comparison"))
        elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
            if self.taint(n.value, env) == NONE:
                self.sinks.append((n.lineno, "attribute"))
        elif isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load):
            if self.taint(n.value, env) == NONE:
                self.sinks.append((n.lineno, "index"))
        elif isinstance(n, ast.Call):
            self._check_call(n, env)
        for c in ast.iter_child_nodes(n):
            if not isinstance(c, ast.stmt):
                self.check_expr(c, env)

    def _check_call(self, call: ast.Call, env: dict[str, str]) -> None:
        if not any(self.taint(a, env) for a in [*call.args, *(k.value for k in call.keywords)]):
            return
        callee_id = _callee_of(self.graph, self.task.entity, call)
        if callee_id is None:
            return
        callee = self.graph.store.entity(callee_id)
        target = _func(self.graph, callee) if callee else None
        if target is None:
            return
        order = _params(target)
        if callee.kind is EntityKind.METHOD and isinstance(call.func, ast.Attribute) and order:
            order = order[1:]
        bound: dict[str, str] = {}
        for p, a in zip(order, call.args, strict=False):
            if isinstance(a, ast.Starred):
                break
            if t := self.taint(a, env):
                bound[p] = t
        for k in call.keywords:
            if k.arg and (t := self.taint(k.value, env)):
                bound[k.arg] = t
        if bound:
            self.passes.append((callee_id, bound))

    def run(self) -> None:
        for _ in range(3):  # a few passes so loop-carried taint settles
            before = dict(self.env)
            self._block(self.func.body, top=True)
            if self.env == before:
                break

    def _assign(self, target: ast.AST, t: str, top: bool) -> None:
        if isinstance(target, ast.Name):
            if top:
                self.env[target.id] = t
            elif t:
                self.env[target.id] = _join(self.env.get(target.id, ""), t)
        elif isinstance(target, ast.Tuple | ast.List):
            for x in target.elts:
                self._assign(x, NONE if t else "", top)
        elif isinstance(target, ast.Subscript | ast.Attribute) and t:
            base = target.value
            while isinstance(base, ast.Subscript | ast.Attribute):
                base = base.value
            if isinstance(base, ast.Name):
                self.env[base.id] = _join(self.env.get(base.id, ""), HOLDS)

    def _block(self, body: list[ast.stmt], top: bool) -> None:
        for s in body:
            self._stmt(s, top)

    def _stmt(self, s: ast.stmt, top: bool) -> None:
        env = self.env
        if isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            return
        if isinstance(s, ast.Assign):
            self.check_expr(s.value, env)
            t = self.taint(s.value, env)
            for target in s.targets:
                if isinstance(target, ast.Subscript):
                    self.check_expr(target.slice, env)
                    if self.taint(target.slice, env):
                        t = t or HOLDS
                self._assign(target, t, top)
        elif isinstance(s, ast.AugAssign | ast.AnnAssign):
            if s.value is not None:
                self.check_expr(s.value, env)
                self._assign(s.target, self.taint(s.value, env), top=False)
        elif isinstance(s, ast.Return):
            if s.value is not None:
                self.check_expr(s.value, env)
                if t := self.taint(s.value, env):
                    self.returns = True
                    self.return_taint = _join(self.return_taint, t)
        elif isinstance(s, ast.Expr):
            self.check_expr(s.value, env)
            call = s.value
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
                if any(self.taint(a, env) for a in call.args):
                    self._assign(call.func, HOLDS, top=False)
        elif isinstance(s, ast.For | ast.AsyncFor):
            self.check_expr(s.iter, env)
            it = self.taint(s.iter, env)
            if it == NONE:
                self.sinks.append((s.iter.lineno, "iteration"))
            self._assign(s.target, NONE if it == HOLDS else "", top=False)
            self._block(s.body, False)
            self._block(s.orelse, False)
        elif isinstance(s, ast.If | ast.While):
            self.check_expr(s.test, env)
            self._block(s.body, False)
            self._block(s.orelse, False)
        elif isinstance(s, ast.With | ast.AsyncWith):
            for item in s.items:
                self.check_expr(item.context_expr, env)
            self._block(s.body, False)
        elif isinstance(s, ast.Try):
            for part in (s.body, *(h.body for h in s.handlers), s.orelse, s.finalbody):
                self._block(part, False)
        else:
            for c in ast.iter_child_nodes(s):
                if not isinstance(c, ast.stmt):
                    self.check_expr(c, env)


def _join(a: str, b: str) -> str:
    return NONE if NONE in (a, b) else (a or b)


def _callers_with_lines(graph: Graph, e: ProgramEntity) -> list[tuple[ProgramEntity, list[int]]]:
    out = []
    for g in graph.store.edges_to(e.entity_id, Relation.CALLS):
        src = graph.store.entity(g.src)
        if src is not None and src.kind in _CODE:
            out.append((src, list(g.attrs.get("lines") or [])))
    return out


def suspects_for(graph: Graph, seed: Seed, max_calls: int = MAX_CALLS) -> list[Suspect]:
    entity = graph.store.entity(seed.entity)
    if entity is None:
        return []
    if seed.kind == "get":
        start = [_Task(entity, (entity.entity_id,), get_seed=True)]
    else:
        start = [
            _Task(
                c,
                (entity.entity_id, c.entity_id),
                tainted_calls=frozenset((line, entity.entity_id, NONE) for line in lines),
            )
            for c, lines in _callers_with_lines(graph, entity)
        ]
    found: dict[tuple[str, int], Suspect] = {}
    seen: set[tuple] = set()
    queue = list(start)
    while queue:
        task = queue.pop(0)
        key = (task.entity.entity_id, tuple(sorted(task.env.items())), task.tainted_calls)
        if key in seen or len(task.chain) - 1 > max_calls:
            continue
        seen.add(key)
        func = _func(graph, task.entity)
        if func is None:
            continue
        a = _Analysis(graph, task, func)
        a.run()
        for line, kind in a.sinks:
            k = (task.entity.entity_id, line)
            s = Suspect(seed, task.chain, task.entity.entity_id, line, kind)
            if k not in found or s.calls < found[k].calls:
                found[k] = s
        for callee_id, bound in a.passes:
            callee = graph.store.entity(callee_id)
            if callee is not None and callee_id not in task.chain:
                queue.append(_Task(callee, (*task.chain, callee_id), env=bound))
        if a.returns:
            for caller, lines in _callers_with_lines(graph, task.entity):
                if caller.entity_id in task.chain:
                    continue
                calls = frozenset((ln, task.entity.entity_id, a.return_taint) for ln in lines)
                queue.append(_Task(caller, (*task.chain, caller.entity_id), tainted_calls=calls))
    return list(found.values())


def find_suspects(graph: Graph, max_calls: int = MAX_CALLS) -> list[Suspect]:
    """All suspects, ranked: fewest calls, then seed kind, then names. Fixed before any run."""
    out = [s for seed in find_seeds(graph) for s in suspects_for(graph, seed, max_calls)]
    name = {e.entity_id: e.qualified_name for e in graph.store.entities(graph.snapshot)}
    return sorted(
        out,
        key=lambda s: (
            s.calls,
            SEED_ORDER[s.seed.kind],
            name[s.seed.entity],
            name[s.sink],
            s.sink_line,
        ),
    )

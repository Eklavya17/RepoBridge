"""Plant bugs in real repositories and keep the ones an existing test catches.

    python testing/planted/make_planted.py --n 10 --seed 527            # writes testing/planted/cases
    python testing/planted/make_planted.py --rebuild testing/planted/manifest.json

Rules, fixed before any case is seen (so the set is held out from the tracer's design):

1. Repositories come from ``repos.toml`` (pure Python, flat layout). Each is cloned once; the
   commit used is written to the manifest.
2. The full test suite runs once per repository. Only tests that pass there are used.
3. Candidate mutations are every match of seven operators inside non-test functions:
   ``get_no_default``      ``d.get(k, default)`` -> ``d.get(k)``
   ``or_default_removed``  ``x = a or b`` / ``return a or b`` -> ``a``
   ``none_check_removed``  a one-statement ``if x is None:`` / ``if not x:`` block is deleted
   ``off_by_one``          ``<`` <-> ``<=``, ``>`` <-> ``>=`` in an ``if`` / ``while`` test
   ``key_casing``          ``d["key"]`` -> ``d["Key"]``
   ``swapped_args``        ``f(a, b)`` -> ``f(b, a)`` for a function the graph resolves
   ``return_none``         one of several value-returning ``return`` lines returns ``None``
4. Candidates are shuffled with ``--seed`` and taken round-robin across repositories. For each,
   the tests the call graph says reach the function are run on the mutated code.
5. A mutation is kept only if a test that passed now fails, the failure's innermost repository
   frame is inside a function, and that function is connected to the mutated one in the call
   graph. Depth = call-graph distance (either direction) from the crash site to the mutated
   function; 0 means it crashed inside the mutated function.
6. Quotas: half of ``--n`` with depth <= 2, half with depth >= 3; at most 30% of cases per
   operator, at most ceil(n / repos) + 1 per repository, one per function.

Each kept case becomes ``<out>/<id>/repo`` (the mutated repository, tests included) and
``<out>/<id>/ground_truth.toml`` in the format ``testing/runners/run_end_to_end.py`` reads. The
manifest lists every case with its exact mutation, plus how many candidates each rule rejected,
so ``--rebuild`` recreates the cases from the commits without rerunning the search.

Runs the repositories' test suites many times: run it on the test VM, not on a laptop.
"""

import argparse
import ast
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tomllib
from collections import Counter, deque
from dataclasses import asdict, dataclass
from pathlib import Path

from repobridge.context.anchors import entity_at, parse_traceback
from repobridge.core import ids
from repobridge.core.schemas import EntityKind, Relation
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
COPY_IGNORE = shutil.ignore_patterns(
    ".git", "__pycache__", ".pytest_cache", ".tox", ".nox", ".venv", "*.pyc", "*.egg-info", "build"
)
# Swapping the arguments of these fails on the line itself and says nothing about context.
BUILTINS = frozenset(
    "isinstance issubclass getattr setattr hasattr delattr super print range zip map filter "
    "min max divmod pow round format iter next sorted enumerate open len str int float".split()
)
_SUMMARY = re.compile(r"^(PASSED|FAILED|ERROR) (.+?)(?: - .*)?$")


@dataclass(frozen=True)
class Mutation:
    path: str  # repo-relative, '/' separators
    start: int  # first line replaced, 1-based
    end: int  # last line replaced, inclusive
    old: str  # exact text of lines start..end, newlines included
    new: str  # replacement text; "" deletes the lines
    operator: str
    entity: str  # qualified name of the mutated function
    note: str


# ------------------------------------------------------------------------------ operators


def _seg(source: str, node: ast.AST) -> str | None:
    return ast.get_source_segment(source, node)


def _one_line(node: ast.AST) -> bool:
    return getattr(node, "lineno", 0) == getattr(node, "end_lineno", -1)


def _replace(line: str, node: ast.AST, text: str) -> str:
    """Replace ``node``'s columns in ``line`` (ast offsets are UTF-8 byte offsets)."""
    b = line.encode("utf-8")
    return (b[: node.col_offset] + text.encode("utf-8") + b[node.end_col_offset :]).decode("utf-8")


def _own_nodes(fn: ast.AST) -> tuple[list[ast.AST], dict[ast.AST, ast.AST]]:
    """Nodes of ``fn``'s own body (nested functions, lambdas and classes are other entities),
    in source order, and each node's parent."""
    other = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef
    body = [s for s in fn.body if not isinstance(s, other)]
    parents: dict[ast.AST, ast.AST] = {s: fn for s in body}
    stack, out = list(body), []
    while stack:
        n = stack.pop()
        out.append(n)
        for c in ast.iter_child_nodes(n):
            if isinstance(c, other):
                continue
            parents[c] = n
            stack.append(c)
    out.sort(key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))
    return out, parents


def _is_none_check(test: ast.AST) -> bool:
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return isinstance(test.operand, ast.Name | ast.Attribute)
    return (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Is)
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value is None
    )


def _in_longer_block(node: ast.AST, parents: dict) -> bool:
    """Deleting ``node`` leaves its block non-empty."""
    parent = parents.get(node)
    for name in ("body", "orelse", "finalbody"):
        block = getattr(parent, name, None)
        if isinstance(block, list) and any(s is node for s in block):
            return len(block) > 1
    return False


def mutations_in(
    fn: ast.AST, source: str, path: str, qualname: str, callee_names: set[str]
) -> list[Mutation]:
    """Every operator match inside one function. ``callee_names``: short names of the functions
    the graph resolves as its callees (``swapped_args`` only swaps calls to those)."""
    lines = source.splitlines(keepends=True)
    nodes, parents = _own_nodes(fn)
    value_returns = [
        n
        for n in nodes
        if isinstance(n, ast.Return)
        and n.value is not None
        and not (isinstance(n.value, ast.Constant) and n.value.value is None)
    ]
    out: list[Mutation] = []

    def line_edit(node: ast.AST, text: str | None, op: str, note: str) -> None:
        if text is None:
            return
        old = lines[node.lineno - 1]
        new = _replace(old, node, text)
        if new != old:
            out.append(Mutation(path, node.lineno, node.lineno, old, new, op, qualname, note))

    for n in nodes:
        if isinstance(n, ast.Call) and _one_line(n) and not n.keywords:
            f = n.func
            if isinstance(f, ast.Attribute) and f.attr == "get" and len(n.args) == 2:
                recv, key = _seg(source, f.value), _seg(source, n.args[0])
                if recv and key:
                    line_edit(
                        n, f"{recv}.get({key})", "get_no_default", f"`{recv}.get` lost its default"
                    )
            name = (
                f.id
                if isinstance(f, ast.Name)
                else f.attr
                if isinstance(f, ast.Attribute)
                else None
            )
            if (
                name
                and name in callee_names
                and name not in BUILTINS
                and len(n.args) == 2
                and all(isinstance(a, ast.Name | ast.Attribute) for a in n.args)
            ):
                a, b, fs = _seg(source, n.args[0]), _seg(source, n.args[1]), _seg(source, f)
                if a and b and fs and a != b:
                    line_edit(
                        n, f"{fs}({b}, {a})", "swapped_args", f"arguments of `{name}` swapped"
                    )
        elif (
            isinstance(n, ast.BoolOp)
            and isinstance(n.op, ast.Or)
            and len(n.values) == 2
            and _one_line(n)
            and isinstance(parents.get(n), ast.Assign | ast.AnnAssign | ast.Return)
        ):
            line_edit(n, _seg(source, n.values[0]), "or_default_removed", "`or` fallback removed")
        elif (
            isinstance(n, ast.Compare)
            and len(n.ops) == 1
            and isinstance(n.ops[0], ast.Lt | ast.LtE | ast.Gt | ast.GtE)
            and _one_line(n)
            and isinstance(parents.get(n), ast.If | ast.While | ast.IfExp)
        ):
            flip = {ast.Lt: "<=", ast.LtE: "<", ast.Gt: ">=", ast.GtE: ">"}[type(n.ops[0])]
            left, right = _seg(source, n.left), _seg(source, n.comparators[0])
            if left and right:
                line_edit(
                    n, f"{left} {flip} {right}", "off_by_one", "boundary comparison off by one"
                )
        elif (
            isinstance(n, ast.Subscript)
            and isinstance(n.ctx, ast.Load)
            and _one_line(n)
            and isinstance(n.slice, ast.Constant)
            and isinstance(n.slice.value, str)
            and re.fullmatch(r"[a-z][a-z0-9_]{2,}", n.slice.value)
        ):
            key, base = n.slice.value, _seg(source, n.value)
            if base:
                bad = key[0].upper() + key[1:]
                line_edit(n, f"{base}[{bad!r}]", "key_casing", f"key {key!r} written as {bad!r}")
        elif (
            isinstance(n, ast.Return)
            and n.value is not None
            and _one_line(n)
            and not isinstance(n.value, ast.Constant)
            and len(value_returns) >= 2
        ):
            line_edit(n.value, "None", "return_none", "one return path returns None")
        elif (
            isinstance(n, ast.If)
            and not n.orelse
            and len(n.body) == 1
            and isinstance(n.body[0], ast.Assign | ast.AugAssign | ast.Return | ast.Raise)
            and _is_none_check(n.test)
            and _in_longer_block(n, parents)
        ):
            start, end = n.lineno, n.body[0].end_lineno
            old = "".join(lines[start - 1 : end])
            out.append(
                Mutation(
                    path, start, end, old, "", "none_check_removed", qualname, "None check removed"
                )
            )
    return out


def apply_mutation(text: str, m: Mutation) -> str:
    lines = text.splitlines(keepends=True)
    if "".join(lines[m.start - 1 : m.end]) != m.old:
        raise ValueError(f"{m.path}:{m.start} does not hold the expected text")
    return "".join(lines[: m.start - 1]) + m.new + "".join(lines[m.end :])


def make_fix(original: str, m: Mutation) -> tuple[str, str]:
    """The reverse edit as (search, replace) on the mutated file, with just enough surrounding
    lines that ``search`` occurs exactly once (the repair format's rule)."""
    orig = original.splitlines(keepends=True)
    new_lines = m.new.splitlines(keepends=True)
    mut = orig[: m.start - 1] + new_lines + orig[m.end :]
    mut_text = "".join(mut)
    s, e_new, e_old = m.start - 1, m.start - 1 + len(new_lines), m.end
    before = after = 0
    while True:
        lo, hi_new, hi_old = s - before, e_new + after, e_old + after
        search = "".join(mut[lo:hi_new])
        if search.strip() and mut_text.count(search) == 1:
            return search, "".join(orig[lo:hi_old])
        if lo > 0 and (before <= after or hi_new >= len(mut)):
            before += 1
        elif hi_new < len(mut):
            after += 1
        else:
            raise ValueError(f"no unique context for the fix at {m.path}:{m.start}")


def line_in_original(m: Mutation, path: str, line: int) -> int:
    """Map a line of the mutated file back to the original (a deletion shifts later lines)."""
    shift = (m.end - m.start + 1) - len(m.new.splitlines())
    if path == m.path and line >= m.start + len(m.new.splitlines()):
        return line + shift
    return line


# ------------------------------------------------------------------------------ graph


def node_id(test) -> str:
    """Pytest node ID of a test entity: ``tests/test_x.py::TestC::test_y``."""
    module = test.path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")
    q = test.qualified_name
    rest = q[len(module) + 1 :] if q.startswith(module + ".") else q.rsplit(".", 1)[-1]
    return f"{test.path}::{rest.replace('.', '::')}"


def is_test_path(path: str) -> bool:
    parts = path.removesuffix(".py").split("/")
    return parts[-1].startswith("test_") or parts[-1].endswith("_test") or "tests" in parts[:-1]


def call_distance(graph: Graph, a: str, b: str, limit: int = 8) -> int | None:
    """Shortest number of resolved CALLS edges between two entities, either direction."""
    if a == b:
        return 0
    seen, queue = {a}, deque([(a, 0)])
    while queue:
        node, d = queue.popleft()
        if d >= limit:
            continue
        nxt = [g.dst for g in graph.store.edges_from(node, Relation.CALLS, resolved=True)]
        nxt += [g.src for g in graph.store.edges_to(node, Relation.CALLS, resolved=True)]
        for n in nxt:
            if n == b:
                return d + 1
            if n not in seen:
                seen.add(n)
                queue.append((n, d + 1))
    return None


def find_def(tree: ast.Module, entity) -> ast.AST | None:
    short = entity.qualified_name.rsplit(".", 1)[-1]
    best = None
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
            and n.name == short
            and entity.span.start_line <= n.lineno <= entity.span.end_line
        ):
            if best is None or n.lineno < best.lineno:  # the def itself, not a nested one
                best = n
    return best


# ------------------------------------------------------------------------------ pytest


def pytest(root: Path, args: list[str], timeout: float) -> tuple[int, str] | None:
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return None
    return r.returncode, r.stdout + r.stderr


def summary(output: str) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {"PASSED": set(), "FAILED": set(), "ERROR": set()}
    for line in output.splitlines():
        m = _SUMMARY.match(line.strip())
        if m:
            out[m.group(1)].add(m.group(2))
    return out


# ------------------------------------------------------------------------------ repos


@dataclass
class Repo:
    name: str
    url: str
    root: Path
    commit: str
    graph: Graph
    passing: set[str]  # test node IDs (parameters stripped) whose every case passed


def clone(name: str, url: str, ref: str, work: Path, commit: str | None = None) -> tuple[Path, str]:
    root = work / name
    if not (root / ".git").exists():
        subprocess.run(["git", "clone", "-q", url, str(root)], check=True)
    git = ["git", "-C", str(root)]
    subprocess.run([*git, "fetch", "-q", "--all", "--tags"], check=False)
    subprocess.run([*git, "reset", "-q", "--hard"], check=True)  # undo a stopped run's mutation
    if commit:
        subprocess.run([*git, "checkout", "-q", "--force", commit], check=True)
    elif subprocess.run([*git, "checkout", "-q", "--force", ref], check=False).returncode == 0:
        subprocess.run([*git, "pull", "-q", "--ff-only"], check=False)
    else:
        print(f"{name}: no ref {ref!r}; using the default branch", file=sys.stderr)
    sha = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    return root, sha


def prepare(spec: dict, work: Path, timeout: float) -> Repo | None:
    root, sha = clone(spec["name"], spec["url"], spec.get("ref", "master"), work)
    store = GraphStore(":memory:")
    store.save(index_repository(root, ids.make_snapshot(sha)))
    res = pytest(root, ["-rA", "--tb=no"], timeout)
    if res is None:
        print(f"{spec['name']}: test suite timed out; skipped", file=sys.stderr)
        return None
    s = summary(res[1])
    bad = {t.split("[", 1)[0] for t in s["FAILED"] | s["ERROR"]}
    passing = {t.split("[", 1)[0] for t in s["PASSED"]} - bad
    print(f"{spec['name']} @ {sha[:12]}: {len(passing)} passing tests", file=sys.stderr)
    return Repo(spec["name"], spec["url"], root, sha, Graph(store), passing)


def candidates(repo: Repo) -> list[Mutation]:
    out: list[Mutation] = []
    trees: dict[str, tuple[str, ast.Module]] = {}
    for e in repo.graph.store.entities(repo.graph.snapshot):
        if e.kind not in (EntityKind.FUNCTION, EntityKind.METHOD) or is_test_path(e.path):
            continue
        if e.path not in trees:
            text = (repo.root / e.path).read_text(encoding="utf-8")
            try:
                trees[e.path] = (text, ast.parse(text))
            except SyntaxError:
                continue
        text, tree = trees[e.path]
        fn = find_def(tree, e)
        if fn is None:
            continue
        callees = {c.qualified_name.rsplit(".", 1)[-1] for c in repo.graph.callees(e.entity_id)}
        out += mutations_in(fn, text, e.path, e.qualified_name, callees)
    return sorted(out, key=lambda m: (m.path, m.start, m.operator))


# ------------------------------------------------------------------------------ search


def try_mutation(
    repo: Repo, m: Mutation, max_tests: int, timeout: float
) -> tuple[dict | None, str]:
    """Run the tests that reach the mutated function. Returns (case, "") or (None, reason)."""
    target = repo.graph.entity(m.entity)
    tests = sorted({node_id(t) for t in repo.graph.tests_for(target.entity_id)} & repo.passing)
    if not tests:
        return None, "no passing test reaches it"
    tests = tests[:max_tests]
    path = repo.root / m.path
    original = path.read_text(encoding="utf-8")
    mutated = apply_mutation(original, m)
    try:
        ast.parse(mutated)
    except SyntaxError:
        return None, "mutation does not parse"
    try:
        path.write_text(mutated, encoding="utf-8")
        res = pytest(repo.root, ["-rf", "--tb=no", *tests], timeout)
        if res is None:
            return None, "tests timed out"
        failed = sorted(summary(res[1])["FAILED"])
        if not failed:
            return None, "no test failed" if res[0] in (0, 1) else "pytest error"
        first = failed[0]
        detail = pytest(repo.root, ["--tb=native", first], timeout)
    finally:
        path.write_text(original, encoding="utf-8")
    if detail is None:
        return None, "tests timed out"
    failure = parse_traceback(detail[1], repo.root)
    if not failure.frames:
        return None, "no repository frame in the traceback"
    f = failure.frames[-1]
    crash = entity_at(repo.graph, f.path, line_in_original(m, f.path, f.line))
    if crash is None:
        return None, "crash outside a function"
    depth = call_distance(repo.graph, crash.entity_id, target.entity_id)
    if depth is None:
        return None, "crash site not connected to the mutation"
    test_entity = entity_at(repo.graph, failure.frames[0].path, failure.frames[0].line)
    search, replace = make_fix(original, m)
    return {
        "repo": repo.name,
        "url": repo.url,
        "commit": repo.commit,
        "mutation": asdict(m),
        "depth": depth,
        "failure_kind": "wrong_result" if crash.kind is EntityKind.TEST else "crash",
        "node_id": first,
        "test": test_entity.qualified_name if test_entity else first,
        "error": failure.summary[:300],
        "crash_site": crash.qualified_name,
        "failing_tests": len(failed),
        "tests_run": len(tests),
        "fix": {"path": m.path, "search": search, "replace": replace},
    }, ""


def search(repos: list[Repo], n: int, seed: int, max_tries: int, max_tests: int, timeout: float):
    rng = random.Random(seed)
    pools = []
    for r in repos:
        pool = candidates(r)
        rng.shuffle(pool)
        pools.append((r, pool))
        print(f"{r.name}: {len(pool)} candidate mutations", file=sys.stderr)
    quota = {"shallow": n // 2, "deep": n - n // 2}
    per_op, per_repo = math.ceil(n * 0.3), math.ceil(n / len(repos)) + 1
    kept: list[dict] = []
    used_fns: set[tuple[str, str]] = set()
    ops, by_repo, rejected = Counter(), Counter(), Counter()
    tries = 0
    while len(kept) < n and tries < max_tries and any(p for _, p in pools):
        for repo, pool in pools:
            if not pool or len(kept) >= n or tries >= max_tries:
                continue
            m = pool.pop()
            if (repo.name, m.entity) in used_fns:
                rejected["function already used"] += 1
                continue
            if ops[m.operator] >= per_op:
                rejected["operator quota full"] += 1
                continue
            if by_repo[repo.name] >= per_repo:
                rejected["repository quota full"] += 1
                continue
            tries += 1
            case, reason = try_mutation(repo, m, max_tests, timeout)
            if case is None:
                rejected[reason] += 1
                continue
            bucket = "shallow" if case["depth"] <= 2 else "deep"
            if quota[bucket] == 0:
                rejected[f"{bucket} quota full"] += 1
                continue
            quota[bucket] -= 1
            ops[m.operator] += 1
            by_repo[repo.name] += 1
            used_fns.add((repo.name, m.entity))
            case["id"] = f"{len(kept) + 1:02d}_{repo.name}_{m.operator}"
            case["bucket"] = bucket
            kept.append(case)
            print(
                f"kept {case['id']}: depth {case['depth']}, {case['failure_kind']}, "
                f"{m.entity} -> {case['crash_site']}",
                file=sys.stderr,
            )
    return kept, rejected, tries


# ------------------------------------------------------------------------------ output


def _s(x: str) -> str:
    return json.dumps(x, ensure_ascii=False)  # JSON string escapes are valid TOML


def ground_truth(case: dict, seed: int) -> str:
    m = case["mutation"]
    required = list(dict.fromkeys(x for x in (case["crash_site"], m["entity"], case["test"]) if x))
    lines = [
        "# Planted bug, written by testing/planted/make_planted.py. Do not edit by hand.",
        f"required_entities = [{', '.join(_s(x) for x in required)}]",
        "",
        "[task]",
        f"test = {_s(case['test'])}",
        f"node_id = {_s(case['node_id'])}",
        f"error = {_s(case['error'])}",
        f"crash_site = {_s(case['crash_site'])}",
        "",
        "[root_cause]",
        f"entity = {_s(m['entity'])}",
        "",
        "[fix]",
        f"path = {_s(case['fix']['path'])}",
        f"search = {_s(case['fix']['search'])}",
        f"replace = {_s(case['fix']['replace'])}",
        "",
        "[planted]",
        f"repo = {_s(case['repo'])}",
        f"url = {_s(case['url'])}",
        f"commit = {_s(case['commit'])}",
        f"operator = {_s(m['operator'])}",
        f"note = {_s(m['note'])}",
        f"depth = {case['depth']}",
        f"bucket = {_s(case['bucket'])}",
        f"failure_kind = {_s(case['failure_kind'])}",
        f"failing_tests = {case['failing_tests']}",
        f"tests_run = {case['tests_run']}",
        f"seed = {seed}",
        "",
    ]
    return "\n".join(lines)


def write_case(case: dict, src_root: Path, out: Path, seed: int) -> None:
    d = out / case["id"]
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(src_root, d / "repo", ignore=COPY_IGNORE)
    m = Mutation(**case["mutation"])
    target = d / "repo" / m.path
    target.write_text(apply_mutation(target.read_text(encoding="utf-8"), m), encoding="utf-8")
    (d / "ground_truth.toml").write_text(ground_truth(case, seed), encoding="utf-8")


def rebuild(manifest: Path, out: Path, work: Path) -> int:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    for case in data["cases"]:
        root, _ = clone(case["repo"], case["url"], case["commit"], work, commit=case["commit"])
        write_case(case, root, out, data["seed"])
        print(f"rebuilt {case['id']}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--repos", type=Path, default=HERE / "repos.toml")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--seed", type=int, default=527)
    ap.add_argument("--max-tries", type=int, default=400, help="mutations actually tested")
    ap.add_argument("--max-tests", type=int, default=40, help="tests run per mutation")
    ap.add_argument("--timeout", type=float, default=600, help="seconds per pytest call")
    ap.add_argument("--work", type=Path, default=Path.home() / "rb-work" / "planted-repos")
    ap.add_argument("--out", type=Path, default=HERE / "cases")
    ap.add_argument("--manifest", type=Path, default=HERE / "manifest.json")
    ap.add_argument("--rebuild", type=Path, help="recreate the cases in a manifest, no search")
    args = ap.parse_args(argv)
    args.work.mkdir(parents=True, exist_ok=True)
    if args.rebuild:
        return rebuild(args.rebuild, args.out, args.work)

    specs = tomllib.loads(args.repos.read_text(encoding="utf-8"))["repo"]
    repos = [r for r in (prepare(s, args.work, args.timeout) for s in specs) if r]
    kept, rejected, tries = search(
        repos, args.n, args.seed, args.max_tries, args.max_tests, args.timeout
    )
    args.out.mkdir(parents=True, exist_ok=True)
    for case in kept:
        write_case(case, next(r.root for r in repos if r.name == case["repo"]), args.out, args.seed)
    args.manifest.write_text(
        json.dumps(
            {
                "seed": args.seed,
                "n": args.n,
                "tries": tries,
                "repos": [{"name": r.name, "url": r.url, "commit": r.commit} for r in repos],
                "rejected": dict(rejected.most_common()),
                "cases": kept,
            },
            indent=1,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\n{len(kept)}/{args.n} cases after {tries} tested mutations -> {args.out}")
    for c in kept:
        print(f"  {c['id']:<36} depth {c['depth']}  {c['failure_kind']:<12} {c['error'][:60]}")
    print("rejected: " + ", ".join(f"{k} {v}" for k, v in rejected.most_common()))
    if len(kept) < args.n:
        print("Fewer cases than asked: raise --max-tries or add repositories to repos.toml.")
    return 0 if kept else 1


if __name__ == "__main__":
    raise SystemExit(main())

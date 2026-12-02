"""Anchors from issue text, for the issue-only setting (docs/evaluation.md §6.6).

SWE-bench-style tasks give the issue text and no failing test. Most issues have no traceback
(4 of the 20 Lite pilot issues do), so anchors come from three kinds of evidence:

- **frames**: ``File "...", line N, in f`` and ``path.py:N:`` lines (tracebacks and warnings).
  Paths from another install (``/usr/lib/python3.10/site-packages/matplotlib/colors.py``) are
  mapped to the indexed file by the longest unique path suffix. Line numbers may come from
  another version, so a frame's function name is preferred over its line when both exist.
- **names**: code-like identifiers (dotted, snake_case, CamelCase, called, or in backticks or
  code blocks). Each is looked up by its longest suffix that exists in the graph. A name that
  matches more than ``max_hits`` functions (``filter``, ``get``) is dropped and reported as
  ambiguous, never guessed.
- **files**: indexed files named by a frame or a path in the text.

Names the issue defines itself (``class A(models.Model)``, ``def f``) are not looked up, nor
dotted names of modules (``django.contrib.auth`` in an import line), which would otherwise
shrink to an unrelated function (``auth``). Functions in test files are not name anchors:
issues describe library behaviour, and the fix is never in a test.
Anchors are ranked: frames innermost first, then names matching fewer entities, then names
mentioned more often, then earlier mentions.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from repobridge.context.anchors import entity_at
from repobridge.core.schemas import EntityKind, ProgramEntity
from repobridge.graph.traversal import Graph

_FRAME = re.compile(
    r'File "(?P<path>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>[\w<>]+))?'
    r"|(?P<path2>[\w./\\:~-]+\.py):(?P<line2>\d+)"
)
_PATH = re.compile(r"(?<![\w/])(?P<path>(?:[\w.-]+/)+[\w.-]+\.py)\b")
_IDENT = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
_CODE_SPAN = re.compile(r"```.*?```|`[^`\n]+`", re.DOTALL)
_DEFINED = re.compile(r"^\s*(?:class|def)\s+([A-Za-z_]\w*)", re.MULTILINE)
_FUNC_KINDS = (EntityKind.FUNCTION, EntityKind.METHOD)
# Too common to mean one function even when the graph has only a few of them.
_STOP = frozenset(
    "self cls None True False print return import from len str int list dict set tuple "
    "object type isinstance range open super property staticmethod classmethod "
    "__init__ __call__ __repr__ __str__ __eq__ __getitem__ __setitem__ main test setup".split()
)


@dataclass(frozen=True)
class IssueAnchor:
    entity: ProgramEntity
    source: str  # "frame" or "name"
    evidence: str  # the text in the issue that produced it
    hits: int  # how many functions the mention matched (1 = unique)


@dataclass
class IssueAnchors:
    anchors: list[IssueAnchor] = field(default_factory=list)
    files: list[str] = field(default_factory=list)  # indexed files the issue names
    ambiguous: dict[str, int] = field(default_factory=dict)  # mention -> matches, dropped
    unresolved_frames: list[str] = field(default_factory=list)  # in-repo-looking, not found

    @property
    def entities(self) -> list[ProgramEntity]:
        return [a.entity for a in self.anchors]


def repo_path(path: str, indexed: list[str]) -> str | None:
    """The indexed file a path from the issue refers to: the longest path suffix that matches
    exactly one indexed file. A bare file name counts only if it is unique."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    for k in range(len(parts), 0, -1):
        suffix = "/".join(parts[-k:])
        hits = [p for p in indexed if p == suffix or p.endswith("/" + suffix)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            return None  # a shorter suffix only matches more files
    return None


def is_test_path(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    name = parts[-1]
    return (
        any(p in ("tests", "test", "testing") for p in parts[:-1])
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
    )


def _code_like(token: str, in_code: bool, called: bool) -> bool:
    if len(token) < 3 or token in _STOP:
        return False
    if in_code or called or "." in token or "_" in token:
        return True
    return any(c.isupper() for c in token[1:]) and any(c.islower() for c in token)


def mentions(text: str) -> Counter:
    """Code-like identifiers in the issue, with counts, in order of first mention."""
    spans = [(m.start(), m.end()) for m in _CODE_SPAN.finditer(text)]
    defined = set(_DEFINED.findall(text))
    out: Counter = Counter()
    for m in _IDENT.finditer(text):
        token = m.group().strip(".")
        if token.split(".")[0] in defined or token.split(".")[-1] in defined:
            continue
        in_code = any(a <= m.start() < b for a, b in spans)
        called = text[m.end() : m.end() + 1] == "("
        if _code_like(token, in_code, called):
            out[token] += 1
    return out


def _lookup(graph: Graph, name: str) -> tuple[str, list[ProgramEntity]]:
    """Functions or methods outside test files for the longest suffix of ``name`` that the
    graph knows."""
    parts = name.split(".")
    for k in range(len(parts)):
        suffix = ".".join(parts[k:])
        if suffix in _STOP:
            break
        hits = [
            e
            for e in graph.find_symbol(suffix)
            if e.kind in _FUNC_KINDS and not is_test_path(e.path)
        ]
        if hits:
            return suffix, hits
    return "", []


def issue_anchors(graph: Graph, text: str, max_hits: int = 3, max_anchors: int = 6) -> IssueAnchors:
    out = IssueAnchors()
    module_entities = graph.store.entities(graph.snapshot, EntityKind.MODULE)
    modules = sorted({e.path for e in module_entities})
    module_names = {e.qualified_name for e in module_entities}

    def names_module(token: str) -> bool:
        if "." not in token:
            return False
        return token in module_names or any(q.endswith("." + token) for q in module_names)

    seen: set[str] = set()
    ranked: list[IssueAnchor] = []

    # Frames, innermost (last printed) first.
    frame_anchors: list[IssueAnchor] = []
    for m in _FRAME.finditer(text):
        raw = m.group("path") or m.group("path2")
        line = int(m.group("line") or m.group("line2"))
        func = m.group("func")
        path = repo_path(raw, modules)
        if path is None:
            if "site-packages" in raw and Path(raw).suffix == ".py":
                out.unresolved_frames.append(f"{raw}:{line}")
            continue
        if path not in out.files:
            out.files.append(path)
        e = None
        if func and not func.startswith("<"):
            named = [x for x in graph.find_symbol(func) if x.path == path and x.kind in _FUNC_KINDS]
            e = named[0] if len(named) == 1 else None
        e = e or entity_at(graph, path, line)
        if e is not None and e.kind in _FUNC_KINDS:
            frame_anchors.append(IssueAnchor(e, "frame", m.group().strip(), 1))
    for a in reversed(frame_anchors):
        if a.entity.entity_id not in seen:
            seen.add(a.entity.entity_id)
            ranked.append(a)

    for m in _PATH.finditer(text):
        path = repo_path(m.group("path"), modules)
        if path and path not in out.files:
            out.files.append(path)

    # Names: fewer matches first, then more mentions, then first mention.
    found = mentions(text)
    candidates = []
    for order, (token, count) in enumerate(found.items()):
        if names_module(token):
            continue
        suffix, hits = _lookup(graph, token)
        if not hits:
            continue
        if len(hits) > max_hits:
            out.ambiguous[suffix] = len(hits)
            continue
        candidates.append((len(hits), -count, order, token, hits))
    for n_hits, _, _, token, hits in sorted(candidates, key=lambda c: c[:3]):
        for e in hits:
            if e.entity_id not in seen:
                seen.add(e.entity_id)
                ranked.append(IssueAnchor(e, "name", token, n_hits))

    out.anchors = ranked[:max_anchors]
    for a in out.anchors:
        if a.entity.path not in out.files:
            out.files.append(a.entity.path)
    return out

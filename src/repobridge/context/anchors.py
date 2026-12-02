"""Turn what we know about a failure into anchor entities: where retrieval starts.

Sources, in the order they are tried:
- explicit names (a failing test ID like ``tests/test_x.py::test_y`` or a qualified name),
- traceback frames (``File "shop/pricing.py", line 11, in apply_rate`` or pytest's
  ``shop/pricing.py:11: TypeError``), mapped to the innermost entity containing that line.

Anchors are returned in a stable order with duplicates removed. Names that cannot be resolved
are reported, never guessed.
"""

import re
from dataclasses import dataclass, field

from repobridge.core.schemas import EntityKind, ProgramEntity
from repobridge.graph.traversal import Graph, GraphQueryError

_PY_FRAME = re.compile(r'File "(?P<path>[^"]+)", line (?P<line>\d+)')
_PYTEST_FRAME = re.compile(r"^(?P<path>[\w./\\-]+\.py):(?P<line>\d+):", re.MULTILINE)
_CODE_KINDS = (EntityKind.FUNCTION, EntityKind.METHOD, EntityKind.TEST)


@dataclass
class Anchors:
    entities: list[ProgramEntity] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)

    def add(self, e: ProgramEntity) -> None:
        if all(x.entity_id != e.entity_id for x in self.entities):
            self.entities.append(e)

    @property
    def ids(self) -> list[str]:
        return [e.entity_id for e in self.entities]


def entity_at(graph: Graph, path: str, line: int) -> ProgramEntity | None:
    """The innermost function, method or test whose span contains ``path:line`` (request R1).

    ``path`` may be absolute or repo-relative; it is matched against the end of indexed paths.
    """
    path = path.replace("\\", "/")
    best = None
    for e in graph.store.entities(graph.snapshot):
        if e.kind not in _CODE_KINDS:
            continue
        if not (path == e.path or path.endswith("/" + e.path)):
            continue
        if e.span.start_line <= line <= e.span.end_line:
            size = e.span.end_line - e.span.start_line
            if best is None or size < best.span.end_line - best.span.start_line:
                best = e
    return best


def _name_from_test_id(test_id: str) -> str:
    """``tests/test_checkout.py::TestX::test_y`` -> ``tests.test_checkout.TestX.test_y``."""
    if "::" not in test_id:
        return test_id
    path, *rest = test_id.split("::")
    module = path.removesuffix(".py").replace("/", ".").replace("\\", ".")
    return ".".join([module, *rest])


def frames(traceback: str) -> list[tuple[str, int]]:
    """``(path, line)`` frames found in a Python or pytest traceback, outermost first."""
    found = [(m["path"], int(m["line"])) for m in _PY_FRAME.finditer(traceback)]
    found += [(m["path"], int(m["line"])) for m in _PYTEST_FRAME.finditer(traceback)]
    return found


def resolve_anchors(
    graph: Graph, names: list[str] | tuple[str, ...] = (), traceback: str = ""
) -> Anchors:
    out = Anchors()
    for raw in names:
        name = _name_from_test_id(raw)
        try:
            out.add(graph.entity(name))
        except GraphQueryError:
            out.unresolved.append(raw)
    for path, line in frames(traceback):
        e = entity_at(graph, path, line)
        if e is not None:
            out.add(e)
        else:
            out.unresolved.append(f"{path}:{line}")
    return out

"""Anchors: map a symptom onto graph entities (I1: Python tracebacks).

    failure = parse_traceback(text, repo_root)         # frames inside the repo, outermost first
    anchors = anchors_from_failure(graph, failure)     # same, with the graph entity for each frame

Frames outside the repository (standard library, site-packages) are dropped. The last
anchor is the crash site.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from repobridge.core.schemas import ProgramEntity
from repobridge.graph.traversal import Graph

_FRAME = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+), in (?P<func>\S+)')
_ERROR = re.compile(
    r"^(?P<type>[A-Za-z_][\w.]*(Error|Exception|Exit|Interrupt|Warning)):\s*(?P<msg>.*)$"
)


@dataclass(frozen=True)
class Frame:
    path: str  # repo-relative, '/' separators
    line: int
    function: str
    code: str = ""  # the source line shown under the frame, if any


@dataclass(frozen=True)
class Anchor:
    frame: Frame
    entity: ProgramEntity | None


@dataclass(frozen=True)
class Failure:
    frames: tuple[Frame, ...]
    error_type: str
    message: str

    @property
    def summary(self) -> str:
        return f"{self.error_type}: {self.message}".strip()


def _relative(path: str, root: Path) -> str | None:
    p = Path(path)
    if not p.is_absolute():
        p = (root / p).resolve()
    try:
        return p.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def parse_traceback(text: str, repo_root: str | Path) -> Failure:
    """Parse a Python traceback (as printed by Python or pytest --tb=native)."""
    root = Path(repo_root)
    frames: list[Frame] = []
    lines = text.splitlines()
    error_type, message = "", ""
    for i, raw in enumerate(lines):
        m = _FRAME.match(raw)
        if m:
            rel = _relative(m.group("path"), root)
            if rel is None or "site-packages" in rel:
                continue
            code = (
                lines[i + 1].strip()
                if i + 1 < len(lines) and not _FRAME.match(lines[i + 1])
                else ""
            )
            frames.append(Frame(rel, int(m.group("line")), m.group("func"), code))
            continue
        e = _ERROR.match(raw.strip())
        if e:
            error_type, message = e.group("type"), e.group("msg")
    return Failure(tuple(frames), error_type, message)


def anchors_from_failure(graph: Graph, failure: Failure) -> list[Anchor]:
    return [Anchor(f, graph.entity_at(f.path, f.line)) for f in failure.frames]

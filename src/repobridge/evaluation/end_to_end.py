"""Score an end-to-end run against a fixture's ground truth: did the model name the root cause,
and did the patch change the root cause or only the crash site?

"Resolved" (tests pass) hides this difference: a None guard at the crash site passes the
failing test while leaving the real defect in place.
"""

import re
from typing import Any

from repobridge.context.anchors import entity_at
from repobridge.graph.traversal import Graph

_FILE = re.compile(r"^--- a/(?P<path>.+)$")
_HUNK = re.compile(r"^@@ -(?P<start>\d+)(?:,(?P<len>\d+))? \+\d+(?:,\d+)? @@")


def changed_lines(diff: str) -> dict[str, set[int]]:
    """Original-file line numbers each unified diff touches (removed lines, and the line an
    insertion follows)."""
    out: dict[str, set[int]] = {}
    path, line = None, 0
    for raw in diff.splitlines():
        if m := _FILE.match(raw):
            path = m.group("path")
            continue
        if raw.startswith("+++ "):
            continue
        if m := _HUNK.match(raw):
            line = int(m.group("start"))
            continue
        if path is None or line == 0:
            continue
        if raw.startswith("-"):
            out.setdefault(path, set()).add(line)
            line += 1
        elif raw.startswith("+"):
            out.setdefault(path, set()).add(max(line - 1, 1))
        else:
            line += 1
    return out


def patched_entities(graph: Graph, diff: str) -> list[str]:
    names: set[str] = set()
    for path, lines in changed_lines(diff).items():
        for n in lines:
            e = entity_at(graph, path, n)
            if e is not None:
                names.add(e.qualified_name)
    return sorted(names)


def _normalize(name: str) -> str:
    """Models write the same function many ways: ``shop/discount.lookup_rate``,
    ``shop/discount.py.lookup_rate``, ``report/render.py:format_line``, ``a/b.py::C.m``."""
    n = name.strip().replace("::", ".").replace(":", ".").replace("/", ".").replace("\\", ".")
    return n.replace(".py.", ".").removesuffix(".py")


def names_match(predicted: str, truth: str) -> bool:
    p = _normalize(predicted)
    return bool(p) and (p == truth or truth.endswith("." + p) or p.endswith("." + truth))


def score_attempt(graph: Graph, ground_truth: dict[str, Any], predicted: str, diff: str) -> dict:
    root = ground_truth["root_cause"]["entity"]
    crash = ground_truth.get("task", {}).get("crash_site")
    touched = patched_entities(graph, diff) if diff else []
    return {
        "root_cause": root,
        "root_cause_named": names_match(predicted, root),
        "patched_entities": touched,
        "root_cause_touched": root in touched,
        "crash_site_only": bool(crash) and crash in touched and root not in touched,
    }

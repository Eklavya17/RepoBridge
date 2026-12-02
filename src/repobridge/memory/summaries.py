"""Revision-scoped summaries keyed by (entity@rev, slot, property), with fingerprint invalidation.

In memory for now (I3 first slice): one store lives as long as the caller keeps it. A summary is
served only if it is at least ``checked`` and the source it relies on is unchanged. Entity IDs
carry the revision, so a new snapshot never sees an old snapshot's answer.
"""

from repobridge.core.rules import invalidate, is_reusable
from repobridge.core.schemas import Question, Summary
from repobridge.graph.traversal import Graph


class SummaryStore:
    def __init__(self) -> None:
        self._by_key: dict[tuple[str, str, str], Summary] = {}

    def put(self, summary: Summary) -> None:
        self._by_key[(summary.entity, summary.slot, summary.property)] = summary

    def get(self, graph: Graph, question: Question) -> Summary | None:
        key = (question.entity, question.slot, question.property)
        summary = self._by_key.get(key)
        if summary is None:
            return None
        current = {}
        for eid in summary.fingerprints:
            e = graph.store.entity(eid)
            if e is not None and e.snapshot == graph.snapshot:
                current[eid] = e.fingerprint
        checked = invalidate(summary, current)
        self._by_key[key] = checked
        return checked if is_reusable(checked) else None

"""Append-only investigation ledger (D.1) and the prompt rendered from it each turn (D.2).

One SQLite table of ``LedgerEvent`` records. Triggers refuse UPDATE and DELETE, so history is
never rewritten; a later event refers to an earlier one by ID instead (a question is closed by a
``question_closed`` event whose ``refs`` name the ``question_opened`` event).

Event types the renderer understands (others are kept and counted):

| Section | Type | Payload | Meaning |
|---|---|---|---|
| plan | ``question_opened`` | ``question``, ``entity`` | an open question on the frontier |
| plan | ``question_closed`` | ``answer`` | refs: the opened event |
| strategy | ``hypothesis`` | ``text`` | an open hypothesis |
| strategy | ``hypothesis_refuted`` / ``hypothesis_confirmed`` | ``why`` | refs: the hypothesis |
| postmortem | ``lesson`` | ``text`` | a lesson from an earlier attempt |
| execution | ``observation`` | ``action`` | refs: one ``EV-`` evidence ID |
| execution | anything else | | an action, shown as one line |

The rendered prompt has no chat history: it is rebuilt from the ledger every turn, with old
observations masked (``context/masking.py``) and a hard token cap, so it stays about the same
size however long the investigation runs.
"""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from repobridge.context.masking import KEEP, Observation, fit
from repobridge.context.tokens import count_tokens
from repobridge.core import ids
from repobridge.core.schemas import LedgerEvent, LedgerSection
from repobridge.memory.evidence import EvidenceStore

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ledger (
    seq              INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id         TEXT NOT NULL UNIQUE,
    investigation_id TEXT NOT NULL,
    section          TEXT NOT NULL,
    type             TEXT NOT NULL,
    record           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ledger_inv ON ledger (investigation_id, seq);
CREATE TRIGGER IF NOT EXISTS ledger_no_update BEFORE UPDATE ON ledger
BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ledger_no_delete BEFORE DELETE ON ledger
BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
"""

MAX_PROMPT_TOKENS = 2000
TOP_QUESTIONS = 5
TOP_HYPOTHESES = 5
TOP_LESSONS = 3


class Ledger:
    def __init__(self, path: str | Path = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        self.conn.close()

    def append(self, event: LedgerEvent) -> LedgerEvent:
        with self.conn:
            self.conn.execute(
                "INSERT INTO ledger (event_id, investigation_id, section, type, record) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    event.event_id,
                    event.investigation_id,
                    str(event.section),
                    event.type,
                    event.to_json(),
                ),
            )
        return event

    def record(
        self,
        investigation_id: str,
        section: LedgerSection,
        type: str,
        producer: str,
        *,
        refs: tuple[str, ...] = (),
        payload: dict[str, Any] | None = None,
        ts: str | None = None,
    ) -> LedgerEvent:
        """Append a new event. Its ID is fixed by the investigation and its position in it."""
        n = self.count(investigation_id)
        return self.append(
            LedgerEvent(
                event_id=ids.new_id("LE", f"{investigation_id}|{n}"),
                investigation_id=investigation_id,
                section=section,
                type=type,
                producer=producer,
                ts=ts or datetime.now(UTC).isoformat(),
                refs=refs,
                payload=payload or {},
            )
        )

    def events(
        self,
        investigation_id: str,
        section: LedgerSection | None = None,
        type: str | None = None,
    ) -> list[LedgerEvent]:
        sql = "SELECT record FROM ledger WHERE investigation_id = ?"
        args: list[Any] = [investigation_id]
        if section is not None:
            sql += " AND section = ?"
            args.append(str(section))
        if type is not None:
            sql += " AND type = ?"
            args.append(type)
        rows = self.conn.execute(sql + " ORDER BY seq", args).fetchall()
        return [LedgerEvent.from_json(r[0]) for r in rows]  # type: ignore[misc]

    def count(self, investigation_id: str) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM ledger WHERE investigation_id = ?", (investigation_id,)
        ).fetchone()[0]


# --------------------------------------------------------------------------- rendering


def _closed(events: list[LedgerEvent], types: tuple[str, ...]) -> set[str]:
    return {r for e in events if e.type in types for r in e.refs}


def open_questions(events: list[LedgerEvent]) -> list[LedgerEvent]:
    done = _closed(events, ("question_closed",))
    return [e for e in events if e.type == "question_opened" and e.event_id not in done]


def open_hypotheses(events: list[LedgerEvent]) -> list[LedgerEvent]:
    done = _closed(events, ("hypothesis_refuted", "hypothesis_confirmed"))
    return [e for e in events if e.type == "hypothesis" and e.event_id not in done]


def _line(e: LedgerEvent) -> str:
    body = json.dumps(e.payload, sort_keys=True) if e.payload else ""
    return f"- {e.type} ({e.producer}){': ' + body if body else ''}"


def render(
    ledger: Ledger,
    investigation_id: str,
    evidence: EvidenceStore | None = None,
    *,
    task: str = "",
    budget_left: int | None = None,
    max_tokens: int = MAX_PROMPT_TOKENS,
    keep: int = KEEP,
) -> str:
    """The coordinator's prompt for the next turn, rebuilt from the ledger alone.

    Fixed-size parts first (task, the newest open questions and hypotheses, lessons, counts),
    then the execution history in whatever room is left: actions as one line each, and
    observations masked except the last ``keep``. Never longer than ``max_tokens``.
    """
    events = ledger.events(investigation_id)
    questions = open_questions(events)
    hypotheses = open_hypotheses(events)
    lessons = [e for e in events if e.type == "lesson"]
    refuted = sum(e.type == "hypothesis_refuted" for e in events)
    closed = sum(e.type == "question_closed" for e in events)
    execution = [e for e in events if e.section is LedgerSection.EXECUTION]

    parts = []
    if task:
        parts.append("## Task\n" + task.strip())
    parts.append(
        "## Open questions (newest first)\n"
        + (
            "\n".join(
                f"- {e.event_id}: {e.payload.get('question', '')}"
                + (f" [{e.payload['entity']}]" if e.payload.get("entity") else "")
                for e in reversed(questions[-TOP_QUESTIONS:])
            )
            or "- none"
        )
        + (
            f"\n- ... {len(questions) - TOP_QUESTIONS} more"
            if len(questions) > TOP_QUESTIONS
            else ""
        )
    )
    parts.append(
        "## Open hypotheses\n"
        + (
            "\n".join(
                f"- {e.event_id}: {e.payload.get('text', '')}"
                for e in reversed(hypotheses[-TOP_HYPOTHESES:])
            )
            or "- none"
        )
    )
    if lessons:
        parts.append(
            "## Lessons\n"
            + "\n".join(f"- {e.payload.get('text', '')}" for e in lessons[-TOP_LESSONS:])
        )
    counts = (
        f"turns: {len(execution)}; questions open {len(questions)}, closed {closed}; "
        f"hypotheses open {len(hypotheses)}, refuted {refuted}"
    )
    if evidence is not None:
        counts += f"; evidence items: {sum(e.type == 'observation' for e in execution)}"
    if budget_left is not None:
        counts += f"; budget left: {budget_left} tokens"
    parts.append("## Status\n" + counts)

    head = "\n\n".join(parts)
    room = max_tokens - count_tokens(head) - count_tokens("\n\n## History (oldest first)\n")
    if room <= 0:  # the fixed parts alone are too long: cut them, keep the status line
        return _cut(head, max_tokens)

    # Every execution event becomes one observation-like block, so masking and the cap apply
    # uniformly; only observations have raw content that can be masked.
    blocks: list[Observation] = []
    for e in execution:
        ev_ref = next((r for r in e.refs if ids.id_prefix(r) == "EV"), None)
        if e.type == "observation" and ev_ref and evidence is not None:
            ev = evidence.get(ev_ref)
            if ev is not None:
                blocks.append(
                    Observation(
                        ev_ref, ev.digest, evidence.content(ev_ref), e.payload.get("action", "")
                    )
                )
                continue
        text = _line(e)
        blocks.append(Observation(e.event_id, text, text))
    history = fit(blocks, room, keep)
    return head + "\n\n## History (oldest first)\n" + "\n".join(history)


def _cut(text: str, max_tokens: int) -> str:
    chars = max_tokens * 4 - 20
    return text if count_tokens(text) <= max_tokens else text[:chars] + "\n... (cut)"

"""Evidence store (D.3): raw artifacts stored once under an ``EV-`` ID, with a one-line digest.

Prompts and messages carry ``EV-id: digest``; the raw text is read back by ID only when needed
(``content``). The same content from the same producer in the same task gets the same ID, so
storing it twice is a no-op. Records are never changed in place; ``set_status`` adds a new row
and the latest row wins.
"""

import hashlib
import sqlite3
from pathlib import Path

from repobridge.core import ids
from repobridge.core.schemas import MAX_DIGEST_CHARS, Evidence, Status

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS evidence (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    evidence_id TEXT NOT NULL,
    task_id     TEXT NOT NULL,
    record      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_evidence_id ON evidence (evidence_id);
CREATE TABLE IF NOT EXISTS evidence_content (
    evidence_id TEXT PRIMARY KEY,
    content     TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS evidence_no_update BEFORE UPDATE ON evidence
BEGIN SELECT RAISE(ABORT, 'evidence is append-only'); END;
CREATE TRIGGER IF NOT EXISTS evidence_no_delete BEFORE DELETE ON evidence
BEGIN SELECT RAISE(ABORT, 'evidence is append-only'); END;
CREATE TRIGGER IF NOT EXISTS content_no_update BEFORE UPDATE ON evidence_content
BEGIN SELECT RAISE(ABORT, 'evidence is append-only'); END;
CREATE TRIGGER IF NOT EXISTS content_no_delete BEFORE DELETE ON evidence_content
BEGIN SELECT RAISE(ABORT, 'evidence is append-only'); END;
"""


def make_digest(text: str, limit: int = MAX_DIGEST_CHARS) -> str:
    """First non-blank line, whitespace collapsed, cut to ``limit`` characters."""
    first = next((ln for ln in text.splitlines() if ln.strip()), "") or "(empty)"
    one = " ".join(first.split())
    return one if len(one) <= limit else one[: limit - 3] + "..."


class EvidenceStore:
    def __init__(self, path: str | Path = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA_SQL)

    def close(self) -> None:
        self.conn.close()

    def put(
        self,
        task_id: str,
        producer: str,
        content: str,
        snapshot: str,
        *,
        digest: str | None = None,
        entity_ids: tuple[str, ...] = (),
        depends_on: tuple[str, ...] = (),
        status: Status = Status.OBSERVED,
    ) -> Evidence:
        key = hashlib.sha256(f"{task_id}|{producer}|{content}".encode()).hexdigest()
        evidence_id = ids.new_id("EV", key)
        existing = self.get(evidence_id)
        if existing is not None:
            return existing
        ev = Evidence(
            evidence_id=evidence_id,
            task_id=task_id,
            entity_ids=entity_ids,
            artifact_ref=f"evidence_content:{evidence_id}",
            digest=make_digest(digest if digest is not None else content),
            producer=producer,
            status=status,
            snapshot=snapshot,
            depends_on=depends_on,
        )
        with self.conn:
            self.conn.execute("INSERT INTO evidence_content VALUES (?, ?)", (evidence_id, content))
            self.conn.execute(
                "INSERT INTO evidence (evidence_id, task_id, record) VALUES (?, ?, ?)",
                (evidence_id, task_id, ev.to_json()),
            )
        return ev

    def set_status(self, evidence_id: str, status: Status) -> Evidence:
        ev = self.get(evidence_id)
        if ev is None:
            raise KeyError(evidence_id)
        new = ev.with_status(status)
        with self.conn:
            self.conn.execute(
                "INSERT INTO evidence (evidence_id, task_id, record) VALUES (?, ?, ?)",
                (evidence_id, new.task_id, new.to_json()),
            )
        return new

    def get(self, evidence_id: str) -> Evidence | None:
        row = self.conn.execute(
            "SELECT record FROM evidence WHERE evidence_id = ? ORDER BY seq DESC LIMIT 1",
            (evidence_id,),
        ).fetchone()
        return Evidence.from_json(row[0]) if row else None  # type: ignore[return-value]

    def content(self, evidence_id: str) -> str:
        row = self.conn.execute(
            "SELECT content FROM evidence_content WHERE evidence_id = ?", (evidence_id,)
        ).fetchone()
        if row is None:
            raise KeyError(evidence_id)
        return row[0]

    def count(self, task_id: str | None = None) -> int:
        sql = "SELECT COUNT(DISTINCT evidence_id) FROM evidence"
        args: tuple = ()
        if task_id is not None:
            sql, args = sql + " WHERE task_id = ?", (task_id,)
        return self.conn.execute(sql, args).fetchone()[0]

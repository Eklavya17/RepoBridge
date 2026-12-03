"""Mode B (I3): look for bugs with no failing test.

1. Copy the repository without its tests, so neither the graph nor the model sees them.
2. Index the copy, then find seeds and suspects (``context/seeds.py``, no model).
3. For the top ``top_k`` suspects, ask a model for a test that triggers each one, and run it
   (``agents/reproduce.py``). Only a confirmed suspect is reported as a bug.
"""

import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from repobridge.agents.llm import LLMClient
from repobridge.agents.reproduce import try_suspect
from repobridge.context.seeds import find_seeds, find_suspects
from repobridge.core import ids
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository

HIDDEN = shutil.ignore_patterns("tests", "test_*.py", "*_test.py", "__pycache__", ".git", ".venv")


def hunt(
    repo: str | Path,
    client: LLMClient | None,
    *,
    top_k: int = 3,
    tries: int = 2,
    snapshot: str | None = None,
) -> dict[str, Any]:
    """``client=None`` finds suspects only, with no model calls and nothing confirmed."""
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="repobridge-hunt-") as tmp:
        root = Path(tmp) / "repo"
        shutil.copytree(Path(repo).resolve(), root, ignore=HIDDEN)
        store = GraphStore()
        store.save(index_repository(root, snapshot or ids.make_snapshot("0" * 40)))
        graph = Graph(store)
        name = {e.entity_id: e.qualified_name for e in store.entities(graph.snapshot)}
        seeds = find_seeds(graph)
        suspects = find_suspects(graph)
        rows: list[dict[str, Any]] = []
        calls = prompt_tokens = completion_tokens = 0
        seconds = 0.0
        for rank, s in enumerate(suspects, start=1):
            row: dict[str, Any] = {
                "rank": rank,
                "seed": name[s.seed.entity],
                "seed_kind": s.seed.kind,
                "chain": [name[c] for c in s.chain],
                "sink": name[s.sink],
                "sink_line": s.sink_line,
                "sink_kind": s.sink_kind,
                "confirmed": False,
                "attempts": [],
            }
            if client is not None and rank <= top_k:
                for a in try_suspect(graph, root, s, client, tries=tries):
                    if a.reply is not None:
                        calls += 1
                        prompt_tokens += a.reply.prompt_tokens
                        completion_tokens += a.reply.completion_tokens
                        seconds += a.reply.seconds
                    row["attempts"].append(
                        {
                            "confirmed": a.confirmed,
                            "outcome": a.outcome,
                            "error": a.error,
                            "innermost": a.innermost,
                            "why": a.why,
                            "test_code": a.test_code,
                        }
                    )
                    row["confirmed"] = row["confirmed"] or a.confirmed
            rows.append(row)
        store.close()
    return {
        "seeds": [{"entity": name[s.entity], "kind": s.kind, "line": s.line} for s in seeds],
        "suspects": rows,
        "confirmed": [r for r in rows if r["confirmed"]],
        "llm": {
            "model": getattr(client, "model", None),
            "calls": calls,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "seconds": round(seconds, 2),
        },
        "seconds": round(time.perf_counter() - started, 2),
    }

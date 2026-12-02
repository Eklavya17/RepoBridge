"""Load a fixture (``testing/fixtures/<name>/``): index its repo and read its ground truth."""

import tomllib
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from repobridge.core import ids
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository

# Fixtures are not git repositories, so they get a fixed snapshot (same as team_guide.md §3).
FIXTURE_SNAPSHOT = "a" * 40


@dataclass
class Fixture:
    name: str
    root: Path
    graph: Graph
    ground_truth: dict
    files: dict[str, str] = field(default_factory=dict)  # repo-relative path -> source
    hotspots: list = field(default_factory=list)  # profile fixtures: filled with the anchors

    @property
    def required(self) -> list[str]:
        return list(self.ground_truth["required_entities"])

    @property
    def root_cause(self) -> str:
        return self.ground_truth["root_cause"]["entity"]

    @property
    def kind(self) -> str:
        """How the symptom is given: ``traceback`` (default) or ``profile`` (a slow benchmark)."""
        return self.ground_truth["task"].get("kind", "traceback")

    @cached_property
    def anchors(self) -> list[str]:
        """Where retrieval starts.

        - traceback fixtures: the failing test and, if known, the crash site;
        - profile fixtures: the benchmark entry plus the hotspots found by running the benchmark
          under cProfile (`repobridge.tasks.optimization.profile_anchors`).
        """
        task = self.ground_truth["task"]
        if self.kind == "profile":
            from repobridge.tasks.optimization.profile_anchors import profile_anchors

            anchors, self.hotspots = profile_anchors(
                self.graph, self.root, task["benchmark"], entry=task.get("entry")
            )
            return anchors
        return [a for a in (task.get("test"), task.get("crash_site")) if a]

    @property
    def query(self) -> str:
        """What a plain agent would search with: the error message plus the test name, or for a
        slow benchmark, the symptom plus the benchmark name."""
        task = self.ground_truth["task"]
        if self.kind == "profile":
            return f"{task.get('symptom', '')} {task.get('benchmark', '')}"
        return f"{task.get('error', '')} {task.get('test', '')}"

    def repo_tokens(self) -> int:
        from repobridge.evaluation.tokens import count_tokens

        return sum(count_tokens(src) for src in self.files.values())


def load_fixture(fixture_dir: str | Path) -> Fixture:
    fixture_dir = Path(fixture_dir)
    root = (fixture_dir / "repo").resolve()
    ground_truth = tomllib.loads((fixture_dir / "ground_truth.toml").read_text(encoding="utf-8"))
    store = GraphStore(":memory:")
    store.save(index_repository(root, ids.make_snapshot(FIXTURE_SNAPSHOT)))
    files = {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*.py"))
    }
    return Fixture(fixture_dir.name, root, Graph(store), ground_truth, files)

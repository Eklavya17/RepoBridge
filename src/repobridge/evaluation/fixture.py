"""Load a fixture (``testing/fixtures/<name>/``): index its repo and read its ground truth."""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from repobridge.context.sources import ObservedFrame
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
    _traceback: str | None = field(default=None, repr=False)

    @property
    def required(self) -> list[str]:
        return list(self.ground_truth["required_entities"])

    @property
    def root_cause(self) -> str:
        return self.ground_truth["root_cause"]["entity"]

    @property
    def anchors(self) -> list[str]:
        """The failing test and the ground-truth crash site. Kept for the Stage C unit tests;
        ladder runs start from the test and its real traceback instead (``traceback``)."""
        task = self.ground_truth["task"]
        return [a for a in (task.get("test"), task.get("crash_site")) if a]

    @property
    def node_id(self) -> str:
        """The failing test as a pytest node ID (``tests/test_x.py::Class::test_y``)."""
        parts = self.ground_truth["task"]["test"].split(".")
        return "/".join(parts[:2]) + ".py::" + "::".join(parts[2:])

    @property
    def traceback(self) -> str:
        """Output of running the failing test once, in a sandbox copy (cached). This is the
        input every ladder run starts from, so no run is given ground truth beyond the test."""
        if self._traceback is None:
            from repobridge.verification.runners import Sandbox

            with Sandbox(self.root) as box:
                out = box.run_tests(self.node_id).output
                # Point frames at the fixture, not the deleted sandbox copy.
                for sandbox_root in {str(box.root), str(box.root.resolve())}:
                    out = out.replace(sandbox_root, str(self.root))
                self._traceback = out
        return self._traceback

    def observed(self) -> tuple[ObservedFrame, ...]:
        """Local values of each in-repo frame when the failing test is run."""
        from repobridge.verification.runners import Sandbox

        with Sandbox(self.root) as box:
            _, frames = box.run_with_values(self.node_id)
        return tuple(ObservedFrame(**f) for f in frames)

    @property
    def query(self) -> str:
        """What a plain agent would search with: the error message plus the test name."""
        task = self.ground_truth["task"]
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

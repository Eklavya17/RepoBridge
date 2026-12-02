"""Run tests and apply patches in a throw-away copy of the repository.

    with Sandbox(repo_root) as box:
        before = box.run_tests("tests/test_x.py::test_y")
        box.apply_edits(edits)
        after = box.run_tests("tests/test_x.py::test_y")

Edits are search/replace blocks: ``search`` must occur exactly once in the file, so a patch
can never be applied in the wrong place.
"""

import difflib
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc", ".git", ".venv")


class EditError(ValueError):
    pass


@dataclass(frozen=True)
class Edit:
    path: str
    search: str
    replace: str


@dataclass(frozen=True)
class TestResult:
    passed: bool
    exit_code: int
    output: str


class Sandbox:
    def __init__(self, repo_root: str | Path) -> None:
        self.source = Path(repo_root).resolve()
        self.root: Path | None = None

    def __enter__(self) -> "Sandbox":
        self._tmp = tempfile.TemporaryDirectory(prefix="repobridge-sandbox-")
        self.root = Path(self._tmp.name) / "repo"
        shutil.copytree(self.source, self.root, ignore=IGNORE)
        return self

    def __exit__(self, *exc: object) -> None:
        self._tmp.cleanup()

    def run_tests(self, target: str | None = None, timeout: float = 300.0) -> TestResult:
        cmd = [sys.executable, "-m", "pytest", "-q", "--tb=native", "-p", "no:cacheprovider"]
        if target:
            cmd.append(target)
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            run = subprocess.run(
                cmd, cwd=self.root, capture_output=True, text=True, timeout=timeout, env=env
            )
        except subprocess.TimeoutExpired as exc:
            return TestResult(False, -1, f"timeout after {timeout}s\n{exc.stdout or ''}")
        return TestResult(run.returncode == 0, run.returncode, run.stdout + run.stderr)

    def apply_edits(self, edits: list[Edit]) -> str:
        """Apply all edits or none. Returns a unified diff of the change."""
        assert self.root is not None
        state: dict[Path, list[str]] = {}  # file -> [original text, edited text]
        for e in edits:
            target = (self.root / e.path).resolve()
            if self.root.resolve() not in target.parents or not target.is_file():
                raise EditError(f"edit path is not a file in the repo: {e.path!r}")
            if target not in state:
                text = target.read_text(encoding="utf-8")
                state[target] = [text, text]
            current = state[target][1]
            count = current.count(e.search) if e.search else 0
            if count != 1:
                raise EditError(f"search text found {count} times in {e.path} (must be exactly 1)")
            state[target][1] = current.replace(e.search, e.replace, 1)
        diff: list[str] = []
        for target, (before, after) in state.items():
            target.write_text(after, encoding="utf-8")
            rel = target.relative_to(self.root).as_posix()
            diff += difflib.unified_diff(
                before.splitlines(True), after.splitlines(True), f"a/{rel}", f"b/{rel}"
            )
        return "".join(diff)

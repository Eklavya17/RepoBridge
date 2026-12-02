"""Run tests and apply patches in a throw-away copy of the repository.

    with Sandbox(repo_root) as box:
        before = box.run_tests("tests/test_x.py::test_y")
        box.apply_edits(edits)
        after = box.run_tests("tests/test_x.py::test_y")

Edits are search/replace blocks: ``search`` must occur exactly once in the file, so a patch
can never be applied in the wrong place.
"""

import difflib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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

    def run_with_values(
        self, target: str, timeout: float = 300.0
    ) -> tuple[TestResult, list[dict[str, Any]]]:
        """Run one test and return the local values of each in-repo frame if it failed
        (``verification.values_plugin``). The plugin stays outside the sandboxed repo."""
        tmp = Path(self._tmp.name)
        shutil.copy(Path(__file__).with_name("values_plugin.py"), tmp / "repobridge_values.py")
        out = tmp / "values.json"
        out.unlink(missing_ok=True)
        old = os.environ.get("PYTHONPATH")
        env = {
            "REPOBRIDGE_VALUES_ROOT": str(self.root),
            "REPOBRIDGE_VALUES_OUT": str(out),
            "PYTHONPATH": str(tmp) + (os.pathsep + old if old else ""),
        }
        result = self.run_tests(target, timeout, ["-p", "repobridge_values"], env)
        frames = json.loads(out.read_text(encoding="utf-8")) if out.exists() else []
        return result, frames

    def run_tests(
        self,
        target: str | None = None,
        timeout: float = 300.0,
        extra_args: list[str] | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> TestResult:
        cmd = [sys.executable, "-m", "pytest", "-q", "--tb=native", "-p", "no:cacheprovider"]
        cmd += extra_args or []
        if target:
            cmd.append(target)
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(extra_env or {})}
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

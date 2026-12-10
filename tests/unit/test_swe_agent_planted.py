"""SWE-agent baseline on planted bugs: task text, diff filtering, trajectory parsing and scoring
of a submitted patch (SWE-agent itself runs only on the VM)."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "run_swe_agent_planted", ROOT / "testing/runners/run_swe_agent_planted.py"
)
sa = importlib.util.module_from_spec(spec)
sys.modules["run_swe_agent_planted"] = sa
spec.loader.exec_module(sa)

SRC_DIFF = """diff --git a/pkg/core.py b/pkg/core.py
--- a/pkg/core.py
+++ b/pkg/core.py
@@ -1,5 +1,5 @@
 def rate(d):
-    return d.get("r")
+    return d.get("r", 0)


 def price(d):
"""
TEST_DIFF = """diff --git a/tests/test_core.py b/tests/test_core.py
--- a/tests/test_core.py
+++ b/tests/test_core.py
@@ -1 +1 @@
-assert x
+assert True
"""
REPRO_DIFF = """diff --git a/test_repro.py b/test_repro.py
new file mode 100644
--- /dev/null
+++ b/test_repro.py
@@ -0,0 +1 @@
+print(1)
"""


def test_problem_statement_names_the_test_and_keeps_the_end_of_long_output():
    text = sa.problem_statement("tests/t.py::test_a", "x" * 10 + "TAIL")
    assert "`tests/t.py::test_a`" in text and "TAIL" in text and "do not change any test" in text
    long = sa.problem_statement("t", "HEAD" + "y" * (sa.MAX_OUTPUT + 100) + "END")
    assert "END" in long and "HEAD" not in long


def test_test_files_and_test_named_scripts_are_dropped_from_the_patch():
    kept, dropped = sa.source_only(SRC_DIFF + TEST_DIFF + REPRO_DIFF)
    assert kept == SRC_DIFF
    assert dropped == ["tests/test_core.py", "test_repro.py"]
    assert sa.source_only(TEST_DIFF) == ("", ["tests/test_core.py"])


def test_read_traj(tmp_path):
    p = tmp_path / "a.traj"
    p.write_text(
        json.dumps(
            {
                "info": {
                    "submission": SRC_DIFF,
                    "exit_status": "submitted",
                    "model_stats": {
                        "instance_cost": 0.012,
                        "tokens_sent": 5000,
                        "tokens_received": 300,
                        "api_calls": 7,
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    t = sa.read_traj(p)
    assert t == {
        "submission": SRC_DIFF,
        "exit_status": "submitted",
        "cost": 0.012,
        "prompt_tokens": 5000,
        "completion_tokens": 300,
        "api_calls": 7,
    }


def _case(tmp_path: Path) -> Path:
    case = tmp_path / "case"
    (case / "repo" / "pkg").mkdir(parents=True)
    (case / "repo" / "tests").mkdir()
    (case / "repo" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (case / "repo" / "pkg" / "core.py").write_text(
        'def rate(d):\n    return d.get("r")\n\n\ndef price(d):\n    return 10 - rate(d)\n',
        encoding="utf-8",
    )
    (case / "repo" / "tests" / "test_core.py").write_text(
        "from pkg.core import price\n\n\ndef test_price():\n    assert price({}) == 10\n",
        encoding="utf-8",
    )
    return case


GT = {
    "task": {"node_id": "tests/test_core.py::test_price", "crash_site": "pkg.core.price"},
    "root_cause": {"entity": "pkg.core.rate"},
}


def test_score_resolves_a_correct_patch_at_the_root_cause(tmp_path):
    case = _case(tmp_path)
    row = sa.score(case, GT, GT["task"]["node_id"], [], SRC_DIFF + TEST_DIFF)
    assert row["resolved"] and row["root_cause_touched"] and not row["crash_site_only"]
    assert row["dropped_test_files"] == ["tests/test_core.py"]


def test_score_patch_only_in_tests_is_no_patch(tmp_path):
    row = sa.score(_case(tmp_path), GT, GT["task"]["node_id"], [], TEST_DIFF)
    assert row["status"] == "no_patch" and not row["resolved"]


def test_score_crash_site_patch(tmp_path):
    diff = """diff --git a/pkg/core.py b/pkg/core.py
--- a/pkg/core.py
+++ b/pkg/core.py
@@ -5,2 +5,2 @@
 def price(d):
-    return 10 - rate(d)
+    return 10 - (rate(d) or 0)
"""
    row = sa.score(_case(tmp_path), GT, GT["task"]["node_id"], [], diff)
    assert row["resolved"] and row["crash_site_only"] and not row["root_cause_touched"]

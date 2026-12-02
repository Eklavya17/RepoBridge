"""Benchmark subset selection: fixed rule, reproducible, no network."""

import importlib.util
import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "select_subset", ROOT / "testing" / "benchmarks" / "select_subset.py"
)
sel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sel)

PATCH = """diff --git a/pkg/core.py b/pkg/core.py
--- a/pkg/core.py
+++ b/pkg/core.py
@@ -10,7 +10,7 @@ def lookup(key):
-    return table.get(key.lower())
+    return table.get(key)
"""


def _rows():
    rows = []
    # repo a: version 1.0 has 6 tasks, 2.0 has 5; repo b: 4; repo c: 3; repo d: 1
    for repo, version, count in [
        ("o/a", "1.0", 6),
        ("o/a", "2.0", 5),
        ("o/b", "3", 4),
        ("o/c", "1", 3),
        ("o/d", "1", 1),
    ]:
        for i in range(count):
            rows.append(
                {
                    "instance_id": f"{repo.split('/')[1]}-{version}-{i}",
                    "repo": repo,
                    "version": version,
                    "base_commit": "0" * 40,
                    "patch": PATCH,
                    "problem_statement": "Traceback (most recent call last):\n  ..."
                    if i % 2
                    else "x",
                    "FAIL_TO_PASS": json.dumps(["t1", "t2"]),
                }
            )
    return rows


def test_environments_are_largest_groups_one_per_repo():
    assert sel.choose_envs(_rows(), 3) == [("o/a", "1.0"), ("o/b", "3"), ("o/c", "1")]


def test_selection_is_reproducible_and_spread_across_groups():
    a = sel.select(_rows(), envs=3, n=7, seed=527)
    b = sel.select(list(reversed(_rows())), envs=3, n=7, seed=527)
    assert [r["instance_id"] for r in a] == [r["instance_id"] for r in b]
    per_env = {}
    for r in a:
        per_env[sel.env_key(r)] = per_env.get(sel.env_key(r), 0) + 1
    assert sorted(per_env.values()) == [2, 2, 3]  # round-robin: as even as the groups allow
    assert all(sel.env_key(r)[0] != "o/d" for r in a)


def test_small_groups_run_out_without_error():
    picked = sel.select(_rows(), envs=3, n=100, seed=1)
    assert len(picked) == 6 + 4 + 3


def test_tags_from_metadata():
    t = sel.tags(_rows()[1])
    assert t == {
        "traceback_in_issue": True,
        "gold_files": ["pkg/core.py"],
        "gold_scopes": ["lookup"],
        "fail_to_pass": 2,
    }


def test_select_writes_a_valid_task_list(tmp_path):
    data = tmp_path / "rows.jsonl"
    data.write_text("".join(json.dumps(r) + "\n" for r in _rows()), encoding="utf-8")
    data.with_suffix(".meta.json").write_text(
        json.dumps({"dataset": "o/bench", "split": "test", "revision": "abc", "sha256": "f00"})
    )
    assert (
        sel.main(
            [
                "select",
                "--data",
                str(data),
                "--name",
                "pilot",
                "--envs",
                "2",
                "--n",
                "4",
                "--out",
                str(tmp_path),
            ]
        )
        == 0
    )
    doc = tomllib.loads((tmp_path / "pilot.toml").read_text(encoding="utf-8"))
    assert doc["dataset"] == "o/bench" and doc["revision"] == "abc"
    assert doc["selection"]["environments"] == ["o/a@1.0", "o/b@3"]
    assert len(doc["task"]) == 4 and doc["task"][0]["gold_scopes"] == ["lookup"]


def test_debugging_manifest_parses():
    doc = tomllib.loads((ROOT / "testing/benchmarks/debugging/manifest.toml").read_text())
    names = [b["name"] for b in doc["benchmark"]]
    assert names[0] == "swe-bench-lite"
    assert doc["benchmark"][0]["selection"] == {"envs": 3, "n": 20, "seed": 527}

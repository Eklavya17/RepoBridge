"""Optimization: the optimization_slow_report fixture (O4), profile anchors (O3, first half), and
the C0-C2 ladder seeded by hotspots instead of a traceback."""

import subprocess
import sys
from pathlib import Path

import pytest

from repobridge.evaluation import load_fixture, score_pack
from repobridge.evaluation.builders import build_c0, build_c1, build_c2

FIXTURE = Path(__file__).resolve().parents[2] / "testing" / "fixtures" / "optimization_slow_report"


@pytest.fixture(scope="module")
def fx():
    fixture = load_fixture(FIXTURE)
    assert fixture.anchors  # runs the benchmark under cProfile once
    return fixture


def test_fixture_correctness_test_passes():
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
        cwd=FIXTURE / "repo",
        capture_output=True,
        text=True,
        env={"PYTHONDONTWRITEBYTECODE": "1", "PATH": ""},
    )
    assert r.returncode == 0, r.stdout + r.stderr


def test_hot_path_is_a_static_call_chain(fx):
    chain = fx.graph.call_chains("bench.bench_report.run", "orders.store.all_orders")
    names = [e.qualified_name for e in chain[0]]
    assert names == fx.ground_truth["hot_path"]["chain"]


def test_profile_finds_the_quadratic_lookup(fx):
    top = fx.hotspots[0]
    assert top.entity == "orders.store.find_orders"
    assert top.share > 0.5 and top.calls == 1000
    assert all(h.entity != "orders.archive.find_archived_orders" for h in fx.hotspots)


def test_profile_anchors_are_entry_plus_hotspot(fx):
    assert fx.kind == "profile"
    assert fx.anchors[0] == "bench.bench_report.run"
    assert "orders.store.find_orders" in fx.anchors


def test_c0_falls_for_the_archive_decoy(fx):
    s = score_pack(build_c0(fx, round(fx.repo_tokens() * 0.5)), fx)
    assert "orders.archive.find_archived_orders" in s["noise"]
    assert not s["root_cause_in_pack"]


@pytest.mark.parametrize("frac", [0.3, 0.5])
def test_graph_runs_get_the_whole_hot_path(fx, frac):
    budget = round(fx.repo_tokens() * frac)
    for build in (build_c1, build_c2):
        s = score_pack(build(fx, budget), fx)
        assert s["recall"] == 1.0 and s["root_cause_bucket"] == "start"


def test_c2_is_cleaner_than_c1_under_a_tight_budget(fx):
    budget = round(fx.repo_tokens() * 0.3)
    c1, c2 = (score_pack(b(fx, budget), fx) for b in (build_c1, build_c2))
    assert c2["precision"] > c1["precision"]

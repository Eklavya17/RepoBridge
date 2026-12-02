"""Context-only evaluation: token counter, BM25, builders and scorer on the cross_file_none fixture."""

import importlib.util
import json
from pathlib import Path

import pytest

from repobridge.evaluation import Pack, PackItem, count_tokens, load_fixture, score_pack
from repobridge.evaluation.builders import (
    bm25_rank,
    bm25_terms,
    build_c0,
    build_c0p,
    build_c1,
    build_c2,
)
from repobridge.evaluation.pack import FILE_PREFIX

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "testing" / "fixtures" / "cross_file_none"


@pytest.fixture(scope="module")
def fx():
    return load_fixture(FIXTURE)


def test_count_tokens_is_ceil_of_chars_over_four():
    assert count_tokens("") == 0
    assert count_tokens("abcd") == 1
    assert count_tokens("abcde") == 2


def test_bm25_terms_split_identifiers():
    assert bm25_terms("lookup_rate NoneType shop.config") == [
        "lookup",
        "rate",
        "none",
        "type",
        "shop",
        "config",
    ]


def test_bm25_ranks_matching_doc_first():
    docs = {"a": "price rate discount", "b": "unrelated words here", "c": "rate"}
    assert bm25_rank("discount rate", docs)[0] == "a"
    assert bm25_rank("discount rate", docs)[-1] == "b"


def test_pack_add_respects_budget():
    pack = Pack("T", budget=10)
    assert pack.add(PackItem("x", "", 6))
    assert not pack.add(PackItem("y", "", 6))
    assert pack.tokens_used == 6 and pack.excluded == ["y"]


def test_whole_repo_pack_has_full_recall(fx):
    pack = Pack("ALL", budget=10**6)
    for path, src in fx.files.items():
        pack.add(PackItem(FILE_PREFIX + path, src, count_tokens(src)))
    s = score_pack(pack, fx)
    assert s["recall"] == 1.0 and s["missed"] == []
    assert s["root_cause_in_pack"]
    assert "shop.legacy_pricing.apply_rate_legacy" in s["noise"]


def test_signature_items_do_not_count_as_seen(fx):
    pack = Pack("T", budget=100)
    pack.add(PackItem(fx.root_cause, "def lookup_rate(settings): ...", 8, fidelity="signature"))
    s = score_pack(pack, fx)
    assert not s["root_cause_in_pack"] and s["recall"] == 0.0


def test_root_cause_position_buckets(fx):
    pack = Pack("T", budget=100)
    pack.add(PackItem("shop.config.parse", "x" * 40, 10))
    pack.add(PackItem("shop.config.load", "x" * 40, 10))
    pack.add(PackItem(fx.root_cause, "x" * 40, 10))
    s = score_pack(pack, fx)
    assert s["root_cause_bucket"] == "end" and s["root_cause_position"] == pytest.approx(0.667)


@pytest.mark.parametrize("builder", [build_c0, build_c0p, build_c1, build_c2])
@pytest.mark.parametrize("frac", [0.2, 0.5, 1.0])
def test_builders_stay_within_budget(fx, builder, frac):
    budget = round(fx.repo_tokens() * frac)
    assert builder(fx, budget).tokens_used <= budget


def test_c0_falls_for_the_lookalike_file(fx):
    pack = build_c0(fx, round(fx.repo_tokens() * 0.5))
    refs = [i.ref for i in pack.items]
    assert FILE_PREFIX + "shop/legacy_pricing.py" in refs
    assert not score_pack(pack, fx)["root_cause_in_pack"]


def test_c1_reaches_root_cause_from_anchors(fx):
    s = score_pack(build_c1(fx, round(fx.repo_tokens() * 0.5)), fx)
    assert s["root_cause_in_pack"]
    assert s["recall"] > score_pack(build_c0(fx, round(fx.repo_tokens() * 0.5)), fx)["recall"]


def test_c2_beats_c0_and_c1_at_half_budget(fx):
    """All runs start from the same failing test and its real traceback (I2). C1 then reaches
    every required entity too; C2's gain over C1 is precision at fewer tokens."""
    budget = round(fx.repo_tokens() * 0.5)
    c0, c0p, c1, c2 = (
        score_pack(b(fx, budget), fx) for b in (build_c0, build_c0p, build_c1, build_c2)
    )
    assert c2["recall"] == 1.0 and c2["root_cause_in_pack"]
    assert c2["recall"] >= c1["recall"] > max(c0["recall"], c0p["recall"])
    assert c2["precision"] > c1["precision"]
    assert c2["tokens_used"] <= min(c0["tokens_used"], c0p["tokens_used"], c1["tokens_used"])


def test_ladder_runner_writes_results(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "run_ladder", ROOT / "testing" / "runners" / "run_ladder.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["--out", str(tmp_path)]) == 0
    row = json.loads((tmp_path / "cross_file_none__C1.json").read_text())
    assert {"recall", "precision", "root_cause_bucket", "tokens_used"} <= row.keys()

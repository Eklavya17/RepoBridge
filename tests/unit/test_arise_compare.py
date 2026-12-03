"""ARISE vs. ARISE + RepoBridge: instance building, prompt overlays and scoring (no model, no
Docker)."""

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "testing" / "baselines" / "arise"
ARISE_CONFIGS = ROOT / "testing" / "prior_work" / "_upstream" / "debugging" / "arise" / "configs"


def load(name):
    sys.path.insert(0, str(HERE))
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


make_instances, make_overlays = load("make_instances"), load("make_overlays")
score_fl, score_apr = load("score_fl"), load("score_apr")


# --------------------------------------------------------------------------- overlays

TEMPLATE = {
    "agent": {
        "tools": {"parse_function": {"type": "single_bash_code_block"}},
        "templates": {
            "system_template": "You are a fault localization assistant.\n  Rules — one per turn.",
            "instance_template": "<issue>\n{{problem_statement}}\n</issue>\n\nYour task: find it.",
        },
    }
}


def test_overlay_inserts_the_context_after_the_issue_and_changes_nothing_else(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for name in make_overlays.SOURCES:
        (src / name).write_text(yaml.safe_dump(TEMPLATE, allow_unicode=True), encoding="utf-8")
    sys.argv = ["make_overlays.py", str(src), str(tmp_path / "out")]
    make_overlays.main()
    for name in make_overlays.SOURCES:
        out = tmp_path / "out" / name.replace(".yaml", "_repobridge.yaml")
        new = yaml.safe_load(out.read_text(encoding="utf-8"))
        t_old, t_new = TEMPLATE["agent"]["templates"], new["agent"]["templates"]
        assert t_new["system_template"] == t_old["system_template"]
        assert new["agent"]["tools"] == TEMPLATE["agent"]["tools"]
        text = t_new["instance_template"]
        assert text.count("{{repobridge_context}}") == 1
        assert text.index("</issue>") < text.index("<repobridge_context>")
        assert text.replace(make_overlays.BLOCK, "") == t_old["instance_template"]


def test_overlay_refuses_a_template_without_exactly_one_issue_block():
    bad = json.loads(json.dumps(TEMPLATE))
    bad["agent"]["templates"]["instance_template"] = "no issue here"
    with pytest.raises(ValueError):
        make_overlays.add_context(bad)


@pytest.mark.skipif(not ARISE_CONFIGS.exists(), reason="pinned ARISE not fetched")
def test_overlays_from_the_pinned_arise_configs(tmp_path):
    sys.argv = ["make_overlays.py", str(ARISE_CONFIGS), str(tmp_path)]
    make_overlays.main()
    for name in make_overlays.SOURCES:
        old = yaml.safe_load((ARISE_CONFIGS / name).read_text(encoding="utf-8"))
        new_path = tmp_path / name.replace(".yaml", "_repobridge.yaml")
        new = yaml.safe_load(new_path.read_text(encoding="utf-8"))
        assert new["agent"]["tools"] == old["agent"]["tools"]
        for k, v in old["agent"]["templates"].items():
            if k != "instance_template":
                assert new["agent"]["templates"][k] == v
        added = new["agent"]["templates"]["instance_template"]
        assert (
            added.replace(make_overlays.BLOCK, "") == old["agent"]["templates"]["instance_template"]
        )


# --------------------------------------------------------------------------- instances


def test_image_name_matches_swe_agent():
    assert make_instances.image_name("sympy__sympy-13773") == (
        "docker.io/swebench/sweb.eval.x86_64.sympy_1776_sympy-13773:latest"
    )


def test_build_one_on_a_fixture_repo(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "testing" / "fixtures" / "cross_file_none" / "repo", repo)
    git = ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "base"], check=True)
    sha = subprocess.run(
        [*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    target = (repo / "shop" / "discount.py").read_text().splitlines()
    n = next(i for i, ln in enumerate(target, 1) if "def lookup_rate" in ln) + 1
    patch = (
        "diff --git a/shop/discount.py b/shop/discount.py\n--- a/shop/discount.py\n"
        f"+++ b/shop/discount.py\n@@ -{n},1 +{n},1 @@\n-{target[n - 1]}\n+    pass\n"
    )
    row = {
        "instance_id": "shop__shop-1",
        "base_commit": sha,
        "problem_statement": "total_price crashes when apply_rate gets no discount rate",
        "patch": patch,
    }
    inst, gold = make_instances.build_one(row, repo, budget=3000)
    assert inst["repo_name"] == "testbed" and inst["base_commit"] == sha
    assert inst["problem_statement"] == row["problem_statement"]
    ctx = inst["extra_fields"]["repobridge_context"]
    assert "shop.pricing.total_price" in ctx and "lookup_rate" not in row["problem_statement"]
    assert [g["name"] for g in gold["functions"]] == ["shop.discount.lookup_rate"]
    assert gold["functions"][0]["path"] == "shop/discount.py"
    assert gold["files"] == ["shop/discount.py"]
    assert isinstance(gold["gold_in_pack"], bool)


# --------------------------------------------------------------------------- scoring

GOLD = {
    "files": ["django/db/models/lookups.py"],
    "functions": [
        {
            "name": "django.db.models.lookups.In.process_rhs",
            "path": "django/db/models/lookups.py",
            "short": "process_rhs",
            "lines": [400, 430],
        }
    ],
}


def test_locations_are_parsed_in_order_without_duplicates():
    text = (
        'echo "LOCATIONS\nfile: /testbed/django/db/models/lookups.py, function: In.process_rhs, '
        "line: 410\nfile: django/db/models/query.py, function: filter, line: 3\n"
        'file: django/db/models/query.py, function: filter, line: 3\nEND_LOCATIONS"'
    )
    preds = score_fl.parse_locations(text)
    assert preds == [
        ("/testbed/django/db/models/lookups.py", "In.process_rhs"),
        ("django/db/models/query.py", "filter"),
    ]
    assert score_fl.hits(preds[0], GOLD) and not score_fl.hits(preds[1], GOLD)


@pytest.mark.parametrize(
    "pred, hit",
    [
        (("django/db/models/lookups.py", "process_rhs"), True),
        (("./django/db/models/lookups.py", "In.process_rhs()"), True),
        (("django/db/models/other.py", "process_rhs"), False),  # right name, wrong file
        (("django/db/models/lookups.py", "rhs"), False),  # suffix of a name is not a match
    ],
)
def test_function_matching(pred, hit):
    assert score_fl.hits(pred, GOLD) is hit


def test_a_missing_trajectory_is_an_error_and_a_miss():
    r = score_fl.score_task(None, GOLD)
    assert r["error"] and not r["hit1"] and not r["hit5"]


def test_read_traj(tmp_path):
    traj = {
        "history": [
            {
                "role": "assistant",
                "content": "LOCATIONS\nfile: a.py, function: f, line: 1\nEND_LOCATIONS",
            },
            {"role": "user", "content": "ok"},
        ],
        "trajectory": [{"action": "arise_search /testbed x"}, {"action": "submit"}],
        "info": {
            "exit_status": "submitted",
            "model_stats": {"api_calls": 4, "tokens_sent": 90, "tokens_received": 10},
        },
    }
    p = tmp_path / "x.traj"
    p.write_text(json.dumps(traj))
    got = score_fl.read_traj(p)
    assert got["predictions"] == [("a.py", "f")]
    assert (got["arise_calls"], got["model_calls"], got["tokens"]) == (1, 4, 100)


@pytest.mark.parametrize(
    "a, b, expected",
    [
        ([True] * 5, [True] * 5, (0, 0, 1.0)),
        ([False] * 5, [True] * 5, (0, 5, 0.0625)),
        ([True, False, False], [False, True, True], (1, 2, 1.0)),
    ],
)
def test_exact_mcnemar(a, b, expected):
    r = score_fl.mcnemar(a, b)
    assert (r["only_first"], r["only_second"], r["p"]) == expected


def test_a_patch_inside_a_gold_function_counts_as_changing_it():
    inside = "--- a/django/db/models/lookups.py\n+++ b/django/db/models/lookups.py\n@@ -410,1 +410,1 @@\n-x\n+y\n"
    outside = inside.replace("410", "10")
    assert score_apr.touches_gold(inside, GOLD)
    assert not score_apr.touches_gold(outside, GOLD)
    rows = score_apr.score({"t": {"model_patch": inside}}, {"t"}, {"t": GOLD, "u": GOLD})
    assert rows["t"] == {"patched": True, "resolved": True, "root_changed": True}
    assert rows["u"] == {"patched": False, "resolved": False, "root_changed": False}

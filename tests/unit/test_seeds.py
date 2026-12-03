"""Mode B seeds and forward search (no model), and the confirmation rule (no model)."""

import ast
import shutil
import tomllib
from pathlib import Path

import pytest

from repobridge.agents.reproduce import run_test
from repobridge.context.seeds import find_seeds, find_suspects
from repobridge.core import ids
from repobridge.core.schemas import EntityKind
from repobridge.graph.store import GraphStore
from repobridge.graph.traversal import Graph
from repobridge.ingestion.python_ast import index_repository
from repobridge.pipeline.hunt import HIDDEN

FIXTURES = Path(__file__).resolve().parents[2] / "testing" / "fixtures"
NONE_FIXTURES = ["cross_file_none", "deep_chain_none", "method_on_object", "sibling_branch_none"]


def hidden_graph(src: Path, tmp_path: Path) -> tuple[Graph, Path]:
    root = tmp_path / "repo"
    shutil.copytree(src, root, ignore=HIDDEN)
    store = GraphStore()
    store.save(index_repository(root, ids.make_snapshot("d" * 40)))
    return Graph(store), root


def names(graph, suspects):
    q = {e.entity_id: e.qualified_name for e in graph.store.entities(graph.snapshot)}
    return [(q[s.seed.entity], q[s.sink], s.sink_kind) for s in suspects]


@pytest.mark.parametrize("fixture", NONE_FIXTURES)
def test_planted_none_reaches_the_crash_site_without_tests(fixture, tmp_path):
    graph, _ = hidden_graph(FIXTURES / fixture / "repo", tmp_path)
    assert not any(e.kind is EntityKind.TEST for e in graph.store.entities(graph.snapshot))
    gt = tomllib.loads((FIXTURES / fixture / "ground_truth.toml").read_text(encoding="utf-8"))
    found = names(graph, find_suspects(graph))
    assert found and found[0][1] == gt["task"]["crash_site"]


@pytest.mark.parametrize("fixture", ["misleading_keyerror", "off_by_one_page"])
def test_fixtures_without_a_none_source_give_no_suspect(fixture, tmp_path):
    graph, _ = hidden_graph(FIXTURES / fixture / "repo", tmp_path)
    assert find_suspects(graph) == []


def test_the_guarded_decoy_is_not_reported(tmp_path):
    graph, _ = hidden_graph(FIXTURES / "cross_file_none" / "repo", tmp_path)
    assert all("legacy" not in sink for _, sink, _ in names(graph, find_suspects(graph)))


def one_module(tmp_path: Path, code: str) -> Graph:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "m.py").write_text(code)
    store = GraphStore()
    store.save(index_repository(tmp_path, ids.make_snapshot("e" * 40)))
    return Graph(store)


SOURCE = "def get(d):\n    return d.get('k')\n\n\n"


@pytest.mark.parametrize(
    "use, kind",
    [
        ("x + 1", "arithmetic"),
        ("x < 3", "comparison"),
        ("x.strip()", "attribute"),
        ("x[0]", "index"),
        ("[y for y in x]", "iteration"),
    ],
)
def test_each_sink_kind(tmp_path, use, kind):
    code = SOURCE + f"def use(d):\n    x = get(d)\n    return {use}\n"
    graph = one_module(tmp_path, code)
    assert [k for _, sink, k in names(graph, find_suspects(graph)) if sink == "pkg.m.use"] == [kind]


@pytest.mark.parametrize(
    "guard",
    [
        "    if x is None:\n        return 0\n",
        "    if not x:\n        return 0\n",
        "    x = x or 0\n",
        "    assert x is not None\n",
    ],
)
def test_guards_stop_the_search(tmp_path, guard):
    code = SOURCE + "def use(d):\n    x = get(d)\n" + guard + "    return x + 1\n"
    graph = one_module(tmp_path, code)
    assert all(sink != "pkg.m.use" for _, sink, _ in names(graph, find_suspects(graph)))


def test_a_container_holding_none_is_followed_to_where_an_element_is_used(tmp_path):
    code = SOURCE + (
        "def collect(rows):\n    out = {}\n    for r in rows:\n        out[get(r)] = 1\n"
        "    return out\n\n\ndef show(rows):\n    return [k.upper() for k in collect(rows)]\n"
    )
    graph = one_module(tmp_path, code)
    found = names(graph, find_suspects(graph))
    assert ("pkg.m.get", "pkg.m.show", "attribute") in found
    assert all(sink != "pkg.m.collect" for _, sink, _ in found)


def test_seed_kinds(tmp_path):
    code = (
        "def a(d):\n    return d.get('k')\n\n\n"
        "def b(x):\n    if x:\n        return 1\n    return None\n\n\n"
        "def c(x):\n    if x:\n        return 1\n\n\n"
        "def d(x):\n    return d.get('k', 0)\n"
    )
    graph = one_module(tmp_path, code)
    q = {e.entity_id: e.qualified_name for e in graph.store.entities(graph.snapshot)}
    kinds = sorted((q[s.entity], s.kind) for s in find_seeds(graph))
    assert kinds == [("pkg.m.a", "get"), ("pkg.m.b", "none"), ("pkg.m.c", "fall_through")]
    assert ast.parse(code)  # the cases themselves are valid Python


@pytest.mark.parametrize(
    "code, confirmed",
    [
        (
            "from shop.pricing import total_price\n\ndef test_x():\n    total_price([(10, 1)], '{}')\n",
            True,
        ),
        ("def test_x():\n    x = None\n    x + 1\n", False),  # raised in the test itself
        ("def test_x():\n    assert 1 == 2\n", False),
        (
            "from shop.pricing import total_price\n\ndef test_x():\n    total_price([], '{\"discount\": 0.1}')\n",
            False,
        ),
    ],
)
def test_only_a_none_error_in_the_sink_confirms(tmp_path, code, confirmed):
    graph, root = hidden_graph(FIXTURES / "cross_file_none" / "repo", tmp_path)
    suspect = find_suspects(graph)[0]
    assert run_test(graph, root, suspect, code).confirmed is confirmed

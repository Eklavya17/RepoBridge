"""Issue-text anchors (issue-only setting) on the cross_file_none fixture."""

from pathlib import Path

import pytest

from repobridge.context.issue import is_test_path, issue_anchors, mentions, repo_path
from repobridge.context.prompt import issue_files_context, issue_graph_context
from repobridge.evaluation import load_fixture

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "testing" / "fixtures" / "cross_file_none"


@pytest.fixture(scope="module")
def fx():
    return load_fixture(FIXTURE)


def names(found):
    return [a.entity.qualified_name for a in found.anchors]


def test_repo_path_uses_longest_unique_suffix():
    indexed = [
        "lib/matplotlib/colors.py",
        "lib/matplotlib/tests/test_colors.py",
        "a/core.py",
        "b/core.py",
    ]
    assert repo_path("/usr/lib/python3.10/site-packages/matplotlib/colors.py", indexed) == (
        "lib/matplotlib/colors.py"
    )
    assert repo_path("C:\\Python\\Lib\\site-packages\\matplotlib\\colors.py", indexed) == (
        "lib/matplotlib/colors.py"
    )
    assert repo_path("core.py", indexed) is None  # two files end with it: not guessed
    assert repo_path("/usr/lib/python3.10/encodings/cp1252.py", indexed) is None


def test_mentions_keep_code_like_names_and_skip_names_the_issue_defines():
    text = (
        "Calling `total_price` crashes. Also shop.discount.resolve_rate looks wrong and "
        "LookupTable is odd.\n```python\nclass Basket:\n    pass\ndef helper():\n    return run(x)\n```\n"
        "The word discount alone is prose."
    )
    found = mentions(text)
    assert "total_price" in found and "shop.discount.resolve_rate" in found
    assert "LookupTable" in found and "run" in found  # CamelCase; called in a code block
    assert "Basket" not in found and "helper" not in found  # defined by the issue
    assert "discount" not in found  # plain prose word


def test_names_resolve_by_longest_suffix_and_rank_unique_first(fx):
    text = "Checkout returns a wrong total. `pricing.total_price` calls `resolve_rate()`."
    found = issue_anchors(fx.graph, text)
    assert names(found)[:2] == ["shop.pricing.total_price", "shop.discount.resolve_rate"]
    assert {a.source for a in found.anchors} == {"name"}
    assert "shop/pricing.py" in found.files and "shop/discount.py" in found.files


def test_frames_come_first_innermost_first_and_prefer_function_name_over_line(fx):
    # Lines are from "another version": the function name decides, not the line.
    text = (
        "Traceback (most recent call last):\n"
        '  File "/venv/lib/site-packages/shop/pricing.py", line 99, in total_price\n'
        '  File "/venv/lib/site-packages/shop/pricing.py", line 98, in apply_rate\n'
        "TypeError: unsupported operand\n"
        "Maybe `lookup_rate` is involved."
    )
    found = issue_anchors(fx.graph, text)
    assert names(found)[:3] == [
        "shop.pricing.apply_rate",
        "shop.pricing.total_price",
        "shop.discount.lookup_rate",
    ]
    assert [a.source for a in found.anchors[:2]] == ["frame", "frame"]


def test_ambiguous_names_are_dropped_and_reported(fx):
    found = issue_anchors(fx.graph, "Something in `rate_for` and `apply_rate`.", max_hits=0)
    assert found.anchors == []
    assert set(found.ambiguous) == {"rate_for", "apply_rate"}


def test_issue_packs(fx):
    issue = "Checkout crashes with TypeError in `apply_rate` when settings have no discount."
    graph_pack = issue_graph_context(fx.graph, issue, budget=4000)
    assert graph_pack.anchors[0] == "shop.pricing.apply_rate"
    assert "shop.pricing.apply_rate" in graph_pack.items
    files = issue_files_context(fx.root, issue, budget=4000, named_first=["shop/discount.py"])
    assert files.items[0] == "shop/discount.py"
    empty = issue_graph_context(fx.graph, "It is broken.", budget=4000)
    assert empty.items == () and empty.anchors == ()


def test_dotted_module_names_and_test_files_are_not_name_anchors(fx):
    # "shop.discount" names a module; shrinking it to "discount" must not reach a function.
    found = issue_anchors(
        fx.graph, "from shop.discount import x\nAlso `test_checkout_without_discount`."
    )
    assert found.anchors == []
    assert is_test_path("tests/test_checkout.py") and is_test_path("lib/pkg/tests/helpers.py")
    assert not is_test_path("shop/pricing.py")

"""Mode B end to end with recorded model replies (no LLM)."""

from pathlib import Path

import pytest

from repobridge.agents.llm import ReplayClient
from repobridge.pipeline.hunt import hunt

ROOT = Path(__file__).resolve().parents[2]
CASSETTE = ROOT / "tests" / "cassettes" / "hunt_fixtures.json"

# Recorded 2026-12-02 with gemma4:e4b: (sink of the first suspect, confirmed).
EXPECTED = {
    "cross_file_none": ("shop.pricing.apply_rate", True),
    "method_on_object": ("billing.invoice.line_total", True),
    "sibling_branch_none": ("report.render.format_line", False),
}


@pytest.mark.parametrize("fixture", sorted(EXPECTED))
def test_hunt_replays(fixture):
    client = ReplayClient(str(CASSETTE), model="gemma4:e4b")
    result = hunt(ROOT / "testing" / "fixtures" / fixture / "repo", client)
    first = result["suspects"][0]
    assert (first["sink"], first["confirmed"]) == EXPECTED[fixture]
    if not first["confirmed"]:
        assert len(first["attempts"]) == 2  # one retry, told why the first test did not count


def test_without_a_model_nothing_is_confirmed():
    result = hunt(ROOT / "testing" / "fixtures" / "cross_file_none" / "repo", None)
    assert result["suspects"] and result["confirmed"] == []
    assert result["llm"]["calls"] == 0

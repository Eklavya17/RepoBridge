"""Context-only evaluation for the C0–C7 ladder (docs/evaluation.md §1).

A *builder* turns a fixture into a `Pack` under a token budget; the scorer grades a pack against
the fixture's `ground_truth.toml`. No LLM is involved: these runs measure context quality only.
"""

from repobridge.evaluation.fixture import Fixture, load_fixture
from repobridge.evaluation.pack import Pack, PackItem
from repobridge.evaluation.score import score_pack
from repobridge.evaluation.tokens import count_tokens

__all__ = ["Fixture", "Pack", "PackItem", "count_tokens", "load_fixture", "score_pack"]

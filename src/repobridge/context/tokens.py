"""One token counter shared by every run, so budgets are comparable across C0–C7.

We use a fixed characters-per-token estimate rather than a model tokenizer: it is deterministic,
needs no dependency, and is close enough for comparing runs against each other.
"""

CHARS_PER_TOKEN = 4


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return -(-len(text) // CHARS_PER_TOKEN)  # ceiling division

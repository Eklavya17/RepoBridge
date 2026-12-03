"""Observation masking (D.3): keep the last ``keep`` observations raw, show older ones as
``EV-id: digest``.

Following The Complexity Trap (arXiv 2508.21433): every action stays in the prompt, only old tool
output is masked, and nothing is summarized by a model. The masked text stays in the evidence store
and can be read back by its ID.
"""

from dataclasses import dataclass

from repobridge.context.tokens import count_tokens

KEEP = 10


@dataclass(frozen=True)
class Observation:
    evidence_id: str
    digest: str
    content: str
    action: str = ""  # what produced it, shown even when the output is masked


def render_one(obs: Observation, raw: bool) -> str:
    head = f"{obs.action} -> " if obs.action else ""
    if raw and obs.content != obs.digest:  # a one-line action has nothing to mask
        return f"{head}{obs.evidence_id}:\n{obs.content.rstrip()}"
    return f"{head}{obs.evidence_id}: {obs.digest}"


def mask(observations: list[Observation], keep: int = KEEP) -> list[str]:
    """One rendered block per observation, oldest first; only the last ``keep`` are raw."""
    cut = max(len(observations) - keep, 0)
    return [render_one(o, i >= cut) for i, o in enumerate(observations)]


def fit(observations: list[Observation], max_tokens: int, keep: int = KEEP) -> list[str]:
    """``mask``, then drop blocks from the oldest end until the rest fits ``max_tokens``.

    A raw block that alone does not fit is shown masked instead. The first line says how many
    observations were left out, so the reader knows the history is incomplete.
    """
    blocks = mask(observations, keep)
    out: list[str] = []
    used = 0
    note = count_tokens(f"({len(blocks)} older observations not shown)") + 1
    for i in range(len(blocks) - 1, -1, -1):
        limit = max_tokens - note if i > 0 else max_tokens  # room for the note if more follow
        block = blocks[i]
        cost = count_tokens(block) + 1
        if used + cost > limit and "\n" in block:
            block = render_one(observations[i], raw=False)
            cost = count_tokens(block) + 1
        if used + cost > limit:
            out.append(f"({i + 1} older observations not shown)")
            break
        out.append(block)
        used += cost
    return list(reversed(out))

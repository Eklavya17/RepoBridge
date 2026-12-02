"""Pack an expansion into a `ContextBundle` under a token budget (L3).

Policy (``configs/context/default.toml`` [bundle]):

- **Fidelity, split instead of truncate.** Every entity starts as its signature. Entities are
  then upgraded to full source in priority order (anchors, spine, feeders nearest first,
  context last) while the budget allows. Nothing is cut mid-function; if even the signatures
  do not fit, the lowest-priority entities are listed in ``excluded``.
- **Placement: anchor first, question last.** Items are emitted in the expansion's reading
  order: anchors, then the call chain with each function's feeders right after it, then
  context. The question (if any) is appended by `render`, after the code.
- **Nothing silently dropped.** Excluded entities and unresolved calls are listed.
"""

from dataclasses import dataclass, field

from repobridge.context.expansion import ANCHOR, CONTEXT, Expansion
from repobridge.context.tokens import count_tokens
from repobridge.core import ids
from repobridge.core.schemas import BundleItem, ContextBundle, Fidelity, ItemRole
from repobridge.graph.traversal import Graph

_ROLE = {ANCHOR: ItemRole.ANCHOR, CONTEXT: ItemRole.SUPPORTING}


def signature_text(lines: list[str]) -> str:
    """The ``def`` header (possibly multi-line) followed by ``...``."""
    header = []
    for line in lines:
        header.append(line)
        if line.rstrip().endswith(":"):
            break
    indent = " " * (len(header[0]) - len(header[0].lstrip()) + 4) if header else "    "
    return "\n".join([*header, f"{indent}..."])


@dataclass
class BuiltBundle:
    bundle: ContextBundle
    texts: dict[str, str] = field(default_factory=dict)  # entity ID -> text actually included
    question: str = ""

    def render(self) -> str:
        parts = []
        for item in self.bundle.items:
            name = ids.parse_entity_id(item.ref)[1]
            parts.append(
                f"# {name} [{item.fidelity.value}, {item.role.value}]\n{self.texts[item.ref]}"
            )
        if self.bundle.unresolved:
            parts.append("# unresolved calls: " + ", ".join(self.bundle.unresolved))
        if self.question:
            parts.append(f"# question\n{self.question}")
        return "\n\n".join(parts)


def build_bundle(
    graph: Graph,
    expansion: Expansion,
    token_budget: int,
    question: str = "",
    order_id: str | None = None,
    pinned: tuple[str, ...] = (),
) -> BuiltBundle:
    """``pinned`` entity IDs (e.g. a traced value chain, origin first) come before everything
    else, both for getting in and for full source. They must be in ``expansion``."""
    files: dict[str, list[str]] = {}
    full: dict[str, str] = {}
    sig: dict[str, str] = {}
    for eid, node in expansion.nodes.items():
        e = node.entity
        if e.path not in files:
            files[e.path] = (graph.root / e.path).read_text(encoding="utf-8").splitlines()
        body = files[e.path][e.span.start_line - 1 : e.span.end_line]
        full[eid] = "\n".join(body)
        sig[eid] = signature_text(body)

    by_priority = sorted(expansion.nodes, key=lambda i: expansion.nodes[i].priority)
    by_priority = list(dict.fromkeys([*pinned, *by_priority]))
    budget = token_budget - count_tokens(question)

    # 1. Signatures for as many entities as fit, highest priority first.
    chosen: dict[str, Fidelity] = {}
    used = 0
    excluded = []
    for eid in by_priority:
        t = count_tokens(sig[eid])
        if used + t <= budget:
            chosen[eid] = Fidelity.SIGNATURE
            used += t
        else:
            excluded.append(eid)

    # 2. Upgrade to full source in the same order while the budget allows.
    for eid in by_priority:
        if eid not in chosen:
            continue
        extra = count_tokens(full[eid]) - count_tokens(sig[eid])
        if used + extra <= budget:
            chosen[eid] = Fidelity.FULL
            used += extra

    items, texts = [], {}
    for eid in expansion.reading_order():
        if eid not in chosen:
            continue
        text = full[eid] if chosen[eid] is Fidelity.FULL else sig[eid]
        role = _ROLE.get(expansion.nodes[eid].kind, ItemRole.ESSENTIAL)
        items.append(
            BundleItem(ref=eid, fidelity=chosen[eid], role=role, tokens=count_tokens(text))
        )
        texts[eid] = text

    seed = f"{graph.snapshot}|{token_budget}|{','.join(sorted(expansion.nodes))}"
    bundle = ContextBundle(
        bundle_id=ids.new_id("CB", seed),
        order_id=order_id or ids.new_id("WO", seed),
        token_budget=max(1, token_budget),
        snapshot=graph.snapshot,
        items=tuple(items),
        excluded=tuple(excluded),
        unresolved=tuple(expansion.unresolved),
    )
    return BuiltBundle(bundle, texts, question)

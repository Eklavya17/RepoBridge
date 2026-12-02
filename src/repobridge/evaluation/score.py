"""Grade a pack against a fixture's ground truth (docs/evaluation.md §2, context quality)."""

from repobridge.core.schemas import EntityKind
from repobridge.evaluation.fixture import Fixture
from repobridge.evaluation.pack import Pack

# Entities that count for precision: code a reader would actually look at.
CODE_KINDS = (EntityKind.FUNCTION, EntityKind.METHOD, EntityKind.TEST)
SEEN_FIDELITIES = ("full", "slice")


def _position_bucket(frac: float) -> str:
    if frac < 1 / 3:
        return "start"
    if frac < 2 / 3:
        return "middle"
    return "end"


def score_pack(pack: Pack, fx: Fixture) -> dict:
    """Return recall/precision of required entities, root-cause placement and token use."""
    code = [e for e in fx.graph.store.entities(fx.graph.snapshot) if e.kind in CODE_KINDS]
    by_name = {e.qualified_name: e for e in code}
    by_path: dict[str, list] = {}
    for e in code:
        by_path.setdefault(e.path, []).append(e)

    seen: set[str] = set()
    offset = 0
    root_frac = None
    rc = by_name.get(fx.root_cause)
    for item in pack.items:
        if item.is_file:
            covered = [e.qualified_name for e in by_path.get(item.path, [])]
            if rc is not None and item.path == rc.path and root_frac is None:
                lines = max(1, fx.files[item.path].count("\n") + 1)
                within = (rc.span.start_line - 1) / lines
                root_frac = offset + within * item.tokens
        else:
            covered = [item.ref] if item.fidelity in SEEN_FIDELITIES else []
            if item.ref == fx.root_cause and covered and root_frac is None:
                root_frac = offset
        seen.update(covered)
        offset += item.tokens

    required = set(fx.required)
    hits = required & seen
    seen_code = seen & set(by_name)
    used = pack.tokens_used
    result = {
        "run": pack.run,
        "fixture": fx.name,
        "budget": pack.budget,
        "tokens_used": used,
        "items": len(pack.items),
        "recall": round(len(hits) / len(required), 3) if required else None,
        "precision": round(len(hits & seen_code) / len(seen_code), 3) if seen_code else 0.0,
        "missed": sorted(required - seen),
        "noise": sorted(seen_code - required),
        "root_cause_in_pack": root_frac is not None,
        "root_cause_position": None,
        "root_cause_bucket": None,
        "excluded": len(pack.excluded),
        "unresolved_listed": len(pack.unresolved),
    }
    if root_frac is not None and used:
        frac = root_frac / used
        result["root_cause_position"] = round(frac, 3)
        result["root_cause_bucket"] = _position_bucket(frac)
    return result

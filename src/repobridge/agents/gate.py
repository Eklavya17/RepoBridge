"""Acceptance gate for scout answers (minimal, I3): schema, choices, grounding, assumptions.

Returns reasons, so a rejected scout can be told what was wrong and asked once more. CFG order is
not checked yet (Stage E).
"""

from repobridge.core.rules import (
    check_assumptions_closed,
    check_finding_grounded,
    check_request_matches_bundle,
)
from repobridge.core.schemas import ContextBundle, ScoutFinding, ScoutRequest


def check_finding(
    request: ScoutRequest,
    finding: ScoutFinding,
    bundle: ContextBundle,
    accepted: set[str],
) -> list[str]:
    """Violations that make a finding unacceptable (empty means accepted)."""
    q, c = request.question, finding.claim
    problems = []
    if (c.entity, c.slot) != (q.entity, q.slot):
        problems.append(f"claim is about {c.entity} {c.slot}, not {q.entity} {q.slot}")
    problems += check_request_matches_bundle(request, bundle)
    problems += check_finding_grounded(finding, bundle)
    problems += check_assumptions_closed(request, accepted)
    return problems

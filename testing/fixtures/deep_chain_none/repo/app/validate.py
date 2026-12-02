"""Validation."""

from app import rules


def check(kind, value):
    limit = rules.threshold_for(kind)
    if value > limit:
        raise ValueError(f"{kind} of {value} exceeds {limit}")
    return value

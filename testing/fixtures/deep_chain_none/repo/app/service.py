"""Batch processing."""

from app import transform


def process(records):
    return [transform.apply(r) for r in records]

"""Record transformation."""

from app import validate


def apply(record):
    value = validate.check(record["kind"], record["value"])
    return {"kind": record["kind"], "value": value}

"""Business rules."""

from app import config


def threshold_for(kind):
    if kind == "payment":
        return config.limit("max_amount")
    return config.limit("max_refund")

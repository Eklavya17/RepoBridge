"""Request handlers."""

from app import service


def handle(payload):
    return {"accepted": service.process(payload["records"])}

"""Settings."""


def settings():
    return {"max-amount": 100.0, "max_refund": 50.0, "currency": "USD"}


def limit(name):
    return settings().get(name)

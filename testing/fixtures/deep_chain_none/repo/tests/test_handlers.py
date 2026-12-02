from app.handlers import handle


def test_payment_within_limit():
    out = handle({"records": [{"kind": "payment", "value": 20.0}]})
    assert out["accepted"] == [{"kind": "payment", "value": 20.0}]


def test_refund_within_limit():
    out = handle({"records": [{"kind": "refund", "value": 10.0}]})
    assert out["accepted"] == [{"kind": "refund", "value": 10.0}]

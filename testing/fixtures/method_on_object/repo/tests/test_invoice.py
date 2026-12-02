from billing.api import make_invoice


def test_invoice_uppercase_sku():
    assert make_invoice({"A1": 2.5}, [("A1", 2)]) == [5.0]


def test_invoice_lowercase_sku():
    assert make_invoice({"b2": 1.0}, [("b2", 3)]) == [3.0]

"""Billing API."""

from billing.catalog import Catalog
from billing.invoice import line_total
from billing.pricer import Pricer


def make_invoice(prices, items):
    pricer = Pricer(Catalog(prices))
    return [line_total(pricer, sku, qty) for sku, qty in items]

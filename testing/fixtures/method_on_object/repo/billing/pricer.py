"""Pricing."""


class Pricer:
    def __init__(self, catalog):
        self.catalog = catalog

    def unit_price(self, sku):
        return self.catalog.lookup(sku)

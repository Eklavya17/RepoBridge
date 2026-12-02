"""Product catalog."""


class Catalog:
    def __init__(self, prices):
        self.prices = prices

    def lookup(self, sku):
        return self.prices.get(sku.lower())

"""Invoice lines."""


def line_total(pricer, sku, qty):
    return round(pricer.unit_price(sku) * qty, 2)

"""Currency handling."""


def currency_of(amount):
    symbols = {"$": "USD", "£": "GBP"}
    return symbols.get(amount[0])


def value_of(amount):
    return float(amount[1:])

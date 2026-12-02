"""In-memory order store."""

_ORDERS = []


def load(orders):
    _ORDERS.clear()
    _ORDERS.extend(orders)


def all_orders():
    return _ORDERS


def find_orders(user):
    # Scans every order on every call: O(orders) per user.
    result = []
    for order in all_orders():
        if order.user_id == user.user_id:
            result.append(order)
    return result


def order_total(orders):
    return sum(o.amount for o in orders)

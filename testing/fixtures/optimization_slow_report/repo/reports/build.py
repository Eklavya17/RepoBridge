"""Build the per-user order report."""

from orders.store import find_orders, order_total

from reports.format import format_row, header


def build_report(users):
    lines = [header("orders by user")]
    for user in users:
        orders = find_orders(user)
        lines.append(format_row(user, order_total(orders), len(orders)))
    return lines

from orders.models import make_orders, make_users
from orders.store import load
from reports.build import build_report


def test_report_counts_and_totals():
    users = make_users(3)
    load(make_orders(9, 3))
    lines = build_report(users)
    assert lines[0] == "== orders by user =="
    assert lines[1] == "user-0: 3 orders, total 33"
    assert len(lines) == 4

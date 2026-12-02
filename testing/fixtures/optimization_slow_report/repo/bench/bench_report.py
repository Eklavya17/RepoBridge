"""Workload: the report for many users over many orders. Run: python -m bench.bench_report"""

import time

from orders.models import make_orders, make_users
from orders.store import load
from reports.build import build_report

USERS = 1000
ORDERS = 10000


def run():
    users = make_users(USERS)
    load(make_orders(ORDERS, USERS))
    return build_report(users)


if __name__ == "__main__":
    t0 = time.perf_counter()
    run()
    print(f"{USERS} users x {ORDERS} orders: {time.perf_counter() - t0:.3f}s")

"""Plain records for users and orders."""

from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    user_id: int
    name: str


@dataclass(frozen=True)
class Order:
    order_id: int
    user_id: int
    amount: int


def make_users(n):
    return [User(i, f"user-{i}") for i in range(n)]


def make_orders(n, n_users):
    return [Order(i, i % n_users, (i * 37) % 100) for i in range(n)]

"""Formatting helpers for report rows."""


def format_row(user, total, count):
    return f"{user.name}: {count} orders, total {total}"


def header(title):
    return f"== {title} =="

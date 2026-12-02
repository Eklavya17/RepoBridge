"""Report formatting."""

from sheets import loader


def build_report(text):
    rows = loader.read_rows(text)
    return [format_row(row) for row in rows]


def format_row(row):
    return f"{row['name']} owes {row['amount']}"

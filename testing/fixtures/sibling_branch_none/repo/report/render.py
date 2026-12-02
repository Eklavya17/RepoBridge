"""Formatting."""


def render_totals(totals):
    ordered = sorted(totals.items(), key=lambda kv: str(kv[0]))
    return [format_line(code, total) for code, total in ordered]


def format_line(code, total):
    return f"{code.lower()}: {total:.2f}"

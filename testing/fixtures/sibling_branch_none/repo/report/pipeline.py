"""Report pipeline."""

from report import money, render, sources


def build_report(rows):
    records = sources.load_records(rows)
    totals = summarize(records)
    return render.render_totals(totals)


def summarize(records):
    totals = {}
    for record in records:
        code = money.currency_of(record["amount"])
        totals[code] = totals.get(code, 0) + money.value_of(record["amount"])
    return totals

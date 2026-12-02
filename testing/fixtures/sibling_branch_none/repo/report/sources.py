"""Raw records."""


def load_records(rows):
    return [parse_record(r) for r in rows]


def parse_record(row):
    name, amount = row.split(",")
    return {"name": name.strip(), "amount": amount.strip()}

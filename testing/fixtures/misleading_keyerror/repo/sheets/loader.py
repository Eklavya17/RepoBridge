"""CSV-like loading."""


def read_rows(text):
    header, *lines = text.strip().splitlines()
    keys = normalize_keys(header.split(","))
    return [dict(zip(keys, line.split(","), strict=True)) for line in lines]


def normalize_keys(keys):
    return [k.strip().title() for k in keys]

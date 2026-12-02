from sheets.loader import normalize_keys
from sheets.report import build_report


def test_report_lines():
    assert build_report("name,amount\nana,3\nbo,5") == ["ana owes 3", "bo owes 5"]


def test_keys_are_stripped():
    assert normalize_keys([" name", "amount "]) == ["name", "amount"]

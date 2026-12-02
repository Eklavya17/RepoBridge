from report.pipeline import build_report


def test_report_with_euros():
    assert build_report(["coffee, €3.50", "tea, $2.00"]) == ["eur: 3.50", "usd: 2.00"]


def test_report_dollars_only():
    assert build_report(["tea, $2.00", "cake, $1.25"]) == ["usd: 3.25"]

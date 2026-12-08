from java_agent.reporting import ResultRow, summarize, wilson_interval


def test_wilson_interval_bounds() -> None:
    low, high = wilson_interval(3, 5)
    assert 0.2 < low < 0.3
    assert 0.8 < high < 0.9


def test_wilson_interval_all_success() -> None:
    low, high = wilson_interval(5, 5)
    assert high == 1.0
    assert low < 1.0


def test_summarize_counts_fixed() -> None:
    rows = [
        ResultRow(model="m", bug="1", result="fixed"),
        ResultRow(model="m", bug="2", result="failed"),
        ResultRow(model="m", bug="3", result="error"),
    ]
    assert "fixed=1" in summarize(rows)
    assert "n=3" in summarize(rows)

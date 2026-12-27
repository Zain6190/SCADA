from presentation.http.routers.operational import _open_alert_stats


def test_worst_severity_is_not_alphabetical():
    # max() on text ranked INFO and WARNING above CRITICAL.
    rows = [(4, "CRITICAL", 1), (4, "INFO", 2), (1, "INFO", 1), (3, "WARNING", 1), (3, "CRITICAL", 1)]
    assert _open_alert_stats(rows) == {4: (3, "CRITICAL"), 1: (1, "INFO"), 3: (2, "CRITICAL")}

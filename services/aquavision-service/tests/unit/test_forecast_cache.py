"""Forecast cache: hit on same fingerprint, miss on change/expiry/unknown."""
from infrastructure import forecast_cache as fc


def setup_function():
    fc.clear()


def test_hit_and_invalidate_on_new_data():
    fc.put("k", ("10", "99", "t1"), "v")
    assert fc.get("k", ("10", "99", "t1")) == "v"
    assert fc.get("k", ("11", "100", "t1")) is None   # new observation
    assert fc.get("k", ("10", "99", "t2")) is None    # pipeline (e.g. retrain) finished


def test_no_fingerprint_means_no_caching():
    fc.put("k", None, "v")
    assert fc.get("k", None) is None


def test_expiry(monkeypatch):
    fc.put("k", ("1", "1", "x"), "v")
    monkeypatch.setattr(fc.time, "monotonic", lambda: 1e12)
    assert fc.get("k", ("1", "1", "x")) is None


class _BadSession:
    def execute(self, *_a, **_k):
        raise RuntimeError("db down")

    def rollback(self):
        pass


def test_fingerprint_failure_is_none():
    assert fc.data_fingerprint(_BadSession()) is None

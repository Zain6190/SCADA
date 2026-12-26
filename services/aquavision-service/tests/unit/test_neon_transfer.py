"""Neon's free plan allows 5 GB of transfer a month; do not fetch data twice."""
import re
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from ml.features.feature_engineering import FloodFeatureBuilder
from presentation.http.routers import stream

START = datetime(2024, 1, 1)


def _builder(monkeypatch):
    b = FloodFeatureBuilder(None)
    calls = {"rows": 0, "prefetch": 0}

    def rows(asset_id, *a, **k):
        calls["rows"] += 1
        return [{"date": (START + timedelta(days=i)).date(), "level": None,
                 "inflow": 1000.0 * asset_id + i, "outflow": 900.0 + i, "discharge": 950.0 + i,
                 "data_origin": "REAL", "source": "IRSA"} for i in range(120)]

    monkeypatch.setattr(b, "_get_observations", rows)
    monkeypatch.setattr(b, "prefetch_asset_features",
                        lambda *a, **k: calls.__setitem__("prefetch", calls["prefetch"] + 1))
    monkeypatch.setattr(b, "_get_threshold", lambda a: None)
    monkeypatch.setattr(b, "_get_ffd_status", lambda a, d: None)
    monkeypatch.setattr(b, "_get_weather_forecast", lambda a, d: None)
    monkeypatch.setattr(b, "_get_gee_row", lambda a, d: None)
    monkeypatch.setattr(b, "_gee_rain_window", lambda a, d, n: 0.0)
    monkeypatch.setattr(b, "_gee_recent_value", lambda a, d, f: 0.0)
    return b, calls


def _table(b, asset=1, horizon=7, hour=0, **kw):
    np.random.seed(0)  # the builder hides a random 15% of inflow values on purpose
    return b.build_training_table(asset, START, datetime(2024, 6, 1, hour), forecast_horizon=horizon,
                                  target_field="outflow", source_priority=True, **kw)


def test_all_horizons_of_a_station_share_one_fetch_and_same_numbers(monkeypatch):
    shared, calls = _builder(monkeypatch)
    got = [_table(shared, horizon=h, hour=i) for i, h in enumerate((3, 7, 14, 30))]
    assert calls == {"rows": 1, "prefetch": 1}
    for h, table in zip((3, 7, 14, 30), got):
        fresh = _table(_builder(monkeypatch)[0], horizon=h)
        for a, b in zip(table, fresh):
            np.testing.assert_array_equal(a, b)


def test_other_station_or_filter_is_fetched_again(monkeypatch):
    b, calls = _builder(monkeypatch)
    _table(b), _table(b, asset=2), _table(b, asset=2, real_only=True)
    assert calls["rows"] == 3


def test_live_push_does_not_keep_the_database_awake():
    assert stream.TICK_SECONDS >= 60


def test_dashboard_has_no_fast_database_polling():
    src = Path(__file__).resolve().parents[4] / "packages" / "dashboard" / "src"
    fast = [f"{p.name}: {m.group(0)}" for p in src.rglob("*.ts*")
            for m in re.finditer(r"refetchInterval: *\d[\d_]*(?! *\*)", p.read_text(encoding="utf-8"))
            if p.name != "system-status.tsx"]  # /health/live only, no database
    assert fast == []
    assert "REFRESH_INTERVAL = 5 * 60_000" in (src / "lib" / "config.ts").read_text(encoding="utf-8")

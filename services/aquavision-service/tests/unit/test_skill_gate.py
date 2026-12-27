"""Skill gate: routing must beat persistence, else persistence is used."""
from datetime import date, timedelta

import pytest

from ml import skill_gate as sg


def _days(n, start=date(2026, 9, 1)):
    return [start + timedelta(days=i) for i in range(n)]


def test_route_projection_matches_legacy_formula():
    assert sg.route_projection(1000.0, None, 3) == 1000.0
    # 10 %/day * 0.6 * 3 = 18 %
    assert round(sg.route_projection(1000.0, 10.0, 3), 6) == 1180.0
    # capped at +/-40 %
    assert sg.route_projection(1000.0, 100.0, 14) == 1400.0
    assert sg.route_projection(1000.0, -100.0, 14) == 600.0


def test_trend_from_recent():
    assert sg.trend_from_recent([100.0] * 6) is None
    # recent avg 110 vs prior 100 -> 10 % over 7 days
    assert round(sg.trend_from_recent([110.0] * 7 + [100.0] * 7), 6) == round(10 / 7, 6)


def test_persistence_wins_when_upstream_overstates_flow():
    # Target steady at 100; upstream reports 300 (canal withdrawals ignored).
    days = _days(40)
    target = {d: {"actual": 100.0, "trend": 100.0} for d in days}
    upstream = {1: {d: 300.0 for d in days}}
    res = sg.backtest_series(target, upstream, [1], [3])[3]
    assert res["persistence"]["mape_pct"] == 0.0
    assert res["physics_routing"]["mape_pct"] == 200.0
    assert res["physics_routing"]["bias_cusecs"] == 200
    assert sg.choose_method(res) == "persistence"


def test_routing_wins_when_it_tracks_a_moving_river():
    # Target follows upstream with a 3-day lag on a rising limb.
    days = _days(40)
    up = {d: 100.0 + 10 * i for i, d in enumerate(days)}
    target = {d: {"actual": 100.0 + 10 * (i - 3) if i >= 3 else 100.0, "trend": None} for i, d in enumerate(days)}
    res = sg.backtest_series(target, {1: up}, [1], [3])[3]
    assert sg.choose_method(res) == "physics_routing"


def test_too_few_samples_falls_back_to_persistence():
    res = {"physics_routing": {"n": 3, "mape_pct": 1.0}, "persistence": {"n": 3, "mape_pct": 50.0}}
    assert sg.choose_method(res) == "persistence"


def test_score_from_excludes_warmup():
    days = _days(30)
    target = {d: {"actual": 100.0, "trend": 100.0} for d in days}
    full = sg.backtest_series(target, {1: {d: 100.0 for d in days}}, [1], [3])[3]["persistence"]["n"]
    part = sg.backtest_series(target, {1: {d: 100.0 for d in days}}, [1], [3], score_from=days[20])[3]["persistence"]["n"]
    assert part < full and part == 7


def test_non_routed_asset_is_not_gated():
    assert sg.evaluate(object(), 1) == {}


# ── Model assets (Tarbela, Mangla, Kabul, Chenab) ─────────────────────────

def _pairs(n, model, no_change, actual=100.0):
    return [(model, no_change, actual)] * n


@pytest.mark.parametrize("pairs,method", [
    (_pairs(20, 101, 120), "xgboost"),
    (_pairs(20, 130, 110), "persistence"),
    (_pairs(20, 80, 115), "blend"),                             # errors 20, 15, average 2.5
    (_pairs(20, 109.7, 110), "persistence"),                    # better, but by less than 5 %
    (_pairs(sg.MODEL_MIN_SAMPLES - 1, 101, 120), "persistence"),  # too few
    (_pairs(10, 101, 200) + _pairs(10, 130, 110), "persistence"),  # one flood wave only
    ([], "persistence"),
])
def test_model_must_beat_no_change(pairs, method):
    assert sg.choose_model_method(pairs) == method


def _gate(monkeypatch, live, replay):
    from ml import forecast_ledger as fl
    monkeypatch.setattr(sg, "_cache", {})
    monkeypatch.setattr(fl, "verify", lambda *a, **k: live)
    monkeypatch.setattr(sg, "_replay_evidence", lambda a, h: replay)
    return sg.evaluate_model(object(), 1, [3])[3]


def _live(n, start, predicted):
    return [{"status": "SCORED", "horizon": 3, "issued_on": start + timedelta(days=i),
             "predicted": predicted, "baseline": 120.0, "actual": 100.0} for i in range(n)]


INSTALLED = date(2026, 12, 27)
GOOD_REPLAY = (INSTALLED, [(d, 101.0, 120.0, 100.0) for d in _days(20)])


def test_scores_of_an_earlier_model_do_not_count(monkeypatch):
    g = _gate(monkeypatch, _live(30, date(2026, 11, 1), 500.0), GOOD_REPLAY)
    assert (g["method"], g["evidence"], g["stats"]["n"]) == ("xgboost", "replay", 20)


def test_live_record_of_the_installed_model_overrules_the_replay(monkeypatch):
    g = _gate(monkeypatch, _live(14, INSTALLED, 500.0), GOOD_REPLAY)
    assert (g["method"], g["evidence"]) == ("persistence", "live")


def test_without_evidence_no_change_shows_its_own_record(monkeypatch):
    g = _gate(monkeypatch, _live(18, date(2026, 11, 1), 101.0), (None, []))
    assert (g["method"], g["evidence"]) == ("persistence", "none")
    assert list(g["candidates"]) == ["persistence"] and g["stats"]["mae_cusecs"] == 20


def test_replay_of_another_model_file_is_ignored(tmp_path, monkeypatch):
    f = tmp_path / "r.json"
    f.write_text('{"replayed_on": "2026-12-27", "models": {"1_3": {"model": "xgb_1_3d@old", "pairs": [["2026-10-01", 1, 2, 3]]}}}')
    monkeypatch.setattr(sg, "REPLAY_FILE", f)
    assert sg._replay_evidence(1, 3) == (None, [])


def test_shipped_replay_belongs_to_the_shipped_models():
    for a in sg.MODEL_ASSETS:
        for h in (3, 7, 14):
            assert sg._replay_evidence(a, h)[0] is not None, (a, h)


def test_barrage_trend_describes_the_displayed_forecast(monkeypatch):
    # Sukkur showed -62 % from the rejected model beside a "no change" forecast.
    from ml.models.prediction_v2 import AquaVisionPredictionModel
    model = AquaVisionPredictionModel(session=None)
    monkeypatch.setattr(model, "_get_discharge_trend", lambda a: 5.0)

    def trend(method):
        return model._build_lead_time_forecast(
            asset_id=7, asset_type="barrage", lead_time=3, current_obs={"inflow_cusecs": 100.0},
            wai_score=50, rainfall_anomaly=None, et_anomaly=None, weather=None, flood_prob=None,
            warn_level=None, danger_level=None, ml_predictions={3: {"predicted_cusecs": 38.0}},
            upstream_discharge=100.0, gate_method=method).water_stress.trend

    assert trend("persistence") == 0
    assert trend("physics_routing") == 9  # 5 %/day, damped 0.6, 3 days


def test_gate_replaces_the_number_and_its_band():
    pred = {"predicted_cusecs": 200.0, "lower_bound": 150.0, "upper_bound": 260.0,
            "target_field": "outflow", "ci_method": "quantile_q10_q90"}
    obs = {"outflow_cusecs": 100.0, "inflow_cusecs": 900.0}
    out = sg.apply_model_gate({3: pred, 7: pred, 14: pred}, {
        3: {"method": "persistence"}, 7: {"method": "blend"}, 14: {"method": "xgboost"}}, obs)
    assert (out[3]["predicted_cusecs"], out[3]["ci_method"]) == (100.0, "persistence_band")
    assert (out[7]["predicted_cusecs"], out[7]["lower_bound"], out[7]["upper_bound"]) == (150.0, 100.0, 210.0)
    assert out[14] is pred

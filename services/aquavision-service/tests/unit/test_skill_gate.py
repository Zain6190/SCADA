"""Skill gate: routing must beat persistence, else persistence is used."""
from datetime import date, timedelta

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

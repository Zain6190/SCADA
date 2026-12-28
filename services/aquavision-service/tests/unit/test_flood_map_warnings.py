"""Barrage flood warnings work on IRSA rows, where discharge is empty."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from infrastructure.thresholds import engine
from infrastructure.thresholds.flood_class import can_judge, classify_flood, river_flow
from ml.models import flood_classifier
from presentation.http.routers import flood_map

GUDDU = NS(asset_id=6, warning_level_ft=None, critical_level_ft=None,
           warning_discharge=250_000, danger_discharge=350_000)


def irsa_row(inflow, outflow, asset_id=6):
    """What IRSA gives for a barrage: no discharge, no level."""
    return NS(asset_id=asset_id, observed_at=datetime.now(timezone.utc) - timedelta(hours=5), discharge_cusecs=None,
              inflow_cusecs=inflow, outflow_cusecs=outflow, water_level_ft=None)


class Rows:
    """Answers each query of load_flood_territory in order."""

    def __init__(self, *answers):
        self.answers = list(answers)

    def execute(self, *_):
        found = self.answers.pop(0)
        return NS(scalars=lambda: NS(all=lambda: found))


def territory(monkeypatch, obs, model=()):
    monkeypatch.setattr(flood_map, "_apply_process_view", lambda session, payload, limits: payload)
    asset = NS(id=6, canonical_name="Guddu Barrage", latitude=28.4, longitude=69.7)
    return flood_map.load_flood_territory(Rows([asset], [GUDDU], list(model), [obs], []))


def quiet_model():
    return NS(asset_id=6, flood_probability=0.001, flood_severity="NONE", flood_recommendation="Normal operations",
              created_at=datetime.now(timezone.utc))


@pytest.mark.parametrize("model", [(), (quiet_model(),)])
def test_guddu_30_july_2026_warns_even_if_the_model_is_quiet(monkeypatch, model):
    out = territory(monkeypatch, irsa_row(426_504, 386_860), model)
    alerts = {a["district"]: a for a in out["alerts"]}
    assert {"Sukkur", "Khairpur", "Ghotki"} <= set(alerts)
    assert alerts["Sukkur"]["severity"] == "CRITICAL"
    assert alerts["Sukkur"]["flood_basis"] == "limit" and alerts["Sukkur"]["flood_probability"] is None
    assert "426,504" in alerts["Sukkur"]["recommendation"]


def test_a_normal_winter_day_warns_nobody(monkeypatch):
    out = territory(monkeypatch, irsa_row(25_150, 20_912), [quiet_model()])
    assert out["alerts"] == []
    sukkur = next(f["properties"] for f in out["features"] if f["properties"]["district"] == "Sukkur")
    assert sukkur["flood_basis"] == "model" and sukkur["flood_probability"] == 0.001


def test_station_alert_is_raised_and_cleared_on_the_same_flow():
    asset = NS(canonical_name="Guddu Barrage")
    (kind, severity, message, value, limit), = engine._eval_absolute_discharge(None, asset, GUDDU, irsa_row(426_504, 386_860))
    assert (kind, severity, value, limit) == ("HIGH_DISCHARGE", "CRITICAL", 426_504, 350_000)
    assert engine._eval_absolute_discharge(None, asset, GUDDU, irsa_row(25_150, 20_912)) == []
    assert engine._clear_check(None, 6, "HIGH_DISCHARGE", irsa_row(25_150, 20_912), GUDDU)[1:] == (25_150, 250_000)


def test_flow_and_limits_helpers():
    assert river_flow(None, 5, 7) == 7 and river_flow(None, None) is None and river_flow(0, None) == 0
    limits = dict(warning_discharge=150_000, danger_discharge=250_000)
    assert can_judge(None, 134_787, **limits) and classify_flood(level=None, discharge=134_787, **limits) is None
    assert not can_judge(None, 134_787) and not can_judge(None, None, **limits)


def test_the_model_reads_official_rows_only():
    asked = []
    session = NS(execute=lambda q, p: asked.append(str(q)) or NS(mappings=lambda: NS(all=lambda: [])))
    assert flood_classifier.recent_official_days(session, 6) is None
    assert engine.official_observation_sql() in asked[0]

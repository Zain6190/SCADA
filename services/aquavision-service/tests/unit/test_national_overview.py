"""The Predictions page reads 3, 7 and 14 days from the national overview."""
from contextlib import nullcontext
from types import SimpleNamespace

from ml import prediction_api_v2 as api
from ml.models import prediction_v2


def test_overview_has_every_horizon_and_one_alert_per_station(monkeypatch):
    asked = {}

    def predict(self, asset_id, asset_name, asset_type, lead_times):
        asked["lead_times"] = lead_times
        day = SimpleNamespace(water_stress=SimpleNamespace(value=35))
        return SimpleNamespace(
            predictions={f"{h}_day": day for h in lead_times},
            alerts=[{"level": "CRITICAL", "lead_time": f"{h}_day"} for h in lead_times])

    monkeypatch.setattr(api, "SessionLocal", lambda: nullcontext(None))
    monkeypatch.setattr(api, "asdict", lambda r: {"predictions": r.predictions})
    monkeypatch.setattr(prediction_v2.AquaVisionPredictionModel, "predict", predict)

    result = api._overview_predict(7, "Sukkur", "barrage")

    assert asked["lead_times"] == [3, 7, 14]
    assert set(result["pred"]["predictions"]) == {"3_day", "7_day", "14_day"}
    assert [a["lead_time"] for a in result["alerts"]] == ["7_day"]

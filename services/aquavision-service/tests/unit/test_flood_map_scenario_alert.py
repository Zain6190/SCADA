"""A district painted by a scenario also appears in the sidebar, labelled as a scenario."""
from types import SimpleNamespace

import pytest

from infrastructure.ot import persist
from presentation.http.routers import flood_map


class NoDevices:
    def execute(self, *_):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))


@pytest.mark.parametrize("mode,flow,listed", [("SCENARIO", 172_000, True), ("SCENARIO", 20_000, False),
                                              ("TRACK", 172_000, False)])
def test_scenario_district_is_listed(monkeypatch, mode, flow, listed):
    row = {"asset_id": 9, "mode": mode, "device_code": "RTU-NOWSHERA",
           "official": {"discharge_cusecs": 12_000}, "ot": {"discharge_cusecs": flow}}
    monkeypatch.setattr(persist, "get_runtime",
                        lambda **k: SimpleNamespace(series_loaded=True, process_view=lambda: [row]))
    payload = {"alerts": [], "features": [{"properties": {
        "district": "Peshawar", "province": "KP", "source_asset_id": 9, "flood_severity": "NONE",
        "population_exposed": 5, "bridges": 1, "hospitals": 2, "inside": [{"name": "x"}]}}]}
    limits = SimpleNamespace(warning_level_ft=None, critical_level_ft=None,
                             warning_discharge=100_000, danger_discharge=150_000)
    out = flood_map._apply_process_view(NoDevices(), payload, {9: limits})
    assert [a["district"] for a in out["alerts"]] == (["Peshawar"] if listed else [])
    if listed:
        alert = out["alerts"][0]
        assert alert["ot_source"] == "SOFT_OT_SCENARIO" and alert["severity"] in ("HIGH", "EXTREME", "CRITICAL")
        assert alert["inside_count"] == 1

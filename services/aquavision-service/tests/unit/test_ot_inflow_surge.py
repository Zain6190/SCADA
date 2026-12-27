"""An injected surge must reach the replayed plant and the flood map."""
from datetime import date, datetime, timedelta, timezone

import pytest

from infrastructure.flood.territories import threshold_flood_classification
from ot_runtime.runtime import OtRuntime
from ot_runtime.series import OfficialDay

DAY = date(2026, 12, 14)


@pytest.fixture
def runtime():
    rt = OtRuntime(sim_minutes=15)
    days = []
    for n in range(3):
        common = dict(observed_on=DAY + timedelta(days=n), source_authority="IRSA", source_url="")
        days.append(OfficialDay(asset_id=9, level_ft=None, inflow_cusecs=None, outflow_cusecs=None,
                                discharge_cusecs=12_000.0, canal_offtake_cusecs=None, **common))
        days.append(OfficialDay(asset_id=7, level_ft=None, inflow_cusecs=37_050.0, outflow_cusecs=13_410.0,
                                discharge_cusecs=13_410.0, canal_offtake_cusecs=23_640.0, **common))
    rt.load_series(days, cursor=DAY)
    return rt


def tick(rt):
    return rt.tick(now=datetime(2026, 12, 14, 18, tzinfo=timezone.utc))


def view(rt, asset_id):
    return next(r for r in rt.process_view() if r["asset_id"] == asset_id)


def test_surge_at_a_gauge_shows_at_once_and_stays(runtime):
    runtime.inject_fault(9, "inflow_surge")
    assert view(runtime, 9)["ot"]["discharge_cusecs"] == 92_000
    runtime.inject_fault(9, "inflow_surge")
    published = [p for p in tick(runtime).published if p.asset_id == 9][0]
    assert published.discharge_cusecs == view(runtime, 9)["ot"]["discharge_cusecs"] == 172_000
    assert published.data_origin == "SCENARIO"
    assert view(runtime, 9)["official"]["discharge_cusecs"] == 12_000
    _, severity, _ = threshold_flood_classification(
        discharge=172_000, inflow=None, level=None, warning_discharge=100_000, danger_discharge=150_000)
    assert severity in ("HIGH", "EXTREME", "CRITICAL")


def test_barrage_passes_a_surge_only_through_an_open_gate(runtime):
    runtime.inject_fault(7, "inflow_surge")
    tick(runtime)
    held = view(runtime, 7)
    assert held["ot"]["inflow_cusecs"] == 117_050 and held["scenario_outflow"] < 20_000
    runtime.set_setpoint(7, "AO.gate_cmd_pct", 60)
    runtime.plcs[7].gate_pos_pct = 60
    tick(runtime)
    assert view(runtime, 7)["scenario_outflow"] == 93_410  # everything the canals leave


def test_clear_removes_the_surge(runtime):
    runtime.inject_fault(9, "inflow_surge")
    runtime.clear_faults(9)
    tick(runtime)
    row = view(runtime, 9)
    assert row["mode"] == "TRACK" and row["ot"]["discharge_cusecs"] == 12_000


def test_surge_survives_a_restart(runtime):
    runtime.inject_fault(9, "inflow_surge")
    again = OtRuntime(sim_minutes=15)
    again.load_series([d for day in runtime._series.values() for d in day.values()], cursor=DAY)
    again.restore_state(runtime.export_state())
    assert view(again, 9)["ot"]["discharge_cusecs"] == 92_000

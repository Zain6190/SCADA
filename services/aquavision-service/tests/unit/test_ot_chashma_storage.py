"""Chashma can release stored water; the other barrages pass on what arrives."""
from datetime import date

import pytest

from ot_runtime.runtime import OtRuntime
from ot_runtime.series import OfficialDay, barrage_release, stored_cusecs

GATE = "AO.gate_cmd_pct"
D2, D3 = date(2026, 12, 2), date(2026, 12, 3)


def runtime(asset_id=3, level=645.6):
    """Chashma's IRSA figures for 2 and 3 December 2026."""
    rt = OtRuntime(sim_minutes=15)
    rt.load_series([
        OfficialDay(observed_on=D2, asset_id=asset_id, level_ft=level, inflow_cusecs=39_046.0,
                    outflow_cusecs=46_000.0, canal_offtake_cusecs=1_617.0),
        OfficialDay(observed_on=D3, asset_id=asset_id, level_ft=level, inflow_cusecs=36_404.0,
                    outflow_cusecs=46_000.0, canal_offtake_cusecs=2_000.0),
    ])
    return rt


def row(rt, asset_id=3):
    return next(r for r in rt.process_view() if r["asset_id"] == asset_id)


def test_opening_chashma_releases_more():
    rt = runtime()
    rt.set_setpoint(3, GATE, 41)
    rt.tick(advance=False)
    assert row(rt)["ot"]["outflow_cusecs"] > 60_000


def test_closing_chashma_releases_less():
    rt = runtime()
    rt.set_setpoint(3, GATE, 5)
    rt.tick(advance=False)
    assert row(rt)["ot"]["outflow_cusecs"] < 30_000


def test_official_opening_gives_the_official_release():
    assert row(runtime())["calc"]["model_outflow_cusecs"] == pytest.approx(46_000, abs=50)


def test_nothing_is_stored_at_dead_level_or_at_other_barrages():
    assert stored_cusecs(3, 637, 637) == 0 and stored_cusecs(3, 636, 637) == 0
    assert all(stored_cusecs(a, 500, 490) == 0 for a in (4, 5, 6, 7, 8))
    assert barrage_release(50_000, 10_000, 200_000) == 40_000


def test_other_barrages_still_stop_at_what_arrives():
    rt = runtime(asset_id=5, level=505.0)
    rt.set_setpoint(5, GATE, 100)
    for _ in range(3):
        rt.tick(advance=False)
    assert row(rt, 5)["ot"]["outflow_cusecs"] == 37_429


@pytest.mark.parametrize("move", [lambda rt: rt.tick(), lambda rt: rt.goto(D3)])
def test_a_what_if_is_compared_with_the_same_day(move):
    rt = runtime()
    rt.set_setpoint(3, GATE, 30)
    move(rt)
    got = row(rt)
    assert got["official_on"] == "2026-12-03" and got["mode"] == "SCENARIO"
    assert got["ot"]["inflow_cusecs"] == got["official"]["inflow_cusecs"] == 36_404
    assert got["ot"]["outflow_cusecs"] == pytest.approx(got["calc"]["model_outflow_cusecs"], abs=1)


def test_a_flood_what_if_moves_with_the_day():
    rt = OtRuntime(sim_minutes=15)
    rt.load_series([OfficialDay(observed_on=d, asset_id=9, discharge_cusecs=q) for d, q in ((D2, 10_000.0), (D3, 12_000.0))])
    rt.inject_fault(9, "inflow_surge")
    rt.tick()
    assert row(rt, 9)["ot"]["discharge_cusecs"] == 92_000

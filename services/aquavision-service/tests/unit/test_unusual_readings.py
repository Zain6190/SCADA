"""A reading is unusual only when it is clearly outside the 30 days before it."""
from datetime import date, timedelta

import pytest

from domain.unusual_readings import judge, station_days
from presentation.http.routers.unusual_readings import OFFICIAL_DAYS, build, metrics_for

FLOW = "inflow_cusecs"
START = date(2026, 11, 28)


def test_marala_on_28_december_2026():
    """IRSA printed 53,535 on the 27th and 134,787 on the 28th after weeks near 7,000."""
    earlier = [6_000.0 + 100 * i for i in range(24)]
    assert judge(FLOW, 53_535.0, earlier)["status"] == "HIGH"
    got = judge(FLOW, 134_787.0, earlier + [53_535.0])
    assert got == {"value": 134_787.0, "low": 6_000.0, "high": 53_535.0, "status": "HIGH"}


@pytest.mark.parametrize("value,status", [
    (100_000, "USUAL"), (119_000, "USUAL"), (121_000, "HIGH"),
    (50_000, "USUAL"), (41_000, "USUAL"), (39_000, "LOW"),
])
def test_twenty_percent_past_the_edge(value, status):
    assert judge(FLOW, value, [50_000.0, 100_000.0] * 5)["status"] == status


def test_small_flows_need_two_thousand_cusecs():
    assert judge(FLOW, 1_900.0, [0.0] * 10)["status"] == "USUAL"
    assert judge(FLOW, 2_100.0, [0.0] * 10)["status"] == "HIGH"


def test_level_margin_is_two_feet():
    assert judge("level_ft", 1451.9, [1450.0] * 10)["status"] == "USUAL"
    assert judge("level_ft", 1447.9, [1450.0] * 10)["status"] == "LOW"


def test_missing_value_is_not_zero():
    assert judge("level_ft", None, [1450.0] * 10)["status"] == "NOT_REPORTED"
    assert judge(FLOW, 0.0, [50_000.0] * 10)["status"] == "LOW"


def test_no_verdict_on_too_little_history():
    assert judge(FLOW, 900_000.0, [1.0] * 9)["status"] == "TOO_FEW"


def rows(values, start=START):
    return [{"day": start + timedelta(days=i), FLOW: v} for i, v in enumerate(values)]


def test_a_day_is_judged_only_by_the_thirty_days_before_it():
    days = station_days(rows([90_000.0] + [10_000.0] * 31 + [50_000.0]), [FLOW])
    last = days[-1]["readings"][FLOW]
    assert (last["low"], last["high"], last["status"]) == (10_000.0, 10_000.0, "HIGH")
    # A later spike does not change an earlier verdict.
    assert days[20]["readings"][FLOW]["high"] == 90_000.0


def test_a_change_that_lasts_becomes_the_usual():
    days = station_days(rows([30_000.0] * 12 + [5_000.0] * 3), [FLOW])
    assert [d["readings"][FLOW]["status"] for d in days[-3:]] == ["LOW", "USUAL", "USUAL"]


def test_a_gap_leaves_too_few_readings():
    days = station_days(rows([10_000.0] * 15) + rows([90_000.0], START + timedelta(days=60)), [FLOW])
    assert days[-1]["readings"][FLOW]["status"] == "TOO_FEW"


def db_row(asset_id, day, **kw):
    return {"asset_id": asset_id, "asset_name": f"S{asset_id}", "day": day, "water_level_ft": None,
            "inflow_cusecs": None, "outflow_cusecs": None, "discharge_cusecs": None,
            "source_authority": "IRSA", **kw}


def test_response_keeps_the_window_but_judges_with_older_days():
    data = [db_row(9, START + timedelta(days=i), discharge_cusecs=11_000) for i in range(20)]
    out = build(data, days=5)
    station = out["stations"][0]
    assert station["metrics"] == ["outflow_cusecs"] and len(station["days"]) == 5
    assert station["days"][0]["readings"]["outflow_cusecs"]["status"] == "USUAL"
    assert out["latest_day"] == START + timedelta(days=19)


def test_no_official_rows():
    assert build([], 30)["stations"] == []


def test_only_stations_with_a_printed_level_show_one():
    assert "level_ft" in metrics_for(1) and "level_ft" not in metrics_for(5)


def test_simulator_rows_are_left_out_by_the_query():
    sql = str(OFFICIAL_DAYS)
    assert sql.count("data_origin = 'REAL'") == 2 and "SOFT_OT" not in sql

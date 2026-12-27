"""Candidate flow model: real readings, calendar days, no look-ahead."""
import numpy as np
import pandas as pd
import pytest

from ml import flow_model as fm


def _rows(days=500, start="2024-01-01"):
    rng, rows, i = np.random.default_rng(0), [], 0
    for d, day in enumerate(pd.date_range(start, periods=days)):
        base = 30000 * np.exp(np.sin(2 * np.pi * d / 365) + 0.05 * rng.normal())
        for asset in (1, 2, 9, 10):
            i += 1
            rows.append({"id": i, "asset_id": asset, "day": day, "inflow_cusecs": base, "outflow_cusecs": base * .9,
                         "discharge_cusecs": base if asset > 2 else None, "water_level_ft": 1500,
                         "source_authority": "KAGGLE"})
    return rows


@pytest.fixture(scope="module")
def frame():
    return fm.daily_frame(_rows())


@pytest.fixture(scope="module")
def artifact(frame):
    return fm.train(frame, 1, 7, "2025-03-01")


def test_only_station_readings_are_used_and_irsa_wins():
    rows = _rows(3)
    extra = {**rows[0], "id": 0, "outflow_cusecs": 5.0}
    rows += [{**extra, "source_authority": s} for s in ("GLOFAS", "SOFT_OT", "SYNTHETIC_HISTORICAL")]
    assert fm.daily_frame(rows)["tarbela_out"].iloc[0] > 1000
    assert fm.daily_frame(rows + [{**extra, "source_authority": "IRSA"}])["tarbela_out"].iloc[0] == 5.0


def test_missing_days_stay_missing():
    rows = [r for r in _rows(20) if r["day"] != pd.Timestamp("2024-01-10")]
    f = fm.daily_frame(rows)
    assert len(f) == 20 and np.isnan(f.loc["2024-01-10", "tarbela_out"])


def test_later_readings_do_not_change_a_forecast(frame, artifact):
    day = pd.Timestamp("2025-04-01")
    changed = frame.copy()
    changed.loc[day + pd.Timedelta(days=1):] *= 10
    assert fm.predict(artifact, changed, 3)[day] == fm.predict(artifact, frame, 3)[day]
    assert fm.predict(artifact, frame.loc[:day], 3)[day] == fm.predict(artifact, frame, 3)[day]


def test_training_never_sees_a_target_after_the_cut(frame, artifact):
    changed = frame.copy()
    changed.loc["2025-03-01":] *= 10
    again = fm.train(changed, 1, 7, "2025-03-01")
    day = pd.Timestamp("2025-02-20")
    assert fm.predict(again, frame, 0)[day] == fm.predict(artifact, frame, 0)[day]


def test_score_compares_the_exact_calendar_day(frame, artifact):
    p = fm.scored_pairs(artifact, frame, 3, "2025-04-01", "2025-04-01")
    assert p.actual.iloc[0] == frame.loc["2025-04-11", "tarbela_out"]  # 7 days + reading 3 days old
    assert p.no_change.iloc[0] == frame.loc["2025-04-01", "tarbela_out"]


def test_live_comparison_skips_days_the_candidate_trained_on(frame, artifact):
    from scripts.score_flow_candidate import compare

    def row(read, issued, due):
        return {"asset_id": 1, "horizon": 7, "input_observed_on": read, "issued_on": issued,
                "target_date": due, "predicted": 1.0}

    ledger = pd.DataFrame([row("2025-04-01", "2025-04-04", "2025-04-11"),
                           row("2025-02-10", "2025-02-13", "2025-02-20"),   # seen in training
                           row("2025-04-01", "2025-04-20", "2025-04-27")])  # reading far too old
    out = compare(ledger, frame, {(1, 7): artifact})
    assert len(out) == 1
    assert out.no_change[0] == abs(frame.tarbela_out["2025-04-01"] - frame.tarbela_out["2025-04-11"])

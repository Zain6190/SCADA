"""Compare the frozen candidate with what the dashboard really showed.

Uses exactly the forecasts in forecast_ledger: same station, issue day, reading
day and target day. The candidate files were committed before those target days,
so this is a fair live test. Reads the database only.

    python scripts/score_flow_candidate.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import joblib
import pandas as pd

from ml import flow_model as fm
from scripts.train_flow_models import OUT, load_rows

MIN_FOR_VERDICT = 14


def compare(ledger: pd.DataFrame, frame: pd.DataFrame, artifacts: dict) -> pd.DataFrame:
    """One row per scored ledger forecast with the candidate's number beside it."""
    out = []
    for (asset_id, horizon), group in ledger.groupby(["asset_id", "horizon"]):
        artifact = artifacts.get((asset_id, horizon))
        if artifact is None:
            continue
        flow = frame[artifact["station"]]
        for r in group.itertuples():
            read, due, issued = (pd.Timestamp(d) for d in (r.input_observed_on, r.target_date, r.issued_on))
            age = (issued - read).days
            # Only targets the candidate had not seen, and ages it was trained for.
            if due < pd.Timestamp(artifact["trained_before"]) or not 0 <= age <= fm.MAX_AGE:
                continue
            known = frame.loc[:read]
            if due not in flow.index or pd.isna(flow[due]) or read not in known.index or pd.isna(flow[read]):
                continue
            value = fm.predict(artifact, known, age)[read]
            out.append({"asset_id": asset_id, "horizon": horizon, "candidate": abs(value - flow[due]),
                        "shown": abs(r.predicted - flow[due]), "no_change": abs(flow[read] - flow[due])})
    return pd.DataFrame(out, columns=["asset_id", "horizon", "candidate", "shown", "no_change"])


def main() -> None:
    from sqlalchemy import text

    from infrastructure.db.engine import SessionLocal

    with SessionLocal() as session:
        ledger = pd.DataFrame([dict(r) for r in session.execute(text("""
            SELECT asset_id, horizon_days AS horizon, issued_on, target_date, input_observed_on,
                   predicted_cusecs AS predicted
            FROM aquavision.forecast_ledger WHERE asset_id = ANY(:ids)
        """), {"ids": list(fm.STATIONS)}).mappings()])
    artifacts = {(a, h): joblib.load(OUT / f"{a}_{h}.joblib") for a in fm.STATIONS for h in fm.HORIZONS}
    pairs = compare(ledger, fm.daily_frame(load_rows(None)), artifacts)
    print("mean error in cusecs; a verdict needs", MIN_FOR_VERDICT, "forecasts")
    for (a, h), g in pairs.groupby(["asset_id", "horizon"]):
        best = g[["candidate", "shown", "no_change"]].mean()
        verdict = "too few" if len(g) < MIN_FOR_VERDICT else ("candidate wins" if best.idxmin() == "candidate" else "keep")
        print(fm.STATIONS[a], f"{h}d n={len(g)}", best.round().to_dict(), verdict)
    if pairs.empty:
        print("nothing to score yet")


if __name__ == "__main__":
    main()

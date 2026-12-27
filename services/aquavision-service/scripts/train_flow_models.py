"""Train and test the candidate flow models (ml/flow_model.py).

    python scripts/train_flow_models.py             readings from the database
    python scripts/train_flow_models.py --csv FILE  readings from an export

Each test period is forecast by a model trained only on the days before it.
Writes models/flow_candidate/*.joblib with their scores beside them. The API does not load
these files; installing them is a separate decision.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import joblib
import numpy as np
import pandas as pd

from ml import flow_model as fm

OUT = ROOT / "models" / "flow_candidate"
# The last period is IRSA's own bulletins. The design was chosen on the first three.
PERIODS = {"2024": ("2024-01-01", "2024-12-31"), "2025": ("2025-01-01", "2025-12-31"),
           "2026 to 21 Jul": ("2026-01-01", "2026-07-21"), "IRSA from 22 Jul 2026": ("2026-07-22", None)}
TYPICAL_AGE = 3  # days between the last reading and the forecast, as in late 2026


def load_rows(csv: str | None) -> list[dict]:
    if csv:
        rows = pd.read_csv(csv)
        rows["day"] = pd.to_datetime(rows["observed_at"], utc=True, format="ISO8601").dt.date
        return rows.to_dict("records")
    from sqlalchemy import text

    from infrastructure.db.engine import SessionLocal

    with SessionLocal() as session:
        return [dict(r) for r in session.execute(text("""
            SELECT id, asset_id, (observed_at AT TIME ZONE 'UTC')::date AS day, inflow_cusecs,
                   outflow_cusecs, discharge_cusecs, water_level_ft, source_authority
            FROM aquavision.water_observations
            WHERE asset_id = ANY(:ids) AND source_authority = ANY(:sources)
        """), {"ids": list(fm.STATIONS), "sources": list(fm.SOURCES)}).mappings()]


def evaluate(frame: pd.DataFrame, asset_id: int, horizon: int) -> tuple[dict, tuple]:
    """Scores per period, and the 80 % band of log errors from the first three."""
    scores, past, last = {}, [], None
    for name, (start, end) in PERIODS.items():
        model = fm.train(frame, asset_id, horizon, start)
        end = end or frame.index[-1]
        scores[name] = {f"age_{age}": fm.score(model, frame, age, start, end) for age in (0, TYPICAL_AGE)}
        last = fm.scored_pairs(model, frame, TYPICAL_AGE, start, end)
        past.append(last)
    errors = pd.concat([np.log(p.actual / p.model) for p in past[:-1]])
    band = (float(errors.quantile(0.1)), float(errors.quantile(0.9)))
    hit = (last.actual >= last.model * np.exp(band[0])) & (last.actual <= last.model * np.exp(band[1]))
    return {"periods": scores, "band_hit_rate_irsa": round(float(hit.mean()), 2)}, band


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv")
    parser.add_argument("--assets", type=int, nargs="*", default=list(fm.STATIONS))
    args = parser.parse_args()
    frame = fm.daily_frame(load_rows(args.csv))
    cut = frame.index[-1] + pd.Timedelta(days=1)
    OUT.mkdir(parents=True, exist_ok=True)
    for asset_id in args.assets:
        for horizon in fm.HORIZONS:
            result, band = evaluate(frame, asset_id, horizon)
            artifact = fm.train(frame, asset_id, horizon, cut) | {"band": band}
            joblib.dump(artifact, OUT / f"{asset_id}_{horizon}.joblib", compress=3)
            result |= {"trained_before": artifact["trained_before"], "days": artifact["days"]}
            (OUT / f"{asset_id}_{horizon}.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
            line = " | ".join(f"{100 * (s['mae'] / s['no_change_mae'] - 1):+.0f}%" if s else "-"
                              for s in (p[f"age_{TYPICAL_AGE}"] for p in result["periods"].values()))
            print(fm.STATIONS[asset_id], horizon, "error vs no change:", line,
                  "| band", result["band_hit_rate_irsa"], flush=True)


if __name__ == "__main__":
    main()

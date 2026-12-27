"""Replay the installed flood models on past official days, as evidence for the skill gate.

Writes ml/artifacts/gate_replay.json. Run it after installing new models: the
gate ignores evidence that belongs to another model file, so without a replay
the dashboard shows "no change" for these assets. Reads the database only.

    python scripts/replay_flood_models.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SINCE = datetime(2026, 4, 1)  # official readings start 22 Jul; earlier days only fill the lag features


def replay(session, asset_id: int, horizon: int) -> list:
    """[[issued_on, model, no_change, actual], ...] in cusecs, official readings
    exactly `horizon` calendar days apart."""
    import joblib
    import numpy as np
    from sqlalchemy import text

    from infrastructure.thresholds.engine import official_observation_sql
    from ml.features.feature_engineering import FloodFeatureBuilder
    from ml.forecast_ledger import MODEL_DIR
    from ml.models.flood_predictor import align_features

    art = joblib.load(MODEL_DIR / f"{asset_id}_{horizon}.joblib")
    target = art["target_field"]
    flow = ("outflow_cusecs" if target == "outflow" else
            "COALESCE(NULLIF(discharge_cusecs, 0), NULLIF(inflow_cusecs, 0), outflow_cusecs)")
    official = dict(session.execute(text(f"""
        SELECT DISTINCT ON (1) (observed_at AT TIME ZONE 'UTC')::date, ({flow})::float8
        FROM aquavision.water_observations
        WHERE asset_id = :a AND observed_at >= :since AND {official_observation_sql()} AND {flow} > 0
        ORDER BY 1, observed_at DESC, id DESC"""), {"a": asset_id, "since": SINCE}).all())
    X, _, names, _, dates = FloodFeatureBuilder(session).build_training_table(
        asset_id=asset_id, start_date=SINCE, end_date=datetime.utcnow(), forecast_horizon=horizon,
        real_only=True, target_field=target, source_priority=True, return_dates=True)
    if X is None or not len(X):
        return []
    Z = align_features(X.copy(), names, art["feature_names"])
    pred = art["model"].predict(art["scaler"].transform(Z))
    if art.get("log_transform"):
        pred = np.expm1(pred)
    alpha = art["metrics"].get("blend_alpha")
    if alpha is not None and target in art["feature_names"]:
        pred = alpha * pred + (1 - alpha) * Z[:, art["feature_names"].index(target)]
    out = []
    for value, (issued, due) in zip(pred, dates):
        d, t = [datetime.fromisoformat(str(x)[:10]).date() for x in (issued, due)]
        if (t - d).days == horizon and d in official and t in official:
            out.append([d.isoformat(), round(float(value)), round(official[d]), round(official[t])])
    return out


def main() -> None:
    from infrastructure.db.engine import SessionLocal
    from ml.forecast_ledger import HORIZONS, model_fingerprint
    from ml.skill_gate import MODEL_ASSETS, REPLAY_FILE

    models = {}
    for asset_id in MODEL_ASSETS:
        for h in HORIZONS:
            with SessionLocal() as session:
                pairs = replay(session, asset_id, h)
            models[f"{asset_id}_{h}"] = {"model": model_fingerprint(asset_id, h), "pairs": pairs}
            print(asset_id, h, len(pairs), "pairs", flush=True)
    body = ",\n".join(f' {json.dumps(k)}: {json.dumps(v)}' for k, v in models.items())
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else REPLAY_FILE
    out.write_text(f'{{"replayed_on": "{datetime.utcnow().date()}", "models": {{\n{body}\n}}}}\n', encoding="utf-8")


if __name__ == "__main__":
    main()

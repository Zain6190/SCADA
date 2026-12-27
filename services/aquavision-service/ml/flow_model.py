"""Flow forecast trained on real readings only (candidate, not used by the API yet).

What differs from ml/models/flood_predictor.py:
- Only official and Kaggle station readings. No GloFAS (it runs far from the
  measured flow, e.g. 25,700 against 17,900 cusecs at Nowshera), no synthetic
  rows, no Soft OT.
- Horizons are calendar days. A missing day stays missing instead of pulling a
  later reading into its place.
- The model learns the change from the last reading, so with nothing to say it
  falls back to "no change".
- IRSA publishes late. Each training row is repeated for readings 0 to MAX_AGE
  days old, and the age is an input.
- Nothing after the reading day enters a row, and rows whose target falls after
  the training cut are left out.

Only the four stations with years of readings are trained. The barrages have
official readings since July 2026, which is not enough for a model of their own.
"""
from __future__ import annotations

from typing import Dict, Iterable, Optional

import numpy as np
import pandas as pd

HORIZONS = (3, 7, 14)
MAX_AGE = 4
STATIONS = {1: "tarbela_out", 2: "mangla_out", 9: "kabul", 10: "chenab"}
SOURCES = ("KAGGLE", "IRSA")  # later wins on a shared day

PARAMS = dict(objective="reg:absoluteerror", n_estimators=250, max_depth=3, learning_rate=0.03,
              subsample=0.7, colsample_bytree=0.6, min_child_weight=100, reg_lambda=10,
              random_state=0, n_jobs=2)


def daily_frame(rows: Iterable[dict]) -> pd.DataFrame:
    """One row per calendar day, one column per series; gaps stay NaN."""
    df = pd.DataFrame(list(rows))
    df = df[df["source_authority"].isin(SOURCES)].copy()
    df["rank"] = df["source_authority"].map({s: i for i, s in enumerate(SOURCES)})
    df["day"] = pd.to_datetime(df["day"])
    df = df.sort_values(["rank", "id"])

    def series(asset_id: int, *columns: str) -> pd.Series:
        part = df[df["asset_id"] == asset_id]
        value = pd.Series(np.nan, index=part.index, dtype=float)
        for column in columns:
            reading = pd.to_numeric(part[column])
            value = value.fillna(reading.where(reading > 0))
        return value.groupby(part["day"]).last()

    out = pd.DataFrame({
        "tarbela_out": series(1, "outflow_cusecs"),
        "tarbela_in": series(1, "inflow_cusecs"),
        "mangla_out": series(2, "outflow_cusecs"),
        "mangla_in": series(2, "inflow_cusecs"),
        "kabul": series(9, "discharge_cusecs", "inflow_cusecs"),
        "chenab": series(10, "discharge_cusecs", "inflow_cusecs"),
        "tarbela_level": series(1, "water_level_ft"),
        "mangla_level": series(2, "water_level_ft"),
    })
    return out.reindex(pd.date_range(out.index.min(), out.index.max(), name="day"))


def climatology(flow: pd.Series, before: pd.Timestamp) -> np.ndarray:
    """Usual log flow for each day of the year (index 1-366), from days before the cut."""
    past = np.log(flow[flow.index < before].dropna())
    days = np.arange(367)
    gap = np.abs(days[:, None] - past.index.dayofyear.values[None])
    weight = np.exp(-((np.minimum(gap, 366 - gap) / 10.0) ** 2) / 2)
    return (weight * past.values).sum(1) / weight.sum(1)


def features(frame: pd.DataFrame, station: str, horizon: int, age: int, usual: np.ndarray) -> pd.DataFrame:
    """Inputs known on each reading day, for a forecast due `horizon + age` days later."""
    flows = np.log(frame[[c for c in frame if not c.endswith("_level")]])
    y = flows[station]
    x = pd.DataFrame({"flow": y, "age": float(age)}, index=frame.index)
    for k in (1, 3, 7, 14):
        x[f"change_{k}d"] = y - y.shift(k)
    x["vs_week"] = y - y.rolling(7, min_periods=4).mean()
    x["vs_month"] = y - y.rolling(30, min_periods=15).mean()
    x["unrest"] = y.diff().rolling(7, min_periods=4).std()
    for name in flows:
        if name != station:
            x[f"{name}_ratio"] = flows[name] - y
            for k in (1, 3):
                x[f"{name}_change_{k}d"] = flows[name] - flows[name].shift(k)
    for name in ("tarbela_level", "mangla_level"):
        x[name] = frame[name]
        x[f"{name}_change_7d"] = frame[name] - frame[name].shift(7)
    doy = frame.index.dayofyear.values
    due = (frame.index + pd.Timedelta(days=horizon + age)).dayofyear.values
    x["vs_usual"] = y - usual[doy]
    x["usual_change"] = usual[due] - usual[doy]
    x["season_sin"] = np.sin(2 * np.pi * doy / 365.25)
    x["season_cos"] = np.cos(2 * np.pi * doy / 365.25)
    return x


def train(frame: pd.DataFrame, asset_id: int, horizon: int, cut) -> dict:
    """Model from days whose target is already known before `cut`."""
    import xgboost as xgb

    station, cut = STATIONS[asset_id], pd.Timestamp(cut)
    flow, usual = frame[station], climatology(frame[station], cut)
    xs, ys, ws = [], [], []
    for age in range(MAX_AGE + 1):
        ahead = horizon + age
        change = np.log(flow.shift(-ahead)) - np.log(flow)
        keep = change.notna() & (frame.index + pd.Timedelta(days=ahead) < cut)
        xs.append(features(frame, station, horizon, age, usual)[keep])
        ys.append(change[keep])
        ws.append(flow[keep])  # an error in the log counts by the size of the flow
    x, y, w = pd.concat(xs), pd.concat(ys), pd.concat(ws)
    model = xgb.XGBRegressor(**PARAMS)
    model.fit(x, y, sample_weight=w / w.mean())
    return {"model": model, "features": list(x), "usual": usual, "station": station,
            "asset_id": asset_id, "horizon": horizon, "trained_before": cut.date().isoformat(),
            "days": int(flow[flow.index < cut].notna().sum())}


def predict(artifact: dict, frame: pd.DataFrame, age: int) -> pd.Series:
    """Forecast in cusecs for every reading day; NaN where that day has no reading."""
    age_in = min(max(age, 0), MAX_AGE)
    x = features(frame, artifact["station"], artifact["horizon"], age_in, artifact["usual"])
    flow = frame[artifact["station"]]
    return (flow * np.exp(artifact["model"].predict(x[artifact["features"]]))).where(flow.notna())


def score(artifact: dict, frame: pd.DataFrame, age: int, start, end) -> Optional[Dict]:
    """Mean error of the model and of "no change" on reading days in [start, end]."""
    pairs = scored_pairs(artifact, frame, age, start, end)
    if pairs.empty:
        return None
    return {"n": len(pairs), "mae": float((pairs.model - pairs.actual).abs().mean()),
            "no_change_mae": float((pairs.no_change - pairs.actual).abs().mean())}


def scored_pairs(artifact: dict, frame: pd.DataFrame, age: int, start, end) -> pd.DataFrame:
    flow = frame[artifact["station"]]
    out = pd.DataFrame({"model": predict(artifact, frame, age), "no_change": flow,
                        "actual": flow.shift(-(artifact["horizon"] + age))})
    return out.loc[pd.Timestamp(start):pd.Timestamp(end)].dropna()

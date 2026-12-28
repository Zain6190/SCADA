"""
Flood Classification Model

Predicts flood probability (YES/NO) for 7-day horizon.
More operationally useful than regression — operators need "flood or not".

Training data:
  - Features: same as regression (lags, rolling stats, seasonal)
  - Label: flood_status in ['HIGH', 'VERY_HIGH', 'EXCEPTIONALLY_HIGH'] = 1 (FLOOD)
  - Label: flood_status in ['NORMAL', 'LOW', 'MODERATE'] = 0 (NO FLOOD)

Output:
  - flood_probability: 0.0-1.0
  - flood_severity: NONE / LOW / MODERATE / HIGH / EXTREME
  - confidence: HIGH / MEDIUM / LOW
  - recommendation: string
"""

from __future__ import annotations

import logging
import pickle
from datetime import datetime
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.metrics import (
    accuracy_score, precision_score, recall_score, f1_score,
    roc_auc_score, confusion_matrix, classification_report,
)
from sklearn.model_selection import TimeSeriesSplit

logger = logging.getLogger(__name__)

MODEL_DIR = Path(__file__).parent.parent.parent / "data" / "models"


def classifier_model_path(asset_id: int, horizon: int = 7) -> Path:
    """Canonical artifact path for a classifier horizon.

    Horizon 7 keeps the legacy name (flood_classifier_asset_{id}.pkl) so
    every existing 7-day caller keeps working; other horizons are suffixed.
    """
    if horizon == 7:
        return MODEL_DIR / f"flood_classifier_asset_{asset_id}.pkl"
    return MODEL_DIR / f"flood_classifier_asset_{asset_id}_h{horizon}.pkl"


class FloodClassifier:
    """Binary classifier: flood / no-flood for a forecast horizon."""

    # Official bulletin statuses that count as a flood event
    FLOOD_STATUSES = ("HIGH", "VERY_HIGH", "EXCEPTIONALLY_HIGH")
    # Minimum known future flood_status DAYS before FFD labels are trusted;
    # below this the percentile fallback is used (FFD history is sparse —
    # row counts are inflated by multi-source frames: ~49 rows/day).
    MIN_STATUS_LABELS = 50

    def __init__(self, asset_id: int, asset_name: str = "", horizon: int = 7):
        self.asset_id = asset_id
        self.asset_name = asset_name
        self.horizon = horizon
        self.model: Optional[GradientBoostingClassifier] = None
        self.feature_names: list[str] = []
        self.threshold: float = 0.5
        self.metrics: dict = {}

    def build_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """Build classification features from observation data."""
        features = pd.DataFrame(index=df.index)

        # Target variable: inflow
        target_col = "inflow_cusecs"
        if target_col not in df.columns:
            return features

        # Lags
        for lag in [1, 2, 3, 5, 7, 14, 21]:
            features[f"inflow_lag_{lag}"] = df[target_col].shift(lag)

        # Rolling statistics
        for window in [3, 7, 14, 21]:
            features[f"inflow_roll_mean_{window}"] = df[target_col].rolling(window).mean()
            features[f"inflow_roll_std_{window}"] = df[target_col].rolling(window).std()
            features[f"inflow_roll_max_{window}"] = df[target_col].rolling(window).max()
            features[f"inflow_roll_min_{window}"] = df[target_col].rolling(window).min()

        # Rate of change
        features["inflow_diff_1d"] = df[target_col].diff(1)
        features["inflow_diff_3d"] = df[target_col].diff(3)
        features["inflow_diff_7d"] = df[target_col].diff(7)

        # Percentage change
        features["inflow_pct_change_1d"] = df[target_col].pct_change(1)
        features["inflow_pct_change_7d"] = df[target_col].pct_change(7)

        # Seasonal features
        if "observed_at" in df.columns:
            dt = pd.to_datetime(df["observed_at"])
            features["month"] = dt.dt.month
            features["day_of_year"] = dt.dt.dayofyear
            features["is_monsoon"] = dt.dt.month.isin([6, 7, 8, 9]).astype(int)
            features["is_post_monsoon"] = dt.dt.month.isin([10, 11]).astype(int)
            features["is_winter"] = dt.dt.month.isin([12, 1, 2]).astype(int)
            features["is_pre_monsoon"] = dt.dt.month.isin([3, 4, 5]).astype(int)

        # Cross features
        features["inflow_x_month"] = features.get("inflow_lag_1", df[target_col]) * features.get("month", 1)

        # pct_change divides by the previous value — zero-flow rows yield
        # inf, which GradientBoosting rejects as float32 input. NaN lets
        # the caller's valid_mask drop those rows instead of crashing.
        features = features.replace([np.inf, -np.inf], np.nan)

        return features

    def build_labels(
        self,
        df: pd.DataFrame,
        horizon: int = 7,
        train_fraction: float = 0.8,
    ) -> pd.Series:
        """Build binary flood labels (1 = flood at t+horizon, NaN = unknown).

        Horizon alignment is by DATE (observed_at + horizon days), not by
        row offset — frames carry ~49 rows/day (multi-source), so a row
        shift of 7 would look only hours ahead and drag FFD status rows
        into the training window.

        Priority:
          1. Official FFD flood_status at the t+horizon date — used only
             when that future status is known for >= MIN_STATUS_LABELS
             distinct DAYS (row counts are meaningless here) AND yields
             both classes.
          2. Fallback: flow above the TRAINING-ERA 90th percentile. The
             threshold is computed on the first `train_fraction` of
             chronological DAYS only, so the test window can never leak
             into its own threshold; rows whose future flow is unknown
             (tail beyond the horizon) become NaN and are dropped.
        """
        target_col = "inflow_cusecs"
        index = df.index

        if "observed_at" in df.columns:
            day = pd.DatetimeIndex(pd.to_datetime(df["observed_at"])).normalize()
            future_day = day + pd.Timedelta(days=horizon)
        else:
            day = pd.Index(np.arange(len(df)))
            future_day = day + horizon

        day_series = pd.Series(day, index=index)
        future_series = pd.Series(future_day, index=index)

        if "flood_status" in df.columns:
            status_by_day = {}
            for d, s in zip(day, df["flood_status"]):
                if pd.notna(s) and str(s).strip():
                    status_by_day[d] = s
            future_status = future_series.map(status_by_day)
            known = future_status.notna() & (future_status.astype(str).str.len() > 0)
            known_days = len(set(np.asarray(future_day)[known.to_numpy()]))
            if known_days >= self.MIN_STATUS_LABELS:
                # Official labels are authoritative even when degenerate
                # (all-NORMAL / all-HIGH) — validation reports the missing
                # class as no_positive/no_negative instead of silently
                # switching label sources.
                return future_status.isin(self.FLOOD_STATUSES).astype(float).where(known)

        flow_by_day = {}
        for d, v in zip(day, df[target_col]):
            flow_by_day[d] = v
        future_flow = future_series.map(flow_by_day)

        days_unique = pd.unique(day)
        n_train_days = max(int(len(days_unique) * train_fraction), 20)
        if n_train_days < len(days_unique):
            cutoff = days_unique[n_train_days]
            train_mask = day_series < cutoff
        else:
            train_mask = day_series == day_series
        threshold = df.loc[train_mask, target_col].quantile(0.90)
        if pd.isna(threshold):
            return pd.Series(np.nan, index=index)
        labels = (future_flow > threshold).astype(float)
        return labels.where(future_flow.notna())

    def train(
        self,
        df: pd.DataFrame,
        horizon: int = 7,
        test_ratio: float = 0.2,
    ) -> dict:
        """Train the flood classifier.

        Returns metrics dict.
        """
        logger.info(f"Training flood classifier for {self.asset_name} (horizon={horizon}d)")
        self.horizon = horizon

        # Build features and labels
        features = self.build_features(df)
        labels = self.build_labels(df, horizon)

        # Align and drop NaN (unknown-future rows carry NaN labels)
        valid_mask = features.notna().all(axis=1) & labels.notna()
        features = features[valid_mask]
        labels = labels[valid_mask].astype(int)

        if len(features) < 100:
            return {"error": f"Insufficient data: {len(features)} samples (need 100+)"}

        self.feature_names = list(features.columns)

        # Chronological split
        split_idx = int(len(features) * (1 - test_ratio))
        X_train, X_test = features.iloc[:split_idx], features.iloc[split_idx:]
        y_train, y_test = labels.iloc[:split_idx], labels.iloc[split_idx:]

        # Handle class imbalance with SMOTE
        n_flood = y_train.sum()
        n_total = len(y_train)
        flood_ratio = n_flood / max(n_total, 1)

        if n_flood == 0 or n_flood == n_total:
            return {
                "error": (
                    f"single_class_labels: train window has floods="
                    f"{int(n_flood)}/{n_total} — no gradient to learn"
                )
            }

        if flood_ratio < 0.3 and n_flood >= 5:
            try:
                from imblearn.over_sampling import SMOTE
                smote = SMOTE(random_state=42, k_neighbors=min(5, int(n_flood) - 1))
                X_train, y_train = smote.fit_resample(X_train, y_train)
                logger.info(f"SMOTE applied: {n_flood} flood samples -> {int(y_train.sum())} (ratio: {float(y_train.mean()):.3f})")
            except ImportError:
                logger.warning("imbalanced-learn not installed, falling back to class weights")
            except Exception as e:
                logger.warning(f"SMOTE failed: {e}, falling back to class weights")

        # Train model
        self.model = GradientBoostingClassifier(
            n_estimators=200,
            max_depth=5,
            learning_rate=0.05,
            subsample=0.8,
            min_samples_leaf=10,
            random_state=42,
        )
        self.model.fit(X_train, y_train)

        # Evaluate
        y_pred = self.model.predict(X_test)
        y_prob = self.model.predict_proba(X_test)[:, 1]

        accuracy = accuracy_score(y_test, y_pred)
        precision = precision_score(y_test, y_pred, zero_division=0)
        recall = recall_score(y_test, y_pred, zero_division=0)
        f1 = f1_score(y_test, y_pred, zero_division=0)

        try:
            auc = roc_auc_score(y_test, y_prob)
        except ValueError:
            auc = 0.5
        if not np.isfinite(auc):
            # single-class test window (barrage drought stretch): AUC is
            # undefined — sklearn returns nan here instead of raising
            auc = 0.5

        cm = confusion_matrix(y_test, y_pred)
        tn, fp, fn, tp = cm.ravel() if cm.size == 4 else (0, 0, 0, 0)

        # Feature importance
        importances = dict(zip(self.feature_names, self.model.feature_importances_))
        top_features = sorted(importances.items(), key=lambda x: x[1], reverse=True)[:10]

        self.metrics = {
            "accuracy": round(accuracy, 4),
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "auc": round(auc, 4),
            "true_positives": int(tp),
            "false_positives": int(fp),
            "true_negatives": int(tn),
            "false_negatives": int(fn),
            "train_samples": len(X_train),
            "test_samples": len(X_test),
            "flood_ratio_train": round(float(y_train.mean()), 4),
            "flood_ratio_test": round(float(y_test.mean()), 4),
            "top_features": top_features,
        }

        logger.info(
            f"Classifier trained: accuracy={accuracy:.3f}, "
            f"precision={precision:.3f}, recall={recall:.3f}, "
            f"f1={f1:.3f}, auc={auc:.3f}"
        )

        return self.metrics

    def predict(self, df: pd.DataFrame) -> dict:
        """Predict flood probability for latest observation."""
        if self.model is None:
            return {"error": "Model not trained"}

        features = self.build_features(df)
        last_row = features.iloc[[-1]]

        if last_row.isna().any().any():
            return {"error": "Insufficient data for prediction"}

        prob = float(self.model.predict_proba(last_row)[0][1])
        pred = int(self.model.predict(last_row)[0])

        # Determine severity
        if prob < 0.2:
            severity = "NONE"
            recommendation = "Normal operations"
        elif prob < 0.4:
            severity = "LOW"
            recommendation = "Monitor conditions"
        elif prob < 0.6:
            severity = "MODERATE"
            recommendation = "Alert downstream operators"
        elif prob < 0.8:
            severity = "HIGH"
            recommendation = "Prepare flood response teams"
        else:
            severity = "EXTREME"
            recommendation = "Activate emergency protocols"

        # Confidence based on probability distance from 0.5
        confidence_score = abs(prob - 0.5) * 2
        if confidence_score > 0.6:
            confidence = "HIGH"
        elif confidence_score > 0.3:
            confidence = "MEDIUM"
        else:
            confidence = "LOW"

        return {
            "flood_probability": round(prob, 4),
            "flood_predicted": bool(pred),
            "flood_severity": severity,
            "confidence": confidence,
            "recommendation": recommendation,
        }

    def save(self, path: Optional[Path] = None):
        """Save model to disk (path defaults to the horizon's canonical file)."""
        if path is None:
            path = classifier_model_path(self.asset_id, self.horizon)
        path.parent.mkdir(parents=True, exist_ok=True)

        data = {
            "asset_id": self.asset_id,
            "asset_name": self.asset_name,
            "horizon": self.horizon,
            "model": self.model,
            "feature_names": self.feature_names,
            "threshold": self.threshold,
            "metrics": self.metrics,
            "saved_at": datetime.utcnow().isoformat(),
        }
        with open(path, "wb") as f:
            pickle.dump(data, f)
        logger.info(f"Classifier saved to {path}")

    @classmethod
    def load(
        cls,
        asset_id: int,
        path: Optional[Path] = None,
        horizon: int = 7,
    ) -> "FloodClassifier":
        """Load model from disk."""
        if path is None:
            path = classifier_model_path(asset_id, horizon)

        with open(path, "rb") as f:
            data = pickle.load(f)

        clf = cls(
            asset_id=data["asset_id"],
            asset_name=data["asset_name"],
            horizon=data.get("horizon", horizon),
        )
        clf.model = data["model"]
        clf.feature_names = data["feature_names"]
        clf.threshold = data["threshold"]
        clf.metrics = data["metrics"]
        return clf


def recent_official_days(session, asset_id: int) -> Optional[pd.DataFrame]:
    """Last 60 official days of a station, oldest first; None without data.

    Simulator, synthetic and reanalysis rows never feed the model.
    """
    from sqlalchemy import text

    from infrastructure.thresholds.engine import official_observation_sql

    rows = session.execute(
        text(f"""
            SELECT observed_at,
                   COALESCE(inflow_cusecs, discharge_cusecs) AS inflow_cusecs,
                   outflow_cusecs, water_level_ft, discharge_cusecs
            FROM (
                SELECT *,
                       ROW_NUMBER() OVER (
                           PARTITION BY observed_at::date
                           ORDER BY COALESCE(source_priority, 99), observed_at DESC
                       ) AS rn
                FROM aquavision.water_observations
                WHERE asset_id = :asset_id
                AND {official_observation_sql()}
                AND (inflow_cusecs IS NOT NULL OR discharge_cusecs IS NOT NULL)
            ) ranked
            WHERE rn = 1
            ORDER BY observed_at DESC
            LIMIT 60
        """),
        {"asset_id": asset_id},
    ).mappings().all()
    if not rows:
        return None
    df = pd.DataFrame([dict(r) for r in reversed(rows)])
    for col in df.columns.drop("observed_at"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def get_flood_probability(
    session,
    asset_id: int,
    horizon: int = 7,
) -> Optional[float]:
    """Chance that flow reaches the station's highest 10% within the horizon.

    Shared by the daily prediction pipeline (persisted on each horizon's
    forecast row for shadow scoring) and the serving API; returns None when
    the model or data is missing.
    """
    path = classifier_model_path(asset_id, horizon)
    if not path.exists():
        return None
    df = recent_official_days(session, asset_id)
    if df is None:
        return None
    pred = FloodClassifier.load(asset_id, path, horizon).predict(df)
    return None if "error" in pred else float(pred["flood_probability"])


def train_all_classifiers(horizon: int = 7) -> list[dict]:
    """Train flood classifiers for all assets with sufficient data."""
    from sqlalchemy import text
    from infrastructure.db.engine import engine as sa_engine

    results = []

    with sa_engine.connect() as conn:
        assets = conn.execute(
            text("""
                SELECT id, canonical_name 
                FROM aquavision.water_assets 
                WHERE id IN (
                    SELECT DISTINCT asset_id 
                    FROM aquavision.water_observations 
                    WHERE inflow_cusecs IS NOT NULL OR discharge_cusecs IS NOT NULL
                    GROUP BY asset_id 
                    HAVING COUNT(*) > 200
                )
                ORDER BY id
            """)
        ).mappings().all()

    for asset in assets:
        asset_id = asset["id"]
        asset_name = asset["canonical_name"]

        logger.info(f"Training classifier for {asset_name}...")

        # Load observations (with official FFD flood_status when available)
        with sa_engine.connect() as conn:
            rows = conn.execute(
                text("""
                    SELECT wo.observed_at,
                           COALESCE(wo.inflow_cusecs, wo.discharge_cusecs) as inflow_cusecs,
                           wo.outflow_cusecs,
                           wo.water_level_ft, wo.discharge_cusecs,
                           (SELECT f.flood_status
                              FROM aquavision.water_ffd_observations f
                             WHERE f.asset_id = wo.asset_id
                               AND f.observed_at = wo.observed_at::date
                             ORDER BY f.id DESC LIMIT 1) AS flood_status
                    FROM aquavision.water_observations wo
                    WHERE wo.asset_id = :asset_id
                    AND (wo.inflow_cusecs IS NOT NULL OR wo.discharge_cusecs IS NOT NULL)
                    ORDER BY wo.observed_at
                """),
                {"asset_id": asset_id},
            ).mappings().all()

        if len(rows) < 200:
            results.append({"asset": asset_name, "horizon": horizon, "error": "insufficient data"})
            continue

        df = pd.DataFrame(rows)
        # Convert Decimal/object columns to float (flood_status stays text)
        from decimal import Decimal
        for col in df.columns:
            if col == "flood_status":
                continue
            if df[col].dtype == object:
                try:
                    df[col] = df[col].apply(lambda x: float(x) if isinstance(x, (Decimal, int)) else x)
                    df[col] = pd.to_numeric(df[col], errors="coerce")
                except Exception:
                    pass

        clf = FloodClassifier(asset_id, asset_name)
        metrics = clf.train(df, horizon=horizon)

        if "error" not in metrics:
            clf.save()
        results.append({"asset": asset_name, "horizon": horizon, **metrics})

    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    results = train_all_classifiers()
    for r in results:
        print(f"\n{r.get('asset', '?')}:")
        if "error" in r:
            print(f"  Error: {r['error']}")
        else:
            print(f"  Accuracy: {r.get('accuracy', 'N/A')}")
            print(f"  Precision: {r.get('precision', 'N/A')}")
            print(f"  Recall: {r.get('recall', 'N/A')}")
            print(f"  F1: {r.get('f1', 'N/A')}")
            print(f"  AUC: {r.get('auc', 'N/A')}")

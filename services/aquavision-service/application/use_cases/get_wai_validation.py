import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, List, Optional

from application.dtos import (
    WaiReliabilityResponse,
    WaiValidationRegion,
    WaiValidationResponse,
    WaiValidationWeek,
)
from infrastructure.db.repositories.wai_validation_repo import WaiValidationRepository
from ml.models.reliability import assess_reliability

SEVERITY_ORDER = ["Normal", "Moderate", "Stressed", "Severe", "Critical"]
_SEVERITY_RANK = {name: idx for idx, name in enumerate(SEVERITY_ORDER)}


def _f(value) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _ratio(value: float) -> float:
    return round(value, 4)


class GetWaiValidationUseCase:
    def __init__(self, repo: WaiValidationRepository):
        self._repo = repo

    def execute(self) -> WaiValidationResponse:
        rows = self._repo.list_predictions()

        scored_regions: List[WaiValidationRegion] = []
        errors: List[float] = []
        abs_errors: List[float] = []
        mape_values: List[float] = []
        confidences: List[float] = []
        bands: List[bool] = []
        severity_pairs: List[tuple] = []
        week_stats: Dict[tuple, dict] = defaultdict(
            lambda: {
                "n": 0,
                "n_scored": 0,
                "n_pending": 0,
                "preds": [],
                "acts": [],
                "errors": [],
                "mapes": [],
                "confs": [],
                "hits": [],
            }
        )
        pending_weeks: List = []

        for row in rows:
            target = row["target_week_start_date"]
            model = row["model_version"]
            key = (target, model)
            stats = week_stats[key]
            stats["n"] += 1

            predicted = _f(row["predicted_wai_score"])
            actual = _f(row["joined_actual"])
            if actual is None:
                actual = _f(row["actual_value"])
            quality = row["actual_quality"]
            complete = row["actual_complete"] is True
            scored = predicted is not None and actual is not None and quality == "VALID" and complete

            if not scored:
                stats["n_pending"] += 1
                pending_weeks.append(target)
                continue

            error = round(predicted - actual, 2)
            abs_error = abs(error)
            stats["n_scored"] += 1
            stats["preds"].append(predicted)
            stats["acts"].append(actual)
            stats["errors"].append(error)
            stats["hits"].append(abs_error <= 10.0)
            if actual != 0:
                stats["mapes"].append(abs_error / abs(actual) * 100.0)
            confidence = _f(row["confidence"])
            if confidence is not None:
                stats["confs"].append(confidence)
                confidences.append(confidence)

            lower = _f(row["lower_bound"])
            upper = _f(row["upper_bound"])
            in_band = None
            if lower is not None and upper is not None:
                in_band = lower <= actual <= upper
                bands.append(in_band)

            predicted_severity = row["predicted_severity"]
            actual_severity = row["actual_severity"]
            if predicted_severity in _SEVERITY_RANK and actual_severity in _SEVERITY_RANK:
                severity_pairs.append((predicted_severity, actual_severity))

            errors.append(error)
            abs_errors.append(abs_error)
            if actual != 0:
                mape_values.append(abs_error / abs(actual) * 100.0)

            scored_regions.append(
                WaiValidationRegion(
                    region_id=int(row["region_id"]),
                    region_name=row["region_name"],
                    target_week_start_date=target,
                    model_version=model,
                    predicted=predicted,
                    actual=actual,
                    error=error,
                    abs_error=round(abs_error, 2),
                    confidence=confidence,
                    in_band=in_band,
                    actual_quality=quality,
                )
            )

        n_scored = len(errors)
        mae = round(sum(abs_errors) / len(abs_errors), 2) if abs_errors else None
        rmse = round(math.sqrt(sum(e * e for e in errors) / len(errors)), 2) if errors else None
        mape = round(sum(mape_values) / len(mape_values), 1) if mape_values else None
        bias = round(sum(errors) / len(errors), 2) if errors else None
        hit_rate = round(sum(1 for a in abs_errors if a <= 10.0) / n_scored, 4) if n_scored else None
        mean_confidence = round(sum(confidences) / len(confidences), 4) if confidences else None
        band_coverage = round(sum(1 for b in bands if b) / len(bands), 4) if bands else None
        calibration_gap = (
            round(hit_rate - mean_confidence, 4)
            if hit_rate is not None and mean_confidence is not None
            else None
        )
        severity_n = len(severity_pairs)
        severity_exact = sum(
            1 for predicted, actual in severity_pairs if predicted == actual
        )
        severity_within_one = sum(
            1
            for predicted, actual in severity_pairs
            if abs(_SEVERITY_RANK[predicted] - _SEVERITY_RANK[actual]) <= 1
        )

        reliability = assess_reliability(n_scored, mape)

        weeks: List[WaiValidationWeek] = []
        for (target, model), stats in sorted(
            week_stats.items(), key=lambda item: (item[0][0], item[0][1]), reverse=True
        ):
            preds = stats["preds"]
            acts = stats["acts"]
            errs = stats["errors"]
            week_mae = round(sum(abs(e) for e in errs) / len(errs), 2) if errs else None
            week_mape = (
                round(sum(stats["mapes"]) / len(stats["mapes"]), 1) if stats["mapes"] else None
            )
            week_bias = round(sum(errs) / len(errs), 2) if errs else None
            week_hit = (
                round(sum(1 for h in stats["hits"] if h) / len(stats["hits"]), 4)
                if stats["hits"]
                else None
            )
            week_conf = (
                round(sum(stats["confs"]) / len(stats["confs"]), 4)
                if stats["confs"]
                else None
            )
            weeks.append(
                WaiValidationWeek(
                    target_week_start_date=target,
                    model_version=model,
                    n=stats["n"],
                    n_scored=stats["n_scored"],
                    n_pending=stats["n_pending"],
                    predicted_avg=round(sum(preds) / len(preds), 2) if preds else None,
                    actual_avg=round(sum(acts) / len(acts), 2) if acts else None,
                    mae=week_mae,
                    mape=week_mape,
                    bias=week_bias,
                    hit_rate_10=week_hit,
                    mean_confidence=week_conf,
                    status="SCORED" if stats["n_scored"] else "PENDING",
                )
            )

        latest_scored_week = max((r.target_week_start_date for r in scored_regions), default=None)
        latest_scored_model = (
            ", ".join(
                sorted(
                    {
                        r.model_version
                        for r in scored_regions
                        if r.target_week_start_date == latest_scored_week
                    }
                )
            )
            if latest_scored_week
            else None
        )
        latest_pending_week = max(pending_weeks, default=None)

        scored_regions.sort(key=lambda r: (r.abs_error or 0.0), reverse=True)

        return WaiValidationResponse(
            as_of=datetime.now(timezone.utc),
            n_scored=n_scored,
            n_pending=len(rows) - n_scored,
            n_regions=len({r.region_id for r in scored_regions}),
            mae=mae,
            rmse=rmse,
            mape=mape,
            bias=bias,
            hit_rate_10=hit_rate,
            mean_confidence=mean_confidence,
            band_coverage_80=band_coverage,
            calibration_gap=calibration_gap,
            severity_n=severity_n,
            severity_accuracy=(
                round(severity_exact / severity_n, 4) if severity_n else None
            ),
            severity_within_one=(
                round(severity_within_one / severity_n, 4) if severity_n else None
            ),
            reliability=WaiReliabilityResponse(**reliability),
            latest_scored_week=latest_scored_week,
            latest_scored_model=latest_scored_model,
            latest_pending_week=latest_pending_week,
            weeks=weeks,
            regions=scored_regions,
            note=(
                "Scored only against complete, VALID observed indicator weeks. "
                "Pending targets are excluded from MAE/MAPE and the reliability tier."
            ),
        )

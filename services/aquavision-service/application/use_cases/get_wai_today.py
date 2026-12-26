from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Dict, Iterable, List, Optional

from application.dtos import (
    WaiCheck,
    WaiComponentStatus,
    WaiCrossCheck,
    WaiCrossCheckSummary,
    WaiProvenance,
    WaiRawRegionCheck,
    WaiRegionToday,
    WaiTodayResponse,
)
from domain.water_classifier import DEFAULT_THRESHOLDS, classify_severity
from infrastructure.db.repositories.wai_validation_repo import WaiValidationRepository
from ml.models.wai_source_check import TOLERANCE, RawWaiSource, load_raw_source

COMPONENTS = (
    ("rainfall_mm_30day", "Rainfall (30d)", 0.25, None),
    ("et_mm_8day", "ET (8d)", 0.15, None),
    ("surface_water_area_km2", "Surface water area", 0.15, None),
    ("sm_rootzone", "Root-zone soil moisture", 0.15, None),
    ("sm_surface", "Surface soil moisture", 0.10, None),
    ("ndvi", "NDVI", 0.20, "not stored in the weekly indicator row"),
)

RAW_CHECK_SOURCE = "region_features.csv re-derived with the documented 6-feature composite"


# The pipeline fetches weekly; one spare day covers the next-day retry.
FETCH_STALE_AFTER_DAYS = 8


def fetch_is_stale(last_fetch_at: Optional[datetime], quality_status, now: datetime) -> bool:
    """Stale when the pipeline said so, or when no fetch has succeeded lately.

    The second part matters when the scheduler is off: nothing is left running
    to mark the row, so an old VALID must not keep looking fresh.
    """
    if quality_status == "STALE" or last_fetch_at is None:
        return True
    return (now - last_fetch_at).total_seconds() > FETCH_STALE_AFTER_DAYS * 86400


def _f(value) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _components(row) -> List[WaiComponentStatus]:
    out: List[WaiComponentStatus] = []
    for key, label, weight, note in COMPONENTS:
        value = _f(row[key]) if key != "ndvi" else None
        out.append(
            WaiComponentStatus(
                key=key,
                label=label,
                weight=weight,
                present=value is not None,
                value=value,
                note=note,
            )
        )
    return out


def _regions(rows: Iterable[dict], thresholds: dict[str, float]) -> List[WaiRegionToday]:
    out: List[WaiRegionToday] = []
    for row in rows:
        score = _f(row["wai_score"])
        severity = row["severity"]
        out.append(
            WaiRegionToday(
                region_id=int(row["region_id"]),
                region_name=row["region_name"],
                wai_score=score,
                severity=severity,
                quality_status=row["quality_status"],
                is_complete_period=row["is_complete_period"],
                components=_components(row),
                severity_consistent=(
                    score is not None
                    and severity is not None
                    and classify_severity(score, thresholds) == severity
                ),
                score_in_range=score is not None and 0.0 <= score <= 100.0,
            )
        )
    return out


def _cross_check(rows: List[dict], week: date, source: RawWaiSource) -> WaiCrossCheck:
    checks: List[WaiRawRegionCheck] = []
    deltas: List[float] = []
    compared = 0
    matched = 0

    for row in rows:
        db_wai = _f(row["wai_score"])
        raw_wai = source.lookup.get((int(row["region_id"]), week)) if source.available else None
        delta = round(db_wai - raw_wai, 2) if db_wai is not None and raw_wai is not None else None
        reason = None
        if db_wai is None:
            reason = "stored WAI is null"
        elif not source.available:
            reason = source.reason or "raw source unavailable"
        elif raw_wai is None:
            reason = f"raw source has no row for {week.isoformat()}"

        is_match: Optional[bool] = None
        if delta is not None:
            deltas.append(delta)
            compared += 1
            is_match = abs(delta) <= TOLERANCE
            if is_match:
                matched += 1

        checks.append(
            WaiRawRegionCheck(
                region_id=int(row["region_id"]),
                region_name=row["region_name"],
                db_wai=db_wai,
                raw_wai=_f(raw_wai),
                delta=delta,
                matched=is_match,
                reason=reason,
            )
        )

    if not source.available:
        status = "NO_SOURCE"
        note = f"Raw source unavailable: {source.reason or 'not found'}"
    elif compared == 0:
        latest = source.latest_month.isoformat() if source.latest_month else "unknown"
        status = "NOT_COMPARABLE"
        note = (
            f"The raw source has no rows for {week.isoformat()} "
            f"(latest raw month {latest}), so this week cannot be independently re-derived."
        )
    elif matched == compared:
        status = "VERIFIED"
        note = (
            f"Stored WAI matches the documented 6-feature composite re-derived from "
            f"{source.path} for all {compared} compared regions (tolerance {TOLERANCE:g})."
        )
    else:
        status = "MISMATCH"
        note = (
            f"Stored WAI differs from the raw-source re-derivation for "
            f"{compared - matched} of {compared} compared regions. The database and the "
            "raw CSV are likely from different source versions."
        )
    if source.available and compared < len(rows):
        note += f" {len(rows) - compared} region(s) had no comparable raw row."

    return WaiCrossCheck(
        status=status,
        source=RAW_CHECK_SOURCE,
        source_version=None,
        source_latest_month=source.latest_month,
        tolerance=TOLERANCE,
        compared=compared,
        matched=matched,
        max_abs_delta=round(max(abs(d) for d in deltas), 2) if deltas else None,
        mean_delta=round(sum(deltas) / len(deltas), 2) if deltas else None,
        regions=checks,
        note=note,
    )


class GetWaiTodayUseCase:
    def __init__(self, repo: WaiValidationRepository):
        self._repo = repo

    def execute(self) -> Optional[WaiTodayResponse]:
        week = self._repo.latest_week()
        if week is None:
            return None

        weeks = self._repo.list_weeks(limit=12)
        rows = self._repo.list_rows_for_weeks(weeks)
        by_week: Dict[date, List[dict]] = defaultdict(list)
        for row in rows:
            by_week[row["week_start_date"]].append(row)

        source = load_raw_source()
        thresholds = {**DEFAULT_THRESHOLDS, **self._repo.get_wai_thresholds()}
        latest_rows = by_week.get(week, [])
        regions = _regions(latest_rows, thresholds)
        cross = _cross_check(latest_rows, week, source)

        recent: List[WaiCrossCheckSummary] = []
        for w in weeks:
            check = _cross_check(by_week.get(w, []), w, source)
            recent.append(
                WaiCrossCheckSummary(
                    week_start_date=w,
                    status=check.status,
                    compared=check.compared,
                    matched=check.matched,
                    max_abs_delta=check.max_abs_delta,
                )
            )
        last_verified = next((r.week_start_date for r in recent if r.status == "VERIFIED"), None)
        last_verified_check = next((r for r in recent if r.week_start_date == last_verified), None)

        scores = [r.wai_score for r in regions if r.wai_score is not None]
        national_avg = round(sum(scores) / len(scores), 2) if scores else None
        national_severity = (
            classify_severity(national_avg, thresholds) if national_avg is not None else None
        )
        score_range_ok = all(r.score_in_range for r in regions) and bool(regions)
        severity_ok = all(r.severity_consistent for r in regions) and bool(regions)
        complete_count = sum(
            1 for r in latest_rows if r["quality_status"] == "VALID" and r["is_complete_period"] is True
        )
        complete = complete_count == len(latest_rows) and bool(latest_rows)

        first = latest_rows[0] if latest_rows else {}
        source_observed = first.get("source_observed_at")
        recorded_snapshot_sha = first.get("source_snapshot_sha256")
        if source.sha256 and recorded_snapshot_sha:
            snapshot_matches = source.sha256 == recorded_snapshot_sha
        else:
            snapshot_matches = None
        if snapshot_matches is True:
            snapshot_status = "pass"
            snapshot_detail = (
                f"API CSV SHA256 {source.sha256[:12]}… matches the snapshot recorded "
                "when the indicators were synced."
            )
        elif snapshot_matches is False:
            snapshot_status = "fail"
            snapshot_detail = (
                f"API CSV SHA256 {source.sha256[:12]}… differs from sync snapshot "
                f"{recorded_snapshot_sha[:12]}…; rebuild the API with the pipeline's "
                "source snapshot."
            )
        else:
            snapshot_status = "warn"
            snapshot_detail = (
                "No snapshot hash was recorded on the latest indicator row; "
                "re-run sync_indicators to enable drift detection."
            )
        now = datetime.now(timezone.utc)
        source_future = bool(source_observed and source_observed.date() > now.date())
        freshness = (now.date() - week).days if week <= now.date() else None
        last_fetch_at = first.get("source_snapshot_mtime")
        is_stale = fetch_is_stale(last_fetch_at, first.get("quality_status"), now)
        fetched_text = (
            f"Last successful satellite fetch: {last_fetch_at.date().isoformat()}."
            if last_fetch_at
            else "No successful satellite fetch is recorded."
        )

        missing: List[str] = []
        for key, label, _weight, note in COMPONENTS:
            if key == "ndvi":
                missing.append(f"{label} (not stored)")
            elif all(_f(row[key]) is None for row in latest_rows):
                missing.append(label)

        checks = [
            WaiCheck(
                key="score_range",
                label="Scores within 0–100",
                status="pass" if score_range_ok else "fail",
                detail=(
                    f"All {len(regions)} published scores are in range."
                    if score_range_ok
                    else "One or more published scores fall outside 0–100."
                ),
            ),
            WaiCheck(
                key="severity_consistency",
                label="Severity matches WAI bands",
                status="pass" if severity_ok else "fail",
                detail=(
                    "Every severity label matches the documented WAI thresholds."
                    if severity_ok
                    else "At least one severity label disagrees with its WAI score."
                ),
            ),
            WaiCheck(
                key="completeness",
                label="Complete forecast period",
                status="pass" if complete else "warn",
                detail=(
                    "Rainfall and ET are finalized for every region."
                    if complete
                    else f"{complete_count}/{len(latest_rows)} regions are complete VALID periods; "
                    + (
                        f"missing {', '.join(missing)}." if missing else "some regions are provisional."
                    )
                ),
            ),
            WaiCheck(
                key="raw_rederivation",
                label="Raw-source re-derivation",
                status=(
                    "pass"
                    if cross.status == "VERIFIED"
                    else "fail"
                    if cross.status == "MISMATCH"
                    else "warn"
                ),
                detail=cross.note,
            ),
            WaiCheck(
                key="source_snapshot",
                label="Source snapshot matches",
                status=snapshot_status,
                detail=snapshot_detail,
            ),
            WaiCheck(
                key="source_timestamp",
                label="Source timestamp is plausible",
                status="warn" if source_future else "pass",
                detail=(
                    f"source_observed_at is {source_observed.date().isoformat()}, after today — "
                    "a month-end placeholder rather than an observation date."
                    if source_future
                    else "source_observed_at is on or before today."
                ),
            ),
            WaiCheck(
                key="freshness",
                label="Satellite data is fresh",
                status="warn" if is_stale else "pass",
                detail=("STALE. " if is_stale else "") + fetched_text,
            ),
        ]

        if (
            cross.status == "MISMATCH"
            or snapshot_matches is False
            or not score_range_ok
            or not severity_ok
        ):
            verdict = "MISMATCH"
            verdict_label = "Cross-check failed"
            if snapshot_matches is False:
                verdict_detail = (
                    "The API's raw CSV hash differs from the snapshot recorded when the "
                    "indicators were synced, so the cross-check is not trustworthy."
                )
            elif cross.status == "MISMATCH":
                verdict_detail = cross.note
            else:
                verdict_detail = "One or more hard consistency checks failed; inspect the check list."
        elif cross.status == "NO_SOURCE":
            verdict = "UNVERIFIABLE"
            verdict_label = "Unverifiable"
            verdict_detail = cross.note
        elif cross.status == "VERIFIED" and complete and not is_stale:
            verdict = "VERIFIED"
            verdict_label = "Verified"
            verdict_detail = (
                "The published score and every severity label pass the checks, and the "
                "raw-source re-derivation matches for all compared regions."
            )
        else:
            verdict = "PROVISIONAL"
            verdict_label = "Provisional"
            reasons = []
            if not complete:
                reasons.append("rainfall/ET are not finalized")
            if is_stale:
                reasons.append("the satellite data is stale")
            if cross.status == "NOT_COMPARABLE":
                reasons.append("the raw source does not cover this week")
            elif cross.status == "MISMATCH":
                reasons.append("the raw-source re-derivation disagrees")
            verdict_detail = "Published WAI is provisional: " + "; ".join(reasons) + "."
            if last_verified:
                extra = (
                    f" Last verified week: {last_verified.isoformat()}"
                    + (
                        f" (max Δ {last_verified_check.max_abs_delta:g})."
                        if last_verified_check and last_verified_check.max_abs_delta is not None
                        else "."
                    )
                )
                verdict_detail += extra

        provenance = WaiProvenance(
            table="aquavision.water_indicators_weekly",
            week_start_date=week,
            source_observed_at=source_observed,
            last_validated_at=first.get("last_validated_at"),
            data_source_version=first.get("data_source_version"),
            wai_model_version=first.get("wai_model_version"),
            data_provider=first.get("data_provider"),
            quality_status=first.get("quality_status"),
            is_complete_period=first.get("is_complete_period"),
            missing_components=missing,
            freshness_days=freshness,
            last_fetch_at=last_fetch_at,
            is_stale=is_stale,
            source_observed_in_future=source_future,
            source_snapshot_sha256=source.sha256,
            source_snapshot_mtime=source.mtime,
            recorded_snapshot_sha256=recorded_snapshot_sha,
            source_snapshot_matches=snapshot_matches,
        )

        return WaiTodayResponse(
            as_of=now,
            week_start_date=week,
            national_avg_wai=national_avg,
            national_severity=national_severity,
            regions_monitored=len(regions),
            regions=regions,
            provenance=provenance,
            checks=checks,
            cross_check=cross,
            recent_checks=recent,
            last_verified_week=last_verified,
            latest_complete_week=self._repo.latest_complete_week(),
            verdict=verdict,
            verdict_label=verdict_label,
            verdict_detail=verdict_detail,
        )

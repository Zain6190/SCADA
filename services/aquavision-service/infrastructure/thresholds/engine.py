# infrastructure/thresholds/engine.py
# Threshold evaluation engine: reads observations, evaluates rules, generates alerts.
#
# Supported threshold types:
#   1. ABSOLUTE - value exceeds fixed threshold (level > 1552 ft)
#   2. RATE_OF_CHANGE - value changes too fast (rise > 1 ft in 6h)
#   3. RELATIONSHIP - combined condition (high inflow + low outflow + rising level)
#   4. DATA_STALENESS - no observation within expected window
#   5. FORECAST - model prediction exceeds threshold
#
# Phase 2C: Added auto-clear, escalation timers, cooldown dedup,
#           FALSE_OR_INVALID_DATA wiring, notification dispatcher.

import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from sqlalchemy import select, and_, desc, func, or_, text
from sqlalchemy.orm import Session

from infrastructure.alerts.workflow import INFO_SEVERITIES
from infrastructure.db.engine import SessionLocal
from infrastructure.db.models import (
    WaterAsset, WaterAssetThreshold, WaterObservation,
    WaterOperationalAlert, WaterAlertAuditLog, WaterFFDObservation,
    WaterAlertEpisode,
)

logger = logging.getLogger("aquavision.thresholds")

# ─── Severity Levels ────────────────────────────────────────────────────────
SEVERITY_NORMAL = "NORMAL"
SEVERITY_WATCH = "WATCH"
SEVERITY_ADVISORY = "ADVISORY"
SEVERITY_WARNING = "WARNING"
SEVERITY_CRITICAL = "CRITICAL"

SEVERITY_ORDER = {
    SEVERITY_NORMAL: 0,
    SEVERITY_WATCH: 1,
    SEVERITY_ADVISORY: 2,
    SEVERITY_WARNING: 3,
    SEVERITY_CRITICAL: 4,
}

# ─── Alert Statuses ─────────────────────────────────────────────────────────
STATUS_NEW = "NEW"
STATUS_ACKNOWLEDGED = "ACKNOWLEDGED"
STATUS_INVESTIGATING = "INVESTIGATING"
STATUS_ESCALATED = "ESCALATED"
STATUS_ACTION_REQUIRED = "ACTION_REQUIRED"
STATUS_WAITING_VERIFICATION = "WAITING_FOR_VERIFICATION"
STATUS_RESOLVED = "RESOLVED"
STATUS_FALSE_INVALID = "FALSE_OR_INVALID_DATA"

# ─── Phase 2C: Escalation & Cooldown Config ────────────────────────────────
ESCALATION_HOURS = 6  # Auto-escalate if unacknowledged after 6 hours
COOLDOWN_HOURS = {
    SEVERITY_WATCH: 6,
    SEVERITY_ADVISORY: 2,
    SEVERITY_WARNING: 0.5,  # 30 minutes
    SEVERITY_CRITICAL: 0.17,  # 10 minutes
}

# ML high-flow outlook gate: alert when the share of the 7-day forecast
# band above the high-flow model's 75th-percentile threshold reaches this.
ML_HIGH_FLOW_PROBABILITY = 0.6


# ─── Alert Types ────────────────────────────────────────────────────────────
class AlertType:
    HIGH_INFLOW = "HIGH_INFLOW"
    RISING_LEVEL = "RISING_LEVEL"
    RAPID_RISE = "RAPID_RISE"
    LEVEL_ABOVE_WARNING = "LEVEL_ABOVE_WARNING"
    LEVEL_ABOVE_DANGER = "LEVEL_ABOVE_DANGER"
    LEVEL_ABOVE_CRITICAL = "LEVEL_ABOVE_CRITICAL"
    HIGH_INFLOW_LOW_OUTFLOW = "HIGH_INFLOW_LOW_OUTFLOW"
    FORECAST_DANGER_24H = "FORECAST_DANGER_24H"
    FORECAST_DANGER_7D = "FORECAST_DANGER_7D"
    ML_HIGH_FLOW = "ML_HIGH_FLOW"
    DATA_STALE = "DATA_STALE"
    HIGH_DISCHARGE = "HIGH_DISCHARGE"
    FFD_FLOOD_HIGH = "FFD_FLOOD_HIGH"
    FFD_FLOOD_MEDIUM = "FFD_FLOOD_MEDIUM"
    FFD_FLOOD_LOW = "FFD_FLOOD_LOW"
    OT_INTERLOCK = "OT_INTERLOCK"
    OT_SCENARIO = "OT_SCENARIO"


NON_OFFICIAL_AUTHORITIES = ("SOFT_OT", "USGS", "USGS/NWIS", "BATADAL", "KAGGLE")


def official_observation_clause():
    """IRSA and FFD rows only. Soft OT replay never becomes the latest official reading."""
    return and_(
        or_(
            WaterObservation.source_authority.is_(None),
            WaterObservation.source_authority.notin_(NON_OFFICIAL_AUTHORITIES),
        ),
        or_(
            WaterObservation.data_origin.is_(None),
            WaterObservation.data_origin == "REAL",
        ),
    )


def official_observation_sql() -> str:
    """SQL predicate matching official_observation_clause() for raw text queries.

    Columns are unqualified, so the query must not join another table that
    also has source_authority or data_origin.
    """
    authorities = ", ".join(f"'{name}'" for name in NON_OFFICIAL_AUTHORITIES)
    return (
        f"(source_authority IS NULL OR source_authority NOT IN ({authorities})) "
        "AND (data_origin IS NULL OR data_origin = 'REAL')"
    )


# Clear condition maps: which alert types auto-clear when condition normalizes.
# Maps alert_type -> (field_to_check, threshold_field, direction)
# "below" means clear when value < threshold
CLEAR_CONDITIONS = {
    AlertType.LEVEL_ABOVE_WARNING: ("water_level_ft", "warning_level_ft", "below"),
    AlertType.LEVEL_ABOVE_DANGER: ("water_level_ft", "danger_level_ft", "below"),
    AlertType.LEVEL_ABOVE_CRITICAL: ("water_level_ft", "critical_level_ft", "below"),
    AlertType.HIGH_INFLOW: ("inflow_cusecs", "warning_inflow", "below"),
    AlertType.HIGH_DISCHARGE: ("discharge_cusecs", "warning_discharge", "below"),
}


def _higher_severity(a: str, b: str) -> str:
    """Return the higher of two severity levels."""
    if SEVERITY_ORDER.get(a, 0) >= SEVERITY_ORDER.get(b, 0):
        return a
    return b


def _get_threshold(db: Session, asset_id: int) -> Optional[WaterAssetThreshold]:
    """Load threshold rules for an asset."""
    return db.execute(
        select(WaterAssetThreshold).where(
            WaterAssetThreshold.asset_id == asset_id,
            WaterAssetThreshold.is_active == True,
        )
    ).scalar_one_or_none()


def _get_latest_observation(db: Session, asset_id: int) -> Optional[WaterObservation]:
    """Latest IRSA/FFD observation. Soft OT rows are ignored here."""
    return db.execute(
        select(WaterObservation)
        .where(WaterObservation.asset_id == asset_id, official_observation_clause())
        .order_by(desc(WaterObservation.observed_at))
        .limit(1)
    ).scalar_one_or_none()


def _get_previous_observation(db: Session, asset_id: int, before: datetime) -> Optional[WaterObservation]:
    """Get the observation immediately before a given time."""
    return db.execute(
        select(WaterObservation)
        .where(
            WaterObservation.asset_id == asset_id,
            WaterObservation.observed_at < before,
            official_observation_clause(),
        )
        .order_by(desc(WaterObservation.observed_at))
        .limit(1)
    ).scalar_one_or_none()


def _get_observation_n_hours_ago(db: Session, asset_id: int, current_time: datetime, hours: int) -> Optional[WaterObservation]:
    """Get the closest observation N hours before current_time."""
    from datetime import timezone
    # Make current_time offset-naive for comparison if needed
    if current_time.tzinfo is not None:
        current_time = current_time.replace(tzinfo=None)
    target = current_time - timedelta(hours=hours)
    return db.execute(
        select(WaterObservation)
        .where(
            WaterObservation.asset_id == asset_id,
            WaterObservation.observed_at <= target,
            official_observation_clause(),
        )
        .order_by(desc(WaterObservation.observed_at))
        .limit(1)
    ).scalar_one_or_none()


def _open_alert_exists(db: Session, asset_id: int, alert_type: str) -> bool:
    """Check if there's already an open (non-resolved) alert of this type for this asset."""
    result = db.execute(
        select(func.count(WaterOperationalAlert.id)).where(
            WaterOperationalAlert.asset_id == asset_id,
            WaterOperationalAlert.alert_type == alert_type,
            WaterOperationalAlert.status.notin_(
                [STATUS_RESOLVED, STATUS_FALSE_INVALID, "AUTO_RESOLVED"]
            ),
        )
    ).scalar()
    return result > 0


def _flood_classification(asset_id: int):
    """Flood model output for an asset's recent official history, or Nones."""
    flood_prob = None
    flood_sev = None
    flood_conf = None
    flood_rec = None
    try:
        from ml.models.flood_classifier import FloodClassifier, classifier_model_path
        from pathlib import Path
        from infrastructure.db.engine import engine as sa_engine
        import pandas as pd
        from decimal import Decimal
        
        model_path = classifier_model_path(asset_id, 7)
        if model_path.exists():
            clf = FloodClassifier.load(asset_id, model_path)
            
            with sa_engine.connect() as conn:
                from sqlalchemy import text
                rows = conn.execute(
                    text("""
                        SELECT observed_at, inflow_cusecs, outflow_cusecs,
                               water_level_ft, discharge_cusecs
                        FROM aquavision.water_observations
                        WHERE asset_id = :asset_id
                        AND inflow_cusecs IS NOT NULL
                        ORDER BY observed_at DESC
                        LIMIT 60
                    """),
                    {"asset_id": asset_id},
                ).mappings().all()
            
            if rows:
                df = pd.DataFrame(list(reversed(rows)))
                for col in df.columns:
                    if df[col].dtype == object:
                        try:
                            df[col] = df[col].apply(lambda x: float(x) if isinstance(x, (Decimal, int)) else x)
                            df[col] = pd.to_numeric(df[col], errors="coerce")
                        except Exception:
                            pass
                
                pred = clf.predict(df)
                if "error" not in pred:
                    flood_prob = pred["flood_probability"]
                    flood_sev = pred["flood_severity"]
                    flood_conf = pred["confidence"]
                    flood_rec = pred["recommendation"]
                    logger.info(f"Flood classification: probability={flood_prob:.3f}, severity={flood_sev}")
    except Exception as e:
        logger.warning(f"Failed to run flood classification: {e}")
    return flood_prob, flood_sev, flood_conf, flood_rec


def _create_alert(
    db: Session,
    asset_id: int,
    alert_type: str,
    severity: str,
    message: str,
    triggered_value: float = None,
    threshold_value: float = None,
    observation_id: int = None,
    reading_level_ft: float = None,
    reading_inflow_cusecs: float = None,
    reading_outflow_cusecs: float = None,
    reading_discharge_cusecs: float = None,
    rate_of_change_ft_6h: float = None,
    alert_source: str = "RULE",
    rule_version: str = None,
    model_version: str = None,
    classify_flood: bool = True,
) -> WaterOperationalAlert:
    """Create a new operational alert and log it.

    classify_flood=False skips the flood model. Soft OT alerts use it: the
    model scores official observation history, which a simulated interlock
    does not change, and loading it added seconds to every OT tick.
    """
    
    # Calculate downstream impact if inflow data available
    impact_summary = None
    impact_population = None
    impact_bridges = None
    impact_hospitals = None
    impact_furthest = None
    impact_arrival_hours = None
    
    flow_cusecs = reading_inflow_cusecs or reading_discharge_cusecs
    if flow_cusecs:
        try:
            flow_cusecs = float(flow_cusecs)
        except (TypeError, ValueError):
            flow_cusecs = None
    if flow_cusecs and flow_cusecs > 100000:
        try:
            from infrastructure.impact.downstream_engine import DownstreamImpactEngine
            from infrastructure.db.engine import engine as sa_engine
            from datetime import datetime as dt
            
            impact_engine = DownstreamImpactEngine(sa_engine)
            result = impact_engine.calculate(
                source_asset_id=asset_id,
                release_flow_cusecs=flow_cusecs,
                release_time=dt.now(timezone.utc),
            )
            if result.segments:
                impact_summary = f"{result.total_population_exposed:,} people, {result.total_bridges} bridges, {result.total_hospitals} hospitals"
                impact_population = result.total_population_exposed
                impact_bridges = result.total_bridges
                impact_hospitals = result.total_hospitals
                impact_furthest = result.furthest_asset
                impact_arrival_hours = result.total_travel_hours
                logger.info(f"Downstream impact calculated: {impact_summary}")
        except Exception as e:
            logger.warning(f"Failed to calculate downstream impact: {e}")

    # Run flood classification if model available
    flood_prob = flood_sev = flood_conf = flood_rec = None
    if classify_flood:
        flood_prob, flood_sev, flood_conf, flood_rec = _flood_classification(asset_id)

    alert = WaterOperationalAlert(
        asset_id=asset_id,
        alert_type=alert_type,
        severity=severity,
        observation_id=observation_id,
        triggered_value=triggered_value,
        threshold_value=threshold_value,
        message=message,
        reading_level_ft=reading_level_ft,
        reading_inflow_cusecs=reading_inflow_cusecs,
        reading_outflow_cusecs=reading_outflow_cusecs,
        reading_discharge_cusecs=reading_discharge_cusecs,
        rate_of_change_ft_6h=rate_of_change_ft_6h,
        status=STATUS_NEW,
        alert_source=alert_source,
        alert_domain="OPERATIONAL",
        rule_version=rule_version or "threshold_v1.0",
        model_version=model_version,
        downstream_impact_summary=impact_summary,
        downstream_population_exposed=impact_population,
        downstream_bridges_at_risk=impact_bridges,
        downstream_hospitals_at_risk=impact_hospitals,
        downstream_furthest_asset=impact_furthest,
        downstream_furthest_arrival_hours=impact_arrival_hours,
        flood_probability=flood_prob,
        flood_severity=flood_sev,
        flood_confidence=flood_conf,
        flood_recommendation=flood_rec,
    )
    # ACK SLA: CRITICAL 15 min, WARNING 4 h (see infrastructure/alerts/workflow.py)
    from infrastructure.alerts.workflow import sla_due_at as _sla_due_at
    alert.sla_due_at = _sla_due_at(severity, datetime.now(timezone.utc))
    db.add(alert)
    db.flush()

    # Audit log
    audit = WaterAlertAuditLog(
        alert_id=alert.id,
        action="CREATED",
        performed_by="SYSTEM",
        actor_role="SYSTEM",
        old_status=None,
        new_status=STATUS_NEW,
        notes=f"Alert generated by threshold engine: {message}",
        payload={"alert_source": alert_source, "sla_due_at": alert.sla_due_at.isoformat() if alert.sla_due_at else None},
    )
    db.add(audit)
    db.flush()

    logger.info(f"Alert created: {severity} | {alert_type} | Asset {asset_id} | {message}")
    return alert


# ─── Alert Episode Grouping ─────────────────────────────────────────────────

# Which alert types belong to the same flood episode
EPISODE_GROUPING = {
    "flood_rising": {AlertType.LEVEL_ABOVE_WARNING, AlertType.LEVEL_ABOVE_DANGER, AlertType.LEVEL_ABOVE_CRITICAL,
                     AlertType.HIGH_INFLOW, AlertType.RAPID_RISE, AlertType.RISING_LEVEL,
                     AlertType.FFD_FLOOD_HIGH, AlertType.FFD_FLOOD_MEDIUM},
    "discharge": {AlertType.HIGH_DISCHARGE, AlertType.FFD_FLOOD_HIGH, AlertType.FFD_FLOOD_MEDIUM},
    "relationship": {AlertType.HIGH_INFLOW_LOW_OUTFLOW},
}


def _get_episode_group(alert_type: str) -> Optional[str]:
    """Return the episode group name for an alert type, or None if standalone."""
    for group_name, types in EPISODE_GROUPING.items():
        if alert_type in types:
            return group_name
    return None


def _get_or_create_episode(
    db: Session,
    asset_id: int,
    alert_type: str,
    severity: str,
    message: str,
    impact_population: int = None,
    impact_furthest: str = None,
    impact_arrival_hours: float = None,
) -> WaterAlertEpisode:
    """Get existing open episode for this asset+group, or create a new one.
    
    Episode key format: {asset_id}_{group}_{date}
    This ensures one active episode per asset per flood event.
    """
    group = _get_episode_group(alert_type)
    if not group:
        return None  # Standalone alert, no episode

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    episode_key = f"asset{asset_id}_{group}_{today}"

    # Check for existing open episode
    existing = db.execute(
        select(WaterAlertEpisode).where(
            WaterAlertEpisode.episode_key == episode_key,
            WaterAlertEpisode.status == "OPEN",
        )
    ).scalar_one_or_none()

    if existing:
        # Update severity if new alert is higher
        if _higher_severity(severity, existing.severity) != existing.severity:
            existing.severity = _higher_severity(severity, existing.severity)
            db.flush()
        return existing

    # Create new episode
    asset = db.get(WaterAsset, asset_id)
    asset_name = asset.canonical_name if asset else f"Asset {asset_id}"
    title = f"{group.replace('_', ' ').title()} — {asset_name} ({today})"

    episode = WaterAlertEpisode(
        episode_key=episode_key,
        title=title,
        severity=severity,
        status="OPEN",
        triggered_by_asset_id=asset_id,
        notes=f"Auto-created for {alert_type} on {asset_name}",
    )
    db.add(episode)
    db.flush()

    logger.info(f"Episode created: {episode_key} | {title}")
    return episode


def _link_alert_to_episode(
    db: Session,
    alert: WaterOperationalAlert,
    episode: WaterAlertEpisode,
):
    """Link an alert to an episode and update episode metadata."""
    if not episode or not alert:
        return

    alert.episode_id = episode.id

    # Update episode with worst impact data from all linked alerts
    if alert.downstream_population_exposed:
        # Check if this is the worst impact so far
        linked = db.execute(
            select(WaterOperationalAlert).where(
                WaterOperationalAlert.episode_id == episode.id,
                WaterOperationalAlert.downstream_population_exposed.isnot(None),
            )
        ).scalars().all()
        
        worst_pop = max([a.downstream_population_exposed or 0 for a in linked] + [0])
        worst_furthest = None
        worst_hours = None
        for a in linked:
            if (a.downstream_population_exposed or 0) == worst_pop:
                worst_furthest = a.downstream_furthest_asset
                worst_hours = a.downstream_furthest_arrival_hours
        
        episode.notes = (
            f"Total population at risk: {worst_pop:,} | "
            f"Furthest: {worst_furthest or 'N/A'} | "
            f"Arrival: {worst_hours or 'N/A'}h"
        )

    db.flush()


def close_resolved_episodes(db: Session) -> int:
    """Resolve OPEN episodes whose member alerts are all terminal.

    Episodes close when every linked alert reached RESOLVED or
    FALSE_OR_INVALID_DATA (UC-8: the umbrella resolves only after its
    members do). Episodes with no linked alerts are left untouched.
    Returns the number of episodes closed.
    """
    open_episodes = db.execute(
        select(WaterAlertEpisode).where(WaterAlertEpisode.status == "OPEN")
    ).scalars().all()

    closed = 0
    for episode in open_episodes:
        members = db.execute(
            select(WaterOperationalAlert).where(
                WaterOperationalAlert.episode_id == episode.id
            )
        ).scalars().all()
        if not members:
            continue
        if any(m.status not in (STATUS_RESOLVED, STATUS_FALSE_INVALID) for m in members):
            continue
        episode.status = "RESOLVED"
        episode.resolved_at = datetime.now(timezone.utc)
        closed += 1
        logger.info(f"Episode closed: {episode.episode_key} (all member alerts resolved)")

    if closed:
        db.commit()
    return closed


# ─── Phase 2C: Auto-Clear ──────────────────────────────────────────────────

def _clear_check(
    db: Session, asset_id: int, alert_type: str, obs: WaterObservation, threshold: WaterAssetThreshold
) -> Tuple[str, Optional[float], Optional[float]]:
    """(label, current value, limit): an open alert clears once the value is below the limit."""
    if alert_type == AlertType.DATA_STALE:
        age = _hours_between(datetime.now(timezone.utc), obs.observed_at)
        return "hours_since_reading", round(age, 1), threshold.stale_hours_warning

    if alert_type in (AlertType.RAPID_RISE, AlertType.RISING_LEVEL):
        limits = [x for x in (threshold.level_rise_watch_6h, threshold.level_rise_warning_6h,
                              threshold.level_rise_critical_6h) if x]
        rise = _level_rise(db, asset_id, obs)
        return ("level_rise_ft_per_6h", round(rise[0], 3) if rise else None,
                min(limits) if limits else None)

    if alert_type in CLEAR_CONDITIONS:
        obs_field, thresh_field, _ = CLEAR_CONDITIONS[alert_type]
        return obs_field, getattr(obs, obs_field, None), getattr(threshold, thresh_field, None)

    return "", None, None


def _auto_clear_resolved_alerts(db: Session, asset_id: int, obs: WaterObservation, threshold: WaterAssetThreshold) -> List[str]:
    """Check open alerts and auto-resolve those whose condition has normalized.
    
    Returns list of alert_types that were auto-cleared.
    """
    cleared = []
    open_alerts = db.execute(
        select(WaterOperationalAlert).where(
            WaterOperationalAlert.asset_id == asset_id,
            WaterOperationalAlert.status.notin_(
                [STATUS_RESOLVED, STATUS_FALSE_INVALID, "AUTO_RESOLVED"]
            ),
        )
    ).scalars().all()

    for alert in open_alerts:
        label, obs_val, thresh_val = _clear_check(db, asset_id, alert.alert_type, obs, threshold)
        if obs_val is None or thresh_val is None:
            continue

        if float(obs_val) < float(thresh_val):
            old_status = alert.status
            alert.status = STATUS_RESOLVED
            alert.resolved_at = datetime.utcnow()

            audit = WaterAlertAuditLog(
                alert_id=alert.id,
                action="AUTO_CLEARED",
                performed_by="SYSTEM",
                old_status=old_status,
                new_status=STATUS_RESOLVED,
                notes=f"Condition normalized: {label}={obs_val} is now below threshold {thresh_val}",
            )
            db.add(audit)
            cleared.append(alert.alert_type)
            logger.info(f"Auto-cleared: {alert.alert_type} on asset {asset_id}")

    return cleared


# ─── Phase 2C: Escalation Timers ───────────────────────────────────────────

def _check_escalation(db: Session) -> List[WaterOperationalAlert]:
    """Auto-escalate alerts that have been NEW for longer than ESCALATION_HOURS.

    Informational alerts (WATCH/ADVISORY) are left alone: scan_slas closes them
    after 24 h, and only while they are still NEW.
    Commits its own changes, because evaluate_asset has already committed by
    the time this runs. Returns list of escalated alerts.
    """
    cutoff = datetime.utcnow() - timedelta(hours=ESCALATION_HOURS)
    escalated = []

    stale_alerts = db.execute(
        select(WaterOperationalAlert).where(
            WaterOperationalAlert.status == STATUS_NEW,
            WaterOperationalAlert.created_at < cutoff,
            func.upper(WaterOperationalAlert.severity).notin_(INFO_SEVERITIES),
        )
    ).scalars().all()

    for alert in stale_alerts:
        old_status = alert.status
        alert.status = STATUS_ESCALATED
        alert.escalated_at = datetime.utcnow()

        audit = WaterAlertAuditLog(
            alert_id=alert.id,
            action="ESCALATED",
            performed_by="SYSTEM",
            old_status=old_status,
            new_status=STATUS_ESCALATED,
            notes=f"Auto-escalated after {ESCALATION_HOURS}h without acknowledgment",
        )
        db.add(audit)
        escalated.append(alert)
        logger.info(f"Auto-escalated alert {alert.id}: {alert.alert_type} on asset {alert.asset_id}")

    if escalated:
        db.commit()
    return escalated


# ─── Phase 2C: Cooldown Dedup ──────────────────────────────────────────────

def _cooldown_allows(db: Session, asset_id: int, alert_type: str, severity: str) -> bool:
    """Check if cooldown period has elapsed since last alert of same type+severity.
    
    Returns True if we should create a new alert (cooldown expired or no prior alert).
    """
    cooldown_hours = COOLDOWN_HOURS.get(severity, 0)
    if cooldown_hours <= 0:
        return True

    cutoff = datetime.utcnow() - timedelta(hours=cooldown_hours)
    recent = db.execute(
        select(func.count(WaterOperationalAlert.id)).where(
            WaterOperationalAlert.asset_id == asset_id,
            WaterOperationalAlert.alert_type == alert_type,
            WaterOperationalAlert.created_at >= cutoff,
        )
    ).scalar()

    return recent == 0


# ─── Phase 2C: FALSE_OR_INVALID_DATA ───────────────────────────────────────

def _wire_false_invalid_data(db: Session, asset_id: int) -> List[str]:
    """Check for quarantined observations and mark corresponding alerts as FALSE_OR_INVALID_DATA.
    
    Returns list of alert_types that were marked false/invalid.
    """
    from infrastructure.db.models import WaterObservationQuarantine
    marked = []

    # Get open alerts for this asset
    open_alerts = db.execute(
        select(WaterOperationalAlert).where(
            WaterOperationalAlert.asset_id == asset_id,
            WaterOperationalAlert.status.notin_([STATUS_RESOLVED, STATUS_FALSE_INVALID]),
        )
    ).scalars().all()

    for alert in open_alerts:
        if not alert.observation_id:
            continue

        # Check if this observation was quarantined
        quarantine = db.execute(
            select(WaterObservationQuarantine).where(
                WaterObservationQuarantine.observation_id == alert.observation_id,
            )
        ).scalar_one_or_none()

        if quarantine:
            old_status = alert.status
            alert.status = STATUS_FALSE_INVALID

            audit = WaterAlertAuditLog(
                alert_id=alert.id,
                action="FALSE_OR_INVALID_DATA",
                performed_by="SYSTEM",
                old_status=old_status,
                new_status=STATUS_FALSE_INVALID,
                notes=f"Observation {alert.observation_id} quarantined: {quarantine.reason}",
            )
            db.add(audit)
            marked.append(alert.alert_type)
            logger.info(f"Marked FALSE_OR_INVALID_DATA: alert {alert.id} (obs {alert.observation_id} quarantined)")

    return marked


# ─── Phase 2C: Notification Dispatcher ──────────────────────────────────────

def _dispatch_notifications(db: Session, alerts: List[WaterOperationalAlert]) -> None:
    """Dispatch notifications for critical/warning alerts.
    
    Uses the NotificationDispatcher to send via configured channels (Email, Slack).
    Includes database-backed deduplication to prevent duplicate sends.
    """
    from infrastructure.notifications.base import AlertNotification
    from infrastructure.notifications.dispatcher import NotificationDispatcher
    from infrastructure.notifications.email_notifier import EmailNotifier
    from infrastructure.notifications.slack_notifier import SlackNotifier
    from config.settings import settings

    # Build notifiers from settings
    notifiers = []
    if settings.SMTP_HOST and settings.SMTP_USERNAME:
        notifiers.append(EmailNotifier(
            smtp_host=settings.SMTP_HOST,
            smtp_port=settings.SMTP_PORT,
            username=settings.SMTP_USERNAME,
            password=settings.SMTP_PASSWORD,
            from_addr=settings.SMTP_FROM or settings.SMTP_USERNAME,
            use_tls=settings.SMTP_USE_TLS,
        ))
    if settings.SLACK_WEBHOOK_URL:
        notifiers.append(SlackNotifier(webhook_url=settings.SLACK_WEBHOOK_URL))

    if not notifiers:
        return  # No channels configured

    dispatcher = NotificationDispatcher(db, notifiers)

    # Parse recipients from env + role-based recipients (supervisors/admins)
    recipients = [r.strip() for r in settings.ALERT_RECIPIENTS.split(",") if r.strip()]
    try:
        from infrastructure.alerts.workflow import role_emails
        recipients = sorted(set(recipients + role_emails(db, ["water_supervisor", "admin"])))
    except Exception as e:
        logger.warning(f"Role-based recipients unavailable: {e}")
    if not recipients:
        recipients = ["ops-team@ibcp.gov.pk"]

    for alert in alerts:
        if alert.severity not in (SEVERITY_WARNING, SEVERITY_CRITICAL):
            continue

        asset = db.get(WaterAsset, alert.asset_id)
        asset_name = asset.canonical_name if asset else f"Asset {alert.asset_id}"

        notification = AlertNotification(
            alert_key=f"alert:{alert.alert_type}:{alert.asset_id}:{alert.severity}",
            alert_type=alert.alert_type,
            severity=alert.severity,
            asset_id=alert.asset_id,
            asset_name=asset_name,
            title=alert.message[:120],
            message=alert.message,
            source="AQUAVISION",
            details={
                "triggered_value": str(alert.triggered_value) if alert.triggered_value else None,
                "threshold_value": str(alert.threshold_value) if alert.threshold_value else None,
                "downstream_population": str(alert.downstream_population_exposed) if alert.downstream_population_exposed else None,
            },
        )

        result = dispatcher.dispatch(notification, recipients)
        logger.info(
            f"Notification dispatch: sent={result['sent']}, "
            f"suppressed={result['suppressed']}, failed={result['failed']} "
            f"for {alert.alert_type} on {asset_name}"
        )


# ─── Threshold Evaluation Functions ─────────────────────────────────────────

def _eval_absolute_level(
    db: Session, asset: WaterAsset, threshold: WaterAssetThreshold, obs: WaterObservation
) -> List[Tuple[str, str, str, float, float]]:
    """Check absolute level thresholds. Returns list of (alert_type, severity, message, triggered, threshold_val)."""
    alerts = []
    level = obs.water_level_ft
    if level is None:
        return alerts

    if threshold.critical_level_ft and level >= threshold.critical_level_ft:
        alerts.append((
            AlertType.LEVEL_ABOVE_CRITICAL,
            SEVERITY_CRITICAL,
            f"{asset.canonical_name}: Level {level:.2f} ft exceeds CRITICAL ({threshold.critical_level_ft:.2f} ft)",
            level, threshold.critical_level_ft,
        ))
    elif threshold.danger_level_ft and level >= threshold.danger_level_ft:
        alerts.append((
            AlertType.LEVEL_ABOVE_DANGER,
            SEVERITY_CRITICAL,
            f"{asset.canonical_name}: Level {level:.2f} ft exceeds DANGER ({threshold.danger_level_ft:.2f} ft)",
            level, threshold.danger_level_ft,
        ))
    elif threshold.warning_level_ft and level >= threshold.warning_level_ft:
        alerts.append((
            AlertType.LEVEL_ABOVE_WARNING,
            SEVERITY_WARNING,
            f"{asset.canonical_name}: Level {level:.2f} ft exceeds WARNING ({threshold.warning_level_ft:.2f} ft)",
            level, threshold.warning_level_ft,
        ))

    return alerts


def _eval_absolute_inflow(
    db: Session, asset: WaterAsset, threshold: WaterAssetThreshold, obs: WaterObservation
) -> List[Tuple[str, str, str, float, float]]:
    """Check absolute inflow thresholds."""
    alerts = []
    inflow = obs.inflow_cusecs
    if inflow is None:
        return alerts

    if threshold.danger_inflow and inflow >= threshold.danger_inflow:
        alerts.append((
            AlertType.HIGH_INFLOW,
            SEVERITY_WARNING,
            f"{asset.canonical_name}: Inflow {inflow:,.0f} cusecs exceeds DANGER ({threshold.danger_inflow:,.0f} cusecs)",
            inflow, threshold.danger_inflow,
        ))
    elif threshold.warning_inflow and inflow >= threshold.warning_inflow:
        alerts.append((
            AlertType.HIGH_INFLOW,
            SEVERITY_WATCH,
            f"{asset.canonical_name}: Inflow {inflow:,.0f} cusecs exceeds WARNING ({threshold.warning_inflow:,.0f} cusecs)",
            inflow, threshold.warning_inflow,
        ))

    return alerts


def _eval_absolute_discharge(
    db: Session, asset: WaterAsset, threshold: WaterAssetThreshold, obs: WaterObservation
) -> List[Tuple[str, str, str, float, float]]:
    """Check absolute discharge thresholds (river stations)."""
    alerts = []
    discharge = obs.discharge_cusecs
    if discharge is None:
        return alerts

    if threshold.danger_discharge and discharge >= threshold.danger_discharge:
        alerts.append((
            AlertType.HIGH_DISCHARGE,
            SEVERITY_CRITICAL,
            f"{asset.canonical_name}: Discharge {discharge:,.0f} cusecs exceeds DANGER ({threshold.danger_discharge:,.0f} cusecs)",
            discharge, threshold.danger_discharge,
        ))
    elif threshold.warning_discharge and discharge >= threshold.warning_discharge:
        alerts.append((
            AlertType.HIGH_DISCHARGE,
            SEVERITY_WARNING,
            f"{asset.canonical_name}: Discharge {discharge:,.0f} cusecs exceeds WARNING ({threshold.warning_discharge:,.0f} cusecs)",
            discharge, threshold.warning_discharge,
        ))

    return alerts


def _hours_between(later: datetime, earlier: datetime) -> float:
    """Hours between two times; a time without a zone is taken as UTC."""
    later, earlier = (t if t.tzinfo else t.replace(tzinfo=timezone.utc) for t in (later, earlier))
    return (later - earlier).total_seconds() / 3600


def _level_rise(db: Session, asset_id: int, obs: WaterObservation) -> Optional[Tuple[float, float, float]]:
    """(ft per 6 hours, total ft, hours) since the reading at least 6 hours earlier.

    Official readings are a day apart, or several days after a weekend, while
    the thresholds are per 6 hours. So the rise is spread over the real gap.
    """
    if obs.water_level_ft is None:
        return None
    prev = _get_observation_n_hours_ago(db, asset_id, obs.observed_at, 6)
    if prev is None or prev.water_level_ft is None:
        return None
    hours = _hours_between(obs.observed_at, prev.observed_at)
    rise_ft = float(obs.water_level_ft) - float(prev.water_level_ft)
    return rise_ft * 6 / hours, rise_ft, hours


def _eval_rate_of_change(
    db: Session, asset: WaterAsset, threshold: WaterAssetThreshold, obs: WaterObservation
) -> List[Tuple[str, str, str, float, float]]:
    """Check rate-of-change thresholds (level rise per 6 hours)."""
    rise = _level_rise(db, asset.id, obs)
    if rise is None or rise[0] <= 0:
        return []  # only trigger on rises, not falls
    rate, rise_ft, hours = rise

    for alert_type, severity, limit in (
        (AlertType.RAPID_RISE, SEVERITY_CRITICAL, threshold.level_rise_critical_6h),
        (AlertType.RAPID_RISE, SEVERITY_WARNING, threshold.level_rise_warning_6h),
        (AlertType.RISING_LEVEL, SEVERITY_WATCH, threshold.level_rise_watch_6h),
    ):
        if limit and rate >= limit:
            return [(
                alert_type, severity,
                f"{asset.canonical_name}: Level rose {rise_ft:.2f} ft in {hours:.0f}h, "
                f"{rate:.2f} ft per 6h ({severity} threshold: {limit:.2f} ft per 6h)",
                rate, limit,
            )]
    return []


def _eval_relationship(
    db: Session, asset: WaterAsset, threshold: WaterAssetThreshold, obs: WaterObservation
) -> List[Tuple[str, str, str, float, float]]:
    """Check relationship thresholds (combined conditions)."""
    alerts = []
    if obs.inflow_cusecs is None or obs.outflow_cusecs is None or obs.water_level_ft is None:
        return alerts

    inflow = float(obs.inflow_cusecs)
    outflow = float(obs.outflow_cusecs)
    level = float(obs.water_level_ft)

    # Get previous level for trend
    prev = _get_observation_n_hours_ago(db, asset.id, obs.observed_at, 6)
    if prev is None or prev.water_level_ft is None:
        return alerts

    rising = level > float(prev.water_level_ft)
    high_inflow = threshold.warning_inflow and inflow >= threshold.warning_inflow
    low_outflow = outflow < inflow * 0.9  # outflow is significantly less than inflow

    if high_inflow and low_outflow and rising:
        alerts.append((
            AlertType.HIGH_INFLOW_LOW_OUTFLOW,
            SEVERITY_WARNING,
            f"{asset.canonical_name}: High inflow ({inflow:,.0f}) + low outflow ({outflow:,.0f}) + rising level ({level:.2f} ft). Water is accumulating.",
            inflow, threshold.warning_inflow or 0,
        ))

    return alerts


def _eval_staleness(
    db: Session, asset: WaterAsset, threshold: WaterAssetThreshold, obs: WaterObservation
) -> List[Tuple[str, str, str, float, float]]:
    """Check if data is stale (no observation within expected window)."""
    alerts = []
    now = datetime.utcnow()
    obs_time = obs.observed_at
    # Handle timezone-aware datetimes
    if obs_time.tzinfo is not None:
        from datetime import timezone
        now = now.replace(tzinfo=timezone.utc)
    hours_since = (now - obs_time).total_seconds() / 3600

    if hours_since >= threshold.stale_hours_critical:
        alerts.append((
            AlertType.DATA_STALE,
            SEVERITY_CRITICAL,
            f"{asset.canonical_name}: No data for {hours_since:.0f} hours (CRITICAL threshold: {threshold.stale_hours_critical}h)",
            hours_since, threshold.stale_hours_critical,
        ))
    elif hours_since >= threshold.stale_hours_warning:
        alerts.append((
            AlertType.DATA_STALE,
            SEVERITY_WATCH,
            f"{asset.canonical_name}: No data for {hours_since:.0f} hours (WARNING threshold: {threshold.stale_hours_warning}h)",
            hours_since, threshold.stale_hours_warning,
        ))

    return alerts


def _eval_ffd_status(
    db: Session, asset: WaterAsset
) -> List[Tuple[str, str, str, float, float]]:
    """Check FFD flood status for the asset.
    
    FFD flood_status mapping:
      HIGH / VERY_HIGH / EXCEPTIONALLY_HIGH → CRITICAL alert
      MEDIUM → WARNING alert
      LOW → WATCH alert (informational)
      BELOW_LOW → no alert
    """
    from sqlalchemy import cast, Date
    alerts = []

    ffd_obs = db.execute(
        select(WaterFFDObservation)
        .where(WaterFFDObservation.asset_id == asset.id)
        .order_by(desc(WaterFFDObservation.observed_at))
        .limit(1)
    ).scalar_one_or_none()

    if not ffd_obs or not ffd_obs.flood_status:
        return alerts

    status = ffd_obs.flood_status.upper()
    inflow = ffd_obs.discharge_cusecs or 0

    if status in ("HIGH", "VERY_HIGH", "EXCEPTIONALLY_HIGH"):
        alerts.append((
            AlertType.FFD_FLOOD_HIGH,
            SEVERITY_CRITICAL,
            f"{asset.canonical_name}: FFD reports {status} flood status (inflow: {inflow:,.0f} cusecs)",
            inflow, 0,
        ))
    elif status == "MEDIUM":
        alerts.append((
            AlertType.FFD_FLOOD_MEDIUM,
            SEVERITY_WARNING,
            f"{asset.canonical_name}: FFD reports MEDIUM flood status (inflow: {inflow:,.0f} cusecs)",
            inflow, 0,
        ))
    elif status == "LOW":
        alerts.append((
            AlertType.FFD_FLOOD_LOW,
            SEVERITY_WATCH,
            f"{asset.canonical_name}: FFD reports LOW flood status (inflow: {inflow:,.0f} cusecs)",
            inflow, 0,
        ))

    return alerts


# ─── Main Evaluation Function ───────────────────────────────────────────────

def evaluate_asset(db: Session, asset_id: int) -> List[WaterOperationalAlert]:
    """Evaluate all threshold rules for a single asset. Returns list of new alerts.
    
    Phase 2C: Now includes auto-clear, cooldown dedup, FALSE_OR_INVALID_DATA
    wiring, escalation, and notification dispatch.
    """
    asset = db.get(WaterAsset, asset_id)
    if not asset:
        logger.warning(f"Asset {asset_id} not found")
        return []

    threshold = _get_threshold(db, asset_id)
    if not threshold:
        logger.debug(f"No threshold rules for asset {asset.canonical_name}, skipping")
        return []

    obs = _get_latest_observation(db, asset_id)
    if not obs:
        logger.debug(f"No observations for asset {asset.canonical_name}, skipping")
        return []

    # Phase 2C: Auto-clear resolved alerts first
    _auto_clear_resolved_alerts(db, asset_id, obs, threshold)

    # Phase 2C: Mark FALSE_OR_INVALID_DATA for quarantined observations
    _wire_false_invalid_data(db, asset_id)

    # Collect all triggered conditions
    triggered = []
    triggered.extend(_eval_absolute_level(db, asset, threshold, obs))
    triggered.extend(_eval_absolute_inflow(db, asset, threshold, obs))
    triggered.extend(_eval_absolute_discharge(db, asset, threshold, obs))
    triggered.extend(_eval_rate_of_change(db, asset, threshold, obs))
    triggered.extend(_eval_relationship(db, asset, threshold, obs))
    triggered.extend(_eval_staleness(db, asset, threshold, obs))
    triggered.extend(_eval_ffd_status(db, asset))

    # Create alerts with cooldown dedup
    new_alerts = []
    for alert_type, severity, message, triggered_val, threshold_val in triggered:
        if _open_alert_exists(db, asset_id, alert_type):
            continue
        if not _cooldown_allows(db, asset_id, alert_type, severity):
            logger.debug(f"Cooldown active for {alert_type}/{severity} on asset {asset_id}, skipping")
            continue

        alert_source = "FFD" if alert_type.startswith("FFD_") else "RULE"
        alert = _create_alert(
            db=db,
            asset_id=asset_id,
            alert_type=alert_type,
            severity=severity,
            message=message,
            triggered_value=triggered_val,
            threshold_value=threshold_val,
            observation_id=obs.id,
            reading_level_ft=obs.water_level_ft,
            reading_inflow_cusecs=obs.inflow_cusecs,
            reading_outflow_cusecs=obs.outflow_cusecs,
            reading_discharge_cusecs=obs.discharge_cusecs,
            alert_source=alert_source,
        )
        new_alerts.append(alert)

        # Link to episode if applicable
        episode = _get_or_create_episode(
            db, asset_id, alert_type, severity, message,
            impact_population=alert.downstream_population_exposed,
            impact_furthest=alert.downstream_furthest_asset,
            impact_arrival_hours=alert.downstream_furthest_arrival_hours,
        )
        if episode:
            _link_alert_to_episode(db, alert, episode)

    # Phase 2C: Dispatch notifications for new critical/warning alerts
    if new_alerts:
        _dispatch_notifications(db, new_alerts)

    db.commit()
    return new_alerts


# ─── ML Prediction → Alert Pipeline ─────────────────────────────────────────

def check_prediction_alerts(db: Session, asset_id: int) -> List[WaterOperationalAlert]:
    """Check ML predictions against thresholds and generate forecast alerts.

    Runs after each prediction. Target-aware: compares the 7-day prediction
    against warning/danger thresholds in the MODEL'S unit — level models
    against ft columns, inflow/discharge models against cusecs columns,
    resolved from the train-time target record (legacy 'auto' artifacts go
    through ml/targets). outflow has no threshold column, so those assets
    skip the unit-matched FORECAST checks instead of comparing cusecs to
    feet — but every target still gets the model-internal ML_HIGH_FLOW
    outlook check (gate in model units, alert at ML_HIGH_FLOW_PROBABILITY).
    Dispatches notifications for new critical/warning forecast alerts, same
    as the observation pipeline.
    """
    alerts = []

    try:
        from ml.models.flood_predictor import (
            FloodPredictor,
            band_highflow_probability,
            get_highflow_flow_threshold,
        )
        from pathlib import Path

        asset = db.get(WaterAsset, asset_id)
        if not asset:
            return []

        threshold = _get_threshold(db, asset_id)
        if not threshold:
            return []

        # Try 7-day prediction
        model_path = Path(__file__).parent.parent.parent / "models" / "flood_xgb" / f"{asset_id}_7.joblib"
        if not model_path.exists():
            return []

        predictor = FloodPredictor()
        key = f"{asset_id}_7"
        if not predictor._load_model(key):
            return []

        # Get latest observation for prediction — any reading the model may
        # build features from (inflow-only gate silenced discharge assets)
        obs = _get_latest_observation(db, asset_id)
        if not obs or not any(
            (obs.inflow_cusecs, obs.outflow_cusecs, obs.discharge_cusecs, obs.water_level_ft)
        ):
            return []

        # Concrete target of this model — recorded at train time; legacy
        # 'auto' artifacts resolve through the canonical ml/targets map.
        model_target = predictor.training_metrics.get(key, {}).get("target_field", "auto")
        if model_target not in ("level", "inflow", "outflow", "discharge"):
            from ml.targets import resolve_target_field
            model_target = resolve_target_field(db, asset_id)

        # Unit-matched thresholds chosen BEFORE predicting so risk_score in
        # the result is scored against the same gate as the alert below.
        # Float-cast: Numeric columns come back as Decimal and the risk
        # scorer divides float/Decimal (TypeError swallowed by the guard).
        if model_target == "level":
            warn_level = float(threshold.warning_level_ft) if threshold.warning_level_ft is not None else None
            danger_level = float(threshold.danger_level_ft) if threshold.danger_level_ft is not None else None
            critical_level = float(threshold.critical_level_ft) if threshold.critical_level_ft is not None else None
            unit = "ft"
        elif model_target == "inflow":
            warn_level = float(threshold.warning_inflow) if threshold.warning_inflow is not None else None
            danger_level = float(threshold.danger_inflow) if threshold.danger_inflow is not None else None
            critical_level = None
            unit = "cusecs"
        elif model_target == "discharge":
            warn_level = float(threshold.warning_discharge) if threshold.warning_discharge is not None else None
            danger_level = float(threshold.danger_discharge) if threshold.danger_discharge is not None else None
            critical_level = None
            unit = "cusecs"
        else:
            # outflow — no operator threshold column, so the unit-matched
            # FORECAST checks are skipped; the model-internal high-flow
            # check below still runs (its gate lives in model units).
            warn_level = None
            danger_level = None
            critical_level = None
            unit = "cusecs"

        # Build feature set for prediction
        from ml.features.feature_engineering import FloodFeatureBuilder
        builder = FloodFeatureBuilder(db)

        from datetime import datetime as dt
        X, feature_names = builder.build_prediction_features(
            asset_id=asset_id,
            as_of_date=dt.now(timezone.utc),
            real_only=True,
            source_priority=True,
        )

        if X is None:
            return []

        # Predict on latest row
        result = predictor.predict(
            asset_id=asset_id,
            asset_name=asset.canonical_name,
            X=X[-1:],
            feature_names=feature_names,
            horizon=7,
            warning_level=warn_level,
            danger_level=danger_level,
        )
        if not result:
            return []

        predicted = {
            "level": result.predicted_level_ft,
            "inflow": result.predicted_inflow,
            "outflow": result.predicted_outflow,
            "discharge": result.predicted_discharge,
        }.get(model_target)
        if predicted is None:
            return []

        if critical_level and predicted >= critical_level:
            if not _open_alert_exists(db, asset_id, AlertType.FORECAST_DANGER_7D):
                alert = _create_alert(
                    db=db,
                    asset_id=asset_id,
                    alert_type=AlertType.FORECAST_DANGER_7D,
                    severity=SEVERITY_CRITICAL,
                    message=(
                        f"ML forecast: {model_target} predicted to reach "
                        f"{predicted:,.0f} {unit} in 7 days "
                        f"(critical={critical_level:,.0f} {unit})"
                    ),
                    triggered_value=predicted,
                    threshold_value=critical_level,
                    alert_source="ML",
                    model_version=f"xgb_{asset_id}_7d",
                )
                alerts.append(alert)
        elif danger_level and predicted >= danger_level:
            if not _open_alert_exists(db, asset_id, AlertType.FORECAST_DANGER_7D):
                alert = _create_alert(
                    db=db,
                    asset_id=asset_id,
                    alert_type=AlertType.FORECAST_DANGER_7D,
                    severity=SEVERITY_WARNING,
                    message=(
                        f"ML forecast: {model_target} predicted to reach "
                        f"{predicted:,.0f} {unit} in 7 days "
                        f"(danger={danger_level:,.0f} {unit})"
                    ),
                    triggered_value=predicted,
                    threshold_value=danger_level,
                    alert_source="ML",
                    model_version=f"xgb_{asset_id}_7d",
                )
                alerts.append(alert)

        # High-flow outlook — gate stored in the high-flow model's own
        # target units, so it also covers targets with no operator
        # threshold column (outflow). Fires when the share of the 7-day
        # forecast band above that gate reaches ML_HIGH_FLOW_PROBABILITY.
        try:
            hf_gate = get_highflow_flow_threshold(asset_id, 7)
            if hf_gate and hf_gate[1] == model_target:
                hf_probability = band_highflow_probability(
                    result.lower_bound, result.upper_bound, hf_gate[0]
                )
                if hf_probability is not None and hf_probability >= ML_HIGH_FLOW_PROBABILITY:
                    if not _open_alert_exists(db, asset_id, AlertType.ML_HIGH_FLOW):
                        alert = _create_alert(
                            db=db,
                            asset_id=asset_id,
                            alert_type=AlertType.ML_HIGH_FLOW,
                            severity=SEVERITY_WARNING,
                            message=(
                                f"ML high-flow outlook: {hf_probability:.0%} chance "
                                f"{model_target} reaches the high-flow gate "
                                f"{hf_gate[0]:,.0f} {unit} within 7 days "
                                f"(alerts at {ML_HIGH_FLOW_PROBABILITY:.0%})"
                            ),
                            triggered_value=round(hf_probability * 100, 1),
                            threshold_value=ML_HIGH_FLOW_PROBABILITY * 100,
                            alert_source="ML",
                            model_version=f"xgb_{asset_id}_7d_hf",
                        )
                        alerts.append(alert)
        except Exception as e:
            logger.debug("High-flow outlook check failed for asset %s: %s", asset_id, e)

        if alerts:
            logger.info(f"ML prediction alerts: {len(alerts)} for {asset.canonical_name}")
            # Forecast alerts must notify like observation alerts do — this
            # path previously created rows that nobody was ever told about.
            _dispatch_notifications(db, alerts)

    except Exception as e:
        logger.warning(f"ML prediction alert check failed for asset {asset_id}: {e}")

    return alerts


# ─── Prediction Persistence ─────────────────────────────────────────────────

def store_prediction(
    db: Session,
    asset_id: int,
    predicted_level_ft: float = None,
    predicted_inflow: float = None,
    predicted_outflow: float = None,
    predicted_discharge: float = None,
    confidence: float = None,
    model_version: str = None,
    horizon_days: int = 7,
    flood_probability: float = None,
    highflow_probability: float = None,
    notes: str = "Auto-persisted by threshold engine",
):
    """Store an ML prediction in water_asset_forecasts for historical tracking."""
    from infrastructure.db.models import WaterAssetForecast
    from datetime import datetime as dt, timedelta
    
    now = dt.now(timezone.utc)
    target_time = now + timedelta(days=horizon_days)
    
    forecast = WaterAssetForecast(
        asset_id=asset_id,
        generated_at=now,
        target_time=target_time,
        predicted_level_ft=predicted_level_ft,
        predicted_inflow=predicted_inflow,
        predicted_outflow=predicted_outflow,
        predicted_discharge=predicted_discharge,
        flood_probability=flood_probability,
        highflow_probability=highflow_probability,
        confidence=confidence,
        model_version=model_version or f"xgb_{asset_id}_{horizon_days}d",
        notes=notes,
    )
    db.add(forecast)
    db.flush()
    logger.info(f"Prediction stored: asset={asset_id}, level={predicted_level_ft}, horizon={horizon_days}d")
    return forecast


def run_prediction_pipeline(db: Session = None) -> dict:
    """Run full prediction pipeline: train→predict→store→alert.
    
    Called after ingestion or on schedule.
    """
    close_session = False
    if db is None:
        db = SessionLocal()
        close_session = True
    
    try:
        assets = db.execute(
            select(WaterAsset).where(WaterAsset.is_active == True)
        ).scalars().all()
        
        total_stored = 0
        total_alerts = 0
        
        for asset in assets:
            try:
                from ml.models.flood_predictor import FloodPredictor
                from ml.features.feature_engineering import FloodFeatureBuilder
                from ml.forecast_ledger import model_fingerprint
                from pathlib import Path
                from datetime import datetime as dt
                import numpy as np
                
                # Try all horizons
                predictor = FloodPredictor()
                builder = FloodFeatureBuilder(db)
                end_dt = dt.now(timezone.utc)

                X, feature_names = builder.build_prediction_features(
                    asset_id=asset.id,
                    as_of_date=end_dt,
                    real_only=True,
                    source_priority=True,
                )

                if X is None:
                    logger.warning(
                        "Prediction pipeline: skipping %s — no REAL observations "
                        "in the last 60 days to build features from",
                        asset.canonical_name,
                    )
                    continue

                for horizon in [3, 7, 14, 30]:
                    key = f"{asset.id}_{horizon}"
                    model_path = Path(__file__).parent.parent.parent / "models" / "flood_xgb" / f"{key}.joblib"
                    if not model_path.exists():
                        continue
                    
                    if key not in predictor.models:
                        if not predictor._load_model(key):
                            continue

                    # ft warning/danger levels are only meaningful against a
                    # level-target model — comparing them to cusecs is a unit bug.
                    model_target = predictor.training_metrics.get(key, {}).get("target_field", "auto")
                    threshold = _get_threshold(db, asset.id) if model_target == "level" else None
                    result = predictor.predict(
                        asset_id=asset.id,
                        asset_name=asset.canonical_name,
                        X=X[-1:],
                        feature_names=feature_names,
                        horizon=horizon,
                        warning_level=threshold.warning_level_ft if threshold else None,
                        danger_level=threshold.danger_level_ft if threshold else None,
                    )
                    if not result:
                        continue

                    # Per-horizon classifier probability — models exist for
                    # some horizons only, missing ones store None honestly.
                    try:
                        from ml.models.flood_classifier import get_flood_probability
                        flood_probability = get_flood_probability(db, asset.id, horizon)
                    except Exception as e:
                        logger.debug("Classifier probability unavailable for %s h%s: %s", asset.canonical_name, horizon, e)
                        flood_probability = None

                    # High-flow readiness: share of this prediction's band
                    # above the high-flow model's 75th-percentile gate,
                    # compared only when both models predict the same field.
                    highflow_probability = None
                    try:
                        from ml.models.flood_predictor import (
                            band_highflow_probability,
                            get_highflow_flow_threshold,
                        )
                        gate = get_highflow_flow_threshold(asset.id, horizon)
                        if gate and gate[1] == result.target_field:
                            highflow_probability = band_highflow_probability(
                                result.lower_bound, result.upper_bound, gate[0]
                            )
                    except Exception as e:
                        logger.debug("High-flow probability unavailable for %s h%s: %s", asset.canonical_name, horizon, e)

                    # Store the field the model actually predicts — a level-target
                    # model must never land in the flow columns and vice versa.
                    # (Legacy 'auto' models put their value in predicted_level_ft
                    # even when trained on cusecs; route those by data detection.)
                    if result.target_field in ("level", "inflow", "outflow", "discharge"):
                        store_prediction(
                            db=db,
                            asset_id=asset.id,
                            predicted_level_ft=result.predicted_level_ft,
                            predicted_inflow=result.predicted_inflow,
                            predicted_outflow=result.predicted_outflow,
                            predicted_discharge=result.predicted_discharge,
                            confidence=100.0 - result.risk_score,
                            model_version=f"xgb_{asset.id}_{horizon}d",
                            horizon_days=horizon,
                            flood_probability=flood_probability,
                            highflow_probability=highflow_probability,
                            notes=model_fingerprint(asset.id, horizon),
                        )
                    else:
                        from ml.targets import resolve_target_field
                        legacy_tf = resolve_target_field(db, asset.id)
                        value = result.predicted_level_ft
                        store_prediction(
                            db=db,
                            asset_id=asset.id,
                            predicted_level_ft=value if legacy_tf == "level" else None,
                            predicted_inflow=value if legacy_tf == "inflow" else None,
                            predicted_outflow=value if legacy_tf == "outflow" else None,
                            predicted_discharge=value if legacy_tf == "discharge" else None,
                            confidence=100.0 - result.risk_score,
                            model_version=f"xgb_{asset.id}_{horizon}d",
                            horizon_days=horizon,
                            flood_probability=flood_probability,
                            highflow_probability=highflow_probability,
                            notes=model_fingerprint(asset.id, horizon),
                        )
                    total_stored += 1
                
                # Check for alerts (7-day)
                alerts = check_prediction_alerts(db, asset.id)
                total_alerts += len(alerts)
                
            except Exception as e:
                logger.warning(f"Prediction pipeline failed for {asset.canonical_name}: {e}")
        
        db.commit()
        logger.info(f"Prediction pipeline: {total_stored} predictions stored, {total_alerts} alerts generated")
        return {"predictions_stored": total_stored, "alerts_generated": total_alerts}
    
    finally:
        if close_session:
            db.close()


def evaluate_all_assets(db: Session = None) -> dict:
    """Evaluate thresholds for all active assets. Called after each ingestion cycle.
    
    Phase 2C: Also runs escalation checks across all assets.
    """
    close_session = False
    if db is None:
        db = SessionLocal()
        close_session = True

    try:
        assets = db.execute(
            select(WaterAsset).where(WaterAsset.is_active == True)
        ).scalars().all()

        total_alerts = 0
        results = {}

        for asset in assets:
            alerts = evaluate_asset(db, asset.id)
            if alerts:
                results[asset.canonical_name] = [
                    {"type": a.alert_type, "severity": a.severity, "message": a.message}
                    for a in alerts
                ]
                total_alerts += len(alerts)

        # Phase 2C: Check escalations across all assets
        escalated = _check_escalation(db)

        episodes_closed = close_resolved_episodes(db)

        logger.info(
            f"Threshold evaluation complete: {len(assets)} assets checked, "
            f"{total_alerts} new alerts, {len(escalated)} escalations, "
            f"{episodes_closed} episodes closed"
        )
        return {
            "assets_checked": len(assets),
            "new_alerts": total_alerts,
            "escalations": len(escalated),
            "episodes_closed": episodes_closed,
            "alerts": results,
        }
    finally:
        if close_session:
            db.close()


# ─── Convenience: Wire to IRSA Ingestion ───────────────────────────────────

def evaluate_ot_process(rows: list, db: Session = None) -> dict:
    """Open OT_INTERLOCK / OT_SCENARIO from the process view. IRSA alerts are left alone."""
    from ot_runtime.series import ot_alert_candidates

    close_session = False
    if db is None:
        db = SessionLocal()
        close_session = True
    created = 0
    resolved = 0
    try:
        candidates = list(ot_alert_candidates(rows))
        # One query for every open OT alert instead of one per candidate.
        open_by_key = {}
        types = sorted({c["alert_type"] for c in candidates})
        if types:
            for found in db.execute(
                select(WaterOperationalAlert)
                .where(
                    WaterOperationalAlert.alert_type.in_(types),
                    WaterOperationalAlert.status.notin_([STATUS_RESOLVED, STATUS_FALSE_INVALID]),
                )
                .order_by(WaterOperationalAlert.id)
            ).scalars():
                open_by_key.setdefault((found.asset_id, found.alert_type), found)
        for item in candidates:
            asset_id = int(item["asset_id"])
            alert_type = item["alert_type"]
            open_alert = open_by_key.get((asset_id, alert_type))
            if item.get("active"):
                if open_alert is None:
                    _create_alert(
                        db,
                        asset_id,
                        alert_type,
                        (item.get("severity") or SEVERITY_WATCH).upper(),
                        item.get("message") or alert_type,
                        alert_source="SOFT_OT",
                        rule_version="soft_ot_v1",
                        classify_flood=False,
                    )
                    created += 1
            elif open_alert is not None:
                old = open_alert.status
                open_alert.status = STATUS_RESOLVED
                open_alert.resolved_at = datetime.utcnow()
                db.add(WaterAlertAuditLog(
                    alert_id=open_alert.id,
                    action="AUTO_CLEARED",
                    performed_by="SYSTEM",
                    old_status=old,
                    new_status=STATUS_RESOLVED,
                    notes="Soft OT condition cleared. IRSA alerts were not changed.",
                ))
                resolved += 1
        db.commit()
        return {"created": created, "resolved": resolved}
    except Exception:
        db.rollback()
        raise
    finally:
        if close_session:
            db.close()


def run_threshold_engine_after_ingestion() -> dict:
    """Called automatically after IRSA ingestion completes."""
    logger.info("Running threshold engine after ingestion...")
    return evaluate_all_assets()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    result = evaluate_all_assets()
    print(f"\nThreshold evaluation result:")
    print(f"  Assets checked: {result['assets_checked']}")
    print(f"  New alerts: {result['new_alerts']}")
    for asset, alerts in result["alerts"].items():
        print(f"\n  {asset}:")
        for a in alerts:
            print(f"    [{a['severity']}] {a['type']}: {a['message']}")

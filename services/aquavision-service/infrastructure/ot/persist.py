# Persist Soft OT catalog / ticks into AquaVision without touching official sources.
from __future__ import annotations

import logging
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from types import SimpleNamespace

from sqlalchemy import and_, case, func, or_, select, text, update
from sqlalchemy.orm import Session

from infrastructure.db.engine import SessionLocal
from infrastructure.territory_cache import invalidate_flood_territory
from infrastructure.db.models import (
    WaterAsset,
    WaterFFDObservation,
    WaterObservation,
    WaterOtCommand,
    WaterOtDevice,
    WaterOtDivergence,
    WaterOtProcessDay,
    WaterOtRuntimeState,
    WaterOtTag,
    WaterOtTagValue,
    WaterSource,
)

logger = logging.getLogger("aquavision.ot")

OT_ROOT = Path(__file__).resolve().parents[3] / "ot-runtime"
if str(OT_ROOT) not in sys.path:
    sys.path.insert(0, str(OT_ROOT))

from ot_runtime.anchor import GAUGE_IDS, SKIP_AUTHORITIES, map_official_anchor  # noqa: E402
from ot_runtime.catalog import DEVICE_BY_ASSET, DEVICE_CATALOG  # noqa: E402
from ot_runtime.runtime import OtRuntime, PublishReading  # noqa: E402

SOFT_OT_AUTHORITY = "SOFT_OT"
SOFT_OT_PRIORITY = 4
SOFT_OT_ORIGIN = "SYNTHETIC"
SOFT_OT_STATUS = "SIMULATED"

_RUNTIME: Optional[OtRuntime] = None
_ANCHORING = False
# Device count once the fixed catalog has been seeded in this process.
_CATALOG_SEEDED: Optional[int] = None
# Last OT alert candidates evaluated, so an unchanged process view skips the DB.
_LAST_OT_ALERT_KEY: Optional[tuple] = None
# Last tag values written per device, so unchanged ticks do not add rows.
_LAST_TAG_VALUES: Dict[str, Dict[str, float]] = {}
# Last divergence written per asset, so a held scenario does not add a row per tick.
_LAST_DIVERGENCE: Dict[int, tuple] = {}
# Serialises ticks: the button and the optional auto-tick share one runtime.
_TICK_LOCK = threading.Lock()
_LOAD_LOCK = threading.RLock()
# Fixed per process: SOFT_OT source id and the catalog's device/tag ids.
_SOURCE_ID: Optional[int] = None
_CATALOG_IDS: Optional[Dict[str, Tuple[int, Dict[str, int]]]] = None
# (asset_id, observed_at) pairs this process knows are already stored.
_PUBLISHED_KEYS: set = set()
# Last runtime state / per-device columns saved, so an unchanged tick skips them.
_LAST_SAVED_STATE: Optional[Dict[str, Any]] = None
_LAST_DEVICE_COLUMNS: Dict[str, tuple] = {}
# True once this process knows runtime-state row 1 exists.
_STATE_ROW_EXISTS = False


def get_runtime(db: Optional[Session] = None, auto_anchor: bool = True) -> OtRuntime:
    global _RUNTIME, _ANCHORING
    if _RUNTIME is None:
        _RUNTIME = OtRuntime(sim_minutes=15.0)
    if not auto_anchor or (_RUNTIME.series_loaded and not _ANCHORING):
        return _RUNTIME
    # The page sends several requests at once after a restart. The others wait
    # here; they used to get the half-loaded simulator and show "Day 1 of 0".
    # Reentrant: loading calls get_runtime again on the same thread.
    with _LOAD_LOCK:
        if not _RUNTIME.series_loaded and not _ANCHORING:
            _ANCHORING = True
            try:
                loaded = load_process_series(_RUNTIME, db=db)
                if loaded:
                    restore_runtime_state(_RUNTIME, db=db)
                elif not _RUNTIME.anchored:
                    apply_official_anchor_now(db=db, force=False)
            finally:
                _ANCHORING = False
    return _RUNTIME


def _observation_to_irsa_dict(obs: WaterObservation) -> Dict[str, Any]:
    return {
        "asset_id": obs.asset_id,
        "water_level_ft": obs.water_level_ft,
        "inflow_cusecs": obs.inflow_cusecs,
        "outflow_cusecs": obs.outflow_cusecs,
        "discharge_cusecs": obs.discharge_cusecs,
        "upstream_discharge_cusecs": obs.upstream_discharge_cusecs,
        "downstream_discharge_cusecs": obs.downstream_discharge_cusecs,
        "source_authority": obs.source_authority,
        "source": "IRSA",
        "observed_at": obs.observed_at,
        "source_priority": obs.source_priority,
    }


def _ffd_to_dict(obs: WaterFFDObservation) -> Dict[str, Any]:
    return {
        "asset_id": obs.asset_id,
        "gauge_level_ft": obs.gauge_level_ft,
        "discharge_cusecs": obs.discharge_cusecs,
        "source_authority": "FFD",
        "source": "FFD",
        "observed_at": obs.observed_at,
    }


def load_official_anchor(db: Session) -> Dict[int, Dict[str, Any]]:
    """Latest IRSA observation per asset + latest FFD row per river station.

    Skips Soft OT / USGS / BATADAL / Kaggle. Does not write official rows.
    """
    skip = tuple(SKIP_AUTHORITIES)
    latest_irsa = (
        select(
            WaterObservation.asset_id.label("asset_id"),
            func.max(WaterObservation.observed_at).label("max_at"),
        )
        .where(
            or_(
                WaterObservation.source_authority == "IRSA",
                WaterObservation.source_priority == 1,
            ),
            or_(
                WaterObservation.source_authority.is_(None),
                WaterObservation.source_authority.notin_(skip),
            ),
        )
        .group_by(WaterObservation.asset_id)
        .subquery()
    )
    irsa_rows = db.execute(
        select(WaterObservation).join(
            latest_irsa,
            and_(
                WaterObservation.asset_id == latest_irsa.c.asset_id,
                WaterObservation.observed_at == latest_irsa.c.max_at,
            ),
        )
    ).scalars().all()
    irsa_by_asset: Dict[int, Dict[str, Any]] = {}
    for obs in irsa_rows:
        if obs.source_authority in SKIP_AUTHORITIES:
            continue
        irsa_by_asset[int(obs.asset_id)] = _observation_to_irsa_dict(obs)

    latest_ffd = (
        select(
            WaterFFDObservation.asset_id.label("asset_id"),
            func.max(WaterFFDObservation.observed_at).label("max_at"),
        )
        .where(WaterFFDObservation.asset_id.in_(tuple(GAUGE_IDS)))
        .group_by(WaterFFDObservation.asset_id)
        .subquery()
    )
    ffd_rows = db.execute(
        select(WaterFFDObservation).join(
            latest_ffd,
            and_(
                WaterFFDObservation.asset_id == latest_ffd.c.asset_id,
                WaterFFDObservation.observed_at == latest_ffd.c.max_at,
            ),
        )
    ).scalars().all()
    ffd_by_asset: Dict[int, Dict[str, Any]] = {}
    for obs in ffd_rows:
        if obs.asset_id is None:
            continue
        ffd_by_asset[int(obs.asset_id)] = _ffd_to_dict(obs)

    return map_official_anchor(irsa_by_asset, ffd_by_asset)


def apply_official_anchor_now(
    db: Optional[Session] = None,
    force: bool = True,
) -> Dict[str, Any]:
    """Load latest official rows and seed the in-memory plant."""
    runtime = get_runtime(auto_anchor=False)
    if runtime.anchored and not force:
        return runtime.anchor_meta
    own = db is None
    session = db
    try:
        if session is None:
            if SessionLocal is None:
                return runtime.anchor_meta
            session = SessionLocal()
        states = load_official_anchor(session)
        return runtime.apply_official_anchor(states, match_gates=True)
    except Exception as exc:
        logger.warning("Soft OT official anchor skipped: %s", exc)
        return runtime.anchor_meta
    finally:
        if own and session is not None:
            session.close()


def reanchor_soft_ot_from_ingest(reason: str = "official-ingest") -> Dict[str, Any]:
    """Called after IRSA/FFD ingest. Never writes official observations."""
    try:
        if SessionLocal is not None:
            with SessionLocal() as db:
                sync_process_days(db)
        meta = apply_official_anchor_now(force=True)
        logger.info("Soft OT re-anchored after %s: %s", reason, meta.get("banner"))
        return meta
    except Exception as exc:
        logger.warning("Soft OT re-anchor after %s failed: %s", reason, exc)
        return {"applied": False, "error": str(exc)}


def _source_id(db: Session) -> int:
    """SOFT_OT source id, looked up once per process."""
    global _SOURCE_ID
    if _SOURCE_ID is None:
        _SOURCE_ID = int(_source(db).id)
    return _SOURCE_ID


def _catalog_ids(db: Session) -> Dict[str, Tuple[int, Dict[str, int]]]:
    """device_code -> (device_id, {tag name: tag id}), loaded once per process.

    The catalog is fixed in code, so the ids never change while the API runs;
    re-reading them cost two round trips to the remote database every tick.
    """
    global _CATALOG_IDS
    if _CATALOG_IDS is None:
        devices = {
            code: device_id
            for device_id, code in db.execute(
                select(WaterOtDevice.id, WaterOtDevice.device_code).where(
                    WaterOtDevice.device_code.in_([s.device_code for s in DEVICE_CATALOG])
                )
            )
        }
        tags: Dict[int, Dict[str, int]] = {}
        if devices:
            for tag_id, device_id, name in db.execute(
                select(WaterOtTag.id, WaterOtTag.device_id, WaterOtTag.name).where(
                    WaterOtTag.device_id.in_(list(devices.values()))
                )
            ):
                tags.setdefault(device_id, {})[name] = tag_id
        _CATALOG_IDS = {code: (device_id, tags.get(device_id, {})) for code, device_id in devices.items()}
    return _CATALOG_IDS


def _source(db: Session) -> WaterSource:
    source = db.execute(
        select(WaterSource).where(WaterSource.authority == SOFT_OT_AUTHORITY)
    ).scalar_one_or_none()
    if source:
        return source
    source = WaterSource(
        authority=SOFT_OT_AUTHORITY,
        source_url="soft-ot-runtime",
        source_type="SIMULATED_OT",
        update_frequency="SUB_DAILY",
        description="Software PLC/RTU runtime — simulated telemetry",
    )
    db.add(source)
    db.flush()
    return source


def seed_ot_catalog(db: Optional[Session] = None, force: bool = False) -> int:
    """Upsert all catalog devices and tags. Returns device count.

    The catalog is fixed in code, so after the first successful seed in this
    process the call returns at once. Before, every request re-ran ~35 single
    queries against the remote database (~8s of a 10-13s page load).
    """
    global _CATALOG_SEEDED
    if _CATALOG_SEEDED is not None and not force:
        return _CATALOG_SEEDED
    own = db is None
    db = db or SessionLocal()
    try:
        _source(db)
        asset_ids = {spec.asset_id for spec in DEVICE_CATALOG}
        present = set(db.execute(
            select(WaterAsset.id).where(WaterAsset.id.in_(asset_ids))
        ).scalars())
        devices_by_code = {
            d.device_code: d
            for d in db.execute(
                select(WaterOtDevice).where(
                    WaterOtDevice.device_code.in_([s.device_code for s in DEVICE_CATALOG])
                )
            ).scalars()
        }
        tag_names: Dict[int, set] = {}
        if devices_by_code:
            for device_id, name in db.execute(
                select(WaterOtTag.device_id, WaterOtTag.name).where(
                    WaterOtTag.device_id.in_([d.id for d in devices_by_code.values()])
                )
            ):
                tag_names.setdefault(device_id, set()).add(name)
        count = 0
        for spec in DEVICE_CATALOG:
            if spec.asset_id not in present:
                logger.warning("Skipping OT device %s — asset %s missing", spec.device_code, spec.asset_id)
                continue
            device = devices_by_code.get(spec.device_code)
            if not device:
                device = WaterOtDevice(
                    device_code=spec.device_code,
                    kind=spec.kind,
                    asset_id=spec.asset_id,
                    scan_ms=spec.scan_ms,
                    publish_s=spec.publish_s,
                    notes="SIMULATION — does not control real infrastructure",
                )
                db.add(device)
                db.flush()
            else:
                device.kind = spec.kind
                device.scan_ms = spec.scan_ms
                device.publish_s = spec.publish_s
            existing = tag_names.get(device.id, set())
            for tag in spec.tags:
                if tag.name not in existing:
                    db.add(WaterOtTag(
                        device_id=device.id,
                        name=tag.name,
                        tag_class=tag.tag_class,
                        unit=tag.unit,
                        description=tag.description,
                    ))
            count += 1
        db.commit()
        _CATALOG_SEEDED = count
        global _CATALOG_IDS
        _CATALOG_IDS = None  # reload ids lazily; seeding may have added rows
        return count
    finally:
        if own:
            db.close()


def publish_soft_ot_readings(
    readings: List[PublishReading],
    db: Optional[Session] = None,
    evaluate_thresholds: bool = True,
) -> Dict[str, Any]:
    """Write AI packets as water_observations under SOFT_OT (priority 4)."""
    own = db is None
    db = db or SessionLocal()
    accepted = 0
    rejected = 0
    errors: List[str] = []
    ids: List[int] = []
    try:
        keys = {(int(r.asset_id), r.observed_at) for r in readings}
        # Holding the latest official day repeats the same timestamps every
        # tick. When this process already stored all of them, skip the lookup.
        if keys and keys <= _PUBLISHED_KEYS:
            seen = set(keys)
        else:
            source_id = _source_id(db)
            # One lookup for every (asset, timestamp) this tick would write,
            # not one query per reading.
            seen = set()
            if readings:
                seen = {
                    (int(asset_id), observed_at)
                    for asset_id, observed_at in db.execute(
                        select(WaterObservation.asset_id, WaterObservation.observed_at).where(
                            WaterObservation.source_id == source_id,
                            WaterObservation.asset_id.in_({r.asset_id for r in readings}),
                            WaterObservation.observed_at.in_({r.observed_at for r in readings}),
                        )
                    )
                }
        new_rows: List[WaterObservation] = []
        for r in readings:
            reading_key = (int(r.asset_id), r.observed_at)
            if reading_key in seen:
                rejected += 1
                errors.append(f"Duplicate SOFT_OT reading asset={r.asset_id} at {r.observed_at}")
                continue
            extras = r.extras or {}
            origin = getattr(r, "data_origin", None) or SOFT_OT_ORIGIN
            status = SOFT_OT_STATUS if origin == SOFT_OT_ORIGIN else origin
            di_bits = []
            for flag in ("comms_ok", "power_ok", "limit_open", "limit_closed", "actuator_fault", "freeze"):
                if flag in extras:
                    di_bits.append(f"{flag}={1 if extras[flag] else 0}")
            notes = r.notes
            if di_bits:
                notes = f"{notes}; di:{','.join(di_bits)}"
            obs = WaterObservation(
                asset_id=r.asset_id,
                source_id=_source_id(db),
                observed_at=r.observed_at,
                water_level_ft=r.water_level_ft,
                inflow_cusecs=r.inflow_cusecs,
                outflow_cusecs=r.outflow_cusecs,
                discharge_cusecs=r.discharge_cusecs,
                data_status=status,
                data_origin=origin,
                quality_status=r.quality or "VALID",
                quality_flag=f"SOFT_OT_{r.device_code}",
                source_authority=SOFT_OT_AUTHORITY,
                source_publication_time=datetime.now(timezone.utc),
                source_parser_version="soft_ot_v1",
                source_priority=SOFT_OT_PRIORITY,
                notes=notes,
            )
            db.add(obs)
            new_rows.append(obs)
            seen.add(reading_key)
            accepted += 1
        if new_rows:
            db.flush()
            ids.extend(obs.id for obs in new_rows)
        db.commit()
        # Every key of this tick is now known to be stored.
        if len(_PUBLISHED_KEYS) > 5000:
            _PUBLISHED_KEYS.clear()
        _PUBLISHED_KEYS.update(keys)
    except Exception:
        db.rollback()
        raise
    finally:
        if own:
            db.close()

    # No threshold re-evaluation here. The engine reads only official IRSA/FFD
    # rows (official_observation_clause excludes SOFT_OT), so running it after a
    # Soft OT publish re-checked unchanged data for every asset and made each
    # tick take 8-19s. OT conditions are alerted by evaluate_ot_process instead.
    # `evaluate_thresholds` is kept for callers and has no effect.
    return {"accepted": accepted, "rejected": rejected, "errors": errors, "observation_ids": ids}


def _write_tag_values(
    db: Session,
    device: Any,
    values: Dict[str, float],
    quality: str,
    when: datetime,
    tags: Optional[Dict[str, Any]] = None,
) -> int:
    """Write the tag values that changed since this process last wrote them.

    Holding the latest official day repeats identical values every tick; storing
    them all grew water_ot_tag_values past half a million rows for no new data.
    Returns the number of rows added.
    """
    if tags is None:
        tags = {t.name: t for t in db.execute(
            select(WaterOtTag).where(WaterOtTag.device_id == device.id)
        ).scalars()}
    last = _LAST_TAG_VALUES.setdefault(device.device_code, {})
    written = 0
    for name, value in values.items():
        tag = tags.get(name)
        if tag is None or value is None:
            continue
        if name in last and last[name] == value:
            continue
        db.add(WaterOtTagValue(
            tag_id=tag if isinstance(tag, int) else tag.id,
            value=value,
            quality=quality,
            observed_at=when,
        ))
        last[name] = value
        written += 1
    return written


def persist_tick_tags(db: Session, runtime: OtRuntime, when: datetime) -> int:
    catalog = _catalog_ids(db)
    written = 0
    comms_changes: Dict[int, bool] = {}
    for spec in DEVICE_CATALOG:
        entry = catalog.get(spec.device_code)
        if entry is None:
            continue
        device_id, tag_ids = entry
        device = SimpleNamespace(id=device_id, device_code=spec.device_code)
        comms_ok = True
        ai = runtime.plant.as_ai(spec.asset_id)
        values: Dict[str, float] = {
            "AI.level_ft": ai["level_ft"],
            "AI.inflow_cusecs": ai["inflow_cusecs"],
            "AI.outflow_cusecs": ai["outflow_cusecs"],
            "AI.discharge_cusecs": ai["discharge_cusecs"],
            "DI.comms_ok": 1.0,
            "DI.power_ok": 1.0,
        }
        if spec.asset_id in runtime.rtus:
            rtu = runtime.rtus[spec.asset_id]
            values["DI.comms_ok"] = 0.0 if rtu.comms_down else 1.0
            values["DI.power_ok"] = 0.0 if rtu.power_fail else 1.0
            comms_ok = not rtu.comms_down
        if spec.asset_id in runtime.plcs:
            plc = runtime.plcs[spec.asset_id]
            values["AI.gate_pos_pct"] = plc.gate_pos_pct
            values["AO.gate_cmd_pct"] = plc.gate_cmd_pct
            values["DI.limit_open"] = 1.0 if plc.gate_pos_pct >= 98 else 0.0
            values["DI.limit_closed"] = 1.0 if plc.gate_pos_pct <= 2 else 0.0
            values["DI.actuator_fault"] = 1.0 if plc.jammed else 0.0
            values["DI.comms_ok"] = 0.0 if plc.comms_down else 1.0
            values["DO.gate_enable"] = 0.0 if plc.comms_down or plc.jammed else 1.0
            comms_ok = not plc.comms_down
        if _LAST_DEVICE_COLUMNS.get(f"comms:{spec.device_code}") != comms_ok:
            comms_changes[device_id] = comms_ok
            _LAST_DEVICE_COLUMNS[f"comms:{spec.device_code}"] = comms_ok
        written += _write_tag_values(db, device, values, "VALID", when, tags=tag_ids)
    # One statement for every device's scan time instead of loading and
    # updating each device row; comms only where it changed.
    device_ids = [device_id for device_id, _ in catalog.values()]
    if device_ids:
        db.execute(
            update(WaterOtDevice)
            .where(WaterOtDevice.id.in_(device_ids))
            .values(last_scan_at=when)
        )
    for device_id, comms_ok in comms_changes.items():
        db.execute(
            update(WaterOtDevice).where(WaterOtDevice.id == device_id).values(comms_ok=comms_ok)
        )
    return written


def apply_hmi_setpoint(
    asset_id: int,
    tag: str,
    value: float,
    actor: str = "virtual-hmi",
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """Write AO into the simulator + audit table. Does NOT write water_observations."""
    own = db is None
    db = db or SessionLocal()
    try:
        seed_ot_catalog(db)
        runtime = get_runtime(db=db)
        runtime.set_setpoint(asset_id, tag, value)
        device = db.execute(
            select(WaterOtDevice).where(WaterOtDevice.asset_id == asset_id, WaterOtDevice.kind == "PLC")
        ).scalar_one_or_none()
        if not device:
            raise ValueError(f"No Soft PLC for asset {asset_id}")
        cmd = WaterOtCommand(
            device_id=device.id,
            asset_id=asset_id,
            tag_name=tag,
            value=value,
            action="SETPOINT",
            actor=actor,
            notes="SIMULATION — setpoint stays inside Soft PLC",
        )
        db.add(cmd)
        db.commit()
        invalidate_flood_territory()
        return {
            "ok": True,
            "action": "SETPOINT",
            "asset_id": asset_id,
            "tag": tag,
            "value": value,
            "writes_observations": False,
        }
    finally:
        if own:
            db.close()


def apply_hmi_fault(
    asset_id: int,
    kind: str,
    actor: str = "virtual-hmi",
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    own = db is None
    db = db or SessionLocal()
    try:
        seed_ot_catalog(db)
        runtime = get_runtime(db=db)
        if kind == "clear":
            runtime.clear_faults(asset_id)
            action = "CLEAR_FAULT"
        else:
            runtime.inject_fault(asset_id, kind)
            action = "FAULT"
        device = db.execute(
            select(WaterOtDevice).where(WaterOtDevice.asset_id == asset_id)
        ).scalar_one_or_none()
        if not device:
            raise ValueError(f"No Soft OT device for asset {asset_id}")
        db.add(WaterOtCommand(
            device_id=device.id,
            asset_id=asset_id,
            tag_name=kind,
            value=None,
            action=action,
            actor=actor,
            notes="SIMULATION — fault injection, no hardware",
        ))
        db.commit()
        invalidate_flood_territory()
        return {"ok": True, "action": action, "asset_id": asset_id, "kind": kind, "writes_observations": False}
    finally:
        if own:
            db.close()


def _week_start(value):
    day = value.date() if isinstance(value, datetime) else value
    return day - timedelta(days=day.weekday())


def _days_from_csv() -> list:
    """Fallback when water_ot_process_days is not loaded yet. The CSV is the collected IRSA/FFD series."""
    import csv
    from ot_runtime.series import OfficialDay, parse_day

    path = None
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "data" / "ot" / "indus_ot_daily.csv"
        if candidate.exists():
            path = candidate
            break
    if path is None:
        return []
    days = []
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            observed = parse_day(row.get("observed_on"))
            if observed is None or not row.get("asset_id"):
                continue

            def _num(key: str):
                raw = row.get(key)
                if raw is None or raw == "":
                    return None
                return float(raw)

            days.append(OfficialDay(
                observed_on=observed,
                asset_id=int(row["asset_id"]),
                level_ft=_num("level_ft"),
                inflow_cusecs=_num("inflow_cusecs"),
                outflow_cusecs=_num("outflow_cusecs"),
                discharge_cusecs=_num("discharge_cusecs"),
                canal_offtake_cusecs=float(_num("canal_offtake_cusecs") or 0),
                gate_pct_derived=_num("gate_pct_derived"),
                source_authority=row.get("source_authority") or "IRSA",
                source_url=row.get("source_url") or "",
                device_code=row.get("device_code") or "",
            ))
    return days


def load_process_series(runtime: OtRuntime, db: Optional[Session] = None) -> int:
    """Load water_ot_process_days into the runtime. Official observation rows are not written."""
    own = db is None
    session = db
    days = []
    try:
        if session is None:
            if SessionLocal is None:
                session = None
            else:
                session = SessionLocal()
        if session is not None:
            rows = session.execute(
                select(WaterOtProcessDay).order_by(WaterOtProcessDay.observed_on, WaterOtProcessDay.asset_id)
            ).scalars().all()
            from ot_runtime.series import OfficialDay
            days = [
                OfficialDay(
                    observed_on=row.observed_on,
                    asset_id=int(row.asset_id),
                    level_ft=row.level_ft,
                    inflow_cusecs=row.inflow_cusecs,
                    outflow_cusecs=row.outflow_cusecs,
                    discharge_cusecs=row.discharge_cusecs,
                    canal_offtake_cusecs=float(row.canal_offtake_cusecs or 0),
                    gate_pct_derived=row.gate_pct_derived,
                    source_authority=row.source_authority,
                    source_url=row.source_url or "",
                    device_code=row.device_code,
                )
                for row in rows
            ]
    except Exception as exc:
        logger.warning("Soft OT process table not loaded: %s", exc)
        days = []
    finally:
        if own and session is not None:
            session.close()
    if not days:
        days = _days_from_csv()
    if not days:
        return 0
    return runtime.load_series(days)


def sync_process_days(db: Session) -> int:
    """Add official IRSA/FFD days that the replay table does not have yet.

    These days used to come only from a script run by hand, so the replay
    stopped on 24 December while newer IRSA days were already stored. A stored
    row changes only if it held no flow at all. Returns the rows written.
    """
    from ot_runtime.series import BARRAGE_ASSET_IDS, OfficialDay, complete_day

    rows = db.execute(text("""
        SELECT DISTINCT ON (day, o.asset_id)
               (o.observed_at AT TIME ZONE 'UTC')::date AS day, o.asset_id, o.water_level_ft,
               o.inflow_cusecs, o.outflow_cusecs, o.discharge_cusecs, o.source_authority, c.canals
        FROM aquavision.water_observations o
        LEFT JOIN (
            SELECT asset_id, (observed_at AT TIME ZONE 'UTC')::date AS canal_day,
                   COALESCE(MAX(discharge_cusecs) FILTER (WHERE is_aggregate),
                            SUM(discharge_cusecs) FILTER (WHERE NOT is_aggregate)) AS canals
            FROM aquavision.water_canal_observations GROUP BY 1, 2
        ) c ON c.asset_id = o.asset_id AND c.canal_day = (o.observed_at AT TIME ZONE 'UTC')::date
        WHERE o.source_authority IN ('IRSA', 'FFD/PMD') AND o.data_origin = 'REAL'
          AND COALESCE(o.inflow_cusecs, o.outflow_cusecs, CASE WHEN o.asset_id = 9 THEN o.discharge_cusecs END) IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM aquavision.water_ot_process_days p
                          WHERE p.asset_id = o.asset_id
                            AND p.observed_on = (o.observed_at AT TIME ZONE 'UTC')::date
                            AND COALESCE(p.inflow_cusecs, p.outflow_cusecs,
                                         CASE WHEN p.asset_id = 9 THEN p.discharge_cusecs END) IS NOT NULL)
        ORDER BY day, o.asset_id, o.source_priority, o.id DESC
    """)).mappings().all()

    new = []
    for r in rows:
        asset_id = int(r["asset_id"])
        if asset_id not in DEVICE_BY_ASSET:
            continue
        inflow, outflow, level, discharge = (
            None if r[k] is None else float(r[k])
            for k in ("inflow_cusecs", "outflow_cusecs", "water_level_ft", "discharge_cusecs")
        )
        is_irsa = r["source_authority"] == "IRSA"
        canals = r["canals"]
        if canals is None and asset_id in BARRAGE_ASSET_IDS and inflow is not None and outflow is not None:
            # FFD prints no canal figure and older IRSA days have none stored.
            # At the barrages the water that does not pass downstream is what
            # the canals took.
            canals = max(0.0, inflow - outflow)
        day = complete_day(OfficialDay(
            observed_on=r["day"], asset_id=asset_id, level_ft=level,
            inflow_cusecs=inflow, outflow_cusecs=outflow, discharge_cusecs=discharge,
            canal_offtake_cusecs=float(canals or 0),
            source_authority="IRSA" if is_irsa else "FFD",
            source_url=(f"http://pakirsa.gov.pk/Doc/Data{r['day']:%d-%m-%Y}.pdf" if is_irsa
                        else "https://ffd.pmd.gov.pk/bulletin/bulletin"),
        ))
        new.append({**day.as_csv_row(), "observed_on": r["day"]})
    if new:
        from sqlalchemy.dialects.postgresql import insert
        stmt = insert(WaterOtProcessDay).values(new)
        db.execute(stmt.on_conflict_do_update(
            index_elements=["observed_on", "asset_id"],
            set_={k: stmt.excluded[k] for k in new[0] if k not in ("observed_on", "asset_id")},
        ))
        db.commit()
        logger.info("Soft OT replay: %s official rows written", len(new))
    return len(new)


def refresh_series(runtime: OtRuntime, db: Session) -> bool:
    """Reload the replay when the scheduler has added official days.

    A replay standing on the latest day moves on to the new latest day; any
    other position is kept.
    """
    if not runtime.series_loaded:
        return False
    days = db.execute(select(func.count(func.distinct(WaterOtProcessDay.observed_on)))).scalar() or 0
    if days <= len(runtime.dates) or not _TICK_LOCK.acquire(blocking=False):
        return False
    try:
        at_latest = runtime.cursor == runtime.dates[-1]
        load_process_series(runtime, db=db)
        if at_latest:
            runtime.goto(runtime.dates[-1])
        return True
    finally:
        _TICK_LOCK.release()


def reset_to_official(asset_id: Optional[int] = None, db: Optional[Session] = None) -> Dict[str, Any]:
    """Put one station, or every station, back on the official day and close its OT alerts."""
    with _TICK_LOCK:
        own = db is None
        session = db or SessionLocal()
        try:
            runtime = get_runtime(db=session)
            targets = [asset_id] if asset_id else [
                spec.asset_id for spec in DEVICE_CATALOG
                if runtime.modes.get(spec.asset_id) == "SCENARIO" or runtime._interlock_reasons(spec)
            ]
            for target in targets:
                runtime.reset_to_official(target)
                device = _catalog_ids(session).get(DEVICE_BY_ASSET[target].device_code)
                if device:
                    session.add(WaterOtCommand(
                        device_id=device[0], asset_id=target, tag_name="reset", value=None,
                        action="RESET", actor="virtual-hmi", notes="Back to the official day",
                    ))
            save_runtime_state(runtime, session)
            session.commit()
            _evaluate_ot_alerts_if_changed(runtime.process_view(), session)
            invalidate_flood_territory()
            return {"ok": True, "reset": targets, "coverage": runtime.coverage()}
        finally:
            if own:
                session.close()


def restore_runtime_state(runtime: OtRuntime, db: Optional[Session] = None) -> bool:
    own = db is None
    session = db
    try:
        if session is None:
            if SessionLocal is None:
                return False
            session = SessionLocal()
        row = session.get(WaterOtRuntimeState, 1)
        if row is None or not row.state_json:
            return False
        runtime.restore_state(row.state_json)
        return True
    except Exception as exc:
        logger.warning("Soft OT state restore skipped: %s", exc)
        return False
    finally:
        if own and session is not None:
            session.close()


def save_runtime_state(runtime: OtRuntime, db: Session, divergences: Optional[List[Dict[str, Any]]] = None) -> None:
    global _LAST_SAVED_STATE, _STATE_ROW_EXISTS
    state = runtime.export_state()
    # Holding the latest day with no operator action leaves the state as it
    # was; re-saving it cost several round trips to the remote database.
    if state != _LAST_SAVED_STATE:
        now = datetime.now(timezone.utc)
        if _STATE_ROW_EXISTS:
            db.execute(
                update(WaterOtRuntimeState)
                .where(WaterOtRuntimeState.id == 1)
                .values(cursor_date=runtime.cursor, state_json=state, updated_at=now)
            )
        else:
            row = db.get(WaterOtRuntimeState, 1)
            if row is None:
                row = WaterOtRuntimeState(id=1)
                db.add(row)
            row.cursor_date = runtime.cursor
            row.state_json = state
            row.updated_at = now
            _STATE_ROW_EXISTS = True
        catalog = _catalog_ids(db)
        changed: Dict[int, tuple] = {}
        changed_codes: Dict[str, tuple] = {}
        for spec in DEVICE_CATALOG:
            entry = catalog.get(spec.device_code)
            if entry is None:
                continue
            plc = runtime.plcs.get(spec.asset_id)
            flags = (state.get("faults") or {}).get(str(spec.asset_id)) or []
            columns = (
                runtime.modes.get(spec.asset_id, "TRACK"),
                None if plc is None else plc.gate_cmd_pct,
                ",".join(flags) or None,
            )
            if _LAST_DEVICE_COLUMNS.get(spec.device_code) == columns:
                continue
            changed[entry[0]] = columns
            changed_codes[spec.device_code] = columns
        if changed:
            # One UPDATE for every changed device; tracked gates move each day.
            ids = list(changed)
            gates = {i: c[1] for i, c in changed.items() if c[1] is not None}
            values: Dict[str, Any] = {
                "control_mode": case({i: c[0] for i, c in changed.items()}, value=WaterOtDevice.id),
                "fault_state": case(
                    {i: c[2] for i, c in changed.items()},
                    value=WaterOtDevice.id,
                    else_=WaterOtDevice.fault_state,
                ),
            }
            if gates:
                values["gate_cmd_pct"] = case(gates, value=WaterOtDevice.id, else_=WaterOtDevice.gate_cmd_pct)
            db.execute(update(WaterOtDevice).where(WaterOtDevice.id.in_(ids)).values(**values))
            _LAST_DEVICE_COLUMNS.update(changed_codes)
        _LAST_SAVED_STATE = state
    for item in divergences or []:
        observed = item.get("observed_on")
        if not observed:
            continue
        # A scenario held on the latest day yields the same divergence every
        # tick; keep one row per distinct state instead of one per tick.
        signature = (
            str(observed)[:10],
            item.get("official_outflow"),
            item.get("scenario_outflow"),
            item.get("scenario_gate_pct"),
            item.get("reason"),
        )
        asset_key = int(item["asset_id"])
        if _LAST_DIVERGENCE.get(asset_key) == signature:
            continue
        _LAST_DIVERGENCE[asset_key] = signature
        db.add(WaterOtDivergence(
            asset_id=int(item["asset_id"]),
            observed_on=observed if isinstance(observed, date) else date.fromisoformat(str(observed)[:10]),
            official_outflow=item.get("official_outflow"),
            scenario_outflow=item.get("scenario_outflow"),
            official_gate_pct=item.get("official_gate_pct"),
            scenario_gate_pct=item.get("scenario_gate_pct"),
            reason=item.get("reason"),
        ))
        note = item.get("canal_note")
        if not note:
            continue
        observed_on = observed if isinstance(observed, date) else date.fromisoformat(str(observed)[:10])
        db.execute(text("""
            UPDATE aquavision.water_channel_condition AS c
            SET notes = :note
            FROM aquavision.water_channels AS ch
            WHERE c.channel_id = ch.id
              AND ch.feeds_from_asset_id = :asset_id
              AND c.method = 'GAUGE_DISCHARGE'
              AND c.observed_week = :week
        """), {
            "note": note,
            "asset_id": int(item["asset_id"]),
            "week": _week_start(observed_on),
        })


def ot_report_section(runtime: Optional[OtRuntime] = None) -> Dict[str, Any]:
    runtime = runtime or get_runtime(auto_anchor=True)
    devices = []
    for row in runtime.process_view():
        devices.append({
            "device_code": row["device_code"],
            "asset_id": row["asset_id"],
            "mode": row["mode"],
            "official_on": row["official_on"],
            "interlock_reasons": row["interlock_reasons"],
            "official_outflow": row["official_outflow"],
            "scenario_outflow": row["scenario_outflow"],
            "comms_ok": row["comms_ok"],
        })
    section = {
        "title": "Soft OT",
        "coverage": runtime.coverage(),
        "devices": devices,
        "open_interlocks": [d for d in devices if d["interlock_reasons"]],
        "scenarios": [d for d in devices if d["mode"] == "SCENARIO"],
    }
    try:
        report_dir = Path(__file__).resolve().parents[2] / "data" / "reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
        path = report_dir / f"ot-section-{stamp}.txt"
        lines = [
            "Soft OT section",
            f"Days loaded: {section['coverage'].get('days')}",
            f"Cursor: {section['coverage'].get('cursor')}",
            f"Last official day: {section['coverage'].get('last')}",
        ]
        for device in devices:
            if device["mode"] != "SCENARIO" and not device["interlock_reasons"]:
                continue
            lines.append(
                f"{device['device_code']} {device['mode']} official={device['official_on']} "
                f"outflow {device['official_outflow']} -> {device['scenario_outflow']} "
                f"interlocks={','.join(device['interlock_reasons']) or 'none'}"
            )
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        section["file_path"] = str(path)
    except Exception as exc:
        logger.warning("OT report section file skipped: %s", exc)
        section["file_path"] = None
    return section


def _ot_alert_key(rows: List[Dict[str, Any]]) -> tuple:
    """What evaluate_ot_process acts on: which OT alerts should be open."""
    from ot_runtime.series import ot_alert_candidates

    return tuple(sorted(
        (int(c["asset_id"]), c["alert_type"], bool(c.get("active")))
        for c in ot_alert_candidates(rows)
    ))


def _evaluate_ot_alerts_if_changed(rows: List[Dict[str, Any]], db: Optional[Session] = None) -> Optional[Dict[str, Any]]:
    """Open/resolve OT alerts only when the set of active conditions changed.

    Re-running it every tick cost a query per asset and alert type against the
    remote database even when nothing had changed.
    """
    global _LAST_OT_ALERT_KEY
    key = _ot_alert_key(rows)
    if key == _LAST_OT_ALERT_KEY:
        return None
    from infrastructure.thresholds.engine import evaluate_ot_process

    # Reuse the tick's session: a fresh one opens a new TLS connection to
    # the remote database, which took seconds.
    outcome = evaluate_ot_process(rows, db=db)
    _LAST_OT_ALERT_KEY = key
    return outcome


def _reset_tick_memos() -> None:
    global _LAST_OT_ALERT_KEY, _LAST_SAVED_STATE
    _LAST_OT_ALERT_KEY = None
    _LAST_SAVED_STATE = None
    _LAST_TAG_VALUES.clear()
    _LAST_DIVERGENCE.clear()
    _LAST_DEVICE_COLUMNS.clear()


def run_ot_tick(evaluate_thresholds: bool = True) -> Dict[str, Any]:
    with _TICK_LOCK:
        db = SessionLocal()
        try:
            seeded = seed_ot_catalog(db)
            runtime = get_runtime(db=db)
            cursor_before = runtime.cursor
            result = runtime.tick()
            tags_written = persist_tick_tags(db, runtime, result.sim_time)
            try:
                save_runtime_state(runtime, db, result.divergences)
            except Exception as exc:
                logger.warning("Soft OT state save skipped: %s", exc)
            db.commit()
            published = publish_soft_ot_readings(
                result.published, db=db, evaluate_thresholds=evaluate_thresholds
            )
            alerts = None
            if evaluate_thresholds:
                try:
                    alerts = _evaluate_ot_alerts_if_changed(runtime.process_view(), db)
                except Exception as exc:
                    logger.warning("OT process alerts skipped: %s", exc)
            coverage = runtime.coverage()
            advanced = cursor_before is not None and runtime.cursor != cursor_before
            return {
                "seeded_devices": seeded,
                "ticks": runtime.ticks,
                "sim_time": result.sim_time.isoformat(),
                "cursor": result.cursor,
                "advanced": advanced,
                "holding_latest": bool(coverage.get("holding_latest")),
                "coverage": coverage,
                "device_count": len(result.devices),
                "tag_values_written": tags_written,
                "publish": published,
                "ot_alerts": alerts,
                "devices": result.devices,
                "divergences": result.divergences,
            }
        finally:
            db.close()


def rewind_ot_replay(db: Optional[Session] = None, target: Optional[date] = None) -> Dict[str, Any]:
    """Move the replay to `target`, or back to the first official day.

    Faults, setpoints and scenario modes are left as they are.
    """
    with _TICK_LOCK:
        own = db is None
        session = db or SessionLocal()
        try:
            runtime = get_runtime(db=session)
            if not (runtime.goto(target) if target else runtime.rewind()):
                return {"ok": False, "reason": "No official series loaded", "coverage": runtime.coverage()}
            _reset_tick_memos()
            save_runtime_state(runtime, session)
            session.commit()
            invalidate_flood_territory()
            return {"ok": True, "cursor": runtime.cursor.isoformat(), "coverage": runtime.coverage()}
        finally:
            if own:
                session.close()

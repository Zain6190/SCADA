# infrastructure/ingestion/ffd_ingest.py
# Ingest FFD/PMD flood bulletin data into the database.
# Pipeline: scrape FFD → validate → match to assets → store observations.
# Includes raw HTML archival for re-parseability.

import hashlib
import logging
from datetime import date, datetime, timezone
from pathlib import Path
from typing import List, Dict

from sqlalchemy import select

from infrastructure.db.engine import SessionLocal
from infrastructure.db.models import (
    WaterSource, WaterAsset, WaterFFDObservation, RawSourceRecord,
    WaterObservationQuarantine, DataQualityLog,
)
from infrastructure.ingestion.pmd_scraper import PMDScraper, PMDObservation
from infrastructure.ingestion.validators import build_quarantine_record, validate_observation

logger = logging.getLogger("aquavision.ffd_ingest")


def _reanchor_soft_ot(reason: str) -> dict:
    try:
        from infrastructure.ot.persist import reanchor_soft_ot_from_ingest
        return reanchor_soft_ot_from_ingest(reason)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Soft OT re-anchor after %s failed: %s", reason, exc)
        return {"applied": False, "error": str(exc)}

FFD_ARCHIVE_DIR = Path(__file__).parent / "raw_archive" / "ffl"


def _get_or_create_source(db) -> WaterSource:
    """Get or create FFD/PMD source."""
    source = db.execute(
        select(WaterSource).where(WaterSource.authority == "FFD/PMD")
    ).scalar_one_or_none()
    if not source:
        source = WaterSource(
            authority="FFD/PMD",
            source_url="https://ffd.pmd.gov.pk",
            source_type="HTML_BULLETIN",
            update_frequency="DAILY",
            description="Pakistan Meteorological Department - Flood Forecasting Division",
        )
        db.add(source)
        db.flush()
    return source


# Parser canonical name -> seeded water_assets.canonical_name where they differ.
ASSET_ALIASES = {"Kalabagh (Indus)": "Kalabagh"}


def _get_asset_id(db, canonical_name: str) -> int:
    """Get asset ID by canonical name (with known aliases)."""
    for name in (canonical_name, ASSET_ALIASES.get(canonical_name)):
        if not name:
            continue
        asset = db.execute(
            select(WaterAsset).where(WaterAsset.canonical_name == name)
        ).scalar_one_or_none()
        if asset:
            return asset.id
    return None


def ingest_ffd_bulletin(target_date: date = None, interactive: bool = False) -> dict:
    """Full pipeline: scrape FFD → archive raw HTML → validate → match assets → store.
    
    Returns summary dict with counts. `interactive` shortens the HTTP retry
    backoff so the dashboard button cannot hang for minutes.
    """
    # target_date is an EXPECTATION only. The stored date is always the
    # bulletin date printed on the page; a mismatch fails honestly below
    # instead of stamping the requested/today's date on a stale bulletin.
    requested_date = target_date

    # 1. Scrape FFD bulletin
    scraper = PMDScraper()
    try:
        html = scraper.fetch_bulletin_page(
            attempts=(1 if interactive else 3),
            wait_seconds=(2.0 if interactive else 60.0),
        )
        observations = scraper.parse_flood_bulletin(html, requested_date)
        fetch_status = "SUCCESS"
    except Exception as e:
        logger.error(f"Failed to scrape FFD: {e}")
        return {
            "date": str(requested_date) if requested_date else None,
            "error": str(e),
            "parsed": 0,
            "stored": 0,
            "skipped": 0,
            "invalid": 0,
            "duplicate": False,
            "fetch_status": "FAILED",
        }
    finally:
        scraper.close()
    
    if not observations:
        logger.warning("No observations parsed from FFD bulletin")
        return {
            "date": str(requested_date) if requested_date else None,
            "parsed": 0,
            "stored": 0,
            "skipped": 0,
            "invalid": 0,
            "duplicate": False,
            "fetch_status": fetch_status,
        }
    
    target_date = observations[0].observed_at  # bulletin date, never today

    # 2. Archive raw HTML
    content_hash = hashlib.sha256(html.encode()).hexdigest()
    FFD_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    archive_path = FFD_ARCHIVE_DIR / f"FFD_{target_date.strftime('%d-%m-%Y')}.html"
    archive_path.write_text(html, encoding="utf-8")
    logger.info(f"Archived FFD HTML to {archive_path}")
    
    # 3. Store in database
    with SessionLocal() as db:
        source = _get_or_create_source(db)
        
        # Check for duplicate (same hash + date)
        existing_raw = db.execute(
            select(RawSourceRecord).where(
                RawSourceRecord.source_id == source.id,
                RawSourceRecord.source_date == target_date,
                RawSourceRecord.content_hash == content_hash,
            )
        ).scalar_one_or_none()

        if existing_raw:
            logger.info(f"Duplicate FFD bulletin detected (hash={content_hash[:16]}...), skipping ingestion for {target_date}")
            db.commit()
            return {
                "date": str(target_date),
                "parsed": len(observations),
                "stored": 0,
                "skipped": len(observations),
                "invalid": 0,
                "fetch_status": fetch_status,
                "duplicate": True,
            }
        
        # Archive raw record
        raw_record = RawSourceRecord(
            source_id=source.id,
            retrieved_at=datetime.now(timezone.utc),
            source_date=target_date,
            file_name=f"FFD_Bulletin_{target_date.strftime('%d-%m-%Y')}.html",
            content_hash=content_hash,
            raw_content=html.encode("utf-8"),
            parser_version="pmd_scraper_v2.0",
            record_count=len(observations),
        )
        db.add(raw_record)
        db.flush()
        
        stored = 0
        skipped = 0
        invalid = 0
        skipped_stations = []

        for obs in observations:
            asset_id = _get_asset_id(db, obs.station_name)

            if asset_id is None:
                logger.info(f"Station '{obs.station_name}' has no water_assets row, skipping (seed it to store)")
                skipped += 1
                skipped_stations.append(obs.station_name)
                continue

            # Check for existing observation (idempotent)
            existing = db.execute(
                select(WaterFFDObservation).where(
                    WaterFFDObservation.asset_id == asset_id,
                    WaterFFDObservation.observed_at == target_date,
                    WaterFFDObservation.source_id == source.id,
                )
            ).scalar_one_or_none()

            if existing:
                skipped += 1
                continue

            # Sanity validation before store: impossible values are quarantined
            row = {
                "water_level_ft": None,  # bulletin prints no gauge level
                "discharge_cusecs": obs.discharge_cusecs,
            }
            validation = validate_observation(row, asset_id, source_date=target_date)
            if validation.quality_status == "INVALID":
                quarantine = build_quarantine_record(
                    row, asset_id, validation,
                    source_record_id=raw_record.id,
                    parser_version="pmd_scraper_v2.0",
                )
                if quarantine:
                    db.add(WaterObservationQuarantine(
                        asset_id=quarantine.asset_id,
                        source_record_id=quarantine.source_record_id,
                        raw_payload=quarantine.raw_payload,
                        parsed_values=quarantine.parsed_values,
                        failure_reason=quarantine.failure_reason,
                        field_name=quarantine.field_name,
                        raw_value=quarantine.raw_value,
                        parser_version=quarantine.parser_version,
                        data_status=quarantine.data_status,
                    ))
                for v in validation.violations:
                    db.add(DataQualityLog(
                        asset_id=asset_id,
                        check_type=v.get("check", "UNKNOWN"),
                        field_name=v.get("field", "unknown"),
                        raw_value=float(v["raw_value"]) if v.get("raw_value") not in (None, "") else None,
                        quality_status="INVALID",
                        details=v.get("detail", ""),
                        source_record_id=raw_record.id,
                    ))
                invalid += 1
                logger.warning(
                    f"FFD {obs.station_name}: INVALID observation quarantined - "
                    f"{[v['detail'] for v in validation.violations]}"
                )
                continue
            if validation.quality_status not in ("VALID",):
                logger.warning(
                    f"FFD {obs.station_name}: quality={validation.quality_status} "
                    f"warnings={validation.warnings}"
                )

            # Store observation
            ffd_obs = WaterFFDObservation(
                asset_id=asset_id,
                source_id=source.id,
                station_name=obs.station_name,
                river_name=obs.river,
                observed_at=target_date,
                gauge_level_ft=None,
                outflow_cusecs=obs.outflow_cusecs,
                discharge_cusecs=obs.discharge_cusecs,
                flood_status=obs.flood_status,
                forecast_trend=obs.forecast_trend,
                bulletin_url="https://ffd.pmd.gov.pk/bulletin/bulletin",
                content_hash=content_hash,
                data_status="FORECAST_FFD",
            )
            db.add(ffd_obs)
            stored += 1
            logger.info(f"Stored FFD: {obs.station_name} - inflow={obs.inflow_cusecs}, outflow={obs.outflow_cusecs} cusecs, status={obs.flood_status}")
        
        db.commit()
    
    # 4. Backfill missing inflow using physics
    try:
        from scripts.backfill_inflow import backfill_all_assets
        with SessionLocal() as db:
            bf_result = backfill_all_assets(db)
            logger.info(f"Inflow backfill: {bf_result.get('backfilled', 0)} estimated")
    except Exception as e:
        logger.warning(f"Inflow backfill failed (non-fatal): {e}")
    
    # 5. Run threshold engine for FFD status
    try:
        from infrastructure.thresholds.engine import evaluate_all_assets
        threshold_result = evaluate_all_assets()
        logger.info(f"FFD threshold evaluation: {threshold_result.get('new_alerts', 0)} new alerts")
    except Exception as e:
        logger.warning(f"Threshold engine failed (non-fatal): {e}")
    
    return {
        "date": str(target_date),
        "parsed": len(observations),
        "stored": stored,
        "skipped": skipped,
        "invalid": invalid,
        "fetch_status": fetch_status,
        "bulletin_date": str(target_date),
        "duplicate": stored == 0 and skipped > 0,
        "skipped_stations": skipped_stations,
        "ot_anchor": _reanchor_soft_ot("ffd-ingest"),
    }


def get_ffd_status_for_asset(asset_id: int, target_date: date = None) -> dict:
    """Get FFD status for a specific asset."""
    if target_date is None:
        target_date = date.today()
    
    with SessionLocal() as db:
        obs = db.execute(
            select(WaterFFDObservation).where(
                WaterFFDObservation.asset_id == asset_id,
                WaterFFDObservation.observed_at == target_date,
            ).order_by(WaterFFDObservation.created_at.desc())
        ).scalar_one_or_none()
        
        if not obs:
            return {"status": "NO_DATA"}
        
        return {
            "status": "OK",
            "station_name": obs.station_name,
            "river_name": obs.river_name,
            "gauge_level_ft": float(obs.gauge_level_ft) if obs.gauge_level_ft else None,
            "outflow_cusecs": float(obs.outflow_cusecs) if getattr(obs, "outflow_cusecs", None) else None,
            "discharge_cusecs": float(obs.discharge_cusecs) if obs.discharge_cusecs else None,
            "flood_status": obs.flood_status,
            "forecast_trend": obs.forecast_trend,
            "observed_at": str(obs.observed_at),
        }


if __name__ == "__main__":
    import sys, io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    
    result = ingest_ffd_bulletin()
    print(f"\nFFD Ingestion result: {result}")

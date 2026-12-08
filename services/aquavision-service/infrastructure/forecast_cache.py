"""Process-local cache for forecast responses.

/v2/predict and /ml/predictions rebuild features and run every model on each
request (4-8 s warm on the cloud DB), yet their output only changes when new
observations land or a pipeline (retrain, weather/GEE refresh, ingest)
finishes. Entries are keyed by request + a cheap data fingerprint, so any such
change invalidates them immediately; a TTL bounds staleness from anything the
fingerprint does not see (e.g. utcnow-relative features).
"""
import threading
import time
from typing import Any, Hashable, Optional, Tuple

from sqlalchemy import text

FORECAST_CACHE_SECONDS = 600.0
_MAX_ENTRIES = 256

_lock = threading.Lock()
_entries: dict = {}

_FINGERPRINT_SQL = text(
    """
    SELECT (SELECT COUNT(*) FROM aquavision.water_observations),
           (SELECT MAX(id) FROM aquavision.water_observations),
           (SELECT MAX(completed_at) FROM aquavision.pipeline_runs
             WHERE status IN ('SUCCESS', 'PARTIAL_SUCCESS'))
    """
)


def data_fingerprint(session) -> Optional[Tuple]:
    """Observation count/max id + newest successful pipeline run; None if unavailable."""
    try:
        row = tuple(session.execute(_FINGERPRINT_SQL).one())
        if len(row) != 3 or row[1] is None:
            return None
        return tuple(str(v) for v in row)
    except Exception:
        try:
            session.rollback()
        except Exception:
            pass
        return None


def get(key: Hashable, fingerprint: Optional[Tuple]) -> Any:
    if fingerprint is None:
        return None
    with _lock:
        hit = _entries.get(key)
    if hit is None:
        return None
    expires_at, fp, value = hit
    if fp != fingerprint or time.monotonic() >= expires_at:
        return None
    return value


def put(key: Hashable, fingerprint: Optional[Tuple], value: Any) -> Any:
    if fingerprint is None:
        return value
    with _lock:
        if len(_entries) >= _MAX_ENTRIES and key not in _entries:
            _entries.pop(next(iter(_entries)))
        _entries[key] = (time.monotonic() + FORECAST_CACHE_SECONDS, fingerprint, value)
    return value


def clear() -> None:
    with _lock:
        _entries.clear()

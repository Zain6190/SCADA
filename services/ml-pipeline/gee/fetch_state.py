"""When the raw feature CSV was last really fetched from GEE.

A file's mtime changes when it is copied or baked into an image, so it proves
nothing. After a successful fetch the pipeline writes a small file next to the
CSV with the fetch time and the CSV's hash. If the CSV is ever swapped for
another copy the hash no longer matches and the fetch time counts as unknown.
"""
from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def _state_path(csv_path: Path) -> Path:
    return csv_path.with_suffix(".fetch.json")


@contextmanager
def atomic_write(path: Path):
    """Write to a temp file and swap it in, so a crash never leaves half a CSV."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", newline="", encoding="utf-8") as fh:
            yield fh
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def record_fetch(csv_path: Path, fetched_at: datetime) -> None:
    state = {
        "fetched_at": fetched_at.astimezone(timezone.utc).isoformat(),
        "sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
    }
    with atomic_write(_state_path(csv_path)) as fh:
        json.dump(state, fh)


def last_fetch(csv_path: Path) -> datetime | None:
    """Time of the fetch that produced this exact CSV, or None if unknown."""
    try:
        state = json.loads(_state_path(csv_path).read_text(encoding="utf-8"))
        if state["sha256"] != hashlib.sha256(csv_path.read_bytes()).hexdigest():
            return None
        return datetime.fromisoformat(state["fetched_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None

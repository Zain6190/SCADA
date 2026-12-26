"""The one place that knows where the GEE service-account key is.

The pipeline's credential check and every fetcher use this module, so they can
never disagree. The key path comes from GEE_SERVICE_ACCOUNT_FILE; without it,
gee/service-account.json (gitignored, never copied into the Docker image).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_KEY = Path(__file__).resolve().parent / "service-account.json"
DEFAULT_PROJECT = "ibcp-scada-504513"


def key_path() -> Path:
    return Path(os.getenv("GEE_SERVICE_ACCOUNT_FILE") or DEFAULT_KEY)


def project() -> str:
    return os.getenv("GEE_PROJECT") or DEFAULT_PROJECT


def credential_problem() -> str | None:
    """Why the key cannot be used, or None when it looks usable.

    Never includes any of the file's content.
    """
    path = key_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return f"no GEE service-account key at {path}"
    except (OSError, ValueError) as exc:
        return f"GEE service-account key at {path} is unreadable ({type(exc).__name__})"
    if not isinstance(data, dict) or not data.get("client_email") or not data.get("private_key"):
        return f"file at {path} is not a GEE service-account key"
    return None


def initialize() -> None:
    """Sign in to Earth Engine with the service account."""
    problem = credential_problem()
    if problem:
        raise RuntimeError(problem)
    import ee

    try:
        login = ee.ServiceAccountCredentials(
            None, key_data=key_path().read_text(encoding="utf-8"))
    except Exception as exc:
        # Google's error text can contain the whole key file, and stage output
        # ends up in logs and on the Pipelines page. Report only the type.
        reason = type(exc).__name__
    else:
        ee.Initialize(login, project=project())
        return
    # raised outside the except block so the original error is not chained
    raise RuntimeError(f"GEE service-account key at {key_path()} was rejected ({reason})")

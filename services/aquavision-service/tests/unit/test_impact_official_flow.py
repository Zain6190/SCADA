"""Calculate Impact starts from the official flow, not from a leftover what-if."""
from datetime import datetime
from types import SimpleNamespace as NS

from infrastructure.db import engine as db
from infrastructure.thresholds.engine import official_observation_sql
from presentation.http.routers import impact


class Conn:
    asked = ""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params):
        Conn.asked = str(query)
        row = {"inflow_cusecs": 17755, "discharge_cusecs": None, "observed_at": datetime(2026, 12, 29)}
        return NS(mappings=lambda: NS(first=lambda: row))


def test_only_official_rows_are_read(monkeypatch):
    monkeypatch.setattr(db, "engine", NS(connect=Conn))
    assert impact.get_latest_flow(3)["effective_flow"] == 17755
    assert official_observation_sql() in Conn.asked

"""Add the append-only forecast_ledger.

Revision ID: 021
Revises: 020
"""
from pathlib import Path

from alembic import op

revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parents[2] / "db" / "forecast_ledger.sql"


def upgrade() -> None:
    op.execute(_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS aquavision.forecast_ledger")
    op.execute("DROP FUNCTION IF EXISTS aquavision.forecast_ledger_is_append_only()")

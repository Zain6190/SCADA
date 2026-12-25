"""Add highflow_probability to water_asset_forecasts (WP2 band-overlap score).

Revision ID: 019
Revises: 018
Create Date: 2026-10-08
"""
from alembic import op

revision = "019"
down_revision = "018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE IF EXISTS aquavision.water_asset_forecasts
        ADD COLUMN IF NOT EXISTS highflow_probability DOUBLE PRECISION
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE IF EXISTS aquavision.water_asset_forecasts
        DROP COLUMN IF EXISTS highflow_probability
    """)

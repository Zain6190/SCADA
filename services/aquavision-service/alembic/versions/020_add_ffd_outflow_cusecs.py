"""Add outflow_cusecs to water_ffd_observations.

The FFD bulletin prints Inflow/Outflow in thousands of cusecs and no gauge
level; outflow was historically stored in gauge_level_ft. New rows store
gauge_level_ft=NULL and outflow here. Existing rows are NOT rewritten by
this migration - fake-fresh/gauge cleanup is a separate, approved data
operation (Neon branch + counts first).

Revision ID: 020
Revises: 019
"""
from alembic import op

revision = "020"
down_revision = "019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE IF EXISTS aquavision.water_ffd_observations
        ADD COLUMN IF NOT EXISTS outflow_cusecs NUMERIC
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE IF EXISTS aquavision.water_ffd_observations
        DROP COLUMN IF EXISTS outflow_cusecs
    """)

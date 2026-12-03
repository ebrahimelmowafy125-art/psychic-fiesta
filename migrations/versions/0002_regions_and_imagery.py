"""regions (kind, owner, km2) and imagery bookkeeping (stage, source)

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-24
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("areas", sa.Column("kind", sa.String(20), nullable=False, server_default="aoi"))
    op.add_column("areas", sa.Column("area_km2", sa.Float, nullable=True))
    op.add_column("areas", sa.Column("created_by_id", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_areas_kind", "areas", ["kind"])
    op.add_column("scans", sa.Column("stage", sa.String(30), nullable=True))
    op.add_column("scans", sa.Column("source", sa.String(30), nullable=False, server_default="manual"))


def downgrade():
    op.drop_column("scans", "source")
    op.drop_column("scans", "stage")
    op.drop_index("ix_areas_kind", "areas")
    op.drop_column("areas", "created_by_id")
    op.drop_column("areas", "area_km2")
    op.drop_column("areas", "kind")

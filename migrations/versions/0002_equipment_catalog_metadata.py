"""Add per-equipment catalog metadata."""
from alembic import op
import sqlalchemy as sa


revision = "0002_equipment_catalog_metadata"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("equipment")}
    if "capacity_mw" not in columns:
        op.add_column("equipment", sa.Column("capacity_mw", sa.Float(), nullable=True))
    if "nominal_kv" not in columns:
        op.add_column("equipment", sa.Column("nominal_kv", sa.Float(), nullable=True))


def downgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("equipment")}
    if "nominal_kv" in columns:
        op.drop_column("equipment", "nominal_kv")
    if "capacity_mw" in columns:
        op.drop_column("equipment", "capacity_mw")
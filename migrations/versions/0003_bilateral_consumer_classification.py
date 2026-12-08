"""Rename bilateral GenCo classification to bilateral consumer."""
from alembic import op
import sqlalchemy as sa


revision = "0003_bilateral_consumer_classification"
down_revision = "0002_equipment_catalog_metadata"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(sa.text(
        "UPDATE stations SET classification = 'bilateral_consumer' "
        "WHERE classification = 'bilateral_genco'"
    ))


def downgrade():
    op.execute(sa.text(
        "UPDATE stations SET classification = 'bilateral_genco' "
        "WHERE classification = 'bilateral_consumer'"
    ))
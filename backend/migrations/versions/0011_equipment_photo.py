"""Store optional equipment photos."""

import sqlalchemy as sa
from alembic import op

revision = "0011_equipment_photo"
down_revision = "0010_inspection_idempotency"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("equipment", sa.Column("photo_content", sa.LargeBinary(), nullable=True))
    op.add_column("equipment", sa.Column("photo_media_type", sa.String(20), nullable=True))


def downgrade():
    op.drop_column("equipment", "photo_media_type")
    op.drop_column("equipment", "photo_content")

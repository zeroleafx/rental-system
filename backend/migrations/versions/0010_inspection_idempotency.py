"""Preserve inspection request keys without rewriting historical records."""

from alembic import op
import sqlalchemy as sa

revision = "0010_inspection_idempotency"
down_revision = "0009_admin_permissions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("inspections", sa.Column("request_key", sa.String(36), nullable=True))
    op.create_index("ix_inspections_request_key", "inspections", ["request_key"], unique=True)


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM inspections WHERE request_key IS NOT NULL")):
        raise RuntimeError("Cannot downgrade: inspection request keys exist.")
    op.drop_index("ix_inspections_request_key", table_name="inspections")
    with op.batch_alter_table("inspections") as batch:
        batch.drop_column("request_key")

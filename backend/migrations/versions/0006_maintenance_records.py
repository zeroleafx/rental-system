"""Add explicitly recorded servicing and configurable category policies."""
from alembic import op
import sqlalchemy as sa

revision = "0006_maintenance_records"
down_revision = "0005_maintenance_cycle"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "maintenance_records",
        sa.Column("maintenance_id", sa.Integer(), primary_key=True),
        sa.Column("unit_id", sa.Integer(), sa.ForeignKey("equipment_units.unit_id"), nullable=False),
        sa.Column("performed_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("serviced_at", sa.DateTime(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.UniqueConstraint("unit_id", "serviced_at", name="uq_maintenance_unit_time"),
    )
    op.create_index("ix_maintenance_records_unit_id", "maintenance_records", ["unit_id"])
    op.create_table(
        "maintenance_policies",
        sa.Column("category", sa.String(100), primary_key=True),
        sa.Column("calendar_days", sa.Integer(), nullable=False),
        sa.Column("usage_days", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("calendar_days BETWEEN 1 AND 36500", name="ck_policy_calendar"),
        sa.CheckConstraint("usage_days BETWEEN 1 AND 36500", name="ck_policy_usage"),
    )


def downgrade():
    # Refuse to drop real service history or configured policy.
    conn = op.get_bind()
    if (conn.scalar(sa.text("SELECT COUNT(*) FROM maintenance_records"))
            or conn.scalar(sa.text("SELECT COUNT(*) FROM maintenance_policies"))):
        raise RuntimeError("Cannot downgrade: maintenance history or policies exist.")
    op.drop_table("maintenance_policies")
    op.drop_index("ix_maintenance_records_unit_id", table_name="maintenance_records")
    op.drop_table("maintenance_records")

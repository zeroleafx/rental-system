"""Copy existing category thresholds to individual equipment models."""

import sqlalchemy as sa
from alembic import op

revision = "0013_equipment_model_policies"
down_revision = "0012_unlist_empty_equipment"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "equipment_maintenance_policies",
        sa.Column("equipment_id", sa.Integer, sa.ForeignKey("equipment.equipment_id"), primary_key=True),
        sa.Column("calendar_days", sa.Integer, nullable=False),
        sa.Column("usage_days", sa.Integer, nullable=False),
        sa.Column("updated_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
        sa.CheckConstraint("calendar_days BETWEEN 1 AND 36500", name="ck_model_policy_calendar"),
        sa.CheckConstraint("usage_days BETWEEN 1 AND 36500", name="ck_model_policy_usage"),
    )
    op.execute("""
        INSERT INTO equipment_maintenance_policies
            (equipment_id, calendar_days, usage_days, updated_by, updated_at)
        SELECT equipment.equipment_id, policy.calendar_days, policy.usage_days,
               policy.updated_by, policy.updated_at
        FROM equipment
        JOIN maintenance_policies AS policy ON equipment.category = policy.category
    """)


def downgrade():
    op.drop_table("equipment_maintenance_policies")

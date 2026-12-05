
"""Add equipment maintenance cycle tracking.

Revision ID: 0005_maintenance_cycle
Revises: 0004_external_user_identity
"""

from alembic import op
import sqlalchemy as sa


revision = "0005_maintenance_cycle"

down_revision = "0004_external_user_identity"

branch_labels = None

depends_on = None


def upgrade():

    # 新增實體器材維護週期欄位
    with op.batch_alter_table(
        "equipment_units"
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                "maintenance_cycle",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )

        batch_op.add_column(
            sa.Column(
                "maintenance_started_at",
                sa.DateTime(),
                nullable=True,
            )
        )

        batch_op.create_check_constraint(
            "ck_equipment_units_maintenance_cycle",
            "maintenance_cycle >= 0",
        )

    # 新增檢查紀錄的維護週期
    with op.batch_alter_table(
        "inspections"
    ) as batch_op:

        batch_op.add_column(
            sa.Column(
                "maintenance_cycle",
                sa.Integer(),
                nullable=True,
            )
        )

        batch_op.create_check_constraint(
            "ck_inspections_maintenance_cycle",
            "maintenance_cycle IS NULL "
            "OR maintenance_cycle >= 1",
        )

    # 舊版已處於維護狀態的器材，
    # 初始化為第一個受追蹤的維護週期
    op.execute(
        sa.text(
            """
            UPDATE equipment_units
            SET maintenance_cycle = 1,
                maintenance_started_at = CURRENT_TIMESTAMP
            WHERE unit_status = 'maintenance'
            """
        )
    )

    # 舊檢查紀錄維持 NULL，
    # 不得作為新維護週期的恢復出租依據


def downgrade():

    connection = op.get_bind()

    tracked_units = connection.execute(
        sa.text(
            """
            SELECT COUNT(*)
            FROM equipment_units
            WHERE maintenance_cycle > 0
               OR maintenance_started_at IS NOT NULL
            """
        )
    ).scalar_one()

    tracked_inspections = connection.execute(
        sa.text(
            """
            SELECT COUNT(*)
            FROM inspections
            WHERE maintenance_cycle IS NOT NULL
            """
        )
    ).scalar_one()

    if tracked_units or tracked_inspections:

        raise RuntimeError(
            "Cannot downgrade: maintenance cycle "
            "history would be lost."
        )

    with op.batch_alter_table(
        "inspections"
    ) as batch_op:

        batch_op.drop_constraint(
            "ck_inspections_maintenance_cycle",
            type_="check",
        )

        batch_op.drop_column(
            "maintenance_cycle"
        )

    with op.batch_alter_table(
        "equipment_units"
    ) as batch_op:

        batch_op.drop_constraint(
            "ck_equipment_units_maintenance_cycle",
            type_="check",
        )

        batch_op.drop_column(
            "maintenance_started_at"
        )

        batch_op.drop_column(
            "maintenance_cycle"
        )

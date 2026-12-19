"""Add the equipment catalog."""

import sqlalchemy as sa
from alembic import op


revision = "0002_equipment"
down_revision = "0001"
branch_labels = None
depends_on = None
# 這個遷移接在初始資料表版本 0001 後面。
# Alembic 依 down_revision 決定升級和回退時的順序。


def upgrade():
    op.create_table(
        "equipment",
        sa.Column("equipment_id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("daily_rate", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("is_listed", sa.Boolean(), server_default="1", nullable=False),
        sa.CheckConstraint("daily_rate >= 0", name="ck_equipment_daily_rate"),
    )
# 升級會建立器材型號表，包含編號、分類、每日租金、介紹和上架狀態。
# 租金採整數儲存，資料庫也檢查金額是否為非負數。


def downgrade():
    op.drop_table("equipment")
# 回退此版本時移除這次遷移建立的器材表。
# 只有執行對應的 Alembic 降版操作才會執行這段。

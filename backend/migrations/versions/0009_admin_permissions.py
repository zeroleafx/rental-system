"""Persist explicit administrator grants without granting any by default."""

from alembic import op
import sqlalchemy as sa

revision = "0009_admin_permissions"
down_revision = "0008_auth_merge"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "admin_permissions",
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("permission_key", sa.String(100), primary_key=True),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM admin_permissions")):
        raise RuntimeError("Cannot downgrade: explicit administrator grants exist.")
    op.drop_table("admin_permissions")

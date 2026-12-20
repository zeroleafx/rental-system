"""Preserve existing sessions and start their idle window at migration."""
from alembic import op
import sqlalchemy as sa
import time

revision = "0017_session_activity"
down_revision = "0016_remove_external_user_identity"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("auth_sessions", sa.Column("last_active_at", sa.Integer(), nullable=False, server_default="0"))
    op.get_bind().execute(sa.text("UPDATE auth_sessions SET last_active_at = :now"), {"now": int(time.time())})


def downgrade():
    op.drop_column("auth_sessions", "last_active_at")

"""Customer support chat: conversations handed off to humans and their messages."""

import sqlalchemy as sa
from alembic import op

revision = "0014_support_chat"
down_revision = "0013_equipment_model_policies"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "support_conversations",
        sa.Column("conversation_id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="waiting"),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
        sa.Column("closed_at", sa.DateTime),
        sa.CheckConstraint("status IN ('waiting', 'active', 'closed')", name="ck_support_status"),
    )
    op.create_index("ix_support_conversations_user_id", "support_conversations", ["user_id"])
    op.create_index("ix_support_conversations_updated_at", "support_conversations", ["updated_at"])
    op.create_index("uq_support_open_per_user", "support_conversations", ["user_id"], unique=True,
                    sqlite_where=sa.text("status != 'closed'"))
    op.create_table(
        "support_messages",
        sa.Column("message_id", sa.Integer, primary_key=True),
        sa.Column("conversation_id", sa.Integer,
                  sa.ForeignKey("support_conversations.conversation_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("sender", sa.String(20), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("agent_name", sa.String(100)),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.CheckConstraint("sender IN ('customer', 'bot', 'agent', 'system')", name="ck_support_sender"),
    )
    op.create_index("ix_support_messages_conversation_id", "support_messages", ["conversation_id"])

    # Admins answer support chats by default; an Owner can still revoke it.
    # New local admins get every permission when created (dev_tools.create_admin).
    op.execute("""
        INSERT OR IGNORE INTO admin_permissions (user_id, permission_key)
        SELECT users.id, 'handle_support'
        FROM users JOIN roles ON roles.id = users.role_id
        WHERE lower(roles.name) = 'admin' AND users.external_user_id IS NULL
    """)


def downgrade():
    op.execute("DELETE FROM admin_permissions WHERE permission_key = 'handle_support'")
    op.drop_table("support_messages")
    op.drop_table("support_conversations")

"""Separate email login identity from display usernames."""

import sqlalchemy as sa
from alembic import op

revision = "0014_account_email_names"
down_revision = "0013_equipment_model_policies"
branch_labels = None
depends_on = None


def upgrade():
    # Existing local accounts are intentionally allowed to have no email; new
    # registrations require one. Email uniqueness is case-insensitive.
    with op.batch_alter_table(
        "users",
        naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"},
    ) as batch:
        batch.add_column(sa.Column("email", sa.String(length=254), nullable=True))
        batch.drop_constraint("uq_users_username", type_="unique")
    op.create_index(
        "uq_users_email_ci", "users", [sa.text("lower(email)")], unique=True,
        sqlite_where=sa.text("email IS NOT NULL"),
    )


def downgrade():
    op.drop_index("uq_users_email_ci", table_name="users")
    # A downgrade cannot restore unique usernames if duplicates were registered.
    bind = op.get_bind()
    duplicates = bind.execute(sa.text(
        "SELECT username FROM users GROUP BY username HAVING COUNT(*) > 1 LIMIT 1"
    )).first()
    if duplicates:
        raise RuntimeError("Cannot restore unique usernames while duplicates exist")
    with op.batch_alter_table(
        "users",
        naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"},
    ) as batch:
        batch.drop_column("email")
        batch.create_unique_constraint("uq_users_username", ["username"])

"""Remove the retired external account identity mapping."""

from alembic import op
import sqlalchemy as sa

revision = "0016_remove_external_user_identity"
down_revision = "0015_password_reset_tokens"
branch_labels = None
depends_on = None


def create_email_index():
    # SQLite table rebuilds cannot reflect expression indexes, so the
    # case-insensitive email index is lost and has to be created again.
    op.create_index(
        "uq_users_email_ci", "users", [sa.text("lower(email)")], unique=True,
        sqlite_where=sa.text("email IS NOT NULL"),
    )


def upgrade():
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("uq_users_external_user_id", type_="unique")
        batch_op.drop_column("external_user_id")
    create_email_index()


def downgrade():
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("external_user_id", sa.String(length=100), nullable=True))
        batch_op.create_unique_constraint("uq_users_external_user_id", ["external_user_id"])
    create_email_index()

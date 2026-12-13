
"""Add external user identity mapping.

Revision ID: 0004_external_user_identity
Revises: 983829c6c369
"""

from alembic import op
import sqlalchemy as sa


revision = "0004_external_user_identity"
down_revision = "983829c6c369"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("users") as batch_op:

        batch_op.add_column(
            sa.Column(
                "external_user_id",
                sa.String(length=100),
                nullable=True,
            )
        )

        batch_op.create_unique_constraint(
            "uq_users_external_user_id",
            ["external_user_id"],
        )

        batch_op.alter_column(
            "password_hash",
            existing_type=sa.String(length=255),
            nullable=True,
        )


def downgrade():
    connection = op.get_bind()

    missing_passwords = connection.execute(
        sa.text(
            "SELECT COUNT(*) FROM users "
            "WHERE password_hash IS NULL"
        )
    ).scalar_one()

    if missing_passwords > 0:
        raise RuntimeError(
            "Cannot downgrade: users without passwords exist."
        )

    with op.batch_alter_table("users") as batch_op:

        batch_op.alter_column(
            "password_hash",
            existing_type=sa.String(length=255),
            nullable=False,
        )

        batch_op.drop_constraint(
            "uq_users_external_user_id",
            type_="unique",
        )

        batch_op.drop_column("external_user_id")

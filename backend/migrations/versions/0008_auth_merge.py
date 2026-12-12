"""Merge the independent upstream account and rental migration branches."""

revision = "0008_auth_merge"
down_revision = ("0007_hourly_rental_pricing", "0003_auth")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass

"""Record hourly pricing explicitly without changing any legacy amounts."""
from alembic import op
import sqlalchemy as sa

revision = "0007_hourly_rental_pricing"
down_revision = "0006_maintenance_records"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE rentals ADD COLUMN rental_hours INTEGER "
        "CONSTRAINT ck_rentals_hours CHECK (rental_hours IS NULL OR rental_hours >= 1)"
    )


def downgrade():
    conn = op.get_bind()
    if conn.scalar(sa.text("SELECT COUNT(*) FROM rentals WHERE rental_hours IS NOT NULL")):
        raise RuntimeError("Cannot downgrade: hourly rental history exists.")
    op.drop_column("rentals", "rental_hours")

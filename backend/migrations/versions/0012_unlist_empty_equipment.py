"""Unlist existing equipment models without any physical units."""

from alembic import op

revision = "0012_unlist_empty_equipment"
down_revision = "0011_equipment_photo"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        UPDATE equipment
        SET is_listed = FALSE
        WHERE is_listed = TRUE
          AND NOT EXISTS (
              SELECT 1 FROM equipment_units
              WHERE equipment_units.equipment_id = equipment.equipment_id
          )
    """)


def downgrade():
    # Previous listing choices cannot be recovered.
    pass

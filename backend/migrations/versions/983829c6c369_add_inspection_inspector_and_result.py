
"""add inspection inspector and result"""
from alembic import op
import sqlalchemy as sa


revision = '983829c6c369'
down_revision = '0003_rental_booking'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('inspections', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('inspector_id', sa.Integer(), nullable=False)
        )
        batch_op.add_column(
            sa.Column('inspection_result', sa.String(length=20), nullable=False)
        )

        batch_op.create_index(
            'ix_inspections_inspector_id',
            ['inspector_id'],
            unique=False
        )

        batch_op.create_foreign_key(
            'fk_inspections_inspector_id_users',
            'users',
            ['inspector_id'],
            ['id']
        )

        batch_op.create_check_constraint(
            'ck_inspections_result',
            "inspection_result IN ('passed', 'failed')"
        )


def downgrade():
    with op.batch_alter_table('inspections', schema=None) as batch_op:
        batch_op.drop_constraint(
            'ck_inspections_result',
            type_='check'
        )
        batch_op.drop_constraint(
            'fk_inspections_inspector_id_users',
            type_='foreignkey'
        )
        batch_op.drop_index('ix_inspections_inspector_id')
        batch_op.drop_column('inspection_result')
        batch_op.drop_column('inspector_id')

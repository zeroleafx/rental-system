"""Add rental booking, physical units, inspections, alerts and payments.

Revision ID: 0003_rental_booking
Revises: 0002_equipment
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_rental_booking"
down_revision = "0002_equipment"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "equipment_units",
        sa.Column("unit_id", sa.Integer(), primary_key=True),
        sa.Column("equipment_id", sa.Integer(), sa.ForeignKey("equipment.equipment_id"), nullable=False),
        sa.Column("asset_tag", sa.String(100), nullable=False, unique=True),
        sa.Column("unit_status", sa.String(30), server_default="available", nullable=False),
        sa.CheckConstraint("unit_status IN ('available', 'maintenance', 'retired')", name="ck_equipment_units_status"),
    )
    op.create_index("ix_equipment_units_equipment_id", "equipment_units", ["equipment_id"])

    op.create_table(
        "bookings",
        sa.Column("booking_id", sa.Integer(), primary_key=True),
        sa.Column("booking_number", sa.String(100), nullable=False, unique=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("total_amount", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(40), server_default="pending_payment", nullable=False),
        sa.Column("payment_deadline_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.CheckConstraint("total_amount >= 0", name="ck_bookings_total_amount"),
        sa.CheckConstraint(
            "status IN ('pending_payment', 'payment_verifying', 'confirmed', "
            "'cancel_requested', 'cancel_rejected', 'refunding', 'canceled', "
            "'expired', 'completed')", name="ck_bookings_status"
        ),
    )
    op.create_index("ix_bookings_user_id", "bookings", ["user_id"])

    op.create_table(
        "rentals",
        sa.Column("rental_id", sa.Integer(), primary_key=True),
        sa.Column("booking_id", sa.Integer(), sa.ForeignKey("bookings.booking_id"), nullable=False),
        sa.Column("unit_id", sa.Integer(), sa.ForeignKey("equipment_units.unit_id"), nullable=False),
        sa.Column("daily_rate_at_booking", sa.Integer(), nullable=False),
        sa.Column("start_at", sa.DateTime(), nullable=False),
        sa.Column("end_at", sa.DateTime(), nullable=False),
        sa.Column("rental_days", sa.Integer(), nullable=False),
        sa.Column("rental_amount", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(30), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.CheckConstraint("daily_rate_at_booking >= 0", name="ck_rentals_daily_rate"),
        sa.CheckConstraint("rental_days >= 1", name="ck_rentals_days"),
        sa.CheckConstraint("rental_amount >= 0", name="ck_rentals_amount"),
        sa.CheckConstraint("start_at < end_at", name="ck_rentals_time_range"),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'checked_out', 'returned', 'canceled')",
            name="ck_rentals_status"
        ),
    )
    op.create_index("ix_rentals_booking_id", "rentals", ["booking_id"])
    op.create_index("ix_rentals_unit_id", "rentals", ["unit_id"])

    op.create_table(
        "rental_events",
        sa.Column("event_id", sa.Integer(), primary_key=True),
        sa.Column("rental_id", sa.Integer(), sa.ForeignKey("rentals.rental_id"), nullable=False),
        sa.Column("event_type", sa.String(30), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("notes", sa.Text()),
        sa.CheckConstraint(
            "event_type IN ('confirmed', 'checked_out', 'returned', 'canceled')",
            name="ck_rental_events_type"
        ),
    )
    op.create_index("ix_rental_events_rental_id", "rental_events", ["rental_id"])

    op.create_table(
        "inspections",
        sa.Column("inspection_id", sa.Integer(), primary_key=True),
        sa.Column("unit_id", sa.Integer(), sa.ForeignKey("equipment_units.unit_id"), nullable=False),
        sa.Column("rental_id", sa.Integer(), sa.ForeignKey("rentals.rental_id"), nullable=True),
        sa.Column("inspected_at", sa.DateTime(), nullable=False),
        sa.Column("damage_level", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text()),
        sa.Column("usage_days_since_service", sa.Integer()),
        sa.CheckConstraint("damage_level BETWEEN 0 AND 3", name="ck_inspections_damage"),
        sa.CheckConstraint(
            "usage_days_since_service IS NULL OR usage_days_since_service >= 0",
            name="ck_inspections_usage_days"
        ),
    )
    op.create_index("ix_inspections_unit_id", "inspections", ["unit_id"])
    op.create_index("ix_inspections_rental_id", "inspections", ["rental_id"])

    op.create_table(
        "alerts",
        sa.Column("alert_id", sa.Integer(), primary_key=True),
        sa.Column("unit_id", sa.Integer(), sa.ForeignKey("equipment_units.unit_id"), nullable=True),
        sa.Column("rental_id", sa.Integer(), sa.ForeignKey("rentals.rental_id"), nullable=True),
        sa.Column("alert_type", sa.String(30), nullable=False),
        sa.Column("severity", sa.String(30), nullable=False),
        sa.Column("status", sa.String(30), server_default="open", nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.CheckConstraint("unit_id IS NOT NULL OR rental_id IS NOT NULL", name="ck_alerts_target"),
        sa.CheckConstraint(
            "alert_type IN ('overlap', 'overdue', 'damage', 'service_due')",
            name="ck_alerts_type"
        ),
        sa.CheckConstraint(
            "status IN ('open', 'investigating', 'resolved')",
            name="ck_alerts_status"
        ),
    )
    op.create_index("ix_alerts_unit_id", "alerts", ["unit_id"])
    op.create_index("ix_alerts_rental_id", "alerts", ["rental_id"])

    op.create_table(
        "payments",
        sa.Column("payment_id", sa.Integer(), primary_key=True),
        sa.Column("booking_id", sa.Integer(), sa.ForeignKey("bookings.booking_id"), nullable=False),
        sa.Column("provider", sa.String(30), server_default="ecpay", nullable=False),
        sa.Column("merchant_trade_no", sa.String(100), nullable=False, unique=True),
        sa.Column("provider_trade_no", sa.String(100), nullable=True),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(30), server_default="pending", nullable=False),
        sa.Column("payment_type", sa.String(30), server_default="credit", nullable=False),
        sa.Column("paid_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.CheckConstraint("amount >= 0", name="ck_payments_amount"),
        sa.CheckConstraint(
            "status IN ('pending', 'paid', 'failed', 'expired', "
            "'refunding', 'refunded', 'refund_failed')",
            name="ck_payments_status"
        ),
    )
    op.create_index("ix_payments_booking_id", "payments", ["booking_id"])


def downgrade():
    op.drop_index("ix_payments_booking_id", table_name="payments")
    op.drop_table("payments")
    op.drop_index("ix_alerts_rental_id", table_name="alerts")
    op.drop_index("ix_alerts_unit_id", table_name="alerts")
    op.drop_table("alerts")
    op.drop_index("ix_inspections_rental_id", table_name="inspections")
    op.drop_index("ix_inspections_unit_id", table_name="inspections")
    op.drop_table("inspections")
    op.drop_index("ix_rental_events_rental_id", table_name="rental_events")
    op.drop_table("rental_events")
    op.drop_index("ix_rentals_unit_id", table_name="rentals")
    op.drop_index("ix_rentals_booking_id", table_name="rentals")
    op.drop_table("rentals")
    op.drop_index("ix_bookings_user_id", table_name="bookings")
    op.drop_table("bookings")
    op.drop_index("ix_equipment_units_equipment_id", table_name="equipment_units")
    op.drop_table("equipment_units")

"""Proposed module models. Import into Alembic only after shared schema approval.
No table is created by importing this module.
"""
from datetime import datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Inspection(Base):
    __tablename__ = 'inspections'
    __table_args__ = (
        CheckConstraint('damage_level BETWEEN 0 AND 3', name='ck_inspections_damage_level'),
        CheckConstraint('usage_days_since_service >= 0', name='ck_inspections_usage_days'),
    )
    inspection_id: Mapped[int] = mapped_column(primary_key=True)
    # Nullable for legacy records; all new API writes require a unique key.
    request_key: Mapped[str | None] = mapped_column(String(36), unique=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey('equipment_units.unit_id'), index=True)
    rental_id: Mapped[int | None] = mapped_column(ForeignKey('rentals.rental_id'), index=True)
    inspected_at: Mapped[datetime] = mapped_column(DateTime)
    damage_level: Mapped[int] = mapped_column(Integer)
    notes: Mapped[str] = mapped_column(Text)
    usage_days_since_service: Mapped[int] = mapped_column(Integer)


class Alert(Base):
    __tablename__ = 'alerts'
    __table_args__ = (
        CheckConstraint("alert_type IN ('overlap','overdue','damage','service_due')", name='ck_alerts_type'),
        CheckConstraint("status IN ('open','investigating','resolved')", name='ck_alerts_status'),
    )
    alert_id: Mapped[int] = mapped_column(primary_key=True)
    unit_id: Mapped[int | None] = mapped_column(ForeignKey('equipment_units.unit_id'), index=True)
    rental_id: Mapped[int | None] = mapped_column(ForeignKey('rentals.rental_id'), index=True)
    alert_type: Mapped[str] = mapped_column(String(50), index=True)
    severity: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(50), default='open', server_default='open')
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime)

"""Shared database models for orders and the equipment catalog."""

import time
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), unique=True)



class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)


    username: Mapped[str] = mapped_column(
        String(100),
    )

    email: Mapped[str | None] = mapped_column(String(254), nullable=True)

    password_hash: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    role_id: Mapped[int] = mapped_column(
        ForeignKey("roles.id"),
        index=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="1",
    )


Index("uq_users_email_ci", func.lower(User.email), unique=True,
      sqlite_where=User.email.is_not(None))


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    last_active_at: Mapped[int] = mapped_column(Integer, default=lambda: int(time.time()), server_default="0")
    expires_at: Mapped[int] = mapped_column(Integer, index=True)


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[int] = mapped_column(Integer, index=True)
    used_at: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AdminPermission(Base):
    """Explicit local grants; authentication/authorization is handled separately."""

    __tablename__ = "admin_permissions"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    permission_key: Mapped[str] = mapped_column(String(100), primary_key=True)


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (CheckConstraint("price_minor >= 0", name="ck_products_price"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    price_minor: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")


class Equipment(Base):
    __tablename__ = "equipment"
    __table_args__ = (CheckConstraint("daily_rate >= 0", name="ck_equipment_daily_rate"),)
    # 用 equipment 表存放可展示的器材型號。
    # 資料庫限制每日租金至少為 0，避免寫入負數租金。

    equipment_id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(100))
    daily_rate: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    is_listed: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    # 這些欄位提供器材編號、名稱、分類、租金、介紹和上架狀態。
    # 編號用來對應列表與詳情，is_listed 決定顧客的公開目錄是否顯示此器材。


    photo_content: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    photo_media_type: Mapped[str | None] = mapped_column(String(20))

    @property
    def has_photo(self) -> bool:
        return self.photo_media_type is not None

class Order(TimestampMixin, Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_number: Mapped[str] = mapped_column(String(100), unique=True)
    status: Mapped[str] = mapped_column(String(50), default="draft", server_default="draft")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_order_items_quantity"),
        CheckConstraint("unit_price_minor >= 0", name="ck_order_items_price"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_minor: Mapped[int] = mapped_column(Integer)


class StockMovement(TimestampMixin, Base):
    __tablename__ = "stock_movements"
    __table_args__ = (CheckConstraint("quantity_delta != 0", name="ck_stock_movements_delta"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), index=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    quantity_delta: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(200))


class Anomaly(TimestampMixin, Base):
    __tablename__ = "anomalies"
    __table_args__ = (
        CheckConstraint("order_id IS NOT NULL OR product_id IS NOT NULL", name="ck_anomalies_target"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_code: Mapped[str] = mapped_column(String(100), index=True)
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(50), default="open", server_default="open")
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), index=True)



class EquipmentUnit(Base):
    """A physical, individually rentable unit of an equipment model."""

    __tablename__ = "equipment_units"

    __table_args__ = (
        CheckConstraint(
            "unit_status IN ('available', 'maintenance', 'retired')",
            name="ck_equipment_units_status",
        ),
        CheckConstraint(
            "maintenance_cycle >= 0",
            name="ck_equipment_units_maintenance_cycle",
        ),
    )

    unit_id: Mapped[int] = mapped_column(
        primary_key=True
    )

    equipment_id: Mapped[int] = mapped_column(
        ForeignKey("equipment.equipment_id"),
        index=True,
    )

    asset_tag: Mapped[str] = mapped_column(
        String(100),
        unique=True,
    )

    unit_status: Mapped[str] = mapped_column(
        String(30),
        default="available",
        server_default="available",
    )

    maintenance_cycle: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
    )

    maintenance_started_at: Mapped[datetime | None] = (
        mapped_column(DateTime)
    )



class Booking(TimestampMixin, Base):
    """One checkout containing one or more physical-unit rentals."""

    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("total_amount >= 0", name="ck_bookings_total_amount"),
        CheckConstraint(
            "status IN ('pending_payment', 'payment_verifying', 'confirmed', "
            "'cancel_requested', 'cancel_rejected', 'refunding', 'canceled', "
            "'expired', 'completed')",
            name="ck_bookings_status",
        ),
    )

    booking_id: Mapped[int] = mapped_column(primary_key=True)
    booking_number: Mapped[str] = mapped_column(String(100), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    total_amount: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        String(40), default="pending_payment", server_default="pending_payment"
    )
    payment_deadline_at: Mapped[datetime | None] = mapped_column(DateTime)


class Rental(Base):
    """A rental record for one physical equipment unit."""

    __tablename__ = "rentals"
    __table_args__ = (
        CheckConstraint("daily_rate_at_booking >= 0", name="ck_rentals_daily_rate"),
        CheckConstraint("rental_days >= 1", name="ck_rentals_days"),
        CheckConstraint("rental_hours IS NULL OR rental_hours >= 1", name="ck_rentals_hours"),
        CheckConstraint("rental_amount >= 0", name="ck_rentals_amount"),
        CheckConstraint("start_at < end_at", name="ck_rentals_time_range"),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'checked_out', 'returned', 'canceled')",
            name="ck_rentals_status",
        ),
    )

    rental_id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.booking_id"), index=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("equipment_units.unit_id"), index=True)
    daily_rate_at_booking: Mapped[int] = mapped_column(Integer)
    start_at: Mapped[datetime] = mapped_column(DateTime)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    rental_days: Mapped[int] = mapped_column(Integer)
    rental_hours: Mapped[int | None] = mapped_column(Integer)
    rental_amount: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        String(30), default="pending", server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.current_timestamp()
    )


class RentalEvent(Base):
    __tablename__ = "rental_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('confirmed', 'checked_out', 'returned', 'canceled')",
            name="ck_rental_events_type",
        ),
    )

    event_id: Mapped[int] = mapped_column(primary_key=True)
    rental_id: Mapped[int] = mapped_column(ForeignKey("rentals.rental_id"), index=True)
    event_type: Mapped[str] = mapped_column(String(30))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.current_timestamp()
    )
    notes: Mapped[str | None] = mapped_column(Text)




class Inspection(Base):

    __tablename__ = "inspections"

    __table_args__ = (
        CheckConstraint(
            "damage_level BETWEEN 0 AND 3",
            name="ck_inspections_damage",
        ),
        CheckConstraint(
            "usage_days_since_service IS NULL "
            "OR usage_days_since_service >= 0",
            name="ck_inspections_usage_days",
        ),
        CheckConstraint(
            "inspection_result IN ('passed', 'failed')",
            name="ck_inspections_result",
        ),
        CheckConstraint(
            "maintenance_cycle IS NULL "
            "OR maintenance_cycle >= 1",
            name="ck_inspections_maintenance_cycle",
        ),
    )

    request_key: Mapped[str | None] = mapped_column(String(36), unique=True, index=True)

    inspection_id: Mapped[int] = mapped_column(
        primary_key=True
    )

    unit_id: Mapped[int] = mapped_column(
        ForeignKey("equipment_units.unit_id"),
        index=True,
    )

    rental_id: Mapped[int | None] = mapped_column(
        ForeignKey("rentals.rental_id"),
        index=True,
    )

    inspector_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        index=True,
    )

    inspected_at: Mapped[datetime] = mapped_column(
        DateTime
    )

    inspection_result: Mapped[str] = mapped_column(
        String(20)
    )

    damage_level: Mapped[int] = mapped_column(
        Integer
    )

    notes: Mapped[str | None] = mapped_column(
        Text
    )

    usage_days_since_service: Mapped[int | None] = (
        mapped_column(Integer)
    )

    maintenance_cycle: Mapped[int | None] = (
        mapped_column(Integer)
    )


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint(
            "unit_id IS NOT NULL OR rental_id IS NOT NULL",
            name="ck_alerts_target",
        ),
        CheckConstraint(
            "alert_type IN ('overlap', 'overdue', 'damage', 'service_due')",
            name="ck_alerts_type",
        ),
        CheckConstraint(
            "status IN ('open', 'investigating', 'resolved')",
            name="ck_alerts_status",
        ),
    )

    alert_id: Mapped[int] = mapped_column(primary_key=True)
    unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("equipment_units.unit_id"), index=True
    )
    rental_id: Mapped[int | None] = mapped_column(
        ForeignKey("rentals.rental_id"), index=True
    )
    alert_type: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(
        String(30), default="open", server_default="open"
    )
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.current_timestamp()
    )


class Payment(TimestampMixin, Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_payments_amount"),
        CheckConstraint(
            "status IN ('pending', 'paid', 'failed', 'expired', "
            "'refunding', 'refunded', 'refund_failed')",
            name="ck_payments_status",
        ),
    )

    payment_id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.booking_id"), index=True)
    provider: Mapped[str] = mapped_column(String(30), default="ecpay", server_default="ecpay")
    merchant_trade_no: Mapped[str] = mapped_column(String(100), unique=True)
    provider_trade_no: Mapped[str | None] = mapped_column(String(100))
    amount: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        String(30), default="pending", server_default="pending"
    )
    payment_type: Mapped[str] = mapped_column(String(30), default="credit", server_default="credit")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)


class MaintenanceRecord(TimestampMixin, Base):
    __tablename__ = "maintenance_records"
    __table_args__ = (
        UniqueConstraint("unit_id", "serviced_at", name="uq_maintenance_unit_time"),
    )
    maintenance_id: Mapped[int] = mapped_column(primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("equipment_units.unit_id"), index=True)
    performed_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    serviced_at: Mapped[datetime] = mapped_column(DateTime)
    notes: Mapped[str | None] = mapped_column(Text)


class MaintenancePolicy(Base):
    __tablename__ = "maintenance_policies"
    __table_args__ = (
        CheckConstraint("calendar_days BETWEEN 1 AND 36500", name="ck_policy_calendar"),
        CheckConstraint("usage_days BETWEEN 1 AND 36500", name="ck_policy_usage"),
    )
    category: Mapped[str] = mapped_column(String(100), primary_key=True)
    calendar_days: Mapped[int] = mapped_column(Integer)
    usage_days: Mapped[int] = mapped_column(Integer)
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class EquipmentMaintenancePolicy(Base):
    __tablename__ = "equipment_maintenance_policies"
    __table_args__ = (
        CheckConstraint("calendar_days BETWEEN 1 AND 36500", name="ck_model_policy_calendar"),
        CheckConstraint("usage_days BETWEEN 1 AND 36500", name="ck_model_policy_usage"),
    )
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.equipment_id"), primary_key=True)
    calendar_days: Mapped[int] = mapped_column(Integer)
    usage_days: Mapped[int] = mapped_column(Integer)
    updated_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class SupportConversation(Base):
    """A customer's chat with human support, opened when the bot hands off."""
    __tablename__ = "support_conversations"
    __table_args__ = (
        CheckConstraint("status IN ('waiting', 'active', 'closed')", name="ck_support_status"),
        # One open conversation per customer.
        Index("uq_support_open_per_user", "user_id", unique=True,
              sqlite_where=text("status != 'closed'")),
    )

    conversation_id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="waiting", server_default="waiting")
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)


class SupportMessage(Base):
    __tablename__ = "support_messages"
    __table_args__ = (
        CheckConstraint("sender IN ('customer', 'bot', 'agent', 'system')", name="ck_support_sender"),
    )

    message_id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("support_conversations.conversation_id", ondelete="CASCADE"), index=True)
    sender: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text)
    agent_name: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime)

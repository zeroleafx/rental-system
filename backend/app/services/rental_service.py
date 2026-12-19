import logging

from datetime import timedelta, timezone
from uuid import uuid4

from sqlalchemy import select, func, literal, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole
from app.services.rental_tasks import TodayTask, taipei_day_start, today_rental_task_time
from app.services.maintenance_service import (
    MaintenanceServiceError,
    enter_maintenance,
)
from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Payment,
    Rental,
    RentalEvent,
    User,
)
from app.services.payment_guard_service import (
    safely_expirable_booking_condition,
    can_safely_expire_booking,
    has_payment_requiring_review,
)

from app.schemas.booking import (
    AdminBookingRead,
    AdminBookingSummary,
    AdminRentalRead,
    BookingCreate,
    BookingRead,
    CustomerBookingSummary,
    RentalRead,
    RentalEventRead,
)

from app.services import availability_service

from app.services.risk_events import record_overdue, resolve_finished_rentals
from app.services.transaction_service import (
    begin_write_transaction,
)

from app.services.user_service import (
    UserIdentityError,
    find_authenticated_user,
    sync_authenticated_user,
)



logger = logging.getLogger(__name__)


class BookingServiceError(Exception):

    def __init__(self, status_code, error_code, message):

        super().__init__(message)

        self.status_code = status_code
        self.error_code = error_code
        self.message = message



def expire_pending_bookings(db: Session, now):
    """
    在既有寫入交易內處理可以安全逾期的訂單。

    本函式不自行 commit。
    """

    bookings = db.scalars(
        select(Booking).where(
            safely_expirable_booking_condition(now)
        )
    ).all()

    expired_count = 0

    for booking in bookings:

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking.booking_id
            )
        ).all()

        booking.status = "expired"

        for rental in rentals:

            rental.status = "canceled"

            db.add(
                RentalEvent(
                    rental_id=rental.rental_id,
                    event_type="canceled",
                    occurred_at=now,
                    notes="等待付款逾期",
                )
            )

        expired_count += 1

    if expired_count:
        resolve_finished_rentals(db)

    return expired_count



def create_booking(
    db: Session,
    identity: AuthenticatedUser,
    booking_data: BookingCreate,
):

    # 1. 檢查使用者身分及角色

    if not identity.is_active:

        raise BookingServiceError(
            403,
            "account_inactive",
            "此帳號已停用",
        )

    if identity.role != UserRole.CUSTOMER:

        raise BookingServiceError(
            403,
            "permission_denied",
            "只有顧客可以建立租借預約",
        )

    try:

        # 2. 在任何資料庫查詢前取得寫入鎖

        begin_write_transaction(db)

        now = availability_service.utc_now()

        # 3. 同步登入使用者

        user = sync_authenticated_user(
            db,
            identity,
        )

        # 4. 處理付款逾期的訂單

        expire_pending_bookings(
            db,
            now,
        )

        # 5. 準備租借紀錄

        rental_records = []

        total_amount = 0

        allocated_unit_ids = set()

        for item in booking_data.items:

            start_at = availability_service.to_utc_naive(
                item.start_at
            )

            end_at = availability_service.to_utc_naive(
                item.end_at
            )

            availability_service.validate_rental_period(
                start_at,
                end_at,
                now,
            )

            equipment = (
                availability_service.get_listed_equipment(
                    db,
                    item.equipment_id,
                )
            )

            # 6. 重新檢查實際可用庫存

            available_units = (
                availability_service.get_available_units(
                    db,
                    item.equipment_id,
                    start_at,
                    end_at,
                    now,
                )
            )

            available_units = [
                unit
                for unit in available_units
                if unit.unit_id not in allocated_unit_ids
            ]

            if len(available_units) < item.quantity:

                raise BookingServiceError(
                    409,
                    "insufficient_inventory",
                    "指定租借時段的可用器材數量不足",
                )

            # 7. 自動分配實體器材

            selected_units = available_units[
                :item.quantity
            ]

            # 8. 計算租借金額

            daily_rate = equipment.daily_rate
            rental_hours, rental_days, rental_amount, _ = (
                availability_service.calculate_rental_price(
                    daily_rate, start_at, end_at, item.quantity,
                )
            )

            for unit in selected_units:

                allocated_unit_ids.add(unit.unit_id)

                rental_records.append({
                    "unit_id": unit.unit_id,
                    "equipment_id": equipment.equipment_id,
                    "equipment_name": equipment.name,
                    "daily_rate_at_booking": daily_rate,
                    "start_at": start_at,
                    "end_at": end_at,
                    "rental_days": rental_days,
                    "rental_hours": rental_hours,
                    "rental_amount": rental_amount,
                })

                total_amount += rental_amount

        # SQLite Integer 可儲存的金額上限

        if total_amount > 2**63 - 1:

            raise BookingServiceError(
                422,
                "booking_amount_too_large",
                "訂單總金額超過系統允許範圍",
            )

        # 9. 建立 Booking

        booking = Booking(
            booking_number=f"BK-{uuid4().hex.upper()}",
            user_id=user.id,
            total_amount=total_amount,
            status="pending_payment",
            payment_deadline_at=now + timedelta(minutes=15),
            created_at=now,
        )

        db.add(booking)
        db.flush()

        rental_responses = []

        # 10. 建立每台實體器材的 Rental

        for record in rental_records:

            rental = Rental(
                booking_id=booking.booking_id,
                unit_id=record["unit_id"],
                daily_rate_at_booking=record[
                    "daily_rate_at_booking"
                ],
                start_at=record["start_at"],
                end_at=record["end_at"],
                rental_days=record["rental_days"],
                rental_hours=record["rental_hours"],
                rental_amount=record["rental_amount"],
                status="pending",
                created_at=now,
            )

            db.add(rental)
            db.flush()

            rental_responses.append(
                RentalRead(
                    rental_id=rental.rental_id,
                    equipment_id=record["equipment_id"],
                    equipment_name=record["equipment_name"],
                    daily_rate_at_booking=(
                        rental.daily_rate_at_booking
                    ),
                    start_at=rental.start_at.replace(
                        tzinfo=timezone.utc
                    ),
                    end_at=rental.end_at.replace(
                        tzinfo=timezone.utc
                    ),
                    rental_days=rental.rental_days,
                    rental_hours=rental.rental_hours,
                    rental_amount=rental.rental_amount,
                    status=rental.status,
                )
            )

        # 11. 準備回傳資料

        result = BookingRead(
            booking_id=booking.booking_id,
            booking_number=booking.booking_number,
            total_amount=booking.total_amount,
            status=booking.status,
            payment_deadline_at=(
                booking.payment_deadline_at.replace(
                    tzinfo=timezone.utc
                )
            ),
            created_at=booking.created_at.replace(
                tzinfo=timezone.utc
            ),
            rentals=rental_responses,
        )

        # 12. 全部成功才提交

        db.commit()

        return result

    except UserIdentityError as exc:

        db.rollback()

        raise BookingServiceError(
            409,
            "user_identity_conflict",
            str(exc),
        ) from exc

    except availability_service.AvailabilityServiceError as exc:

        db.rollback()

        raise BookingServiceError(
            exc.status_code,
            exc.error_code,
            exc.message,
        ) from exc

    except IntegrityError as exc:

        db.rollback()

        raise BookingServiceError(
            409,
            "booking_conflict",
            "預約資料與既有資料發生衝突",
        ) from exc

    except Exception:

        db.rollback()

        raise

def validate_rental_operation_permission(
    identity: AuthenticatedUser,
    permission: str,
):

    if not identity.is_active:

        raise BookingServiceError(
            403,
            "account_inactive",
            "此帳號已停用",
        )

    if identity.role == UserRole.OWNER:

        return

    if (
        identity.role == UserRole.ADMIN
        and permission in identity.permissions
    ):

        return

    raise BookingServiceError(
        403,
        "permission_denied",
        "沒有執行此租借操作的權限",
    )

def checkout_booking(
    db: Session,
    identity: AuthenticatedUser,
    booking_id: int,
):

    # 1. 驗證操作人員權限

    validate_rental_operation_permission(
        identity,
        "checkout_rentals",
    )

    try:

        # 2. 在查詢資料庫前取得寫入鎖

        begin_write_transaction(db)

        now = availability_service.utc_now()

        # 3. 查詢租借訂單

        booking = db.get(
            Booking,
            booking_id,
        )

        if booking is None:

            raise BookingServiceError(
                404,
                "booking_not_found",
                "找不到指定的租借訂單",
            )

        # 4. 檢查訂單狀態

        # 取消申請被駁回的訂單維持原預約，可照常借出

        if booking.status not in ("confirmed", "cancel_rejected"):

            raise BookingServiceError(
                409,
                "booking_not_checkoutable",
                "只有已確認的訂單才能借出器材",
            )

        # 5. 查詢所有租借項目

        rentals = db.scalars(
            select(Rental)
            .where(
                Rental.booking_id == booking_id
            )
            .order_by(
                Rental.rental_id
            )
        ).all()

        if not rentals:

            raise BookingServiceError(
                409,
                "booking_has_no_rentals",
                "此訂單沒有租借項目",
            )

        # 6. 檢查付款紀錄

        paid_payments = db.scalars(
            select(Payment).where(
                Payment.booking_id == booking_id,
                Payment.status == "paid",
            )
        ).all()

        if len(paid_payments) != 1:

            raise BookingServiceError(
                409,
                "booking_payment_not_verified",
                "訂單尚未完成有效付款確認",
            )

        payment = paid_payments[0]

        if (
            payment.amount != booking.total_amount
            or payment.paid_at is None
            or not payment.provider_trade_no
            or not payment.provider_trade_no.strip()
        ):

            raise BookingServiceError(
                409,
                "invalid_booking_payment",
                "訂單付款紀錄不完整或金額不一致",
            )

        # 7. 檢查是否存在其他需要核對的付款

        conflicting_payment = db.scalar(
            select(Payment.payment_id)
            .where(
                Payment.booking_id == booking_id,
                Payment.payment_id != payment.payment_id,
                Payment.status.not_in(
                    ("failed", "expired")
                ),
            )
            .limit(1)
        )

        if conflicting_payment is not None:

            raise BookingServiceError(
                409,
                "booking_payment_requires_review",
                "訂單存在其他需要核對的付款紀錄",
            )

        # 8. 防止重複借出

        if all(
            rental.status == "checked_out"
            for rental in rentals
        ):

            result = build_booking_detail(
                db,
                booking,
                now,
            )

            db.commit()

            return result

        # 9. 所有租借項目必須已確認

        if any(
            rental.status != "confirmed"
            for rental in rentals
        ):

            raise BookingServiceError(
                409,
                "invalid_rental_status",
                "訂單內有器材不符合借出條件",
            )

        # 10. 檢查每台實體器材

        allocated_unit_ids = set()

        for rental in rentals:

            # 防止同一訂單重複分配器材

            if rental.unit_id in allocated_unit_ids:

                raise BookingServiceError(
                    409,
                    "duplicate_reserved_unit",
                    "訂單內存在重複分配的實體器材",
                )

            allocated_unit_ids.add(
                rental.unit_id
            )

            # 尚未到達租借開始時間

            if now < rental.start_at:

                raise BookingServiceError(
                    409,
                    "rental_not_started",
                    "尚未到達租借開始時間",
                )

            # 已經超過租借結束時間

            if now >= rental.end_at:

                raise BookingServiceError(
                    409,
                    "rental_period_ended",
                    "租借時段已經結束",
                )

            # 查詢實體器材

            unit = db.get(
                EquipmentUnit,
                rental.unit_id,
            )

            if unit is None:

                raise BookingServiceError(
                    409,
                    "reserved_unit_not_found",
                    "找不到訂單分配的實體器材",
                )

            # 器材必須處於可使用狀態

            if unit.unit_status != "available":

                raise BookingServiceError(
                    409,
                    "reserved_unit_unavailable",
                    "訂單分配的器材目前不可使用",
                )

            # 檢查器材是否仍在其他顧客手上
            # 不論其他訂單的狀態或預計歸還時間

            outstanding_rental = db.scalar(
                select(Rental.rental_id)
                .where(
                    Rental.unit_id == rental.unit_id,
                    Rental.booking_id != booking_id,
                    Rental.status == "checked_out",
                )
                .limit(1)
            )

            if outstanding_rental is not None:

                raise BookingServiceError(
                    409,
                    "equipment_unit_not_returned",
                    "此器材仍有尚未歸還的租借紀錄",
                )

            # 檢查其他有效預約的時段衝突

            conflicting_rental = db.scalar(
                select(Rental.rental_id)
                .join(
                    Booking,
                    Rental.booking_id
                    == Booking.booking_id,
                )
                .where(
                    Rental.unit_id == rental.unit_id,
                    Rental.booking_id != booking_id,

                    Booking.status.in_(
                        availability_service
                        .OCCUPYING_BOOKING_STATUSES
                    ),

                    ~safely_expirable_booking_condition(
                        now
                    ),

                    Rental.status.in_(
                        availability_service
                        .OCCUPYING_RENTAL_STATUSES
                    ),

                    Rental.start_at < rental.end_at,

                    Rental.end_at > rental.start_at,
                )
                .limit(1)
            )

            if conflicting_rental is not None:

                raise BookingServiceError(
                    409,
                    "reserved_unit_conflict",
                    "器材與其他有效租借紀錄發生衝突",
                )

        # 11. 同步管理員身分

        operator = sync_authenticated_user(
            db,
            identity,
        )

        # 12. 全部器材通過檢查後才更新

        for rental in rentals:

            rental.status = "checked_out"

            db.add(
                RentalEvent(
                    rental_id=rental.rental_id,
                    event_type="checked_out",
                    occurred_at=now,
                    notes=(
                        "整筆訂單借出；"
                        f"操作人員 ID：{operator.id}"
                    ),
                )
            )

        # 13. 寫入目前交易

        db.flush()

        # 14. 建立回傳資料

        result = build_booking_detail(
            db,
            booking,
            now,
        )

        # 15. 全部成功才提交

        db.commit()

        return result

    except UserIdentityError as exc:

        db.rollback()

        raise BookingServiceError(
            409,
            "user_identity_conflict",
            str(exc),
        ) from exc

    except IntegrityError as exc:

        db.rollback()

        raise BookingServiceError(
            409,
            "booking_checkout_conflict",
            "器材借出時發生資料衝突",
        ) from exc

    except Exception:

        db.rollback()

        raise


def return_booking(
    db: Session,
    identity: AuthenticatedUser,
    booking_id: int,
):

    # 1. 驗證操作人員權限

    validate_rental_operation_permission(
        identity,
        "return_rentals",
    )

    try:

        # 2. 在查詢資料庫前取得寫入鎖

        begin_write_transaction(db)

        now = availability_service.utc_now()

        # 3. 查詢租借訂單

        booking = db.get(
            Booking,
            booking_id,
        )

        if booking is None:

            raise BookingServiceError(
                404,
                "booking_not_found",
                "找不到指定的租借訂單",
            )

        # 4. 查詢所有租借項目

        rentals = db.scalars(
            select(Rental)
            .where(
                Rental.booking_id == booking_id
            )
            .order_by(
                Rental.rental_id
            )
        ).all()

        if not rentals:

            raise BookingServiceError(
                409,
                "booking_has_no_rentals",
                "此訂單沒有租借項目",
            )

        # 5. 防止重複歸還

        if (
            booking.status == "completed"
            and all(
                rental.status == "returned"
                for rental in rentals
            )
        ):

            result = build_booking_detail(
                db,
                booking,
                now,
            )

            db.commit()

            return result

        # 6. 確認訂單狀態

        if booking.status not in ("confirmed", "cancel_rejected"):

            raise BookingServiceError(
                409,
                "booking_not_returnable",
                "目前訂單狀態不允許執行一般歸還流程",
            )

        # 7. 確認所有器材均已借出

        if any(
            rental.status != "checked_out"
            for rental in rentals
        ):

            raise BookingServiceError(
                409,
                "invalid_rental_status",
                "訂單內有器材尚未借出或狀態異常",
            )

        # 8. 準備實體器材資料

        allocated_unit_ids = set()

        unit_records = {}

        for rental in rentals:

            # 防止重複分配同一台器材

            if rental.unit_id in allocated_unit_ids:

                raise BookingServiceError(
                    409,
                    "duplicate_reserved_unit",
                    "訂單內存在重複分配的實體器材",
                )

            allocated_unit_ids.add(
                rental.unit_id
            )

            # 查詢實體器材

            unit = db.get(
                EquipmentUnit,
                rental.unit_id,
            )

            if unit is None:

                raise BookingServiceError(
                    409,
                    "reserved_unit_not_found",
                    "找不到訂單分配的實體器材",
                )

            unit_records[rental.unit_id] = unit

        # 9. 同步操作人員身分

        operator = sync_authenticated_user(
            db,
            identity,
        )

        # 10. 更新所有租借項目

        for rental in rentals:

            unit = unit_records[
                rental.unit_id
            ]

            # 記錄是否逾期歸還

            is_overdue = (
                now > rental.end_at
            )

            # 更新租借狀態

            record_overdue(db, rental, now)
            rental.status = "returned"

            # 已退役器材不得重新啟用

            if unit.unit_status != "retired":

                try:

                    enter_maintenance(
                        unit,
                        now,
                        restart_cycle=True,
                    )

                except MaintenanceServiceError as exc:

                    raise BookingServiceError(
                        exc.status_code,
                        exc.error_code,
                        exc.message,
                    ) from exc


            # 準備歸還紀錄

            event_notes = (
                "整筆訂單歸還；"
                f"操作人員 ID：{operator.id}"
            )

            if is_overdue:

                event_notes += "；逾期歸還"

            else:

                event_notes += "；期限內歸還"

            if unit.unit_status == "retired":

                event_notes += "；保留退役狀態"

            else:

                event_notes += "；等待器材檢查"

            # 新增歸還事件

            db.add(
                RentalEvent(
                    rental_id=rental.rental_id,
                    event_type="returned",
                    occurred_at=now,
                    notes=event_notes,
                )
            )

        # 11. 更新整筆訂單狀態

        booking.status = "completed"

        # 12. 寫入目前交易，並結案已排除的逾期／重疊警示

        resolve_finished_rentals(db)

        # 13. 建立回傳資料

        result = build_booking_detail(
            db,
            booking,
            now,
        )

        # 14. 全部成功後才提交

        db.commit()

        return result

    except UserIdentityError as exc:

        db.rollback()

        raise BookingServiceError(
            409,
            "user_identity_conflict",
            str(exc),
        ) from exc

    except IntegrityError as exc:

        db.rollback()

        raise BookingServiceError(
            409,
            "booking_return_conflict",
            "器材歸還時發生資料衝突",
        ) from exc

    except Exception:

        db.rollback()

        raise

def to_utc_aware(value):

    if value is None:

        return None

    if value.tzinfo is None:

        return value.replace(
            tzinfo=timezone.utc
        )

    return value.astimezone(
        timezone.utc
    )


def get_effective_booking_status(
    db: Session,
    booking: Booking,
    now,
):
    """
    計算目前應顯示的訂單狀態。

    查詢時不直接修改資料庫。
    """

    if (
        booking.status == "pending_payment"
        and booking.payment_deadline_at is not None
        and booking.payment_deadline_at <= now
        and can_safely_expire_booking(
            db,
            booking.booking_id,
            now,
        )
    ):

        return "expired"

    return booking.status

def build_booking_detail(
    db: Session,
    booking: Booking,
    now,
):

    query = (
        select(
            Rental,
            Equipment,
        )
        .join(
            EquipmentUnit,
            Rental.unit_id == EquipmentUnit.unit_id,
        )
        .join(
            Equipment,
            EquipmentUnit.equipment_id
            == Equipment.equipment_id,
        )
        .where(
            Rental.booking_id == booking.booking_id
        )
        .order_by(
            Rental.rental_id
        )
    )

    records = db.execute(query).all()

    rental_responses = []

    effective_status = (
        get_effective_booking_status(
            db,
            booking,
            now,
        )
    )

    for rental, equipment in records:

        rental_status = rental.status

        # 逾期訂單的待付款租借項目，
        # 查詢時顯示為已取消。

        if (
            effective_status == "expired"
            and rental_status == "pending"
        ):

            rental_status = "canceled"

        rental_responses.append(
            RentalRead(
                rental_id=rental.rental_id,
                equipment_id=equipment.equipment_id,
                equipment_name=equipment.name,
                daily_rate_at_booking=(
                    rental.daily_rate_at_booking
                ),
                start_at=to_utc_aware(
                    rental.start_at
                ),
                end_at=to_utc_aware(
                    rental.end_at
                ),
                rental_days=rental.rental_days,
                rental_hours=rental.rental_hours,
                rental_amount=rental.rental_amount,
                status=rental_status,
            )
        )

    return BookingRead(
        booking_id=booking.booking_id,
        booking_number=booking.booking_number,
        total_amount=booking.total_amount,
        status=effective_status,
        payment_deadline_at=to_utc_aware(
            booking.payment_deadline_at
        ),
        created_at=to_utc_aware(
            booking.created_at
        ),
        rentals=rental_responses,
    )


def list_my_bookings(
    db: Session,
    identity: AuthenticatedUser,
    limit: int = 50,
    offset: int = 0,
):

    if not identity.is_active:

        raise BookingServiceError(
            403,
            "account_inactive",
            "此帳號已停用",
        )

    if (
        limit < 1
        or limit > 100
        or offset < 0
    ):

        raise BookingServiceError(
            422,
            "invalid_pagination",
            "訂單分頁參數錯誤",
        )

    user = find_authenticated_user(db, identity)

    # 尚未建立過租借訂單的使用者，
    # 直接回傳空清單，不建立本機帳號。

    if user is None:

        return []

    now = availability_service.utc_now()

    rental_count = (
        select(func.count(Rental.rental_id))
        .where(
            Rental.booking_id == Booking.booking_id
        )
        .correlate(Booking)
        .scalar_subquery()
    )

    next_pickup = (
        select(func.min(Rental.start_at))
        .where(Rental.booking_id == Booking.booking_id, Rental.status == "confirmed")
        .correlate(Booking)
        .scalar_subquery()
    )
    next_return = (
        select(func.min(Rental.end_at))
        .where(Rental.booking_id == Booking.booking_id, Rental.status == "checked_out")
        .correlate(Booking)
        .scalar_subquery()
    )

    rebook_equipment = (
        select(func.min(Equipment.equipment_id))
        .select_from(Rental)
        .join(EquipmentUnit, EquipmentUnit.unit_id == Rental.unit_id)
        .join(Equipment, Equipment.equipment_id == EquipmentUnit.equipment_id)
        .where(Rental.booking_id == Booking.booking_id)
        .having(func.count(func.distinct(Equipment.equipment_id)) == 1)
        .having(func.min(Equipment.is_listed) == 1)
        .correlate(Booking)
        .scalar_subquery()
    )

    query = (
        select(
            Booking,
            rental_count.label("rental_count"),
            next_pickup.label("next_pickup_at"),
            next_return.label("next_return_at"),
            rebook_equipment.label("rebook_equipment_id"),
        )
        .where(
            Booking.user_id == user.id
        )
        .order_by(
            Booking.created_at.desc(),
            Booking.booking_id.desc(),
        )
        .limit(limit)
        .offset(offset)
    )

    records = db.execute(query).all()

    results = []

    for booking, count, pickup_at, return_at, equipment_id in records:

        results.append(
            CustomerBookingSummary(
                booking_id=booking.booking_id,
                booking_number=booking.booking_number,
                total_amount=booking.total_amount,
                status=get_effective_booking_status(
                    db,
                    booking,
                    now,
                ),
                payment_deadline_at=to_utc_aware(
                    booking.payment_deadline_at
                ),
                created_at=to_utc_aware(
                    booking.created_at
                ),
                rental_count=count,
                next_pickup_at=to_utc_aware(pickup_at),
                next_return_at=to_utc_aware(return_at),
                rebook_equipment_id=equipment_id,
            )
        )

    return results


def get_my_booking(
    db: Session,
    identity: AuthenticatedUser,
    booking_id: int,
):

    if not identity.is_active:

        raise BookingServiceError(
            403,
            "account_inactive",
            "此帳號已停用",
        )

    user = find_authenticated_user(db, identity)

    if user is None:

        raise BookingServiceError(
            404,
            "booking_not_found",
            "找不到指定的租借訂單",
        )

    booking = db.scalar(
        select(Booking).where(
            Booking.booking_id == booking_id,
            Booking.user_id == user.id,
        )
    )

    if booking is None:

        raise BookingServiceError(
            404,
            "booking_not_found",
            "找不到指定的租借訂單",
        )

    now = availability_service.utc_now()

    return build_booking_detail(
        db,
        booking,
        now,
    )

def cancel_my_booking(
    db: Session,
    identity: AuthenticatedUser,
    booking_id: int,
):

    # 檢查使用者帳號

    if not identity.is_active:

        raise BookingServiceError(
            403,
            "account_inactive",
            "此帳號已停用",
        )

    try:

        # 必須先取得寫入鎖，再查詢資料庫

        begin_write_transaction(db)

        now = availability_service.utc_now()

        user = find_authenticated_user(db, identity)

        if user is None:

            raise BookingServiceError(
                404,
                "booking_not_found",
                "找不到指定的租借訂單",
            )

        # 只能取消自己的訂單

        booking = db.scalar(
            select(Booking).where(
                Booking.booking_id == booking_id,
                Booking.user_id == user.id,
            )
        )

        if booking is None:

            raise BookingServiceError(
                404,
                "booking_not_found",
                "找不到指定的租借訂單",
            )

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        # 檢查訂單是否具有租借項目

        if not rentals:

            raise BookingServiceError(
                409,
                "booking_has_no_rentals",
                "此訂單沒有租借項目",
            )

        # 已借出或已歸還，不允許取消

        if any(
            rental.status in (
                "checked_out",
                "returned",
            )
            for rental in rentals
        ):

            raise BookingServiceError(
                409,
                "booking_already_started",
                "已借出或已歸還的訂單無法取消",
            )

        # 避免重複取消或重複申請

        if booking.status in (
            "canceled",
            "expired",
            "cancel_requested",
        ):

            result = build_booking_detail(
                db,
                booking,
                now,
            )

            db.commit()

            return result

        # 情況一：尚未付款

        if booking.status == "pending_payment":

            if any(
                rental.status != "pending"
                for rental in rentals
            ):

                raise BookingServiceError(
                    409,
                    "invalid_rental_status",
                    "租借項目狀態異常，無法取消",
                )

            # 若已存在可能涉及金流的付款紀錄，
            # 暫時禁止直接取消，避免付款與取消衝突。

            if has_payment_requiring_review(
                db,
                booking_id,
            ):

                raise BookingServiceError(
                    409,
                    "payment_requires_review",
                    "付款紀錄需要確認，暫時無法取消",
                )

            # 判斷是否已經超過付款期限

            is_expired = (
                booking.payment_deadline_at
                is not None
                and booking.payment_deadline_at
                <= now
            )

            if is_expired:

                booking.status = "expired"

                event_notes = "等待付款逾期"

            else:

                booking.status = "canceled"

                event_notes = "顧客取消未付款訂單"

            # 取消所有租借項目

            for rental in rentals:

                rental.status = "canceled"

                db.add(
                    RentalEvent(
                        rental_id=rental.rental_id,
                        event_type="canceled",
                        occurred_at=now,
                        notes=event_notes,
                    )
                )

            resolve_finished_rentals(db)

        # 情況二：已確認的訂單

        elif booking.status == "confirmed":

            if any(
                rental.status != "confirmed"
                for rental in rentals
            ):

                raise BookingServiceError(
                    409,
                    "invalid_rental_status",
                    "租借項目狀態異常，無法申請取消",
                )

            # 不直接釋放器材
            # 等待取消審核及退款流程

            booking.status = "cancel_requested"

        # 情況三：其他不允許取消的狀態

        else:

            raise BookingServiceError(
                409,
                "booking_not_cancelable",
                "目前的訂單狀態不允許取消",
            )

        db.flush()

        result = build_booking_detail(
            db,
            booking,
            now,
        )

        db.commit()

        return result

    except IntegrityError as exc:

        db.rollback()

        raise BookingServiceError(
            409,
            "booking_conflict",
            "取消訂單時發生資料衝突",
        ) from exc

    except Exception:

        db.rollback()

        raise

def validate_admin_booking_access(
    identity: AuthenticatedUser,
):

    if not identity.is_active:

        raise BookingServiceError(
            403,
            "account_inactive",
            "此帳號已停用",
        )

    if identity.role == UserRole.OWNER:

        return

    if (
        identity.role == UserRole.ADMIN
        and "view_rentals" in identity.permissions
    ):

        return

    raise BookingServiceError(
        403,
        "permission_denied",
        "沒有查看租借訂單的權限",
    )


def list_admin_bookings(
    db: Session,
    identity: AuthenticatedUser,
    booking_status: str | None = None,
    keyword: str | None = None,
    limit: int = 50,
    offset: int = 0,
    today_task: TodayTask | None = None,
):

    validate_admin_booking_access(identity)

    if (
        limit < 1
        or limit > 100
        or offset < 0
        or offset > 2**63 - 1
    ):

        raise BookingServiceError(
            422,
            "invalid_pagination",
            "訂單分頁參數錯誤",
        )

    valid_statuses = (
        "pending_payment",
        "payment_verifying",
        "confirmed",
        "cancel_requested",
        "cancel_rejected",
        "refunding",
        "canceled",
        "expired",
        "completed",
    )

    if (
        booking_status is not None
        and booking_status not in valid_statuses
    ):

        raise BookingServiceError(
            422,
            "invalid_booking_status",
            "無效的訂單狀態",
        )

    now = availability_service.utc_now()

    rental_count = (
        select(func.count(Rental.rental_id))
        .where(
            Rental.booking_id == Booking.booking_id
        )
        .correlate(Booking)
        .scalar_subquery()
    )

    task_time = (
        today_rental_task_time(today_task, taipei_day_start(now))
        if today_task is not None else literal(None)
    )
    scheduled_at = task_time.label("task_scheduled_at")

    query = (
        select(
            Booking,
            User,
            rental_count.label("rental_count"),
            scheduled_at,
        )
        .join(
            User,
            Booking.user_id == User.id,
        )
    )

    if today_task is not None:
        query = query.where(task_time.is_not(None))

    # 計算已超過付款期限的訂單

    expired_pending = (
        safely_expirable_booking_condition(now)
    )

    # 依照實際顯示狀態篩選

    if booking_status == "expired":

        query = query.where(
            or_(
                Booking.status == "expired",
                expired_pending,
            )
        )

    elif booking_status == "pending_payment":

        query = query.where(
            Booking.status == "pending_payment",
            ~expired_pending,
        )

    elif booking_status is not None:

        query = query.where(
            Booking.status == booking_status
        )

    # 搜尋訂單編號或使用者名稱

    if keyword is not None:

        keyword = keyword.strip()

        if len(keyword) > 100:

            raise BookingServiceError(
                422,
                "invalid_keyword",
                "搜尋關鍵字過長",
            )

        if keyword:

            query = query.where(
                or_(
                    Booking.booking_number.contains(
                        keyword,
                        autoescape=True,
                    ),
                    User.username.contains(
                        keyword,
                        autoescape=True,
                    ),
                )
            )

    ordering = (
        (scheduled_at.asc(), Booking.booking_id.asc())
        if today_task is not None
        else (Booking.created_at.desc(), Booking.booking_id.desc())
    )
    query = query.order_by(*ordering).limit(limit).offset(offset)

    records = db.execute(query).all()

    results = []

    for booking, user, count, task_at in records:

        results.append(
            AdminBookingSummary(
                booking_id=booking.booking_id,
                booking_number=booking.booking_number,
                user_id=user.id,
                username=user.username,
                total_amount=booking.total_amount,
                status=get_effective_booking_status(
                    db,
                    booking,
                    now,
                ),
                payment_deadline_at=to_utc_aware(
                    booking.payment_deadline_at
                ),
                created_at=to_utc_aware(
                    booking.created_at
                ),
                rental_count=count,
                **({"task_scheduled_at": to_utc_aware(task_at)} if task_at is not None else {}),
            )
        )

    return results


def get_admin_booking(
    db: Session,
    identity: AuthenticatedUser,
    booking_id: int,
):

    validate_admin_booking_access(identity)

    record = db.execute(
        select(
            Booking,
            User,
        )
        .join(
            User,
            Booking.user_id == User.id,
        )
        .where(
            Booking.booking_id == booking_id
        )
    ).first()

    if record is None:

        raise BookingServiceError(
            404,
            "booking_not_found",
            "找不到指定的租借訂單",
        )

    booking, user = record

    now = availability_service.utc_now()

    effective_status = get_effective_booking_status(
        db,
        booking,
        now,
    )

    query = (
        select(
            Rental,
            EquipmentUnit,
            Equipment,
        )
        .join(
            EquipmentUnit,
            Rental.unit_id == EquipmentUnit.unit_id,
        )
        .join(
            Equipment,
            EquipmentUnit.equipment_id
            == Equipment.equipment_id,
        )
        .where(
            Rental.booking_id == booking_id
        )
        .order_by(
            Rental.rental_id
        )
    )

    rental_records = db.execute(query).all()

    rental_responses = []

    for rental, unit, equipment in rental_records:

        rental_status = rental.status

        if (
            effective_status == "expired"
            and rental_status == "pending"
        ):

            rental_status = "canceled"

        rental_responses.append(
            AdminRentalRead(
                rental_id=rental.rental_id,
                equipment_id=equipment.equipment_id,
                equipment_name=equipment.name,
                unit_id=unit.unit_id,
                asset_tag=unit.asset_tag,
                unit_status=unit.unit_status,
                daily_rate_at_booking=(
                    rental.daily_rate_at_booking
                ),
                start_at=to_utc_aware(
                    rental.start_at
                ),
                end_at=to_utc_aware(
                    rental.end_at
                ),
                rental_days=rental.rental_days,
                rental_hours=rental.rental_hours,
                rental_amount=rental.rental_amount,
                status=rental_status,
            )
        )

    return AdminBookingRead(
        booking_id=booking.booking_id,
        booking_number=booking.booking_number,
        user_id=user.id,
        username=user.username,
        total_amount=booking.total_amount,
        status=effective_status,
        payment_deadline_at=to_utc_aware(
            booking.payment_deadline_at
        ),
        created_at=to_utc_aware(
            booking.created_at
        ),
        rentals=rental_responses,
    )

# 管理員查詢租借事件紀錄

def list_booking_events(
    db: Session,
    identity: AuthenticatedUser,
    booking_id: int,
    limit: int = 50,
    offset: int = 0,
) -> list[RentalEventRead]:

    # 驗證管理員查詢權限

    validate_admin_booking_access(identity)

    # 驗證分頁參數

    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or limit < 1
        or limit > 100
        or isinstance(offset, bool)
        or not isinstance(offset, int)
        or offset < 0
        or offset > 2**63 - 1
    ):

        raise BookingServiceError(
            422,
            "invalid_pagination",
            "分頁參數不合法",
        )

    # 確認訂單存在

    booking = db.get(
        Booking,
        booking_id,
    )

    if booking is None:

        raise BookingServiceError(
            404,
            "booking_not_found",
            "找不到指定租借訂單",
        )

    # 查詢該訂單所有實體器材的事件

    statement = (
        select(
            RentalEvent,
            Rental,
            EquipmentUnit,
        )
        .join(
            Rental,
            RentalEvent.rental_id
            == Rental.rental_id,
        )
        .join(
            EquipmentUnit,
            Rental.unit_id
            == EquipmentUnit.unit_id,
        )
        .where(
            Rental.booking_id == booking_id
        )
        .order_by(
            RentalEvent.occurred_at.asc(),
            RentalEvent.event_id.asc(),
        )
        .limit(limit)
        .offset(offset)
    )

    rows = db.execute(statement).all()

    results = []

    for event, rental, unit in rows:

        record = RentalEventRead(
            event_id=event.event_id,
            rental_id=rental.rental_id,
            booking_id=rental.booking_id,
            unit_id=unit.unit_id,
            asset_tag=unit.asset_tag,
            event_type=event.event_type,
            occurred_at=to_utc_aware(
                event.occurred_at
            ),
            notes=event.notes,
        )

        results.append(record)

    return results


# 退款可以直接完成的付款來源（模擬金流與本機展示付款）。
# 真實金流尚未串接退款，不得在此自動標示為已退款。

AUTO_REFUND_PROVIDERS = (
    "mock",
    "local_demo",
)


def review_cancellation(
    db: Session,
    identity: AuthenticatedUser,
    booking_id: int,
    decision: str,
):

    # 1. 驗證操作人員權限

    validate_rental_operation_permission(
        identity,
        "cancel_rentals",
    )

    if decision not in ("approve", "reject"):

        raise BookingServiceError(
            422,
            "validation_error",
            "審核結果格式錯誤",
        )

    try:

        # 2. 在查詢資料庫前取得寫入鎖

        begin_write_transaction(db)

        now = availability_service.utc_now()

        booking, rentals = _reviewable_booking(db, booking_id, decision)

        if decision == "reject":

            # 3a. 駁回：維持原預約，之後可照常借出

            booking.status = "cancel_rejected"

            return _commit_detail(db, booking, now)

        payment = _refundable_payment(db, booking)

        if payment.provider in AUTO_REFUND_PROVIDERS:

            # 3b. 模擬付款：直接完成退款

            _finish_refund(db, booking, rentals, payment, now)

            return _commit_detail(db, booking, now)

        if payment.provider != "ecpay":

            raise BookingServiceError(
                409,
                "refund_unavailable",
                "此付款方式尚不支援自動退款，請人工處理",
            )

        # 3c. 綠界：先標記退款處理中並提交，釋放寫入鎖後才呼叫綠界，
        # 避免網路等待期間阻擋其他寫入；也防止同時重複退款。

        payment.status = "refunding"
        booking.status = "refunding"
        refund = {
            "payment_id": payment.payment_id,
            "merchant_trade_no": payment.merchant_trade_no,
            "trade_no": payment.provider_trade_no,
            "amount": payment.amount,
        }
        db.commit()

    except IntegrityError as exc:

        db.rollback()

        raise BookingServiceError(
            409,
            "booking_conflict",
            "審核取消申請時發生資料衝突",
        ) from exc

    except Exception:

        db.rollback()

        raise

    return _refund_with_ecpay(db, booking_id, refund)


def _commit_detail(db, booking, now):

    db.flush()

    result = build_booking_detail(
        db,
        booking,
        now,
    )

    db.commit()

    return result


def _reviewable_booking(db, booking_id, decision):

    booking = db.get(
        Booking,
        booking_id,
    )

    if booking is None:

        raise BookingServiceError(
            404,
            "booking_not_found",
            "找不到指定的租借訂單",
        )

    # 只有取消申請中的訂單可以審核；
    # 綠界退款結果不明的訂單（refunding）可以再次核准以重試退款。

    retrying = booking.status == "refunding" and decision == "approve"

    if booking.status != "cancel_requested" and not retrying:

        raise BookingServiceError(
            409,
            "booking_not_reviewable",
            "只有取消申請中的訂單可以審核",
        )

    rentals = db.scalars(
        select(Rental)
        .where(
            Rental.booking_id == booking_id
        )
        .order_by(
            Rental.rental_id
        )
    ).all()

    if not rentals:

        raise BookingServiceError(
            409,
            "booking_has_no_rentals",
            "此訂單沒有租借項目",
        )

    # 取消申請只允許在借出前提出，所有項目必須仍為 confirmed

    if any(
        rental.status != "confirmed"
        for rental in rentals
    ):

        raise BookingServiceError(
            409,
            "invalid_rental_status",
            "租借項目狀態異常，無法審核取消申請",
        )

    return booking, rentals


def _refundable_payment(db, booking):

    # 確認唯一有效付款：一般為 paid；重試綠界退款時為 refunding

    expected = "refunding" if booking.status == "refunding" else "paid"

    payments = db.scalars(
        select(Payment).where(
            Payment.booking_id == booking.booking_id,
            Payment.status.not_in(
                ("failed", "expired")
            ),
        )
    ).all()

    if any(payment.status != expected for payment in payments):

        raise BookingServiceError(
            409,
            "booking_payment_requires_review",
            "訂單存在其他需要核對的付款紀錄",
        )

    if len(payments) != 1:

        raise BookingServiceError(
            409,
            "booking_payment_not_verified",
            "訂單尚未完成有效付款確認",
        )

    payment = payments[0]

    if payment.amount != booking.total_amount:

        raise BookingServiceError(
            409,
            "invalid_booking_payment",
            "訂單付款紀錄不完整或金額不一致",
        )

    if payment.provider == "ecpay" and not payment.provider_trade_no:

        raise BookingServiceError(
            409,
            "invalid_booking_payment",
            "綠界付款缺少交易編號，無法退款",
        )

    return payment


def _finish_refund(db, booking, rentals, payment, now):

    payment.status = "refunded"

    booking.status = "canceled"

    for rental in rentals:

        rental.status = "canceled"

        db.add(
            RentalEvent(
                rental_id=rental.rental_id,
                event_type="canceled",
                occurred_at=now,
                notes="取消申請核准，已退款",
            )
        )

    resolve_finished_rentals(db)


def _refund_with_ecpay(db, booking_id, refund):

    from app.services import ecpay

    try:
        message = ecpay.refund(
            ecpay.load_config(),
            merchant_trade_no=refund["merchant_trade_no"],
            trade_no=refund["trade_no"],
            amount=refund["amount"],
        )
        outcome, detail = "refunded", message
    except ecpay.ECPayRefundError as exc:
        outcome, detail = "refused", str(exc)
    except (ecpay.ECPayRefundUncertain, ecpay.ECPayConfigError) as exc:
        outcome, detail = "uncertain", str(exc)

    try:

        begin_write_transaction(db)

        now = availability_service.utc_now()

        booking = db.get(Booking, booking_id)
        payment = db.get(Payment, refund["payment_id"])

        if booking.status != "refunding" or payment.status != "refunding":

            # 其他操作已處理這筆退款
            logger.error("ECPay refund for booking %s finished as %s but state is %s/%s",
                         booking_id, outcome, booking.status, payment.status)
            return _commit_detail(db, booking, now)

        if outcome == "refunded":

            rentals = db.scalars(
                select(Rental).where(Rental.booking_id == booking_id)
                .order_by(Rental.rental_id)
            ).all()

            _finish_refund(db, booking, rentals, payment, now)

            return _commit_detail(db, booking, now)

        if outcome == "refused":

            # 綠界確定未退款：回到取消申請中，可再次審核
            payment.status = "paid"
            booking.status = "cancel_requested"
            db.commit()

            logger.warning("ECPay refused refund for booking %s: %s", booking_id, detail)

            raise BookingServiceError(
                409,
                "refund_failed",
                "綠界拒絕退款，訂單維持取消申請中：" + detail[:200],
            )

        # 結果不明：維持退款處理中，可再次核准以重試
        db.rollback()

        logger.error("ECPay refund for booking %s uncertain: %s", booking_id, detail)

        raise BookingServiceError(
            503,
            "refund_uncertain",
            "無法確認綠界退款結果，訂單維持退款處理中，請稍後再核准一次",
        )

    except BookingServiceError:

        raise

    except Exception:

        db.rollback()

        raise

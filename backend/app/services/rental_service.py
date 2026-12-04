
from datetime import timedelta, timezone
from math import ceil
from uuid import uuid4

from sqlalchemy import select, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole

from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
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
    BookingSummary,
    RentalRead,
)

from app.services import availability_service

from app.services.transaction_service import (
    begin_write_transaction,
)

from app.services.user_service import (
    UserIdentityError,
    get_user_by_external_id,
    sync_authenticated_user,
)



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

    db.flush()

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

            duration = end_at - start_at

            rental_days = ceil(
                duration.total_seconds() / 86400
            )

            daily_rate = equipment.daily_rate

            rental_amount = daily_rate * rental_days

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


def checkout_booking(db: Session, booking_id: int):
    """
    將整筆訂單中的所有器材一起取件。

    規則：
    1. 訂單必須存在。
    2. 訂單必須處於 confirmed 狀態。
    3. 所有 Rental 必須處於 confirmed 狀態。
    4. 全部成功後，所有 Rental 改為 checked_out。
    5. 每筆 Rental 都新增一筆 RentalEvent。
    """

    # 1. 查詢訂單
    booking = db.get(Booking, booking_id)

    if booking is None:
        raise ValueError("找不到這筆訂單")

    if booking.status != "confirmed":
        raise ValueError("只有已確認的訂單才能取件")

    # 2. 查詢這筆訂單的所有租借紀錄
    rentals = db.scalars(
        select(Rental)
        .where(Rental.booking_id == booking_id)
        .with_for_update()
    ).all()

    if not rentals:
        raise ValueError("訂單沒有租借紀錄")

    # 3. 確認所有器材都可以取件
    for rental in rentals:
        if rental.status != "confirmed":
            raise ValueError("訂單內有器材尚未確認，無法整筆取件")

    # 4. 一起更新所有器材
    for rental in rentals:
        rental.status = "checked_out"

        event = RentalEvent(
            rental_id=rental.rental_id,
            event_type="checked_out",
            notes="整筆訂單取件"
        )
        db.add(event)

    # 5. 提交交易
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    return rentals

def return_booking(db: Session, booking_id: int):
    """
    將整筆訂單中的所有器材一起歸還。

    規則：
    1. 訂單必須存在。
    2. 訂單必須處於 confirmed 狀態。
    3. 所有 Rental 必須處於 checked_out 狀態。
    4. 全部 Rental 改為 returned。
    5. 所有 EquipmentUnit 改為 maintenance，等待管理者檢查。
    6. 每筆 Rental 都新增一筆 RentalEvent。
    7. Booking 改為 completed。
    """

    # 1. 查詢訂單
    booking = db.get(Booking, booking_id)

    if booking is None:
        raise ValueError("找不到這筆訂單")

    if booking.status != "confirmed":
        raise ValueError("只有已確認的訂單才能歸還")

    # 2. 查詢訂單中的所有租借紀錄
    rentals = db.scalars(
        select(Rental)
        .where(Rental.booking_id == booking_id)
        .with_for_update()
    ).all()

    if not rentals:
        raise ValueError("訂單沒有租借紀錄")

    # 3. 確認所有器材都已取件
    for rental in rentals:
        if rental.status != "checked_out":
            raise ValueError("訂單內有器材尚未取件，無法整筆歸還")

    # 4. 一起更新所有器材
    try:
        for rental in rentals:
            # 更新租借紀錄
            rental.status = "returned"

            # 將實體器材設為維護中，暫停出租
            unit = db.get(EquipmentUnit, rental.unit_id)

            if unit is None:
                raise ValueError(
                    f"找不到實體器材 {rental.unit_id}"
                )

            unit.unit_status = "maintenance"

            # 新增歸還事件
            event = RentalEvent(
                rental_id=rental.rental_id,
                event_type="returned",
                notes="整筆訂單歸還，等待管理者檢查"
            )
            db.add(event)

        # 5. 更新整筆訂單狀態
        booking.status = "completed"

        # 6. 提交交易
        db.commit()

    except Exception:
        db.rollback()
        raise

    return rentals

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

    user = get_user_by_external_id(
        db,
        identity.external_user_id,
    )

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

    query = (
        select(
            Booking,
            rental_count.label("rental_count"),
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

    for booking, count in records:

        results.append(
            BookingSummary(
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

    user = get_user_by_external_id(
        db,
        identity.external_user_id,
    )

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

        user = get_user_by_external_id(
            db,
            identity.external_user_id,
        )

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

    query = (
        select(
            Booking,
            User,
            rental_count.label("rental_count"),
        )
        .join(
            User,
            Booking.user_id == User.id,
        )
    )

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

    # 最新訂單優先，並進行分頁

    query = (
        query
        .order_by(
            Booking.created_at.desc(),
            Booking.booking_id.desc(),
        )
        .limit(limit)
        .offset(offset)
    )

    records = db.execute(query).all()

    results = []

    for booking, user, count in records:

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

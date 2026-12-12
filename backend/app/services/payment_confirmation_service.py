
from datetime import datetime

from sqlalchemy import select, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Booking,
    EquipmentUnit,
    Payment,
    Rental,
    RentalEvent,
)

from app.services import availability_service

from app.services.payment_guard_service import (
    safely_expirable_booking_condition,
)

from app.services.rental_service import (
    BookingServiceError,
    build_booking_detail,
)

from app.services.transaction_service import (
    begin_write_transaction,
)


# 檢查付款確認時的器材分配是否仍然有效

def validate_reserved_units(
    db: Session,
    rentals: list[Rental],
    now: datetime,
):

    allocated_unit_ids = set()

    for rental in rentals:

        # 同一筆訂單不得重複分配相同實體器材

        if rental.unit_id in allocated_unit_ids:

            raise BookingServiceError(
                409,
                "duplicate_reserved_unit",
                "訂單內存在重複分配的實體器材",
            )

        allocated_unit_ids.add(rental.unit_id)

        # 檢查器材是否存在

        unit = db.get(
            EquipmentUnit,
            rental.unit_id,
        )

        if unit is None:

            raise BookingServiceError(
                409,
                "reserved_unit_not_found",
                "訂單分配的實體器材不存在",
            )

        # 確認器材本身可使用

        if unit.unit_status != "available":

            raise BookingServiceError(
                409,
                "reserved_unit_unavailable",
                "訂單分配的實體器材目前不可使用",
            )

        # 租借時間已經結束，不允許確認

        if rental.end_at <= now:

            raise BookingServiceError(
                409,
                "rental_period_ended",
                "租借時段已經結束",
            )

        # 檢查其他訂單的租借衝突

        conflict = db.scalar(
            select(Rental.rental_id)
            .join(
                Booking,
                Rental.booking_id
                == Booking.booking_id,
            )
            .where(
                Rental.unit_id == rental.unit_id,

                Rental.booking_id
                != rental.booking_id,

                or_(
                    # 其他尚未結束的有效預約

                    (
                        Booking.status.in_(
                            availability_service
                            .OCCUPYING_BOOKING_STATUSES
                        )
                        & ~safely_expirable_booking_condition(now)
                        & Rental.status.in_(
                            availability_service
                            .OCCUPYING_RENTAL_STATUSES
                        )
                        & (Rental.start_at < rental.end_at)
                        & (Rental.end_at > rental.start_at)
                    ),

                    # 已借出且逾期未歸還

                    (
                        (Rental.status == "checked_out")
                        & (Rental.end_at <= now)
                    ),

                    # 已借出的器材與本訂單時段重疊

                    (
                        (Rental.status == "checked_out")
                        & (Rental.start_at < rental.end_at)
                        & (Rental.end_at > rental.start_at)
                    ),
                ),
            )
            .limit(1)
        )

        if conflict is not None:

            raise BookingServiceError(
                409,
                "reserved_unit_conflict",
                "訂單器材與其他租借紀錄發生衝突",
            )


# 確認付款並更新整筆租借訂單
#
# 注意：
# 本函式只能由已完成金流驗證的可信任後端呼叫。
# 不得直接開放給一般顧客操作。

def confirm_booking_payment(
    db: Session,
    booking_id: int,
    payment_id: int,
    verified_amount: int,
    provider_trade_no: str,
):

    # 驗證付款資料格式

    if (
        not isinstance(verified_amount, int)
        or isinstance(verified_amount, bool)
        or verified_amount < 0
        or verified_amount > 2**63 - 1
    ):

        raise BookingServiceError(
            422,
            "invalid_payment_amount",
            "付款金額格式錯誤",
        )

    if (
        not isinstance(provider_trade_no, str)
        or not provider_trade_no.strip()
        or len(provider_trade_no) > 100
    ):

        raise BookingServiceError(
            422,
            "invalid_provider_trade_no",
            "金流交易編號格式錯誤",
        )

    provider_trade_no = provider_trade_no.strip()

    try:

        # 1. 取得 SQLite 寫入鎖

        begin_write_transaction(db)

        now = availability_service.utc_now()

        # 2. 查詢訂單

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

        # 3. 查詢付款紀錄

        payment = db.scalar(
            select(Payment).where(
                Payment.payment_id == payment_id,
                Payment.booking_id == booking_id,
            )
        )

        if payment is None:

            raise BookingServiceError(
                404,
                "payment_not_found",
                "找不到對應的付款紀錄",
            )

        # 4. 驗證付款金額

        if (
            payment.amount != booking.total_amount
            or verified_amount != booking.total_amount
        ):

            raise BookingServiceError(
                409,
                "payment_amount_mismatch",
                "付款金額與訂單金額不一致",
            )

        # 5. 驗證既有金流交易編號

        if (
            payment.provider_trade_no is not None
            and payment.provider_trade_no
            != provider_trade_no
        ):

            raise BookingServiceError(
                409,
                "payment_trade_no_mismatch",
                "金流交易編號與既有紀錄不一致",
            )

        # 6. 防止相同金流交易編號重複使用

        duplicate_payment = db.scalar(
            select(Payment.payment_id)
            .where(
                Payment.provider == payment.provider,
                Payment.provider_trade_no
                == provider_trade_no,
                Payment.payment_id != payment_id,
            )
            .limit(1)
        )

        if duplicate_payment is not None:

            raise BookingServiceError(
                409,
                "duplicate_provider_trade_no",
                "此金流交易編號已被其他付款紀錄使用",
            )

        # 7. 查詢所有租借項目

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

        # 8. 重複付款通知的安全處理

        if (
            payment.status == "paid"
            and payment.provider_trade_no
            == provider_trade_no
            and payment.paid_at is not None
        ):

            already_confirmed = (
                booking.status == "confirmed"
                and all(
                    rental.status in (
                        "confirmed",
                        "checked_out",
                    )
                    for rental in rentals
                )
            )

            already_completed = (
                booking.status == "completed"
                and all(
                    rental.status == "returned"
                    for rental in rentals
                )
            )

            if already_confirmed or already_completed:

                result = build_booking_detail(
                    db,
                    booking,
                    now,
                )

                db.commit()

                return result

        # 9. 檢查訂單是否允許確認付款

        if booking.status not in (
            "pending_payment",
            "payment_verifying",
        ):

            raise BookingServiceError(
                409,
                "booking_not_confirmable",
                "目前訂單狀態不允許確認付款",
            )

        # 10. 檢查付款紀錄狀態

        if payment.status != "pending":

            raise BookingServiceError(
                409,
                "payment_not_confirmable",
                "目前付款狀態不允許確認",
            )

        # 11. 檢查付款期限

        if (
            booking.status == "pending_payment"
            and booking.payment_deadline_at is not None
            and booking.payment_deadline_at <= now
        ):

            raise BookingServiceError(
                409,
                "payment_deadline_passed",
                "付款期限已過，必須先進行金流核對",
            )

        # 12. 防止同一筆訂單重複付款

        other_payment = db.scalar(
            select(Payment.payment_id)
            .where(
                Payment.booking_id == booking_id,
                Payment.payment_id != payment_id,
                Payment.status.in_(
                    (
                        "paid",
                        "refunding",
                        "refunded",
                        "refund_failed",
                    )
                ),
            )
            .limit(1)
        )

        if other_payment is not None:

            raise BookingServiceError(
                409,
                "booking_payment_requires_review",
                "此訂單存在其他需要核對的付款紀錄",
            )

        # 13. 所有租借項目必須尚未確認

        if any(
            rental.status != "pending"
            for rental in rentals
        ):

            raise BookingServiceError(
                409,
                "invalid_rental_status",
                "租借項目狀態異常，無法確認付款",
            )

        # 14. 重新檢查器材分配

        validate_reserved_units(
            db,
            rentals,
            now,
        )

        # 15. 更新付款紀錄

        payment.status = "paid"

        payment.provider_trade_no = provider_trade_no

        payment.paid_at = now

        # 16. 更新整筆訂單

        booking.status = "confirmed"

        # 17. 更新所有租借項目

        for rental in rentals:

            rental.status = "confirmed"

            db.add(
                RentalEvent(
                    rental_id=rental.rental_id,
                    event_type="confirmed",
                    occurred_at=now,
                    notes="付款確認完成",
                )
            )

        # 18. 將資料寫入目前交易

        db.flush()

        # 19. 建立回傳資料

        result = build_booking_detail(
            db,
            booking,
            now,
        )

        # 20. 全部成功後才提交

        db.commit()

        return result

    except IntegrityError as exc:

        db.rollback()

        raise BookingServiceError(
            409,
            "payment_confirmation_conflict",
            "付款確認時發生資料衝突",
        ) from exc

    except Exception:

        db.rollback()

        raise

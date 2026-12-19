"""Mock payment gateway for demos and tests.

Customers pay their own pending booking through a simulated gateway that
answers immediately with success or failure. No money moves and no
external provider is contacted. A successful mock payment goes through the
same ``confirm_payment_locked`` checks as a real provider notification
(amount, deadline, reserved units, duplicate payments).

The gateway is off unless ``RENTAL_PAYMENT_MODE=mock`` is set explicitly,
because it lets a customer confirm a booking without paying.
"""
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole
from app.models import Booking, Payment
from app.services import availability_service
from app.services.payment_confirmation_service import confirm_payment_locked
from app.services.payment_guard_service import has_payment_requiring_review
from app.services.payment_mode import payment_mode
from app.services.rental_service import BookingServiceError, build_booking_detail
from app.services.transaction_service import begin_write_transaction
from app.services.user_service import find_authenticated_user

MOCK_PROVIDER = "mock"


def mock_payments_enabled() -> bool:
    return payment_mode() == "mock"


def pay_booking_mock(
    db: Session,
    identity: AuthenticatedUser,
    booking_id: int,
    outcome: str,
):
    if not mock_payments_enabled():
        raise BookingServiceError(503, "payment_unavailable", "目前未啟用付款服務")

    if not identity.is_active:
        raise BookingServiceError(403, "account_inactive", "此帳號已停用")

    if identity.role != UserRole.CUSTOMER:
        raise BookingServiceError(403, "permission_denied", "只有顧客可以付款")

    if outcome not in ("success", "failure"):
        raise BookingServiceError(422, "validation_error", "付款結果格式錯誤")

    try:
        # 在任何查詢前取得寫入鎖，與預約、取消、逾期處理互斥
        begin_write_transaction(db)

        now = availability_service.utc_now()

        user = find_authenticated_user(db, identity)

        booking = None if user is None else db.scalar(
            select(Booking).where(
                Booking.booking_id == booking_id,
                Booking.user_id == user.id,
            )
        )

        # 非本人與不存在一律回 404，不透露他人訂單
        if booking is None:
            raise BookingServiceError(404, "booking_not_found", "找不到指定的租借訂單")

        if booking.status != "pending_payment":
            raise BookingServiceError(409, "booking_not_payable", "目前訂單狀態不允許付款")

        if booking.payment_deadline_at is not None and booking.payment_deadline_at <= now:
            raise BookingServiceError(409, "payment_deadline_passed", "付款期限已過，請重新預約")

        # failed / expired 的付款可以重試；其他付款紀錄需要人工核對
        if has_payment_requiring_review(db, booking.booking_id):
            raise BookingServiceError(
                409, "booking_payment_requires_review", "此訂單存在其他需要核對的付款紀錄",
            )

        payment = Payment(
            booking_id=booking.booking_id,
            provider=MOCK_PROVIDER,
            merchant_trade_no=f"MOCK-{uuid4().hex.upper()}",
            amount=booking.total_amount,
            status="pending" if outcome == "success" else "failed",
        )
        db.add(payment)
        db.flush()

        if outcome == "success":
            # 與真實金流通知相同的確認流程；任何檢查失敗都整筆回滾，
            # 不會留下 pending 付款而卡住訂單逾期釋放。
            result = confirm_payment_locked(
                db,
                booking.booking_id,
                payment.payment_id,
                booking.total_amount,
                f"MOCKTXN-{uuid4().hex.upper()}",
            )
        else:
            # 付款失敗只留下紀錄，訂單維持待付款，可在期限內重試
            result = build_booking_detail(db, booking, now)

        db.commit()
        return result

    except IntegrityError as exc:
        db.rollback()
        raise BookingServiceError(
            409, "payment_confirmation_conflict", "付款時發生資料衝突",
        ) from exc

    except Exception:
        db.rollback()
        raise

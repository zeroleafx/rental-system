"""Booking payments through ECPay (綠界) credit-card checkout.

State machine for one checkout attempt
- start:    Booking pending_payment -> payment_verifying, Payment pending.
            ``payment_verifying`` is exempt from the 15-minute expiry, so a
            customer who pays at ECPay near the deadline is never released.
- paid:     ECPay reports RtnCode=1 / TradeStatus=1 -> the same
            ``confirm_payment_locked`` checks as every provider; Booking and
            Rentals confirmed.
- failed:   ECPay reports failure, or a refresh finds the checkout abandoned
            -> Payment failed, Booking back to pending_payment (and therefore
            expired once its deadline has passed).

Results arrive from three places and are all idempotent: the server-side
notification, the browser's OrderResultURL post, and QueryTradeInfo.

``release_stale_checkouts`` runs on a schedule, so a customer who leaves the
payment page without paying does not hold the equipment forever.
"""
import logging
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole
from app.models import Booking, Payment
from app.services import availability_service, ecpay
from app.services.payment_confirmation_service import confirm_payment_locked
from app.services.payment_guard_service import has_payment_requiring_review
from app.services.payment_mode import payment_mode
from app.services.rental_service import BookingServiceError, build_booking_detail
from app.services.transaction_service import begin_write_transaction
from app.services.user_service import find_authenticated_user

logger = logging.getLogger(__name__)

PROVIDER = "ecpay"
# An unpaid checkout older than this is treated as abandoned on refresh.
ABANDON_AFTER = timedelta(minutes=10)
# ECPay TradeStatus: "1" paid; "10200047" no such order (never submitted).
PAID = "1"
NO_SUCH_ORDER = "10200047"


def _config():
    if payment_mode() != "ecpay":
        raise BookingServiceError(503, "payment_unavailable", "目前未啟用綠界付款")
    try:
        return ecpay.load_config()
    except ecpay.ECPayConfigError as exc:
        logger.error("ECPay is not configured: %s", exc)
        raise BookingServiceError(503, "payment_unavailable", "綠界付款設定不完整") from exc


def _require_customer(identity: AuthenticatedUser):
    if not identity.is_active:
        raise BookingServiceError(403, "account_inactive", "此帳號已停用")
    if identity.role != UserRole.CUSTOMER:
        raise BookingServiceError(403, "permission_denied", "只有顧客可以付款")


def _own_booking(db: Session, identity: AuthenticatedUser, booking_id: int) -> Booking:
    user = find_authenticated_user(db, identity)
    booking = None if user is None else db.scalar(
        select(Booking).where(Booking.booking_id == booking_id, Booking.user_id == user.id))
    if booking is None:
        # Not found and not yours look the same.
        raise BookingServiceError(404, "booking_not_found", "找不到指定的租借訂單")
    return booking


def start_checkout(db: Session, identity: AuthenticatedUser, booking_id: int) -> dict:
    """Create a pending ECPay payment and return the signed checkout form."""
    config = _config()
    _require_customer(identity)
    try:
        begin_write_transaction(db)
        now = availability_service.utc_now()
        booking = _own_booking(db, identity, booking_id)
        if booking.status != "pending_payment":
            raise BookingServiceError(409, "booking_not_payable", "目前訂單狀態不允許付款")
        if booking.payment_deadline_at is not None and booking.payment_deadline_at <= now:
            raise BookingServiceError(409, "payment_deadline_passed", "付款期限已過，請重新預約")
        if has_payment_requiring_review(db, booking.booking_id):
            raise BookingServiceError(409, "booking_payment_requires_review",
                                      "此訂單存在其他需要核對的付款紀錄")
        if booking.total_amount <= 0:
            raise BookingServiceError(409, "payment_amount_invalid", "訂單金額無法使用線上付款")

        # MerchantTradeNo: at most 20 alphanumeric characters, unique per merchant.
        merchant_trade_no = "RT" + uuid4().hex[:18].upper()
        db.add(Payment(booking_id=booking.booking_id, provider=PROVIDER,
                       merchant_trade_no=merchant_trade_no, amount=booking.total_amount,
                       status="pending", created_at=now))
        booking.status = "payment_verifying"
        form = ecpay.checkout_form(
            config, merchant_trade_no=merchant_trade_no, amount=booking.total_amount,
            item_name=f"器材租借 {booking.booking_number}", booking_id=booking.booking_id, now=now)
        db.commit()
        return {"action_url": config.checkout_url, "fields": form}
    except Exception:
        db.rollback()
        raise


def _settle(db: Session, merchant_trade_no: str, *, paid: bool, trade_no: str = "",
            amount: int | None = None, source: str):
    """Apply one ECPay result under the write lock. Returns the booking id or None."""
    begin_write_transaction(db)
    try:
        now = availability_service.utc_now()
        payment = db.scalar(select(Payment).where(Payment.merchant_trade_no == merchant_trade_no,
                                                  Payment.provider == PROVIDER))
        if payment is None:
            logger.warning("ECPay %s for unknown trade %s", source, merchant_trade_no)
            db.rollback()
            return None
        booking_id = payment.booking_id

        if paid:
            if payment.status == "paid":
                db.rollback()
                return booking_id
            if payment.status != "pending":
                # Paid after the checkout was abandoned or released: the booking is
                # not held for it, so give the money back.
                db.rollback()
                _refund_late_payment(db, merchant_trade_no, trade_no, source)
                return booking_id
            try:
                confirm_payment_locked(db, booking_id, payment.payment_id,
                                       amount if amount is not None else -1, trade_no)
                db.commit()
                return booking_id
            except BookingServiceError as exc:
                db.rollback()
                logger.error("ECPay %s: trade %s paid but booking %s not confirmable (%s); "
                             "kept as paid for manual review", source, merchant_trade_no,
                             booking_id, exc.error_code)
            # Record the money we received; the booking stays payment_verifying.
            begin_write_transaction(db)
            payment = db.scalar(select(Payment).where(Payment.merchant_trade_no == merchant_trade_no))
            if payment.status == "pending":
                payment.status = "paid"
                payment.provider_trade_no = trade_no or None
                payment.paid_at = now
            db.commit()
            return booking_id

        if payment.status == "pending":
            payment.status = "failed"
            booking = db.get(Booking, booking_id)
            if booking.status == "payment_verifying" and not has_payment_requiring_review(db, booking_id):
                # Back to awaiting payment; once past the deadline it expires as usual.
                booking.status = "pending_payment"
        db.commit()
        return booking_id
    except Exception:
        db.rollback()
        raise


def _refund_late_payment(db: Session, merchant_trade_no: str, trade_no: str, source: str):
    """Refund a payment that arrived after its checkout was given up.

    Claimed by recording the ECPay trade number first, so a repeated notify or
    a query racing it does not refund twice. The payment keeps its failed /
    expired status (the booking was never paid by it); refund_failed marks one
    that still needs a person.
    """
    begin_write_transaction(db)
    try:
        payment = db.scalar(select(Payment).where(Payment.merchant_trade_no == merchant_trade_no,
                                                  Payment.provider == PROVIDER))
        if payment.status not in ("failed", "expired") or payment.provider_trade_no or not trade_no:
            db.rollback()
            return
        payment.provider_trade_no = trade_no
        claim = (payment.payment_id, payment.amount)
        db.commit()
    except Exception:
        db.rollback()
        raise

    payment_id, amount = claim
    try:
        message = ecpay.refund(ecpay.load_config(), merchant_trade_no=merchant_trade_no,
                               trade_no=trade_no, amount=amount)
        logger.warning("ECPay %s: late payment %s refunded (%s)", source, merchant_trade_no, message)
        return
    except (ecpay.ECPayRefundError, ecpay.ECPayRefundUncertain, ecpay.ECPayConfigError) as exc:
        logger.error("ECPay %s: late payment %s NOT refunded, manual refund needed: %s",
                     source, merchant_trade_no, exc)

    begin_write_transaction(db)
    try:
        db.get(Payment, payment_id).status = "refund_failed"
        db.commit()
    except Exception:
        db.rollback()
        raise


def abandon_checkout(db: Session, identity: AuthenticatedUser, booking_id: int, *, client=None):
    """The customer gives up the open ECPay checkout (e.g. closed the page).

    ECPay is asked first: a payment that already went through is confirmed
    instead. Otherwise the checkout is marked failed at once and the booking
    returns to pending_payment, so it can be paid again or canceled. Should the
    old ECPay page still be paid later, that payment is refunded automatically.
    """
    config = _config()
    _require_customer(identity)
    try:
        booking = _own_booking(db, identity, booking_id)
        payment = db.scalar(select(Payment).where(
            Payment.booking_id == booking.booking_id, Payment.provider == PROVIDER,
            Payment.status == "pending").order_by(Payment.payment_id.desc()).limit(1))
        merchant_trade_no = None if payment is None else payment.merchant_trade_no
    finally:
        db.rollback()
    if merchant_trade_no is None:
        raise BookingServiceError(409, "payment_not_in_progress", "目前沒有進行中的綠界付款")

    try:
        result = ecpay.query_trade(config, merchant_trade_no, client=client)
    except ecpay.ECPayQueryError as exc:
        # Unknown whether it was paid: do not release the booking blindly.
        logger.warning("ECPay query failed for %s: %s", merchant_trade_no, exc)
        raise BookingServiceError(503, "payment_query_unavailable",
                                  "暫時無法向綠界查詢付款結果，請稍後再試") from exc
    if result.get("TradeStatus") == PAID:
        _settle(db, merchant_trade_no, paid=True, trade_no=result.get("TradeNo", ""),
                amount=_amount(result.get("TradeAmt")), source="abandon")
    else:
        _settle(db, merchant_trade_no, paid=False, source="abandon")

    try:
        booking = _own_booking(db, identity, booking_id)
        return build_booking_detail(db, booking, availability_service.utc_now())
    finally:
        db.rollback()


def release_stale_checkouts(db: Session, *, client=None) -> dict[str, int]:
    """Settle open checkouts whose payment deadline has passed.

    ECPay is asked about each one: a payment that went through is confirmed,
    anything else is marked failed so the booking expires. When ECPay cannot
    answer, the booking is kept and the next run tries again.
    """
    result = {"paid": 0, "released": 0}
    if payment_mode() != "ecpay":
        return result
    try:
        config = ecpay.load_config()
    except ecpay.ECPayConfigError:
        return result
    now = availability_service.utc_now()
    try:
        trades = db.scalars(
            select(Payment.merchant_trade_no)
            .join(Booking, Booking.booking_id == Payment.booking_id)
            .where(Payment.provider == PROVIDER, Payment.status == "pending",
                   Payment.created_at <= now - ABANDON_AFTER,
                   Booking.status == "payment_verifying", Booking.payment_deadline_at <= now)
            .order_by(Payment.payment_id)).all()
    finally:
        # No open transaction during the network calls below.
        db.rollback()

    for merchant_trade_no in trades:
        try:
            answer = ecpay.query_trade(config, merchant_trade_no, client=client)
            paid = answer.get("TradeStatus") == PAID
            _settle(db, merchant_trade_no, paid=paid, trade_no=answer.get("TradeNo", "") if paid else "",
                    amount=_amount(answer.get("TradeAmt")), source="sweep")
        except ecpay.ECPayQueryError as exc:
            logger.warning("ECPay query failed for %s: %s", merchant_trade_no, exc)
            continue
        except Exception:
            # One bad trade must not keep the others from being released.
            logger.exception("Could not settle stale checkout %s", merchant_trade_no)
            continue
        result["paid" if paid else "released"] += 1
    return result


def _amount(value) -> int | None:
    return int(value) if isinstance(value, str) and value.isdigit() else None


def handle_callback(db: Session, params: dict, source: str):
    """Server notification or browser OrderResultURL post. Returns booking id or None."""
    config = ecpay.load_config()
    if not ecpay.verify(params, config) or params.get("MerchantID") != config.merchant_id:
        logger.warning("ECPay %s rejected: invalid CheckMacValue or merchant", source)
        return None
    merchant_trade_no = params.get("MerchantTradeNo", "")
    if params.get("SimulatePaid") == "1" and not config.is_stage:
        logger.warning("ECPay %s: simulated payment ignored outside stage", source)
        return None
    return _settle(db, merchant_trade_no, paid=params.get("RtnCode") == "1",
                   trade_no=params.get("TradeNo", ""), amount=_amount(params.get("TradeAmt")),
                   source=source)


def refresh_payment(db: Session, identity: AuthenticatedUser, booking_id: int, *, client=None):
    """Ask ECPay for the result of this booking's checkout and apply it."""
    config = _config()
    _require_customer(identity)
    # Read without the write lock: the ECPay query is a network call.
    try:
        now = availability_service.utc_now()
        booking = _own_booking(db, identity, booking_id)
        payment = db.scalar(select(Payment).where(
            Payment.booking_id == booking.booking_id, Payment.provider == PROVIDER,
            Payment.status == "pending").order_by(Payment.payment_id.desc()).limit(1))
        trade = None if payment is None else (payment.merchant_trade_no, payment.created_at)
    finally:
        db.rollback()

    if trade is not None:
        merchant_trade_no, created_at = trade
        try:
            result = ecpay.query_trade(config, merchant_trade_no, client=client)
        except ecpay.ECPayQueryError as exc:
            logger.warning("ECPay query failed for %s: %s", merchant_trade_no, exc)
            raise BookingServiceError(503, "payment_query_unavailable",
                                      "暫時無法向綠界查詢付款結果，請稍後再試") from exc
        status = result.get("TradeStatus")
        if status == PAID:
            _settle(db, merchant_trade_no, paid=True, trade_no=result.get("TradeNo", ""),
                    amount=_amount(result.get("TradeAmt")), source="query")
        elif status == NO_SUCH_ORDER or (created_at is not None and now - created_at >= ABANDON_AFTER):
            _settle(db, merchant_trade_no, paid=False, source="query")

    try:
        booking = _own_booking(db, identity, booking_id)
        return build_booking_detail(db, booking, availability_service.utc_now())
    finally:
        db.rollback()

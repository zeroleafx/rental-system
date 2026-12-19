# ruff: noqa: F811
"""Admins review customer cancellation requests: approve refunds, reject keeps the booking."""
from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole
from app.models import Alert, Booking, Payment, Rental, RentalEvent
from app.services import availability_service, rental_service

from accounts import account_id
from test_bookings_api import (  # noqa: F401
    BASE_URL, api, assert_error, create_booking, make_identity,
)

ADMIN_URL = "/api/v1/admin/bookings"


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch):
    monkeypatch.setenv("RENTAL_PAYMENT_MODE", "mock")


def staff(role=UserRole.ADMIN, permissions=("view_rentals", "cancel_rentals")):
    return AuthenticatedUser(user_id=account_id(1, role), username="customer-1", role=role,
                             is_active=True, permissions=frozenset(permissions))


def requested_booking(client, provider, quantity=1):
    """A paid booking whose customer asked to cancel it."""
    provider.identity = make_identity()
    booking = create_booking(client, quantity=quantity)
    paid = client.post(f"{BASE_URL}/{booking['booking_id']}/payments/mock", json={"outcome": "success"})
    assert paid.json()["status"] == "confirmed"
    requested = client.post(f"{BASE_URL}/{booking['booking_id']}/cancel")
    assert requested.json()["status"] == "cancel_requested"
    return booking["booking_id"]


def review(client, booking_id, decision):
    return client.post(f"{ADMIN_URL}/{booking_id}/cancellation", json={"decision": decision})


def test_approve_refunds_cancels_and_releases_units(api):
    client, provider, engine = api
    booking_id = requested_booking(client, provider, quantity=3)
    provider.identity = staff()

    response = review(client, booking_id, "approve")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "canceled"
    assert {row["status"] for row in data["rentals"]} == {"canceled"}
    with Session(engine) as db:
        assert db.scalars(select(Payment.status).where(Payment.booking_id == booking_id)).all() == ["refunded"]
        notes = db.scalars(select(RentalEvent.notes).join(Rental)
                           .where(Rental.booking_id == booking_id,
                                  RentalEvent.event_type == "canceled")).all()
        assert notes == ["取消申請核准，已退款"] * 3
    # All three units are free again for the same period.
    provider.identity = make_identity()
    assert create_booking(client, quantity=3)["status"] == "pending_payment"
    # Reviewing again is rejected.
    provider.identity = staff()
    assert_error(review(client, booking_id, "approve"), 409, "booking_not_reviewable")


def add_overlap_alert(engine, booking_id):
    with Session(engine) as db:
        rental = db.scalar(select(Rental).where(Rental.booking_id == booking_id))
        db.add(Alert(alert_type="overlap", severity="medium", unit_id=rental.unit_id, status="open",
                     rental_id=rental.rental_id, message=f"有效租借時段重疊：{rental.rental_id} / 999"))
        db.commit()


def alert_status(engine):
    with Session(engine) as db:
        return db.scalar(select(Alert.status))


@pytest.mark.parametrize("decision,expected", [("approve", "resolved"), ("reject", "open")])
def test_overlap_alert_closes_only_when_refund_cancels(api, decision, expected):
    client, provider, engine = api
    booking_id = requested_booking(client, provider)
    add_overlap_alert(engine, booking_id)
    provider.identity = staff()
    assert review(client, booking_id, decision).status_code == 200
    assert alert_status(engine) == expected


def test_overlap_alert_closes_when_unpaid_booking_ends(api):
    client, provider, engine = api
    provider.identity = make_identity()
    canceled = create_booking(client)["booking_id"]
    add_overlap_alert(engine, canceled)
    assert client.post(f"{BASE_URL}/{canceled}/cancel").status_code == 200
    assert alert_status(engine) == "resolved"

    with Session(engine) as db:
        db.delete(db.scalar(select(Alert)))
        db.commit()
    expired = create_booking(client)["booking_id"]
    add_overlap_alert(engine, expired)
    with Session(engine) as db:
        deadline = db.get(Booking, expired).payment_deadline_at
        assert rental_service.expire_pending_bookings(db, deadline) == 1
        db.commit()
    assert alert_status(engine) == "resolved"


def test_reject_keeps_booking_and_allows_checkout_and_return(api, monkeypatch):
    client, provider, engine = api
    booking_id = requested_booking(client, provider, quantity=3)
    provider.identity = staff()

    response = review(client, booking_id, "reject")

    assert response.status_code == 200
    assert response.json()["status"] == "cancel_rejected"
    assert {row["status"] for row in response.json()["rentals"]} == {"confirmed"}
    with Session(engine) as db:
        assert db.scalars(select(Payment.status).where(Payment.booking_id == booking_id)).all() == ["paid"]
    # Units stay reserved.
    provider.identity = make_identity()
    assert_error(client.post(BASE_URL, json={"items": [{
        "equipment_id": 1, "quantity": 1,
        "start_at": "2030-01-10T10:00:00+08:00", "end_at": "2030-01-12T10:00:00+08:00"}]}),
        409, "insufficient_inventory")
    # The customer cannot request again.
    assert_error(client.post(f"{BASE_URL}/{booking_id}/cancel"), 409, "booking_not_cancelable")

    monkeypatch.setattr(availability_service, "utc_now", lambda: datetime(2030, 1, 10, 2))
    provider.identity = staff(permissions=("view_rentals", "checkout_rentals", "return_rentals"))
    checked_out = client.post(f"{ADMIN_URL}/{booking_id}/checkout")
    assert checked_out.status_code == 200, checked_out.json()
    assert {row["status"] for row in checked_out.json()["rentals"]} == {"checked_out"}
    returned = client.post(f"{ADMIN_URL}/{booking_id}/return")
    assert returned.status_code == 200, returned.json()
    assert returned.json()["status"] == "completed"


def test_owner_can_review_without_grants(api):
    client, provider, _ = api
    booking_id = requested_booking(client, provider)
    provider.identity = staff(role=UserRole.OWNER, permissions=())
    assert review(client, booking_id, "reject").json()["status"] == "cancel_rejected"


@pytest.mark.parametrize("identity", [
    staff(permissions=("view_rentals",)),
    staff(permissions=("view_rentals", "checkout_rentals")),
    make_identity(),
])
def test_requires_cancel_permission(api, identity):
    client, provider, engine = api
    booking_id = requested_booking(client, provider)
    provider.identity = identity
    assert_error(review(client, booking_id, "approve"), 403, "permission_denied")
    with Session(engine) as db:
        assert db.get(Booking, booking_id).status == "cancel_requested"


def test_only_cancel_requested_bookings_are_reviewable(api):
    client, provider, _ = api
    provider.identity = make_identity()
    pending = create_booking(client)
    provider.identity = staff()
    for decision in ("approve", "reject"):
        assert_error(review(client, pending["booking_id"], decision), 409, "booking_not_reviewable")
    assert_error(review(client, 999999, "approve"), 404, "booking_not_found")


def test_non_mock_payments_are_not_auto_refunded(api):
    client, provider, engine = api
    booking_id = requested_booking(client, provider)
    with Session(engine) as db:
        db.scalar(select(Payment).where(Payment.booking_id == booking_id)).provider = "linepay"
        db.commit()
    provider.identity = staff()

    assert_error(review(client, booking_id, "approve"), 409, "refund_unavailable")
    with Session(engine) as db:
        assert db.get(Booking, booking_id).status == "cancel_requested"
        assert db.scalar(select(Payment.status).where(Payment.booking_id == booking_id)) == "paid"


def test_extra_payment_records_block_approval(api):
    client, provider, engine = api
    booking_id = requested_booking(client, provider)
    with Session(engine) as db:
        db.add(Payment(booking_id=booking_id, provider="mock", merchant_trade_no="MOCK-EXTRA",
                       amount=1, status="pending"))
        db.commit()
    provider.identity = staff()
    assert_error(review(client, booking_id, "approve"), 409, "booking_payment_requires_review")


@pytest.mark.parametrize("body", [{}, {"decision": "maybe"}, {"decision": "approve", "note": "x"}])
def test_invalid_body(api, body):
    client, provider, _ = api
    booking_id = requested_booking(client, provider)
    provider.identity = staff()
    response = client.post(f"{ADMIN_URL}/{booking_id}/cancellation", json=body)
    assert_error(response, 422, "validation_error")


# --- ECPay refunds ----------------------------------------------------------

from app.services import ecpay  # noqa: E402


def ecpay_paid(engine, booking_id):
    """Turn the booking's mock payment into a captured ECPay payment."""
    with Session(engine) as db:
        payment = db.scalar(select(Payment).where(Payment.booking_id == booking_id))
        payment.provider, payment.provider_trade_no = "ecpay", "2612191644457397"
        payment.merchant_trade_no = f"RT{booking_id:018d}"
        db.commit()


def fake_refund(monkeypatch, outcome):
    calls = []

    def refund(config, *, merchant_trade_no, trade_no, amount, client=None):
        calls.append((merchant_trade_no, trade_no, amount))
        with Session(engine_ref[0]) as db:
            seen.append((db.get(Booking, booking_ref[0]).status,
                         db.scalar(select(Payment.status).where(Payment.booking_id == booking_ref[0]))))
        if outcome == "ok":
            return "R: 成功"
        if outcome == "refused":
            raise ecpay.ECPayRefundError("R: 訂單狀態錯誤; N: 訂單狀態錯誤")
        raise ecpay.ECPayRefundUncertain("timeout")

    engine_ref, booking_ref, seen = [], [], []
    monkeypatch.setattr(ecpay, "refund", refund)
    monkeypatch.setattr(ecpay, "load_config", lambda: object())
    return calls, engine_ref, booking_ref, seen


def payment_status(engine, booking_id):
    with Session(engine) as db:
        return (db.get(Booking, booking_id).status,
                db.scalar(select(Payment.status).where(Payment.booking_id == booking_id)))


def test_ecpay_refund_success_cancels_and_releases(api, monkeypatch):
    client, provider, engine = api
    booking_id = requested_booking(client, provider, quantity=3)
    ecpay_paid(engine, booking_id)
    calls, engine_ref, booking_ref, seen = fake_refund(monkeypatch, "ok")
    engine_ref.append(engine), booking_ref.append(booking_id)
    provider.identity = staff()

    response = review(client, booking_id, "approve")

    assert response.status_code == 200 and response.json()["status"] == "canceled"
    total = response.json()["total_amount"]
    assert calls == [(f"RT{booking_id:018d}", "2612191644457397", total)]
    # The refund ran outside the write lock, with the booking claimed as refunding.
    assert seen == [("refunding", "refunding")]
    assert payment_status(engine, booking_id) == ("canceled", "refunded")
    provider.identity = make_identity()
    assert create_booking(client, quantity=3)["status"] == "pending_payment"


def test_ecpay_refusal_restores_cancel_request(api, monkeypatch):
    client, provider, engine = api
    booking_id = requested_booking(client, provider)
    ecpay_paid(engine, booking_id)
    _, engine_ref, booking_ref, _ = fake_refund(monkeypatch, "refused")
    engine_ref.append(engine), booking_ref.append(booking_id)
    provider.identity = staff()

    response = review(client, booking_id, "approve")

    assert_error(response, 409, "refund_failed")
    assert "訂單狀態錯誤" in response.json()["message"]
    assert payment_status(engine, booking_id) == ("cancel_requested", "paid")
    # Still reviewable: the admin can reject instead.
    assert review(client, booking_id, "reject").json()["status"] == "cancel_rejected"


def test_ecpay_uncertain_refund_can_be_retried(api, monkeypatch):
    client, provider, engine = api
    booking_id = requested_booking(client, provider)
    ecpay_paid(engine, booking_id)
    calls, engine_ref, booking_ref, _ = fake_refund(monkeypatch, "uncertain")
    engine_ref.append(engine), booking_ref.append(booking_id)
    provider.identity = staff()

    assert_error(review(client, booking_id, "approve"), 503, "refund_uncertain")
    assert payment_status(engine, booking_id) == ("refunding", "refunding")
    # Rejecting is not allowed while money may already be on its way back.
    assert_error(review(client, booking_id, "reject"), 409, "booking_not_reviewable")

    calls2, engine_ref2, booking_ref2, _ = fake_refund(monkeypatch, "ok")
    engine_ref2.append(engine), booking_ref2.append(booking_id)
    assert review(client, booking_id, "approve").json()["status"] == "canceled"
    assert payment_status(engine, booking_id) == ("canceled", "refunded")


def test_ecpay_payment_without_trade_no_is_not_refunded(api, monkeypatch):
    client, provider, engine = api
    booking_id = requested_booking(client, provider)
    ecpay_paid(engine, booking_id)
    with Session(engine) as db:
        db.scalar(select(Payment).where(Payment.booking_id == booking_id)).provider_trade_no = None
        db.commit()
    calls, *_ = fake_refund(monkeypatch, "ok")
    provider.identity = staff()

    assert_error(review(client, booking_id, "approve"), 409, "invalid_booking_payment")
    assert calls == []
    assert payment_status(engine, booking_id) == ("cancel_requested", "paid")

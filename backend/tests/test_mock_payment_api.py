# ruff: noqa: F811
"""Mock payment gateway: customers can pay their own pending booking."""
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.schemas import UserRole
from app.models import Booking, EquipmentUnit, Payment, Rental, RentalEvent
from app.services import availability_service

from test_bookings_api import (  # noqa: F401
    BASE_URL, NOW, api, assert_error, create_booking, make_identity,
)


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch):
    monkeypatch.setenv("RENTAL_PAYMENT_MODE", "mock")


def pay(client, booking_id, outcome="success"):
    return client.post(f"{BASE_URL}/{booking_id}/payments/mock", json={"outcome": outcome})


def payments(engine, booking_id):
    with Session(engine) as db:
        return db.execute(select(Payment.provider, Payment.status, Payment.amount)
                          .where(Payment.booking_id == booking_id)
                          .order_by(Payment.payment_id)).all()


def test_success_confirms_booking_rentals_and_payment(api):
    client, _, engine = api
    booking = create_booking(client, quantity=2)

    response = pay(client, booking["booking_id"])

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "confirmed"
    assert {rental["status"] for rental in data["rentals"]} == {"confirmed"}
    assert payments(engine, booking["booking_id"]) == [
        ("mock", "paid", booking["total_amount"])]
    with Session(engine) as db:
        payment = db.scalar(select(Payment).where(Payment.booking_id == booking["booking_id"]))
        assert payment.merchant_trade_no.startswith("MOCK-")
        assert payment.provider_trade_no.startswith("MOCKTXN-")
        assert payment.paid_at == NOW
        events = db.scalars(select(RentalEvent.event_type).join(Rental)
                            .where(Rental.booking_id == booking["booking_id"])).all()
        assert events.count("confirmed") == 2
    # Paying twice is rejected; the booking is no longer pending.
    assert_error(pay(client, booking["booking_id"]), 409, "booking_not_payable")
    assert client.get(f"{BASE_URL}/{booking['booking_id']}").json()["status"] == "confirmed"


def test_failure_keeps_booking_pending_and_allows_retry(api):
    client, _, engine = api
    booking = create_booking(client)

    failed = pay(client, booking["booking_id"], "failure")

    assert failed.status_code == 200
    assert failed.json()["status"] == "pending_payment"
    assert payments(engine, booking["booking_id"]) == [("mock", "failed", booking["total_amount"])]

    retried = pay(client, booking["booking_id"])
    assert retried.status_code == 200 and retried.json()["status"] == "confirmed"
    assert [row.status for row in payments(engine, booking["booking_id"])] == ["failed", "paid"]


def test_failed_payment_does_not_block_cancel_or_expiry(api, monkeypatch):
    client, _, engine = api
    first = create_booking(client)
    assert pay(client, first["booking_id"], "failure").status_code == 200
    assert client.post(f"{BASE_URL}/{first['booking_id']}/cancel").json()["status"] == "canceled"

    second = create_booking(client, quantity=3)
    assert pay(client, second["booking_id"], "failure").status_code == 200
    later = NOW + timedelta(minutes=16)
    monkeypatch.setattr(availability_service, "utc_now", lambda: later)
    # Units are released after the deadline even with a failed payment on record.
    assert create_booking(client, quantity=3)["status"] == "pending_payment"
    with Session(engine) as db:
        assert db.get(Booking, second["booking_id"]).status == "expired"


def test_deadline_passed_is_rejected_without_payment_record(api, monkeypatch):
    client, _, engine = api
    booking = create_booking(client)
    monkeypatch.setattr(availability_service, "utc_now", lambda: NOW + timedelta(minutes=15))

    assert_error(pay(client, booking["booking_id"]), 409, "payment_deadline_passed")
    assert payments(engine, booking["booking_id"]) == []


def test_confirmation_failure_rolls_back_the_mock_payment(api):
    client, _, engine = api
    booking = create_booking(client)
    with Session(engine) as db:
        unit_id = db.scalar(select(Rental.unit_id).where(Rental.booking_id == booking["booking_id"]))
        db.get(EquipmentUnit, unit_id).unit_status = "maintenance"
        db.commit()

    assert_error(pay(client, booking["booking_id"]), 409, "reserved_unit_unavailable")
    # No pending payment is left behind to block cancel or expiry.
    assert payments(engine, booking["booking_id"]) == []
    with Session(engine) as db:
        assert db.get(Booking, booking["booking_id"]).status == "pending_payment"


def test_other_customers_booking_is_not_found(api):
    client, provider, engine = api
    booking = create_booking(client)
    provider.identity = make_identity(number=2)

    assert_error(pay(client, booking["booking_id"]), 404, "booking_not_found")
    assert_error(pay(client, 999999), 404, "booking_not_found")
    assert payments(engine, booking["booking_id"]) == []


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.OWNER])
def test_staff_cannot_pay(api, role):
    client, provider, _ = api
    booking = create_booking(client)
    provider.identity = make_identity(role=role)

    assert_error(pay(client, booking["booking_id"]), 403, "permission_denied")


def test_inactive_and_anonymous_users_are_rejected(api):
    client, provider, _ = api
    booking = create_booking(client)
    provider.identity = make_identity(is_active=False)
    assert_error(pay(client, booking["booking_id"]), 403, "account_inactive")
    provider.identity = None
    assert_error(pay(client, booking["booking_id"]), 401, "authentication_required")


def test_disabled_unless_mock_mode(api, monkeypatch):
    client, _, engine = api
    booking = create_booking(client)
    for value in (None, "", "ecpay", "MOCK"):
        if value is None:
            monkeypatch.delenv("RENTAL_PAYMENT_MODE", raising=False)
        else:
            monkeypatch.setenv("RENTAL_PAYMENT_MODE", value)
        assert_error(pay(client, booking["booking_id"]), 503, "payment_unavailable")
    assert payments(engine, booking["booking_id"]) == []


@pytest.mark.parametrize("body", [{}, {"outcome": "maybe"}, {"outcome": "success", "amount": 1}])
def test_invalid_body(api, body):
    client, _, _ = api
    booking = create_booking(client)
    response = client.post(f"{BASE_URL}/{booking['booking_id']}/payments/mock", json=body)
    assert_error(response, 422, "validation_error")

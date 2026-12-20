# ruff: noqa: F811
"""ECPay (綠界) checkout: start, signed callbacks, query reconciliation."""
from datetime import timedelta
from urllib.parse import urlencode

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.schemas import UserRole
from app.models import Booking, EquipmentUnit, Payment, Rental
from app.services import availability_service, ecpay, ecpay_payment_service

from test_bookings_api import (  # noqa: F401
    BASE_URL, NOW, api, assert_error, create_booking, make_identity,
)

# ECPay's published stage test merchant (not a secret).
MERCHANT, KEY, IV = "3002607", "pwFHCqoQZGmho4w6", "EkRm7iFT261dpevs"
ORIGIN = "http://127.0.0.1:5173"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


@pytest.fixture(autouse=True)
def ecpay_mode(monkeypatch):
    for name, value in {"RENTAL_PAYMENT_MODE": "ecpay", "ECPAY_MERCHANT_ID": MERCHANT,
                        "ECPAY_HASH_KEY": KEY, "ECPAY_HASH_IV": IV, "ECPAY_ENV": "stage",
                        "RENTAL_BROWSER_ORIGIN": ORIGIN}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("RENTAL_PUBLIC_BASE_URL", raising=False)


def start(client, booking_id):
    return client.post(f"{BASE_URL}/{booking_id}/payments/ecpay")


def started(client):
    booking = create_booking(client)
    response = start(client, booking["booking_id"])
    assert response.status_code == 200, response.json()
    return booking, response.json()["fields"]


def signed(**params):
    params["CheckMacValue"] = ecpay.check_mac_value(params, KEY, IV)
    return params


def result_params(fields, rtn_code="1", simulate="0"):
    return signed(MerchantID=MERCHANT, MerchantTradeNo=fields["MerchantTradeNo"],
                  RtnCode=rtn_code, RtnMsg="Succeeded" if rtn_code == "1" else "Failed",
                  TradeNo="2412131234567890", TradeAmt=fields["TotalAmount"],
                  PaymentDate="2030/01/01 08:05:00", PaymentType="Credit_CreditCard",
                  SimulatePaid=simulate, CustomField1=fields["CustomField1"])


def post_form(client, path, params):
    return client.post(path, content=urlencode(params), headers=FORM, follow_redirects=False)


def notify(client, params):
    return post_form(client, "/api/v1/payments/ecpay/notify", params)


def state(engine, booking_id):
    with Session(engine) as db:
        booking = db.get(Booking, booking_id)
        payments = db.execute(select(Payment.status, Payment.provider_trade_no)
                              .where(Payment.booking_id == booking_id)
                              .order_by(Payment.payment_id)).all()
        return booking.status, [tuple(row) for row in payments]


def fake_query(monkeypatch, **answer):
    calls = []

    def query(config, merchant_trade_no, client=None):
        calls.append(merchant_trade_no)
        if isinstance(answer.get("raise"), Exception):
            raise answer["raise"]
        return {"MerchantTradeNo": merchant_trade_no, "TradeNo": "Q1234567890",
                "TradeAmt": answer.get("amount", "0"), "TradeStatus": answer["status"]}

    monkeypatch.setattr(ecpay, "query_trade", query)
    return calls


def test_mode_endpoint(api, monkeypatch):
    client, _, _ = api
    assert client.get("/api/v1/payments/mode").json() == {"mode": "ecpay", "stage": True}
    monkeypatch.setenv("ECPAY_ENV", "production")
    assert client.get("/api/v1/payments/mode").json() == {"mode": "ecpay", "stage": False}
    monkeypatch.setenv("ECPAY_HASH_KEY", "")
    assert client.get("/api/v1/payments/mode").json() == {"mode": "disabled", "stage": False}
    monkeypatch.setenv("RENTAL_PAYMENT_MODE", "mock")
    assert client.get("/api/v1/payments/mode").json() == {"mode": "mock", "stage": False}
    monkeypatch.delenv("RENTAL_PAYMENT_MODE")
    assert client.get("/api/v1/payments/mode").json() == {"mode": "disabled", "stage": False}


def test_start_returns_signed_credit_checkout_and_holds_booking(api):
    client, _, engine = api
    booking = create_booking(client)

    response = start(client, booking["booking_id"])

    assert response.status_code == 200
    data = response.json()
    assert data["action_url"] == "https://payment-stage.ecpay.com.tw/Cashier/AioCheckOut/V5"
    fields = data["fields"]
    config = ecpay.load_config()
    assert ecpay.verify(fields, config)
    assert fields["MerchantID"] == MERCHANT
    assert fields["TotalAmount"] == str(booking["total_amount"])
    assert fields["ChoosePayment"] == "Credit"
    assert fields["MerchantTradeDate"] == "2030/01/01 08:00:00"  # Taiwan time
    assert len(fields["MerchantTradeNo"]) <= 20 and fields["MerchantTradeNo"].isalnum()
    # Plain-http origin: no OrderResultURL (browsers block ECPay posting to it).
    assert "OrderResultURL" not in fields
    assert fields["ClientBackURL"] == f"{ORIGIN}/#bookings/{booking['booking_id']}"
    assert state(engine, booking["booking_id"]) == ("payment_verifying", [("pending", None)])
    # A second checkout for the same booking is refused.
    assert_error(start(client, booking["booking_id"]), 409, "booking_not_payable")


def test_server_notification_confirms_once(api):
    client, _, engine = api
    booking, fields = started(client)
    params = result_params(fields)

    first = notify(client, params)
    again = notify(client, params)

    assert (first.text, again.text) == ("1|OK", "1|OK")
    assert state(engine, booking["booking_id"]) == ("confirmed", [("paid", "2412131234567890")])
    with Session(engine) as db:
        assert set(db.scalars(select(Rental.status).where(
            Rental.booking_id == booking["booking_id"]))) == {"confirmed"}


def test_browser_result_confirms_and_redirects_to_booking(api):
    client, _, engine = api
    booking, fields = started(client)

    response = post_form(client, "/api/v1/payments/ecpay/result", result_params(fields))

    assert response.status_code == 303
    assert response.headers["location"] == f"{ORIGIN}/#bookings/{booking['booking_id']}"
    assert state(engine, booking["booking_id"])[0] == "confirmed"


def test_forged_or_wrong_merchant_callbacks_change_nothing(api):
    client, _, engine = api
    booking, fields = started(client)
    forged = dict(result_params(fields), TradeAmt="1")  # signature no longer matches
    other_merchant = signed(**{**{k: v for k, v in result_params(fields).items()
                                  if k != "CheckMacValue"}, "MerchantID": "2000132"})

    assert notify(client, forged).text == "0|rejected"
    assert notify(client, other_merchant).text == "0|rejected"
    assert notify(client, {}).text == "0|rejected"
    redirect = post_form(client, "/api/v1/payments/ecpay/result", forged)
    assert redirect.status_code == 303 and redirect.headers["location"] == f"{ORIGIN}/#bookings"
    assert state(engine, booking["booking_id"]) == ("payment_verifying", [("pending", None)])


def test_failed_payment_allows_a_new_checkout(api):
    client, _, engine = api
    booking, fields = started(client)

    assert notify(client, result_params(fields, rtn_code="10100058")).text == "1|OK"

    assert state(engine, booking["booking_id"]) == ("pending_payment", [("failed", None)])
    retry = start(client, booking["booking_id"])
    assert retry.status_code == 200
    assert retry.json()["fields"]["MerchantTradeNo"] != fields["MerchantTradeNo"]


def test_checkout_in_progress_survives_the_deadline(api, monkeypatch):
    client, _, engine = api
    booking, fields = started(client)
    monkeypatch.setattr(availability_service, "utc_now", lambda: NOW + timedelta(minutes=20))
    # Another customer cannot take the held unit while the payment is open.
    provider = api[1]
    provider.identity = make_identity(number=2)
    create_booking(client, quantity=2)
    from test_bookings_api import make_payload
    assert_error(client.post(BASE_URL, json=make_payload(quantity=1)), 409, "insufficient_inventory")

    assert notify(client, result_params(fields)).text == "1|OK"
    assert state(engine, booking["booking_id"])[0] == "confirmed"


def test_paid_but_unconfirmable_is_kept_for_review(api):
    client, _, engine = api
    booking, fields = started(client)
    with Session(engine) as db:
        unit_id = db.scalar(select(Rental.unit_id).where(Rental.booking_id == booking["booking_id"]))
        db.get(EquipmentUnit, unit_id).unit_status = "maintenance"
        db.commit()

    assert notify(client, result_params(fields)).text == "1|OK"

    assert state(engine, booking["booking_id"]) == ("payment_verifying", [("paid", "2412131234567890")])


def test_simulated_payment_only_in_stage(api, monkeypatch):
    client, _, engine = api
    booking, fields = started(client)
    params = result_params(fields, simulate="1")
    monkeypatch.setenv("ECPAY_ENV", "production")
    assert notify(client, params).text == "0|rejected"
    assert state(engine, booking["booking_id"])[0] == "payment_verifying"
    monkeypatch.setenv("ECPAY_ENV", "stage")
    assert notify(client, params).text == "1|OK"
    assert state(engine, booking["booking_id"])[0] == "confirmed"


def refresh(client, booking_id):
    return client.post(f"{BASE_URL}/{booking_id}/payments/ecpay/refresh")


def test_refresh_confirms_when_ecpay_reports_paid(api, monkeypatch):
    client, _, engine = api
    booking, fields = started(client)
    calls = fake_query(monkeypatch, status="1", amount=fields["TotalAmount"])

    response = refresh(client, booking["booking_id"])

    assert response.status_code == 200 and response.json()["status"] == "confirmed"
    assert calls == [fields["MerchantTradeNo"]]
    assert state(engine, booking["booking_id"]) == ("confirmed", [("paid", "Q1234567890")])


def test_refresh_releases_checkout_never_submitted(api, monkeypatch):
    client, _, engine = api
    booking, _ = started(client)
    fake_query(monkeypatch, status="10200047")

    assert refresh(client, booking["booking_id"]).json()["status"] == "pending_payment"
    assert state(engine, booking["booking_id"]) == ("pending_payment", [("failed", None)])


def test_refresh_waits_before_releasing_an_unpaid_checkout(api, monkeypatch):
    client, _, engine = api
    booking, _ = started(client)
    fake_query(monkeypatch, status="0")

    assert refresh(client, booking["booking_id"]).json()["status"] == "payment_verifying"
    monkeypatch.setattr(availability_service, "utc_now", lambda: NOW + timedelta(minutes=10))
    # Past the 15-minute deadline the released booking reads as expired.
    monkeypatch.setattr(availability_service, "utc_now", lambda: NOW + timedelta(minutes=16))
    assert refresh(client, booking["booking_id"]).json()["status"] == "expired"
    assert state(engine, booking["booking_id"]) == ("pending_payment", [("failed", None)])


def test_refresh_query_failure_is_503_and_changes_nothing(api, monkeypatch):
    client, _, engine = api
    booking, _ = started(client)
    fake_query(monkeypatch, status="1", **{"raise": ecpay.ECPayQueryError("down")})

    assert_error(refresh(client, booking["booking_id"]), 503, "payment_query_unavailable")
    assert state(engine, booking["booking_id"]) == ("payment_verifying", [("pending", None)])


def test_refresh_without_open_checkout_returns_booking(api, monkeypatch):
    client, _, _ = api
    booking = create_booking(client)
    calls = fake_query(monkeypatch, status="1")
    assert refresh(client, booking["booking_id"]).json()["status"] == "pending_payment"
    assert calls == []


def test_only_the_owner_customer_can_pay(api):
    client, provider, engine = api
    booking = create_booking(client)
    provider.identity = make_identity(number=2)
    assert_error(start(client, booking["booking_id"]), 404, "booking_not_found")
    assert_error(refresh(client, booking["booking_id"]), 404, "booking_not_found")
    for role in (UserRole.ADMIN, UserRole.OWNER):
        provider.identity = make_identity(role=role)
        assert_error(start(client, booking["booking_id"]), 403, "permission_denied")
    assert state(engine, booking["booking_id"]) == ("pending_payment", [])


def test_deadline_passed_cannot_start(api, monkeypatch):
    client, _, _ = api
    booking = create_booking(client)
    monkeypatch.setattr(availability_service, "utc_now", lambda: NOW + timedelta(minutes=15))
    assert_error(start(client, booking["booking_id"]), 409, "payment_deadline_passed")


@pytest.mark.parametrize("env", [
    {"RENTAL_PAYMENT_MODE": "mock"}, {"RENTAL_PAYMENT_MODE": ""}, {"ECPAY_HASH_KEY": ""},
    {"ECPAY_ENV": "sandbox"}, {"RENTAL_BROWSER_ORIGIN": "http://127.0.0.1:5173/app"},
])
def test_unavailable_when_not_configured(api, monkeypatch, env):
    client, _, engine = api
    booking = create_booking(client)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert_error(start(client, booking["booking_id"]), 503, "payment_unavailable")
    assert state(engine, booking["booking_id"]) == ("pending_payment", [])


def test_mock_endpoint_is_off_in_ecpay_mode(api):
    client, _, _ = api
    booking = create_booking(client)
    response = client.post(f"{BASE_URL}/{booking['booking_id']}/payments/mock", json={"outcome": "success"})
    assert_error(response, 503, "payment_unavailable")


def test_https_origin_gets_order_result_url(api, monkeypatch):
    client, _, _ = api
    monkeypatch.setenv("RENTAL_BROWSER_ORIGIN", "https://rental.example.com")
    booking = create_booking(client)
    fields = start(client, booking["booking_id"]).json()["fields"]
    assert fields["OrderResultURL"] == "https://rental.example.com/api/v1/payments/ecpay/result"
    assert fields["ClientBackURL"] == f"https://rental.example.com/#bookings/{booking['booking_id']}"
    assert ecpay.verify(fields, ecpay.load_config())


class FakeECPay:
    """Answers DoAction like ECPay: per-action RtnCode."""

    def __init__(self, answers):
        self.answers, self.actions = answers, []

    def post(self, url, data):
        import httpx
        assert url == "https://payment-stage.ecpay.com.tw/CreditDetail/DoAction"
        assert ecpay.verify(data, ecpay.load_config())
        self.actions.append(data["Action"])
        code, message = self.answers.get(data["Action"], ("0", "訂單狀態錯誤"))
        body = urlencode({"MerchantID": MERCHANT, "MerchantTradeNo": data["MerchantTradeNo"],
                          "TradeNo": data["TradeNo"], "RtnCode": code, "RtnMsg": message})
        return httpx.Response(200, text=body)


def do_refund(fake):
    return ecpay.refund(ecpay.load_config(), merchant_trade_no="RTABC", trade_no="2612",
                        amount=229, client=fake)


def test_refund_uses_refund_for_captured_payments():
    fake = FakeECPay({"R": ("1", "成功")})
    assert do_refund(fake) == "R: 成功"
    assert fake.actions == ["R"]


def test_refund_cancels_capture_then_voids_when_awaiting_capture():
    fake = FakeECPay({"E": ("1", "成功"), "N": ("1", "成功")})
    assert do_refund(fake) == "N: 成功"
    assert fake.actions == ["R", "E", "N"]


def test_refund_voids_authorisation_only():
    fake = FakeECPay({"N": ("1", "成功")})
    assert do_refund(fake) == "N: 成功"
    assert fake.actions == ["R", "E", "N"]


def test_refund_refused_by_every_action_raises():
    fake = FakeECPay({})
    with pytest.raises(ecpay.ECPayRefundError, match="訂單狀態錯誤"):
        do_refund(fake)


def test_refund_network_error_is_uncertain():
    import httpx

    class Down:
        def post(self, url, data):
            raise httpx.ConnectTimeout("down")

    with pytest.raises(ecpay.ECPayRefundUncertain):
        do_refund(Down())


# --- Abandoning a checkout and late payments --------------------------------

def abandon(client, booking_id):
    return client.post(f"{BASE_URL}/{booking_id}/payments/ecpay/abandon")


def fake_refund(monkeypatch, error=None):
    calls = []

    def refund(config, *, merchant_trade_no, trade_no, amount, client=None):
        calls.append((merchant_trade_no, trade_no, amount))
        if error is not None:
            raise error
        return "N: 成功"

    monkeypatch.setattr(ecpay, "refund", refund)
    return calls


def test_abandon_unpaid_checkout_frees_booking_at_once(api, monkeypatch):
    client, _, engine = api
    booking, fields = started(client)
    fake_query(monkeypatch, status="0")  # ECPay order exists, not paid

    response = abandon(client, booking["booking_id"])

    assert response.status_code == 200 and response.json()["status"] == "pending_payment"
    assert state(engine, booking["booking_id"]) == ("pending_payment", [("failed", None)])
    # Can pay again with a new checkout, or cancel.
    assert start(client, booking["booking_id"]).status_code == 200


def test_abandoned_booking_can_be_canceled(api, monkeypatch):
    client, _, _ = api
    booking, _ = started(client)
    fake_query(monkeypatch, status="10200047")
    abandon(client, booking["booking_id"])
    response = client.post(f"{BASE_URL}/{booking['booking_id']}/cancel")
    assert response.status_code == 200 and response.json()["status"] == "canceled"


def test_abandon_confirms_if_already_paid(api, monkeypatch):
    client, _, engine = api
    booking, fields = started(client)
    fake_query(monkeypatch, status="1", amount=fields["TotalAmount"])

    assert abandon(client, booking["booking_id"]).json()["status"] == "confirmed"
    assert state(engine, booking["booking_id"]) == ("confirmed", [("paid", "Q1234567890")])


def test_abandon_query_failure_keeps_checkout(api, monkeypatch):
    client, _, engine = api
    booking, _ = started(client)
    fake_query(monkeypatch, status="0", **{"raise": ecpay.ECPayQueryError("down")})

    assert_error(abandon(client, booking["booking_id"]), 503, "payment_query_unavailable")
    assert state(engine, booking["booking_id"]) == ("payment_verifying", [("pending", None)])


def test_abandon_without_open_checkout_is_409(api, monkeypatch):
    client, _, _ = api
    booking = create_booking(client)
    fake_query(monkeypatch, status="0")
    assert_error(abandon(client, booking["booking_id"]), 409, "payment_not_in_progress")


def test_late_payment_after_abandon_is_refunded_once(api, monkeypatch):
    client, _, engine = api
    booking, fields = started(client)
    fake_query(monkeypatch, status="0")
    abandon(client, booking["booking_id"])
    calls = fake_refund(monkeypatch)

    # The old ECPay page was still open and got paid; ECPay notifies twice.
    assert notify(client, result_params(fields)).text == "1|OK"
    assert notify(client, result_params(fields)).text == "1|OK"

    assert calls == [(fields["MerchantTradeNo"], "2412131234567890", int(fields["TotalAmount"]))]
    # The booking is untouched and still payable.
    assert state(engine, booking["booking_id"]) == ("pending_payment", [("failed", "2412131234567890")])


def test_late_payment_refund_failure_needs_review(api, monkeypatch):
    client, _, engine = api
    booking, fields = started(client)
    fake_query(monkeypatch, status="0")
    abandon(client, booking["booking_id"])
    fake_refund(monkeypatch, ecpay.ECPayRefundError("R: 失敗"))

    assert notify(client, result_params(fields)).text == "1|OK"
    assert state(engine, booking["booking_id"]) == ("pending_payment", [("refund_failed", "2412131234567890")])


def sweep(engine, monkeypatch, minutes):
    monkeypatch.setattr(availability_service, "utc_now", lambda: NOW + timedelta(minutes=minutes))
    with Session(engine) as db:
        return ecpay_payment_service.release_stale_checkouts(db)


def test_sweep_frees_unpaid_checkouts_after_the_deadline(api, monkeypatch):
    client, provider, engine = api
    booking = create_booking(client, quantity=3)
    fields = start(client, booking["booking_id"]).json()["fields"]
    calls = fake_query(monkeypatch, status="0")

    # Still within the deadline: the customer may be typing a card number.
    assert sweep(engine, monkeypatch, 14) == {"paid": 0, "released": 0}
    assert calls == []
    assert sweep(engine, monkeypatch, 16) == {"paid": 0, "released": 1}
    assert calls == [fields["MerchantTradeNo"]]
    assert state(engine, booking["booking_id"]) == ("pending_payment", [("failed", None)])
    assert client.get(f"{BASE_URL}/{booking['booking_id']}").json()["status"] == "expired"

    # Every unit can be booked again, and a second run has nothing to do.
    provider.identity = make_identity(number=2)
    create_booking(client, quantity=3)
    assert sweep(engine, monkeypatch, 17) == {"paid": 0, "released": 0}


def test_sweep_gives_a_late_checkout_ten_minutes(api, monkeypatch):
    client, _, engine = api
    booking = create_booking(client)
    monkeypatch.setattr(availability_service, "utc_now", lambda: NOW + timedelta(minutes=14))
    assert start(client, booking["booking_id"]).status_code == 200
    fake_query(monkeypatch, status="0")
    assert sweep(engine, monkeypatch, 23)["released"] == 0
    assert sweep(engine, monkeypatch, 24)["released"] == 1


def test_sweep_confirms_a_payment_that_went_through(api, monkeypatch):
    client, _, engine = api
    booking, fields = started(client)
    fake_query(monkeypatch, status="1", amount=fields["TotalAmount"])
    assert sweep(engine, monkeypatch, 16) == {"paid": 1, "released": 0}
    assert state(engine, booking["booking_id"]) == ("confirmed", [("paid", "Q1234567890")])


def test_sweep_keeps_the_booking_when_ecpay_cannot_answer(api, monkeypatch):
    client, _, engine = api
    booking, _ = started(client)
    fake_query(monkeypatch, status="0", **{"raise": ecpay.ECPayQueryError("down")})
    assert sweep(engine, monkeypatch, 16) == {"paid": 0, "released": 0}
    assert state(engine, booking["booking_id"]) == ("payment_verifying", [("pending", None)])


def test_sweep_does_nothing_when_ecpay_is_off(api, monkeypatch):
    client, _, engine = api
    started(client)
    calls = fake_query(monkeypatch, status="0")
    monkeypatch.setenv("RENTAL_PAYMENT_MODE", "mock")
    assert sweep(engine, monkeypatch, 16) == {"paid": 0, "released": 0}
    assert calls == []

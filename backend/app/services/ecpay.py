"""ECPay (綠界) AIO credit-card checkout: configuration, signing and query.

Only signing, configuration and the outbound QueryTradeInfo call live here;
booking/payment state changes are in ``ecpay_payment_service``.

Flow
1. The customer starts checkout; the backend returns a signed form that the
   browser auto-submits to ECPay.
2. ECPay reports the result twice, each signed with CheckMacValue:
   - ``ReturnURL``: server-to-server POST. ECPay must be able to reach it, so
     it only works when ``RENTAL_PUBLIC_BASE_URL`` is a public URL.
   - ``OrderResultURL``: the customer's browser POSTs back to us. Only sent
     for an https browser origin: browsers block ECPay's https page from
     posting to a plain-http local address.
3. As a fallback (and before releasing an abandoned checkout) the backend
   asks ECPay directly with QueryTradeInfo, which is an outbound call and
   also works on localhost.
"""
import hashlib
import hmac
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, quote_plus, urlsplit

import httpx

ENDPOINTS = {
    "stage": "https://payment-stage.ecpay.com.tw",
    "production": "https://payment.ecpay.com.tw",
}
CHECKOUT_PATH = "/Cashier/AioCheckOut/V5"
QUERY_PATH = "/Cashier/QueryTradeInfo/V5"
TAIPEI = timedelta(hours=8)


class ECPayConfigError(Exception):
    """ECPay is not configured; payments are unavailable."""


class ECPayQueryError(Exception):
    """QueryTradeInfo failed or returned an unverifiable answer."""


def _origin(value: str, name: str, allow_empty=False) -> str:
    if not value and allow_empty:
        return ""
    parts = urlsplit(value)
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username
            or parts.password or parts.path or parts.query or parts.fragment
            or value != f"{parts.scheme}://{parts.netloc}"):
        raise ECPayConfigError(f"{name} must be an origin such as https://example.com")
    return value


@dataclass(frozen=True)
class ECPayConfig:
    merchant_id: str
    hash_key: str
    hash_iv: str
    environment: str
    browser_origin: str
    public_base_url: str

    @property
    def base_url(self) -> str:
        return ENDPOINTS[self.environment]

    @property
    def checkout_url(self) -> str:
        return self.base_url + CHECKOUT_PATH

    @property
    def query_url(self) -> str:
        return self.base_url + QUERY_PATH

    @property
    def is_stage(self) -> bool:
        return self.environment == "stage"

    @property
    def return_url(self) -> str:
        # Server-to-server notification. Without a public URL ECPay cannot
        # reach us; OrderResultURL and QueryTradeInfo still confirm payment.
        return (self.public_base_url or self.browser_origin) + "/api/v1/payments/ecpay/notify"

    @property
    def order_result_url(self) -> str:
        return self.browser_origin + "/api/v1/payments/ecpay/result"


def load_config() -> ECPayConfig:
    merchant_id = os.getenv("ECPAY_MERCHANT_ID", "").strip()
    hash_key = os.getenv("ECPAY_HASH_KEY", "").strip()
    hash_iv = os.getenv("ECPAY_HASH_IV", "").strip()
    environment = os.getenv("ECPAY_ENV", "stage").strip()
    if not (merchant_id.isdigit() and len(merchant_id) <= 10 and hash_key and hash_iv):
        raise ECPayConfigError("ECPAY_MERCHANT_ID, ECPAY_HASH_KEY and ECPAY_HASH_IV are required")
    if environment not in ENDPOINTS:
        raise ECPayConfigError("ECPAY_ENV must be stage or production")
    return ECPayConfig(
        merchant_id=merchant_id,
        hash_key=hash_key,
        hash_iv=hash_iv,
        environment=environment,
        browser_origin=_origin(os.getenv("RENTAL_BROWSER_ORIGIN", ""), "RENTAL_BROWSER_ORIGIN"),
        public_base_url=_origin(os.getenv("RENTAL_PUBLIC_BASE_URL", ""), "RENTAL_PUBLIC_BASE_URL",
                                allow_empty=True),
    )


def check_mac_value(params: dict, hash_key: str, hash_iv: str) -> str:
    """ECPay CheckMacValue (EncryptType=1, SHA256), as in ECPay's official SDK."""
    fields = sorted(((k, v) for k, v in params.items() if k != "CheckMacValue"),
                    key=lambda item: item[0].lower())
    raw = f"HashKey={hash_key}&" + "".join(f"{k}={v}&" for k, v in fields) + f"HashIV={hash_iv}"
    encoded = quote_plus(raw, safe="-_.!*()").lower()
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest().upper()


def verify(params: dict, config: ECPayConfig) -> bool:
    provided = params.get("CheckMacValue")
    if not isinstance(provided, str) or not provided:
        return False
    expected = check_mac_value(params, config.hash_key, config.hash_iv)
    return hmac.compare_digest(provided.upper(), expected)


def taipei_time(now_utc_naive: datetime) -> str:
    return (now_utc_naive + TAIPEI).strftime("%Y/%m/%d %H:%M:%S")


def checkout_form(config: ECPayConfig, *, merchant_trade_no: str, amount: int,
                  item_name: str, booking_id: int, now: datetime) -> dict:
    fields = {
        "MerchantID": config.merchant_id,
        "MerchantTradeNo": merchant_trade_no,
        "MerchantTradeDate": taipei_time(now),
        "PaymentType": "aio",
        "TotalAmount": str(amount),
        "TradeDesc": "equipment rental",
        "ItemName": item_name,
        "ReturnURL": config.return_url,
        "ClientBackURL": f"{config.browser_origin}/#bookings/{booking_id}",
        # Credit card only: ATM / convenience-store payments settle days
        # later, long after the 15-minute payment deadline.
        "ChoosePayment": "Credit",
        "EncryptType": "1",
        "CustomField1": str(booking_id),
    }
    if config.browser_origin.startswith("https://"):
        # ECPay forwards the result by auto-posting a form from its https page.
        # Browsers block that post to a plain-http local address (white page),
        # so on http the customer returns via ClientBackURL and the booking
        # page asks ECPay for the result (QueryTradeInfo) instead.
        fields["OrderResultURL"] = config.order_result_url
    fields["CheckMacValue"] = check_mac_value(fields, config.hash_key, config.hash_iv)
    return fields


def query_trade(config: ECPayConfig, merchant_trade_no: str, *, client=None) -> dict:
    """Ask ECPay for the authoritative trade status (verified response)."""
    params = {
        "MerchantID": config.merchant_id,
        "MerchantTradeNo": merchant_trade_no,
        "TimeStamp": str(int(time.time())),
    }
    params["CheckMacValue"] = check_mac_value(params, config.hash_key, config.hash_iv)
    try:
        if client is None:
            with httpx.Client(timeout=10.0, follow_redirects=False, trust_env=False) as owned:
                response = owned.post(config.query_url, data=params)
        else:
            response = client.post(config.query_url, data=params)
    except httpx.HTTPError as exc:
        raise ECPayQueryError("QueryTradeInfo request failed") from exc
    if response.status_code != 200:
        raise ECPayQueryError(f"QueryTradeInfo HTTP {response.status_code}")
    result = dict(parse_qsl(response.text, keep_blank_values=True))
    if (not verify(result, config) or result.get("MerchantTradeNo") != merchant_trade_no
            or result.get("MerchantID", config.merchant_id) != config.merchant_id):
        raise ECPayQueryError("QueryTradeInfo response could not be verified")
    return result


REFUND_PATH = "/CreditDetail/DoAction"


class ECPayRefundError(Exception):
    """ECPay definitely refused the refund (nothing was refunded)."""


class ECPayRefundUncertain(Exception):
    """The refund outcome is unknown (network error or unreadable answer)."""


def _do_action(config: ECPayConfig, client, *, merchant_trade_no, trade_no, amount, action):
    params = {
        "MerchantID": config.merchant_id,
        "MerchantTradeNo": merchant_trade_no,
        "TradeNo": trade_no,
        "Action": action,
        "TotalAmount": str(amount),
    }
    params["CheckMacValue"] = check_mac_value(params, config.hash_key, config.hash_iv)
    try:
        response = client.post(config.base_url + REFUND_PATH, data=params)
    except httpx.HTTPError as exc:
        raise ECPayRefundUncertain(f"DoAction {action} request failed") from exc
    result = dict(parse_qsl(response.text, keep_blank_values=True))
    if (response.status_code != 200 or "RtnCode" not in result
            or result.get("MerchantTradeNo") not in (merchant_trade_no, "")):
        raise ECPayRefundUncertain(f"DoAction {action} answer unreadable")
    return result.get("RtnCode") == "1", result.get("RtnMsg", "")


def refund(config: ECPayConfig, *, merchant_trade_no: str, trade_no: str, amount: int,
           client=None) -> str:
    """Refund a credit-card payment in full. Returns ECPay's message on success.

    The right action depends on the capture state, which ECPay decides daily:
    already captured (關帳) -> R 退刷; awaiting capture (要關帳) -> E 取消 then
    N 放棄; authorised only -> N 放棄. Each is tried in turn; a refusal
    from ECPay means that action did not apply.
    """
    def run(http):
        messages = []
        for steps in (("R",), ("E", "N"), ("N",)):
            for action in steps:
                ok, message = _do_action(config, http, merchant_trade_no=merchant_trade_no,
                                         trade_no=trade_no, amount=amount, action=action)
                messages.append(f"{action}: {message}")
                if not ok:
                    break
            else:
                return messages[-1]
        raise ECPayRefundError("; ".join(messages))

    if client is not None:
        return run(client)
    with httpx.Client(timeout=15.0, follow_redirects=False, trust_env=False) as owned:
        return run(owned)

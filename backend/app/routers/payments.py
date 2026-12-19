"""Payment mode and ECPay (綠界) callbacks.

The callbacks carry no session: ECPay posts them (server notification) or the
customer's browser posts them cross-site from ECPay (OrderResultURL). They are
trusted only after CheckMacValue verification.
"""
import logging
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.services import ecpay, ecpay_payment_service
from app.services.payment_mode import payment_mode

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/payments", tags=["payments"])

MAX_CALLBACK_BYTES = 16 * 1024


async def _form(request: Request) -> dict:
    body = await request.body()
    if len(body) > MAX_CALLBACK_BYTES:
        return {}
    try:
        return dict(parse_qsl(body.decode("utf-8"), keep_blank_values=True))
    except UnicodeDecodeError:
        return {}


@router.get("/mode")
def get_payment_mode():
    mode = payment_mode()
    stage = False
    if mode == "ecpay":
        try:
            stage = ecpay.load_config().is_stage
        except ecpay.ECPayConfigError:
            mode = "disabled"
    # stage: the frontend may show ECPay's public test card for convenience.
    return {"mode": mode, "stage": stage}


@router.post("/ecpay/notify", response_class=PlainTextResponse)
async def ecpay_notify(request: Request, db: Session = Depends(get_db)):
    """ReturnURL: ECPay expects the body 1|OK once the result is stored."""
    if payment_mode() != "ecpay":
        return PlainTextResponse("0|disabled", status_code=503)
    params = await _form(request)
    try:
        booking_id = await run_in_threadpool(
            ecpay_payment_service.handle_callback, db, params, "notify")
    except ecpay.ECPayConfigError:
        return PlainTextResponse("0|disabled", status_code=503)
    except Exception:
        logger.exception("ECPay notify failed")
        # Not 1|OK: ECPay retries the notification later.
        return PlainTextResponse("0|error", status_code=500)
    return PlainTextResponse("1|OK" if booking_id is not None else "0|rejected")


@router.post("/ecpay/result")
async def ecpay_result(request: Request, db: Session = Depends(get_db)):
    """OrderResultURL: the customer's browser comes back here after paying."""
    params = await _form(request)
    booking_id = None
    try:
        config = ecpay.load_config()
        if payment_mode() == "ecpay":
            booking_id = await run_in_threadpool(
                ecpay_payment_service.handle_callback, db, params, "result")
        origin = config.browser_origin
    except ecpay.ECPayConfigError:
        return PlainTextResponse("payment unavailable", status_code=503)
    except Exception:
        logger.exception("ECPay result handling failed")
        origin = ecpay.load_config().browser_origin
    target = f"{origin}/#bookings/{booking_id}" if booking_id else f"{origin}/#bookings"
    return RedirectResponse(target, status_code=303)

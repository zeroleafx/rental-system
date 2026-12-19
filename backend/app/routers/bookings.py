
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    status,
)

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from sqlalchemy.orm import Session

from app.database import get_db

from app.auth.dependencies import (
    get_current_user,
    require_roles,
)

from app.auth.schemas import (
    AuthenticatedUser,
    UserRole,
)

from app.schemas.booking import (
    BookingCreate,
    BookingRead,
    CustomerBookingSummary,
    BookingError,
    ECPayCheckout,
    MockPaymentRequest,
)

from app.services.mock_payment_service import pay_booking_mock
from app.services import ecpay_payment_service

from app.services.rental_service import (
    BookingServiceError,
    create_booking,
    list_my_bookings,
    get_my_booking,
    cancel_my_booking,
)


# 統一 API 錯誤回傳格式

class BookingRoute(APIRoute):

    def get_route_handler(self):

        handle_request = super().get_route_handler()

        async def handle_booking_request(
            request: Request,
        ):

            try:

                return await handle_request(request)

            except RequestValidationError:

                return JSONResponse(
                    status_code=422,
                    content={
                        "error_code": "validation_error",
                        "message": "預約資料格式錯誤",
                        "details": {},
                    },
                )

            except BookingServiceError as exc:

                return JSONResponse(
                    status_code=exc.status_code,
                    content={
                        "error_code": exc.error_code,
                        "message": exc.message,
                        "details": {},
                    },
                )

            except HTTPException as exc:

                if (
                    isinstance(exc.detail, dict)
                    and "error_code" in exc.detail
                ):

                    return JSONResponse(
                        status_code=exc.status_code,
                        content=exc.detail,
                        headers=exc.headers,
                    )

                raise

        return handle_booking_request


# Router 設定

router = APIRouter(
    prefix="/api/v1/bookings",
    tags=["bookings"],
    route_class=BookingRoute,
    responses={
        401: {"model": BookingError},
        403: {"model": BookingError},
        404: {"model": BookingError},
        409: {"model": BookingError},
        422: {"model": BookingError},
        503: {"model": BookingError},
    },
)


# 資料庫 Dependency

DatabaseSession = Annotated[
    Session,
    Depends(get_db),
]


# 顧客身分驗證

CustomerIdentity = Annotated[
    AuthenticatedUser,
    Depends(
        require_roles(UserRole.CUSTOMER)
    ),
]


# 一般登入身分驗證

CurrentIdentity = Annotated[
    AuthenticatedUser,
    Depends(get_current_user),
]


# 訂單 ID 驗證

BookingId = Annotated[
    int,
    Path(
        ge=1,
        le=2**63 - 1,
    ),
]


# API 1：建立租借預約

@router.post(
    "",
    response_model=BookingRead,
    status_code=status.HTTP_201_CREATED,
    summary="建立租借預約",
)
def create_booking_endpoint(
    booking_data: BookingCreate,
    identity: CustomerIdentity,
    db: DatabaseSession,
):

    return create_booking(
        db,
        identity,
        booking_data,
    )


# API 2：查詢自己的所有訂單

@router.get(
    "/me",
    response_model=list[CustomerBookingSummary],
    summary="查詢我的租借訂單",
)
def get_my_bookings_endpoint(
    identity: CurrentIdentity,
    db: DatabaseSession,
    limit: Annotated[
        int,
        Query(ge=1, le=100),
    ] = 50,
    offset: Annotated[
        int,
        Query(ge=0, le=2**63 - 1),
    ] = 0,
):

    return list_my_bookings(
        db,
        identity,
        limit,
        offset,
    )


# API 3：查詢自己的指定訂單

@router.get(
    "/{booking_id}",
    response_model=BookingRead,
    summary="查詢我的租借訂單詳細資料",
)
def get_my_booking_endpoint(
    booking_id: BookingId,
    identity: CurrentIdentity,
    db: DatabaseSession,
):

    return get_my_booking(
        db,
        identity,
        booking_id,
    )
@router.post(
    "/{booking_id}/cancel",
    response_model=BookingRead,
    status_code=status.HTTP_200_OK,
    summary="取消我的租借訂單",
)
def cancel_my_booking_endpoint(
    booking_id: BookingId,
    identity: CurrentIdentity,
    db: DatabaseSession,
):

    return cancel_my_booking(
        db,
        identity,
        booking_id,
    )


# API 5：模擬付款（僅 RENTAL_PAYMENT_MODE=mock）

@router.post(
    "/{booking_id}/payments/mock",
    response_model=BookingRead,
    status_code=status.HTTP_200_OK,
    summary="以模擬金流付款",
)
def pay_booking_mock_endpoint(
    booking_id: BookingId,
    payment: MockPaymentRequest,
    identity: CustomerIdentity,
    db: DatabaseSession,
):

    return pay_booking_mock(
        db,
        identity,
        booking_id,
        payment.outcome,
    )


# API 6：發起綠界信用卡付款（僅 RENTAL_PAYMENT_MODE=ecpay）

@router.post(
    "/{booking_id}/payments/ecpay",
    response_model=ECPayCheckout,
    status_code=status.HTTP_200_OK,
    summary="發起綠界付款",
)
def start_ecpay_checkout_endpoint(
    booking_id: BookingId,
    identity: CustomerIdentity,
    db: DatabaseSession,
):

    return ecpay_payment_service.start_checkout(
        db,
        identity,
        booking_id,
    )


# API 7：向綠界查詢付款結果並更新訂單

@router.post(
    "/{booking_id}/payments/ecpay/refresh",
    response_model=BookingRead,
    status_code=status.HTTP_200_OK,
    summary="查詢綠界付款結果",
)
def refresh_ecpay_payment_endpoint(
    booking_id: BookingId,
    identity: CustomerIdentity,
    db: DatabaseSession,
):

    return ecpay_payment_service.refresh_payment(
        db,
        identity,
        booking_id,
    )


# API 8：放棄進行中的綠界付款（例如不小心關掉付款頁），之後可重新付款或取消

@router.post(
    "/{booking_id}/payments/ecpay/abandon",
    response_model=BookingRead,
    status_code=status.HTTP_200_OK,
    summary="放棄綠界付款",
)
def abandon_ecpay_payment_endpoint(
    booking_id: BookingId,
    identity: CustomerIdentity,
    db: DatabaseSession,
):

    return ecpay_payment_service.abandon_checkout(
        db,
        identity,
        booking_id,
    )

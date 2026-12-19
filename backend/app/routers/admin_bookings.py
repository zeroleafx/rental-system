
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    Path,
    Query,
)

from sqlalchemy.orm import Session

from app.database import get_db

from app.auth.dependencies import require_permission

from app.auth.schemas import AuthenticatedUser

from app.schemas.booking import (
    AdminBookingRead,
    AdminBookingSummary,
    BookingRead,
    BookingError,
    CancellationReview,
    RentalEventRead,
)

from app.routers.bookings import BookingRoute

from app.services.rental_tasks import TodayTask
from app.services.rental_service import (
    list_admin_bookings,
    get_admin_booking,
    checkout_booking,
    return_booking,
    list_booking_events,
    review_cancellation,
)


router = APIRouter(
    prefix="/api/v1/admin/bookings",
    tags=["admin_bookings"],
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


# 訂單查詢權限

AdminIdentity = Annotated[
    AuthenticatedUser,
    Depends(
        require_permission("view_rentals")
    ),
]


# 器材借出權限

CheckoutIdentity = Annotated[
    AuthenticatedUser,
    Depends(
        require_permission("checkout_rentals")
    ),
]
# 器材歸還權限

ReturnIdentity = Annotated[
    AuthenticatedUser,
    Depends(
        require_permission("return_rentals")
    ),
]

# 取消申請審核權限

CancelIdentity = Annotated[
    AuthenticatedUser,
    Depends(
        require_permission("cancel_rentals")
    ),
]

# 訂單 ID 驗證

BookingId = Annotated[
    int,
    Path(
        ge=1,
        le=2**63 - 1,
    ),
]


# API 1：管理員查詢所有租借訂單

@router.get(
    "",
    response_model=list[AdminBookingSummary],
    response_model_exclude_unset=True,
    summary="管理員查詢所有租借訂單",
)
def list_admin_bookings_endpoint(
    identity: AdminIdentity,
    db: DatabaseSession,
    booking_status: Annotated[
        str | None,
        Query(max_length=40),
    ] = None,
    today_task: TodayTask | None = None,
    keyword: Annotated[
        str | None,
        Query(max_length=100),
    ] = None,
    limit: Annotated[
        int,
        Query(ge=1, le=100),
    ] = 50,
    offset: Annotated[
        int,
        Query(ge=0, le=2**63 - 1),
    ] = 0,
):

    return list_admin_bookings(
        db=db,
        identity=identity,
        booking_status=booking_status,
        keyword=keyword,
        today_task=today_task,
        limit=limit,
        offset=offset,
    )


# API 2：管理員查詢指定租借訂單

@router.get(
    "/{booking_id}",
    response_model=AdminBookingRead,
    summary="管理員查詢租借訂單詳細資料",
)
def get_admin_booking_endpoint(
    booking_id: BookingId,
    identity: AdminIdentity,
    db: DatabaseSession,
):

    return get_admin_booking(
        db,
        identity,
        booking_id,
    )


# API 3：管理員借出整筆訂單的器材

@router.post(
    "/{booking_id}/checkout",
    response_model=BookingRead,
    status_code=200,
    summary="管理員借出器材",
    description=(
        "確認訂單付款、租借時間及實體器材狀態後，"
        "一次借出整筆訂單的所有器材。"
    ),
)
def checkout_booking_endpoint(
    booking_id: BookingId,
    identity: CheckoutIdentity,
    db: DatabaseSession,
):

    return checkout_booking(
        db=db,
        identity=identity,
        booking_id=booking_id,
    )

# API 4：管理員歸還整筆訂單的器材

@router.post(
    "/{booking_id}/return",
    response_model=BookingRead,
    status_code=200,
    summary="管理員歸還器材",
    description=(
        "一次歸還整筆訂單的所有器材，"
        "完成租借訂單並建立新的器材維護週期。"
        "已退役器材保留原本狀態。"
    ),
)
def return_booking_endpoint(
    booking_id: BookingId,
    identity: ReturnIdentity,
    db: DatabaseSession,
):

    return return_booking(
        db=db,
        identity=identity,
        booking_id=booking_id,
    )

# API 5：管理員審核顧客的取消申請

@router.post(
    "/{booking_id}/cancellation",
    response_model=BookingRead,
    status_code=200,
    summary="審核取消申請",
    description=(
        "核准：退款並取消整筆訂單、釋放器材；"
        "駁回：訂單改為 cancel_rejected，維持原預約並可照常借出。"
    ),
)
def review_cancellation_endpoint(
    booking_id: BookingId,
    review: CancellationReview,
    identity: CancelIdentity,
    db: DatabaseSession,
):

    return review_cancellation(
        db=db,
        identity=identity,
        booking_id=booking_id,
        decision=review.decision,
    )


# 管理員查詢租借事件紀錄

@router.get(
    "/{booking_id}/events",
    response_model=list[RentalEventRead],
    status_code=200,
    summary="查詢租借事件紀錄",
    description=(
        "查詢指定租借訂單的所有器材事件紀錄，"
        "包含付款確認、借出、歸還及取消。"
        "依事件發生時間由舊到新排列，"
        "並支援分頁查詢。"
    ),
)
def list_booking_events_endpoint(
    booking_id: BookingId,
    identity: AdminIdentity,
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

    return list_booking_events(
        db=db,
        identity=identity,
        booking_id=booking_id,
        limit=limit,
        offset=offset,
    )

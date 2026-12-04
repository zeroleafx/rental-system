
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
    BookingError,
)

from app.routers.bookings import BookingRoute

from app.services.rental_service import (
    list_admin_bookings,
    get_admin_booking,
)


router = APIRouter(
    prefix="/api/v1/admin/bookings",
    tags=["admin_bookings"],
    route_class=BookingRoute,
    responses={
        401: {"model": BookingError},
        403: {"model": BookingError},
        404: {"model": BookingError},
        422: {"model": BookingError},
        503: {"model": BookingError},
    },
)


DatabaseSession = Annotated[
    Session,
    Depends(get_db),
]


AdminIdentity = Annotated[
    AuthenticatedUser,
    Depends(
        require_permission("view_rentals")
    ),
]


BookingId = Annotated[
    int,
    Path(
        ge=1,
        le=2**63 - 1,
    ),
]


@router.get(
    "",
    response_model=list[AdminBookingSummary],
    summary="管理員查詢所有租借訂單",
)
def list_admin_bookings_endpoint(
    identity: AdminIdentity,
    db: DatabaseSession,
    booking_status: Annotated[
        str | None,
        Query(max_length=40),
    ] = None,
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
        limit=limit,
        offset=offset,
    )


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

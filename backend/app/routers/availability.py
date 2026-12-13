
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    Path,
    Query,
    Request,
)

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from app.database import get_db

from app.schemas.availability import (
    AvailabilityError,
    AvailabilityQuery,
    AvailabilityRead,
)

from app.services.availability_service import (
    AvailabilityServiceError,
    check_availability,
)


class AvailabilityRoute(APIRoute):

    def get_route_handler(self):

        handle_request = super().get_route_handler()

        async def handle_availability_request(
            request: Request,
        ):

            try:

                return await handle_request(request)

            except RequestValidationError:

                return JSONResponse(
                    status_code=422,
                    content={
                        "error_code": "validation_error",
                        "message": "租借查詢資料格式錯誤",
                        "details": {},
                    },
                )

            except AvailabilityServiceError as exc:

                return JSONResponse(
                    status_code=exc.status_code,
                    content={
                        "error_code": exc.error_code,
                        "message": exc.message,
                        "details": {},
                    },
                )

        return handle_availability_request


router = APIRouter(
    prefix="/api/v1/equipment",
    tags=["availability"],
    route_class=AvailabilityRoute,
)


DatabaseSession = Annotated[
    Session,
    Depends(get_db),
]


EquipmentId = Annotated[
    int,
    Path(ge=1, le=2**63 - 1),
]


@router.get(
    "/{equipment_id}/availability",
    response_model=AvailabilityRead,
    responses={
        404: {"model": AvailabilityError},
        422: {"model": AvailabilityError},
    },
)
def get_equipment_availability(
    equipment_id: EquipmentId,
    query: Annotated[AvailabilityQuery, Query()],
    db: DatabaseSession,
):

    return check_availability(
        db,
        equipment_id,
        query.start_at,
        query.end_at,
        query.quantity,
    )

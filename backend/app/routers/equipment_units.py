
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
)

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session

from app.auth.dependencies import require_permission
from app.database import get_db

from app.schemas.equipment_unit import (
    EquipmentUnitCreate,
    EquipmentUnitError,
    EquipmentUnitRead,
    EquipmentUnitStatusUpdate,
    UnitStatus,
)

from app.services.equipment_unit_service import (
    EquipmentUnitServiceError,
    create_equipment_unit,
    get_equipment_unit,
    list_equipment_units,
    update_equipment_unit_status,
)


class EquipmentUnitRoute(APIRoute):

    def get_route_handler(self):

        handle_request = super().get_route_handler()

        async def handle_equipment_unit_request(
            request: Request,
        ):

            try:
                return await handle_request(request)

            except RequestValidationError:

                return JSONResponse(
                    status_code=422,
                    content={
                        "error_code": "validation_error",
                        "message": "器材資料格式錯誤",
                        "details": {},
                    },
                )

            except EquipmentUnitServiceError as exc:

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

        return handle_equipment_unit_request


router = APIRouter(
    prefix="/api/v1/equipment-units",
    tags=["equipment_units"],
    route_class=EquipmentUnitRoute,
    responses={
        401: {"model": EquipmentUnitError},
        403: {"model": EquipmentUnitError},
        404: {"model": EquipmentUnitError},
        409: {"model": EquipmentUnitError},
        422: {"model": EquipmentUnitError},
        503: {"model": EquipmentUnitError},
    },
)


DatabaseSession = Annotated[
    Session,
    Depends(get_db),
]

UnitId = Annotated[
    int,
    Path(ge=1, le=2**63 - 1),
]

EquipmentFilter = Annotated[
    int | None,
    Query(ge=1, le=2**63 - 1),
]


@router.get(
    "",
    response_model=list[EquipmentUnitRead],
    dependencies=[
        Depends(require_permission("view_equipment_units"))
    ],
)
def list_units(
    db: DatabaseSession,
    equipment_id: EquipmentFilter = None,
    unit_status: UnitStatus | None = None,
):

    return list_equipment_units(
        db,
        equipment_id,
        unit_status,
    )


@router.get(
    "/{unit_id}",
    response_model=EquipmentUnitRead,
    dependencies=[
        Depends(require_permission("view_equipment_units"))
    ],
)
def get_unit(
    unit_id: UnitId,
    db: DatabaseSession,
):

    return get_equipment_unit(db, unit_id)


@router.post(
    "",
    response_model=EquipmentUnitRead,
    status_code=201,
    dependencies=[
        Depends(require_permission("manage_equipment_units"))
    ],
)
def create_unit(
    payload: EquipmentUnitCreate,
    db: DatabaseSession,
):

    return create_equipment_unit(
        db,
        payload.equipment_id,
        payload.asset_tag,
    )


@router.patch(
    "/{unit_id}/status",
    response_model=EquipmentUnitRead,
    dependencies=[
        Depends(require_permission("update_equipment_status"))
    ],
)
def update_unit_status(
    unit_id: UnitId,
    payload: EquipmentUnitStatusUpdate,
    db: DatabaseSession,
):

    return update_equipment_unit_status(
        db,
        unit_id,
        payload.unit_status,
    )

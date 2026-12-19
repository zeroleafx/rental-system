
import json
from typing import Annotated
from urllib.parse import unquote

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Header,
    Path,
    Query,
    Request,
    Response,
)

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict, Field

from app.auth.dependencies import require_permission
from app.database import get_db
from app.models import Equipment
from app.services.transaction_service import begin_write_transaction

from app.schemas.equipment_unit import (
    EquipmentUnitCreate,
    EquipmentUnitError,
    EquipmentUnitRead,
    EquipmentUnitStatusUpdate,
    UnitStatus,
)

from app.services.equipment_unit_service import (
    EquipmentUnitServiceError,
    add_generated_units,
    create_equipment_unit,
    delete_equipment_unit,
    get_equipment_unit,
    list_equipment_units,
    update_equipment_unit_status,
)
from app.auth.schemas import AuthenticatedUser

from app.schemas.inspection import (
    InspectionCreate,
    InspectionRead,
)

from app.services.inspection_service import (
    InspectionServiceError,
    create_inspection,
    list_inspections,
)
from app.services.maintenance_service import (
    MaintenanceServiceError,
    release_equipment_unit,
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

            except (
                EquipmentUnitServiceError,
                InspectionServiceError,
                MaintenanceServiceError,
            ) as exc:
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
InspectionIdentity = Annotated[
    AuthenticatedUser,
    Depends(
        require_permission("update_equipment")
    ),
]
# 器材檢查紀錄查詢權限

InspectionReadIdentity = Annotated[
    AuthenticatedUser,
    Depends(
        require_permission("view_products_inventory")
    ),
]

EquipmentFilter = Annotated[
    int | None,
    Query(ge=1, le=2**63 - 1),
]
# 安全恢復出租權限

ReleaseIdentity = Annotated[
    AuthenticatedUser,
    Depends(
        require_permission("update_equipment")
    ),
]

@router.get(
    "",
    response_model=list[EquipmentUnitRead],
    dependencies=[
        Depends(require_permission("view_products_inventory"))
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
        Depends(require_permission("view_products_inventory"))
    ],
)
def get_unit(
    unit_id: UnitId,
    db: DatabaseSession,
):

    return get_equipment_unit(db, unit_id)


@router.delete(
    "/{unit_id}",
    status_code=204,
    dependencies=[Depends(require_permission("manage_equipment"))],
)
def delete_unit(
    unit_id: UnitId,
    db: DatabaseSession,
    asset_tag: Annotated[str, Query(min_length=1, max_length=100)],
):
    delete_equipment_unit(db, unit_id, asset_tag)
    return Response(status_code=204)


@router.post(
    "",
    response_model=EquipmentUnitRead,
    status_code=201,
    dependencies=[
        Depends(require_permission("manage_equipment"))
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


class EquipmentUnitBatchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    equipment_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    quantity: int = Field(strict=True, ge=1, le=100)


@router.post(
    "/batch",
    response_model=list[EquipmentUnitRead],
    status_code=201,
    dependencies=[Depends(require_permission("manage_equipment"))],
)
def create_units(payload: EquipmentUnitBatchCreate, db: DatabaseSession):
    begin_write_transaction(db)
    if db.get(Equipment, payload.equipment_id) is None:
        raise EquipmentUnitServiceError(404, "equipment_not_found", "找不到對應的器材型號")
    units = add_generated_units(db, payload.equipment_id, payload.quantity)
    db.flush()
    result = [EquipmentUnitRead.model_validate(unit) for unit in units]
    db.commit()
    return result


@router.patch(
    "/{unit_id}/status",
    response_model=EquipmentUnitRead,
    dependencies=[
        Depends(require_permission("update_equipment"))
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

# 建立器材檢查紀錄

@router.post(
    "/{unit_id}/inspections",
    response_model=InspectionRead,
    status_code=201,
    summary="建立器材檢查紀錄",
    description=(
        "建立目前維護週期的器材檢查紀錄。"
        "檢查人員由登入身分取得，"
        "檢查時間由伺服器產生。"
        "建立檢查紀錄不會自動恢復出租。"
    ),
)
def create_inspection_endpoint(
    unit_id: UnitId,
    inspection_data: InspectionCreate,
    identity: InspectionIdentity,
    db: DatabaseSession,
    idempotency_key: Annotated[list[str] | None, Header()] = None,
    inspection_cycle: Annotated[list[str] | None, Header(alias="X-Inspection-Cycle")] = None,
    inspection_actor: Annotated[list[str] | None, Header(alias="X-Inspection-Actor")] = None,
):

    if idempotency_key is not None and len(idempotency_key) != 1:
        raise InspectionServiceError(422, "invalid_idempotency_key", "僅允許一個請求識別碼")
    # A browser's stale view must not submit an uncommitted retry under a newly
    # signed-in account. This is a precondition, never an identity source.
    if inspection_actor is not None:
        try:
            if idempotency_key is None or len(inspection_actor) != 1 or len(inspection_actor[0]) > 1600:
                raise ValueError("Invalid actor precondition")
            actor = json.loads(unquote(inspection_actor[0], errors="strict"))
        except (ValueError, UnicodeError):
            raise InspectionServiceError(422, "invalid_inspection_actor", "檢查操作者識別不正確") from None
        mode = "local" if identity.local_user_id is not None else "django"
        if actor != [mode, identity.username]:
            raise InspectionServiceError(409, "inspection_actor_mismatch", "登入帳號已變更")
    cycle = None
    if inspection_cycle is not None:
        if (len(inspection_cycle) != 1 or not inspection_cycle[0].isascii()
                or not inspection_cycle[0].isdigit() or len(inspection_cycle[0]) > 19):
            raise InspectionServiceError(422, "invalid_inspection_cycle", "檢查週期識別不正確")
        cycle = int(inspection_cycle[0])
    return create_inspection(
        db=db,
        identity=identity,
        unit_id=unit_id,
        inspection_data=inspection_data,
        request_key=idempotency_key[0] if idempotency_key is not None else None,
        expected_cycle=cycle,
    )

# 查詢器材歷史檢查紀錄

@router.get(
    "/{unit_id}/inspections",
    response_model=list[InspectionRead],
    status_code=200,
    summary="查詢器材檢查紀錄",
    description=(
        "查詢指定實體器材的所有維護週期檢查紀錄，"
        "依照檢查時間由新到舊排列，"
        "並支援分頁查詢。"
    ),
)
def list_inspections_endpoint(
    unit_id: UnitId,
    identity: InspectionReadIdentity,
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

    return list_inspections(
        db=db,
        identity=identity,
        unit_id=unit_id,
        limit=limit,
        offset=offset,
    )

# 安全恢復器材出租

@router.post(
    "/{unit_id}/release",
    response_model=EquipmentUnitRead,
    status_code=200,
    summary="安全恢復器材出租",
    description=(
        "確認器材目前維護週期的最新檢查紀錄合格，"
        "且沒有尚未歸還的租借紀錄後，"
        "將器材恢復為可出租狀態。"
    ),
)
def release_equipment_unit_endpoint(
    unit_id: UnitId,
    identity: ReleaseIdentity,
    db: DatabaseSession,
):

    return release_equipment_unit(
        db=db,
        identity=identity,
        unit_id=unit_id,
    )

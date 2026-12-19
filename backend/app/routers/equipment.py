from base64 import b64decode
from binascii import Error as Base64Error
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.dependencies import require_permission
from app.database import get_db
from app.models import Equipment
from app.services.equipment_unit_service import add_generated_units


class EquipmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    equipment_id: int
    name: str
    category: str
    daily_rate: int
    description: str
    is_listed: bool
    has_photo: bool


MAX_PHOTO_BYTES = 2 * 1024 * 1024


class EquipmentListing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_listed: bool = Field(strict=True)


def decode_photo(encoded: str) -> tuple[bytes, str]:
    try:
        content = b64decode(encoded, validate=True)
    except (ValueError, Base64Error):
        content = b""
    media_type = None
    if content.startswith(b"\xff\xd8\xff"):
        media_type = "image/jpeg"
    elif content.startswith(b"\x89PNG\r\n\x1a\n"):
        media_type = "image/png"
    elif content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        media_type = "image/webp"
    if not media_type or len(content) > MAX_PHOTO_BYTES:
        raise HTTPException(422, {
            "error_code": "validation_error",
            "message": "照片須為 JPEG、PNG 或 WebP，且不得超過 2 MB",
            "details": {},
        })
    return content, media_type


class EquipmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    daily_rate: int = Field(strict=True, ge=0, le=2**53 - 1)
    description: str = Field(default="", max_length=2000)
    is_listed: bool = True
    initial_quantity: int = Field(default=0, strict=True, ge=0, le=100)
    photo_base64: str | None = Field(default=None, max_length=4 * ((MAX_PHOTO_BYTES + 2) // 3))


class EquipmentCreated(EquipmentRead):
    units_created: int


class EquipmentError(BaseModel):
    error_code: str
    message: str
    details: dict[str, int]


class EquipmentRoute(APIRoute):
    def get_route_handler(self):
        handle_request = super().get_route_handler()

        async def handle_equipment_request(request: Request):
            try:
                return await handle_request(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=422,
                    content={
                        "error_code": "validation_error",
                        "message": ("器材資料格式不正確" if request.method in {"POST", "PATCH"}
                                    else "器材編號必須是有效的正整數"),
                        "details": {},
                    },
                )
            except HTTPException as exc:
                if not isinstance(exc.detail, dict):
                    raise
                return JSONResponse(status_code=exc.status_code, content=exc.detail, headers=exc.headers)

        return handle_equipment_request


router = APIRouter(prefix="/api/v1/equipment", tags=["equipment"], route_class=EquipmentRoute)
DatabaseSession = Annotated[Session, Depends(get_db)]


def validate_equipment_id(value: str) -> str:
    if not (value.isascii() and value.isdecimal()):
        raise ValueError("Equipment ID must contain only digits")
    return value


EquipmentId = Annotated[
    int, Path(ge=1, le=2**63 - 1), BeforeValidator(validate_equipment_id)
]


@router.get("", response_model=list[EquipmentRead])
def list_equipment(db: DatabaseSession):
    query = select(Equipment).where(Equipment.is_listed.is_(True)).order_by(Equipment.equipment_id)
    return db.scalars(query).all()


@router.get(
    "/catalog",
    response_model=list[EquipmentRead],
    dependencies=[Depends(require_permission("view_products_inventory"))],
)
def list_management_catalog(db: DatabaseSession):
    return db.scalars(select(Equipment).order_by(Equipment.name, Equipment.equipment_id)).all()


@router.get(
    "/{equipment_id}",
    response_model=EquipmentRead,
    responses={404: {"model": EquipmentError}, 422: {"model": EquipmentError}},
)
def get_equipment(equipment_id: EquipmentId, db: DatabaseSession):
    query = select(Equipment).where(
        Equipment.equipment_id == equipment_id,
        Equipment.is_listed.is_(True),
    )
    equipment = db.scalar(query)
    if equipment is None:
        return JSONResponse(
            status_code=404,
            content={
                "error_code": "equipment_not_found",
                "message": "找不到上架的器材",
                "details": {"equipment_id": equipment_id},
            },
        )
    return equipment


@router.post(
    "",
    status_code=201,
    response_model=EquipmentCreated,
    dependencies=[Depends(require_permission("manage_equipment"))],
)
def create_equipment(data: EquipmentCreate, db: DatabaseSession):
    equipment = Equipment(**data.model_dump(exclude={"initial_quantity", "photo_base64"}))
    if data.photo_base64 is not None:
        equipment.photo_content, equipment.photo_media_type = decode_photo(data.photo_base64)
    db.add(equipment)
    db.flush()
    add_generated_units(db, equipment.equipment_id, data.initial_quantity)
    result = EquipmentCreated(
        **EquipmentRead.model_validate(equipment).model_dump(),
        units_created=data.initial_quantity,
    )
    db.commit()
    return result


@router.get("/{equipment_id}/photo", response_class=Response)
def get_equipment_photo(equipment_id: EquipmentId, db: DatabaseSession):
    row = db.execute(
        select(Equipment.photo_content, Equipment.photo_media_type).where(
            Equipment.equipment_id == equipment_id,
            Equipment.is_listed.is_(True),
            Equipment.photo_media_type.is_not(None),
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "找不到器材照片")
    content, media_type = row
    return Response(content, media_type=media_type, headers={
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })


@router.patch(
    "/{equipment_id}/listing",
    response_model=EquipmentRead,
    dependencies=[Depends(require_permission("manage_equipment"))],
)
def update_equipment_listing(equipment_id: EquipmentId, data: EquipmentListing, db: DatabaseSession):
    equipment = db.get(Equipment, equipment_id)
    if equipment is None:
        raise HTTPException(404, {
            "error_code": "equipment_not_found", "message": "找不到器材型號", "details": {},
        })
    equipment.is_listed = data.is_listed
    result = EquipmentRead.model_validate(equipment)
    db.commit()
    return result

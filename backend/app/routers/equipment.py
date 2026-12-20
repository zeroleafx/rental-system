from base64 import b64decode
from binascii import Error as Base64Error
from io import BytesIO
from threading import BoundedSemaphore
from typing import Annotated

from PIL import Image, ImageOps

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
# EquipmentRead 整理器材列表與詳情回傳的欄位。
# from_attributes 讓 Pydantic 能從 SQLAlchemy 的器材物件讀取這些欄位。


MAX_PHOTO_BYTES = 2 * 1024 * 1024


class EquipmentListing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_listed: bool = Field(strict=True)


PHOTO_FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
PHOTO_SLOTS = BoundedSemaphore(2)


def decode_photo(encoded: str) -> tuple[bytes, str]:
    try:
        content = b64decode(encoded, validate=True)
        if len(content) > MAX_PHOTO_BYTES:
            raise ValueError
        with PHOTO_SLOTS, Image.open(BytesIO(content), formats=list(PHOTO_FORMATS)) as image:
            if image.width * image.height > 16_000_000 or getattr(image, "is_animated", False):
                raise ValueError
            format_name = image.format
            image.load()
            clean = ImageOps.exif_transpose(image)
            if format_name == "JPEG" and clean.mode not in ("RGB", "L"):
                clean = clean.convert("RGB")
            if "transparency" in clean.info:
                clean = clean.convert("RGBA")
            clean.info.clear()
            output = BytesIO()
            clean.save(output, format=format_name)
            if output.tell() > MAX_PHOTO_BYTES:
                raise ValueError
            return output.getvalue(), PHOTO_FORMATS[format_name]
    except (ValueError, Base64Error, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, {
            "error_code": "validation_error",
            "message": "請使用有效的靜態 JPEG、PNG 或 WebP，限 1,600 萬畫素，處理前後皆須在 2 MB 內",
            "details": {},
        }) from exc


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
# 器材查詢失敗時用固定欄位回傳錯誤代碼、提示文字與明細。
# 前端可以依代碼及狀態判斷要顯示查無資料，還是請使用者重試。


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
                # 請求欄位驗證失敗時回傳 422 及統一的錯誤格式。
                # 器材編號有問題時，使用者會看到應使用正整數的提示。
            except HTTPException as exc:
                if not isinstance(exc.detail, dict):
                    raise
                return JSONResponse(status_code=exc.status_code, content=exc.detail, headers=exc.headers)

        return handle_equipment_request
        # 這層處理包在器材路由外面，讓各查詢使用相同的錯誤格式。
        # 查詢本身仍由對應的路由函式讀取資料庫。


router = APIRouter(prefix="/api/v1/equipment", tags=["equipment"], route_class=EquipmentRoute)
DatabaseSession = Annotated[Session, Depends(get_db)]
# 器材路由共用 /api/v1/equipment 這個網址前綴。
# 需要查詢資料庫的函式可透過 DatabaseSession 取得連線。


def validate_equipment_id(value: str) -> str:
    if not (value.isascii() and value.isdecimal()):
        raise ValueError("Equipment ID must contain only digits")
    return value
# validate_equipment_id 在轉為整數前先確認器材編號只含 ASCII 數字。
# 這能排除小數字串、英文字母與其他不符合網址格式的輸入。


EquipmentId = Annotated[
    int, Path(ge=1, le=2**63 - 1), BeforeValidator(validate_equipment_id)
]
# EquipmentId 也要求編號必須大於零，且在資料庫整數能容納的範圍內。
# 檢查通過後，查詢函式就會收到整數編號。


@router.get("", response_model=list[EquipmentRead])
def list_equipment(db: DatabaseSession):
    query = select(Equipment).where(Equipment.is_listed.is_(True)).order_by(Equipment.equipment_id)
    return db.scalars(query).all()
# list_equipment 只讀取已上架的器材，並依編號排序。
# 顧客每次重開列表時會得到一致的排序。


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
    # 依網址指定的器材編號查找詳情，只接受已上架的資料。
    # 沒找到時，下方會回傳 404 及指定的器材編號，供前端顯示提示。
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
# get_equipment 提供單件器材的基本資料給詳情頁。
# 查詢成功時，回傳格式與列表中的器材資料一致。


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

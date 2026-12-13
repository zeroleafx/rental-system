
from datetime import timezone
import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole

from app.models import (
    EquipmentUnit,
    Inspection,
    Rental,
)

from app.schemas.inspection import (
    InspectionCreate,
    InspectionRead,
)

from app.services import availability_service
from app.services.risk_events import record_damage

from app.services.transaction_service import (
    begin_write_transaction,
)

from app.services.user_service import (
    UserIdentityError,
    sync_authenticated_user,
    find_authenticated_user,
)


class InspectionServiceError(Exception):

    def __init__(
        self,
        status_code,
        error_code,
        message,
    ):

        super().__init__(message)

        self.status_code = status_code
        self.error_code = error_code
        self.message = message


# 驗證管理員權限
def validate_inspection_permission(
    identity: AuthenticatedUser,
    permission: str,
):

    if not identity.is_active:

        raise InspectionServiceError(
            403,
            "account_inactive",
            "此帳號尚未啟用",
        )

    if identity.role == UserRole.OWNER:
        return

    if (
        identity.role == UserRole.ADMIN
        and permission in identity.permissions
    ):
        return

    raise InspectionServiceError(
        403,
        "permission_denied",
        "沒有執行此器材檢查操作的權限",
    )


# 取得實體器材
def get_inspection_unit(
    db: Session,
    unit_id: int,
):

    unit = db.get(EquipmentUnit, unit_id)

    if unit is None:

        raise InspectionServiceError(
            404,
            "equipment_unit_not_found",
            "找不到指定的實體器材",
        )

    return unit


# 檢查器材是否仍在借出中
def has_checked_out_rental(
    db: Session,
    unit_id: int,
) -> bool:

    rental_id = db.scalar(
        select(Rental.rental_id)
        .where(
            Rental.unit_id == unit_id,
            Rental.status == "checked_out",
        )
        .limit(1)
    )

    return rental_id is not None


# 驗證檢查時所指定的租借紀錄
def validate_inspection_rental(
    db: Session,
    unit_id: int,
    rental_id: int | None,
):

    if rental_id is None:
        return None

    rental = db.get(Rental, rental_id)

    if rental is None:

        raise InspectionServiceError(
            404,
            "rental_not_found",
            "找不到指定的租借紀錄",
        )

    if rental.unit_id != unit_id:

        raise InspectionServiceError(
            409,
            "inspection_rental_unit_mismatch",
            "租借紀錄與指定器材不相符",
        )

    if rental.status != "returned":

        raise InspectionServiceError(
            409,
            "rental_not_returned",
            "只有已歸還的租借紀錄才能建立歸還檢查",
        )

    return rental


# 將資料庫紀錄轉換成回傳格式
def build_inspection_read(
    inspection: Inspection,
) -> InspectionRead:

    inspected_at = inspection.inspected_at

    if inspected_at.tzinfo is None:

        inspected_at = inspected_at.replace(
            tzinfo=timezone.utc,
        )

    else:

        inspected_at = inspected_at.astimezone(
            timezone.utc,
        )

    return InspectionRead(
        inspection_id=inspection.inspection_id,
        unit_id=inspection.unit_id,
        rental_id=inspection.rental_id,
        inspector_id=inspection.inspector_id,
        inspected_at=inspected_at,
        inspection_result=inspection.inspection_result,
        damage_level=inspection.damage_level,
        notes=inspection.notes,
        usage_days_since_service=(
            inspection.usage_days_since_service
        ),
        maintenance_cycle=inspection.maintenance_cycle,
    )


def normalize_request_key(value: str | None) -> str | None:
    if value is None:
        return None
    if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        raise InspectionServiceError(422, "invalid_idempotency_key", "請求識別碼必須為 UUID")
    return str(UUID(value))


# 建立器材檢查紀錄
def create_inspection(
    db: Session,
    identity: AuthenticatedUser,
    unit_id: int,
    inspection_data: InspectionCreate,
    request_key: str | None = None,
    expected_cycle: int | None = None,
) -> InspectionRead:

    validate_inspection_permission(
        identity,
        "update_equipment",
    )

    request_key = normalize_request_key(request_key)
    if expected_cycle is not None and (request_key is None or not 1 <= expected_cycle <= 2**63 - 1):
        raise InspectionServiceError(422, "invalid_inspection_cycle", "檢查週期識別不正確")

    try:

        begin_write_transaction(db)

        if request_key is not None:
            previous = db.scalar(select(Inspection).where(Inspection.request_key == request_key))
            if previous is not None:
                actor = find_authenticated_user(db, identity)
                same = (actor is not None and actor.id == previous.inspector_id
                        and previous.unit_id == unit_id
                        and (expected_cycle is None or previous.maintenance_cycle == expected_cycle)
                        and all(getattr(previous, name) == value
                                for name, value in inspection_data.model_dump(mode="json").items()))
                if not same:
                    raise InspectionServiceError(409, "idempotency_conflict", "請求識別碼與原檢查不符")
                result = build_inspection_read(previous)
                db.rollback()
                return result

        now = availability_service.utc_now()

        unit = get_inspection_unit(
            db,
            unit_id,
        )

        if unit.unit_status == "retired":

            raise InspectionServiceError(
                409,
                "equipment_unit_retired",
                "已退役器材不能執行此檢查流程",
            )

        if has_checked_out_rental(
            db,
            unit_id,
        ):

            raise InspectionServiceError(
                409,
                "equipment_unit_checked_out",
                "器材仍在借出中，不能執行檢查",
            )

        if unit.unit_status != "maintenance":

            raise InspectionServiceError(
                409,
                "equipment_unit_not_in_maintenance",
                "器材必須處於維護狀態才能執行檢查",
            )

        validate_inspection_rental(
            db,
            unit_id,
            inspection_data.rental_id,
        )
        # 確認器材具有有效的維護週期
        if (
            unit.maintenance_cycle is None
            or unit.maintenance_cycle < 1
            or unit.maintenance_started_at is None
        ):

            raise InspectionServiceError(
                409,
                "invalid_maintenance_cycle",
                "器材尚未建立有效的維護週期",
            )

        if expected_cycle is not None and expected_cycle != unit.maintenance_cycle:
            raise InspectionServiceError(409, "inspection_cycle_mismatch", "器材維護週期已變更")

        if now < unit.maintenance_started_at:

            raise InspectionServiceError(
                409,
                "invalid_inspection_time",
                "檢查時間不得早於本次維護開始時間",
            )

        # 從可信任的登入身分取得檢查人員
        inspector = sync_authenticated_user(
            db,
            identity,
        )

        inspection = Inspection(
            request_key=request_key,
            unit_id=unit_id,
            rental_id=inspection_data.rental_id,
            inspector_id=inspector.id,
            inspected_at=now,
            inspection_result=(
                inspection_data.inspection_result.value
            ),
            damage_level=inspection_data.damage_level,
            notes=inspection_data.notes,
            usage_days_since_service=(
                inspection_data.usage_days_since_service
            ),
            maintenance_cycle=unit.maintenance_cycle,
        )

        db.add(inspection)

        db.flush()
        record_damage(db, inspection)

        result = build_inspection_read(
            inspection,
        )

        # 本階段不修改器材狀態
        db.commit()

        return result

    except UserIdentityError as exc:

        db.rollback()

        raise InspectionServiceError(
            409,
            "user_identity_conflict",
            str(exc),
        ) from exc

    except IntegrityError as exc:

        db.rollback()

        raise InspectionServiceError(
            409,
            "inspection_conflict",
            "器材檢查資料與既有資料發生衝突",
        ) from exc

    except Exception:

        db.rollback()

        raise


# 查詢指定器材的歷史檢查紀錄
def list_inspections(
    db: Session,
    identity: AuthenticatedUser,
    unit_id: int,
    limit: int = 50,
    offset: int = 0,
) -> list[InspectionRead]:

    validate_inspection_permission(
        identity,
        "view_products_inventory",
    )

    if (
        limit < 1
        or limit > 100
        or offset < 0
        or offset > 2**63 - 1
    ):

        raise InspectionServiceError(
            422,
            "invalid_pagination",
            "查詢筆數或分頁參數不正確",
        )

    get_inspection_unit(
        db,
        unit_id,
    )

    inspections = db.scalars(
        select(Inspection)
        .where(
            Inspection.unit_id == unit_id,
        )
        .order_by(
            Inspection.inspected_at.desc(),
            Inspection.inspection_id.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()

    return [
        build_inspection_read(inspection)
        for inspection in inspections
    ]


# 取得最新檢查紀錄
# 此函數供內部 Service 使用
# 不自行開啟交易，也不執行 Commit
def get_latest_inspection(
    db: Session,
    unit_id: int,
) -> Inspection | None:

    return db.scalar(
        select(Inspection)
        .where(
            Inspection.unit_id == unit_id,
        )
        .order_by(
            Inspection.inspected_at.desc(),
            Inspection.inspection_id.desc(),
        )
        .limit(1)
    )

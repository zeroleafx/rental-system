from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole

from app.models import Inspection, Rental

from app.schemas.equipment_unit import EquipmentUnitRead

from app.services import availability_service

from app.services.transaction_service import (
    begin_write_transaction,
)
from datetime import datetime

from app.models import EquipmentUnit


class MaintenanceServiceError(Exception):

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


# 讓器材進入維護狀態
# 呼叫端必須持有資料庫寫入交易
# 此函數不自行執行 Commit 或 Rollback
def enter_maintenance(
    unit: EquipmentUnit,
    now: datetime,
    *,
    restart_cycle: bool = False,
) -> bool:

    # 已退役的器材不能重新進入維護
    if unit.unit_status == "retired":

        raise MaintenanceServiceError(
            409,
            "equipment_unit_retired",
            "已退役器材不能重新進入維護狀態",
        )

    # 防止不合理的器材狀態
    if unit.unit_status not in (
        "available",
        "maintenance",
    ):

        raise MaintenanceServiceError(
            409,
            "invalid_equipment_unit_status",
            "器材目前的狀態不允許進入維護",
        )

    # 系統內部時間統一使用 UTC naive
    if now.tzinfo is not None:

        raise MaintenanceServiceError(
            422,
            "invalid_maintenance_time",
            "維護時間必須使用系統內部 UTC 時間格式",
        )

    current_cycle = unit.maintenance_cycle

    if current_cycle is None:

        current_cycle = 0

    if current_cycle < 0:

        raise MaintenanceServiceError(
            409,
            "invalid_maintenance_cycle",
            "器材維護週期資料不正確",
        )

    # 已處於有效維護週期，
    # 且不是重新開始維護時，不重複增加週期
    if (
        unit.unit_status == "maintenance"
        and current_cycle >= 1
        and unit.maintenance_started_at is not None
        and not restart_cycle
    ):

        return False

    # 防止超出 SQLite Integer 範圍
    if current_cycle >= 2**63 - 1:

        raise MaintenanceServiceError(
            409,
            "maintenance_cycle_overflow",
            "器材維護週期已達系統上限",
        )

    # 建立新的維護週期
    unit.maintenance_cycle = current_cycle + 1

    unit.maintenance_started_at = now

    unit.unit_status = "maintenance"

    return True

# 驗證恢復出租操作權限
def validate_release_permission(
    identity: AuthenticatedUser,
):

    if not identity.is_active:

        raise MaintenanceServiceError(
            403,
            "account_inactive",
            "此帳號尚未啟用",
        )

    if identity.role == UserRole.OWNER:
        return

    if (
        identity.role == UserRole.ADMIN
        and "update_equipment" in identity.permissions
    ):
        return

    raise MaintenanceServiceError(
        403,
        "permission_denied",
        "沒有恢復器材出租的權限",
    )


# 確認器材沒有尚未歸還的租借紀錄
def validate_no_checked_out_rental(
    db: Session,
    unit_id: int,
):

    rental_id = db.scalar(
        select(Rental.rental_id)
        .where(
            Rental.unit_id == unit_id,
            Rental.status == "checked_out",
        )
        .limit(1)
    )

    if rental_id is not None:

        raise MaintenanceServiceError(
            409,
            "equipment_unit_checked_out",
            "器材仍有尚未歸還的租借紀錄",
        )


# 驗證本次維護週期的最新檢查
def validate_release_inspection(
    db: Session,
    unit: EquipmentUnit,
    now: datetime,
):

    if (
        unit.maintenance_cycle is None
        or unit.maintenance_cycle < 1
        or unit.maintenance_started_at is None
    ):

        raise MaintenanceServiceError(
            409,
            "invalid_maintenance_cycle",
            "器材沒有有效的維護週期",
        )

    if unit.maintenance_started_at > now:

        raise MaintenanceServiceError(
            409,
            "invalid_maintenance_time",
            "維護開始時間不得晚於目前時間",
        )

    # 查詢器材最新的檢查紀錄
    inspection = db.scalar(
        select(Inspection)
        .where(
            Inspection.unit_id == unit.unit_id,
        )
        .order_by(
            Inspection.inspected_at.desc(),
            Inspection.inspection_id.desc(),
        )
        .limit(1)
    )

    if inspection is None:

        raise MaintenanceServiceError(
            409,
            "inspection_required",
            "器材尚未完成檢查",
        )

    # 防止使用舊維護週期的檢查紀錄
    if (
        inspection.maintenance_cycle
        != unit.maintenance_cycle
    ):

        raise MaintenanceServiceError(
            409,
            "inspection_cycle_mismatch",
            "最新檢查紀錄不屬於本次維護週期",
        )

    # 防止使用維護開始前的檢查
    if (
        inspection.inspected_at
        < unit.maintenance_started_at
    ):

        raise MaintenanceServiceError(
            409,
            "stale_inspection",
            "檢查紀錄早於本次維護開始時間",
        )

    # 防止異常的未來檢查時間
    if inspection.inspected_at > now:

        raise MaintenanceServiceError(
            409,
            "invalid_inspection_time",
            "檢查時間不得晚於目前時間",
        )

    # 最新檢查必須通過
    if inspection.inspection_result != "passed":

        raise MaintenanceServiceError(
            409,
            "inspection_not_passed",
            "最新檢查未通過，不能恢復出租",
        )

    # 再次驗證損壞程度
    if inspection.damage_level not in (0, 1):

        raise MaintenanceServiceError(
            409,
            "equipment_damage_not_acceptable",
            "器材損壞程度不符合出租條件",
        )

    return inspection


# 安全恢復器材出租
def release_equipment_unit(
    db: Session,
    identity: AuthenticatedUser,
    unit_id: int,
) -> EquipmentUnitRead:

    validate_release_permission(identity)

    try:

        # 所有檢查及狀態更新使用同一筆交易
        begin_write_transaction(db)

        now = availability_service.utc_now()

        unit = db.get(
            EquipmentUnit,
            unit_id,
        )

        if unit is None:

            raise MaintenanceServiceError(
                404,
                "equipment_unit_not_found",
                "找不到指定的實體器材",
            )

        if unit.unit_status == "retired":

            raise MaintenanceServiceError(
                409,
                "equipment_unit_retired",
                "已退役器材不能恢復出租",
            )

        # 只有維護中的器材才能恢復出租
        if unit.unit_status != "maintenance":

            raise MaintenanceServiceError(
                409,
                "equipment_unit_not_in_maintenance",
                "器材目前不在維護狀態",
            )

        # 確認器材已經實際歸還
        validate_no_checked_out_rental(
            db,
            unit_id,
        )

        # 驗證本次維護的最新檢查紀錄
        validate_release_inspection(
            db,
            unit,
            now,
        )

        # 恢復器材出租
        unit.unit_status = "available"

        # 清除目前維護開始時間
        unit.maintenance_started_at = None

        # 不修改 maintenance_cycle
        # 不刪除歷史檢查紀錄

        db.flush()

        result = EquipmentUnitRead.model_validate(
            unit,
        )

        db.commit()

        return result

    except IntegrityError as exc:

        db.rollback()

        raise MaintenanceServiceError(
            409,
            "equipment_release_conflict",
            "恢復出租時發生資料衝突",
        ) from exc

    except Exception:

        db.rollback()

        raise

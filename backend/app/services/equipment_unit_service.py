from secrets import token_hex

from sqlalchemy import select, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Booking, Equipment, EquipmentUnit, Rental
from app.schemas.equipment_unit import UnitStatus
from app.services import availability_service
from app.services.maintenance_service import (
    MaintenanceServiceError,
    enter_maintenance,
)
from app.services.payment_guard_service import (
    safely_expirable_booking_condition,
)
from app.services.transaction_service import (
    begin_write_transaction,
)
class EquipmentUnitServiceError(Exception):

    def __init__(self, status_code, error_code, message):
        super().__init__(message)

        self.status_code = status_code
        self.error_code = error_code
        self.message = message


def add_generated_units(db: Session, equipment_id: int, quantity: int) -> list[EquipmentUnit]:
    """Add units inside the caller's SQLite write transaction."""
    units = []
    tags = set()
    while len(units) < quantity:
        tag = f"EQ-{token_hex(3).upper()}"
        if tag in tags or db.scalar(select(EquipmentUnit.unit_id).where(EquipmentUnit.asset_tag == tag)):
            continue
        tags.add(tag)
        units.append(EquipmentUnit(equipment_id=equipment_id, asset_tag=tag))
    db.add_all(units)
    return units


def list_equipment_units(
    db: Session,
    equipment_id: int | None = None,
    unit_status: UnitStatus | None = None,
):

    query = select(EquipmentUnit)

    if equipment_id is not None:
        query = query.where(
            EquipmentUnit.equipment_id == equipment_id
        )

    if unit_status is not None:
        query = query.where(
            EquipmentUnit.unit_status == unit_status.value
        )

    query = query.order_by(EquipmentUnit.unit_id)

    return db.scalars(query).all()


def get_equipment_unit(
    db: Session,
    unit_id: int,
):

    unit = db.get(EquipmentUnit, unit_id)

    if unit is None:
        raise EquipmentUnitServiceError(
            404,
            "equipment_unit_not_found",
            "找不到指定的實體器材",
        )

    return unit


def delete_equipment_unit(db: Session, unit_id: int, asset_tag: str) -> None:
    begin_write_transaction(db)
    unit = get_equipment_unit(db, unit_id)
    if unit.asset_tag != asset_tag:
        raise EquipmentUnitServiceError(
            404, "equipment_unit_not_found", "找不到指定的實體器材"
        )
    db.delete(unit)
    try:
        db.flush()
        remaining_unit = db.scalar(
            select(EquipmentUnit.unit_id)
            .where(EquipmentUnit.equipment_id == unit.equipment_id)
            .limit(1)
        )
        if remaining_unit is None:
            equipment = db.get(Equipment, unit.equipment_id)
            equipment.is_listed = False
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise EquipmentUnitServiceError(
            409,
            "equipment_unit_has_history",
            "此器材已有租借、訂單或維修紀錄，無法刪除。",
        ) from exc


def create_equipment_unit(
    db: Session,
    equipment_id: int,
    asset_tag: str,
):

    asset_tag = asset_tag.strip()

    if not asset_tag or len(asset_tag) > 100:
        raise EquipmentUnitServiceError(
            422,
            "invalid_asset_tag",
            "器材編號必須為 1 至 100 個字元",
        )

    try:
        begin_write_transaction(db)

        equipment = db.get(Equipment, equipment_id)

        if equipment is None:
            raise EquipmentUnitServiceError(
                404,
                "equipment_not_found",
                "找不到對應的器材商品",
            )

        existing_unit = db.scalar(
            select(EquipmentUnit).where(
                EquipmentUnit.asset_tag == asset_tag
            )
        )

        if existing_unit is not None:
            raise EquipmentUnitServiceError(
                409,
                "duplicate_asset_tag",
                "此實體器材編號已存在",
            )

        unit = EquipmentUnit(
            equipment_id=equipment_id,
            asset_tag=asset_tag,
            unit_status=UnitStatus.AVAILABLE.value,
        )

        db.add(unit)
        db.flush()
        db.commit()

    except IntegrityError as exc:

        db.rollback()

        raise EquipmentUnitServiceError(
            409,
            "equipment_unit_conflict",
            "器材資料與既有資料發生衝突",
        ) from exc

    except Exception:
        db.rollback()
        raise

    db.refresh(unit)

    return unit



def has_unfinished_rentals(
    db: Session,
    unit_id: int,
) -> bool:

    now = availability_service.utc_now()

    rental_id = db.scalar(
        select(Rental.rental_id)
        .join(
            Booking,
            Rental.booking_id == Booking.booking_id,
        )
        .where(
            Rental.unit_id == unit_id,

            or_(
                Rental.status.in_([
                    "confirmed",
                    "checked_out",
                ]),

                (
                    (Rental.status == "pending")
                    & ~safely_expirable_booking_condition(now)
                ),
            ),
        )
        .limit(1)
    )

    return rental_id is not None


def update_equipment_unit_status(
    db: Session,
    unit_id: int,
    new_status: UnitStatus,
):

    new_status = UnitStatus(new_status)

    try:
        begin_write_transaction(db)

        unit = get_equipment_unit(db, unit_id)

        old_status = UnitStatus(unit.unit_status)

        # 相同狀態不需要重複修改
        if old_status == new_status:

            db.commit()

            return unit

        # 已退役的器材不能重新啟用
        if old_status == UnitStatus.RETIRED:
            raise EquipmentUnitServiceError(
                409,
                "equipment_unit_retired",
                "已退役器材不能修改為其他狀態",
            )

        # 恢復可用必須由後續的檢查流程處理
        if (
            old_status == UnitStatus.MAINTENANCE
            and new_status == UnitStatus.AVAILABLE
        ):
            raise EquipmentUnitServiceError(
                409,
                "inspection_required",
                "器材必須完成檢查才能恢復可用",
            )

        # 防止未完成的租借受到狀態修改影響
        if has_unfinished_rentals(db, unit_id):

            raise EquipmentUnitServiceError(
                409,
                "equipment_unit_has_active_rentals",
                "此器材仍有未完成的租借紀錄",
            )

        if new_status.value == "maintenance":

            try:

                enter_maintenance(
                    unit,
                    availability_service.utc_now(),
                )

            except MaintenanceServiceError as exc:

                raise EquipmentUnitServiceError(
                    exc.status_code,
                    exc.error_code,
                    exc.message,
                ) from exc

        else:

            unit.unit_status = new_status.value

            if new_status.value == "retired":

                unit.maintenance_started_at = None

        db.flush()
        db.commit()

    except Exception:
        db.rollback()
        raise

    db.refresh(unit)

    return unit

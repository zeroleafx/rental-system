
from datetime import datetime, timedelta, timezone

import pytest

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import Base, make_engine

from app.models import (
    Equipment,
    EquipmentUnit,
    Booking,
    Rental,
    RentalEvent,
    Payment,
    Inspection,
)

from app.schemas.booking import BookingCreate
from app.schemas.equipment_unit import UnitStatus
from app.schemas.inspection import InspectionCreate

from app.services import availability_service

from app.services.equipment_unit_service import (
    EquipmentUnitServiceError,
    update_equipment_unit_status,
)

from app.services.rental_service import (
    create_booking,
    checkout_booking,
    return_booking,
)

from app.services.payment_confirmation_service import (
    confirm_booking_payment,
)

from app.services.inspection_service import (
    create_inspection,
)

from app.services.maintenance_service import (
    MaintenanceServiceError,
    release_equipment_unit,
)

from accounts import account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

START = datetime(2030, 1, 10, 2, 0)

END = datetime(2030, 1, 12, 2, 0)


CUSTOMER = AuthenticatedUser(
    user_id=account_id(1),
    username="account1",
    role=UserRole.CUSTOMER,
    is_active=True,
)

OWNER = AuthenticatedUser(
    user_id=account_id(1, UserRole.OWNER),
    username="account1",
    role=UserRole.OWNER,
    is_active=True,
)


@pytest.fixture
def environment(tmp_path, monkeypatch):

    engine = make_engine(
        f"sqlite:///{tmp_path / 'integration.db'}"
    )

    Base.metadata.create_all(engine)
    seed_accounts(engine, "account{}")

    clock = {"now": NOW}

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: clock["now"],
    )

    with Session(engine) as db:

        equipment = Equipment(
            equipment_id=1,
            name="Camera A",
            category="Camera",
            daily_rate=600,
            description="Integration test camera",
            is_listed=True,
        )

        db.add(equipment)
        db.flush()

        db.add(
            EquipmentUnit(
                unit_id=1,
                equipment_id=1,
                asset_tag="CAM-001",
                unit_status="available",
            )
        )

        db.commit()

    yield engine, clock

    engine.dispose()


def get_unit_state(engine):

    with Session(engine) as db:

        unit = db.get(EquipmentUnit, 1)

        return (
            unit.unit_status,
            unit.maintenance_cycle,
            unit.maintenance_started_at,
        )


def change_status(engine, status):

    with Session(engine) as db:

        return update_equipment_unit_status(
            db,
            1,
            UnitStatus(status),
        )


def inspect_unit(engine, result="passed", damage=0):

    with Session(engine) as db:

        return create_inspection(
            db,
            OWNER,
            1,
            InspectionCreate(
                inspection_result=result,
                damage_level=damage,
            ),
        )


def release_unit(engine):

    with Session(engine) as db:

        return release_equipment_unit(
            db,
            OWNER,
            1,
        )


def prepare_checkout(
    environment,
    start=START,
    end=END,
    trade_no="INTEGRATION-TRADE-001",
):

    engine, clock = environment

    booking_data = BookingCreate(
        items=[
            {
                "equipment_id": 1,
                "quantity": 1,
                "start_at": start.replace(
                    tzinfo=timezone.utc
                ),
                "end_at": end.replace(
                    tzinfo=timezone.utc
                ),
            }
        ]
    )

    # 建立預約
    with Session(engine) as db:

        booking = create_booking(
            db,
            CUSTOMER,
            booking_data,
        )

    booking_id = booking.booking_id

    # 模擬已建立的付款紀錄
    with Session(engine) as db:

        payment = Payment(
            booking_id=booking_id,
            provider="ecpay",
            merchant_trade_no=trade_no,
            amount=booking.total_amount,
            status="pending",
            payment_type="credit",
        )

        db.add(payment)
        db.flush()

        payment_id = payment.payment_id

        db.commit()

    # 模擬可信任的金流確認結果
    with Session(engine) as db:

        confirmed = confirm_booking_payment(
            db,
            booking_id,
            payment_id,
            booking.total_amount,
            trade_no,
        )

        assert confirmed.status == "confirmed"

    # 將測試時間移至租借開始時間
    clock["now"] = start

    # 借出器材
    with Session(engine) as db:

        checked_out = checkout_booking(
            db,
            OWNER,
            booking_id,
        )

        assert checked_out.status == "confirmed"

        assert all(
            rental.status == "checked_out"
            for rental in checked_out.rentals
        )

    return booking_id


def return_unit(environment, booking_id, now=END):

    engine, clock = environment

    clock["now"] = now

    with Session(engine) as db:

        return return_booking(
            db,
            OWNER,
            booking_id,
        )


def count_return_events(engine):

    with Session(engine) as db:

        return db.scalar(
            select(func.count())
            .select_from(RentalEvent)
            .where(
                RentalEvent.event_type == "returned"
            )
        )


# 管理員手動進入維護
def test_manual_maintenance(environment):

    engine, clock = environment

    change_status(engine, "maintenance")

    assert get_unit_state(engine) == (
        "maintenance",
        1,
        clock["now"],
    )


# 重複手動維護不能增加週期
def test_repeated_manual_maintenance(environment):

    engine, clock = environment

    change_status(engine, "maintenance")

    original_state = get_unit_state(engine)

    clock["now"] += timedelta(hours=1)

    change_status(engine, "maintenance")

    assert get_unit_state(engine) == original_state


# 一般狀態修改不能繞過檢查
def test_direct_status_change_blocked(environment):

    engine, _ = environment

    change_status(engine, "maintenance")

    with pytest.raises(
        EquipmentUnitServiceError
    ) as error:

        change_status(engine, "available")

    assert error.value.status_code == 409

    assert error.value.error_code == (
        "inspection_required"
    )

    assert get_unit_state(engine)[0] == "maintenance"


# 即使已有通過檢查，
# 仍必須使用專用恢復出租函數
def test_passed_inspection_cannot_bypass_release(
    environment,
):

    engine, _ = environment

    change_status(engine, "maintenance")

    inspect_unit(engine)

    with pytest.raises(
        EquipmentUnitServiceError
    ) as error:

        change_status(engine, "available")

    assert error.value.error_code == (
        "inspection_required"
    )

    result = release_unit(engine)

    assert result.unit_status == "available"


# 管理員再次送入維護
def test_manual_second_cycle(environment):

    engine, clock = environment

    change_status(engine, "maintenance")

    inspect_unit(engine)

    release_unit(engine)

    clock["now"] += timedelta(hours=1)

    change_status(engine, "maintenance")

    assert get_unit_state(engine) == (
        "maintenance",
        2,
        clock["now"],
    )

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert error.value.error_code == (
        "inspection_cycle_mismatch"
    )


# 實際歸還建立維護週期
def test_return_creates_maintenance_cycle(
    environment,
):

    engine, _ = environment

    booking_id = prepare_checkout(environment)

    result = return_unit(
        environment,
        booking_id,
    )

    assert result.status == "completed"

    assert all(
        rental.status == "returned"
        for rental in result.rentals
    )

    assert get_unit_state(engine) == (
        "maintenance",
        1,
        END,
    )

    assert count_return_events(engine) == 1


# 重複歸還不得建立新週期
def test_repeated_return_preserves_cycle(
    environment,
):

    engine, _ = environment

    booking_id = prepare_checkout(environment)

    return_unit(environment, booking_id)

    original_state = get_unit_state(engine)

    result = return_unit(
        environment,
        booking_id,
        now=END + timedelta(hours=1),
    )

    assert result.status == "completed"

    assert get_unit_state(engine) == original_state

    assert count_return_events(engine) == 1


# 歸還前已處於維護狀態的異常資料，
# 實際歸還必須開始新週期
def test_return_restarts_existing_maintenance(
    environment,
):

    engine, _ = environment

    booking_id = prepare_checkout(environment)

    # 模擬外部異常造成的維護狀態
    with Session(engine) as db:

        unit = db.get(EquipmentUnit, 1)

        unit.unit_status = "maintenance"
        unit.maintenance_cycle = 3
        unit.maintenance_started_at = START

        db.commit()

    return_unit(environment, booking_id)

    assert get_unit_state(engine) == (
        "maintenance",
        4,
        END,
    )


# 歸還時保留退役狀態
def test_return_preserves_retired_unit(
    environment,
):

    engine, _ = environment

    booking_id = prepare_checkout(environment)

    with Session(engine) as db:

        unit = db.get(EquipmentUnit, 1)

        unit.unit_status = "retired"
        unit.maintenance_cycle = 3
        unit.maintenance_started_at = None

        db.commit()

    return_unit(environment, booking_id)

    assert get_unit_state(engine) == (
        "retired",
        3,
        None,
    )


# 歸還後尚未檢查，不得恢復出租
def test_return_requires_new_inspection(
    environment,
):

    engine, _ = environment

    booking_id = prepare_checkout(environment)

    return_unit(environment, booking_id)

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert error.value.error_code == (
        "inspection_required"
    )


# 歸還後檢查失敗
def test_failed_inspection_after_return(
    environment,
):

    engine, _ = environment

    booking_id = prepare_checkout(environment)

    return_unit(environment, booking_id)

    inspection = inspect_unit(
        engine,
        result="failed",
        damage=3,
    )

    assert inspection.maintenance_cycle == 1

    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert error.value.error_code == (
        "inspection_not_passed"
    )


# 歸還、檢查、恢復出租
def test_return_inspect_release(environment):

    engine, _ = environment

    booking_id = prepare_checkout(environment)

    return_unit(environment, booking_id)

    inspection = inspect_unit(engine)

    assert inspection.maintenance_cycle == 1

    result = release_unit(engine)

    assert result.unit_status == "available"

    assert get_unit_state(engine) == (
        "available",
        1,
        None,
    )

    # 恢復出租不能修改原本的租借紀錄
    with Session(engine) as db:

        booking = db.get(Booking, booking_id)

        assert booking.status == "completed"

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        assert all(
            rental.status == "returned"
            for rental in rentals
        )

        payment = db.scalar(
            select(Payment).where(
                Payment.booking_id == booking_id
            )
        )

        assert payment.status == "paid"


# 已恢復出租後重複歸還，
# 不能再次將器材改成 maintenance
def test_old_return_does_not_restart_maintenance(
    environment,
):

    engine, _ = environment

    booking_id = prepare_checkout(environment)

    return_unit(environment, booking_id)

    inspect_unit(engine)

    release_unit(engine)

    return_unit(
        environment,
        booking_id,
        now=END + timedelta(hours=1),
    )

    assert get_unit_state(engine) == (
        "available",
        1,
        None,
    )

    assert count_return_events(engine) == 1


# 完整兩次租借生命週期
def test_two_complete_rental_cycles(environment):

    engine, clock = environment

    first_booking_id = prepare_checkout(
        environment,
        trade_no="INTEGRATION-TRADE-001",
    )

    return_unit(
        environment,
        first_booking_id,
    )

    first_inspection = inspect_unit(engine)

    assert first_inspection.maintenance_cycle == 1

    release_unit(engine)

    second_start = END + timedelta(days=1)

    second_end = second_start + timedelta(days=2)

    clock["now"] = END + timedelta(hours=1)

    second_booking_id = prepare_checkout(
        environment,
        start=second_start,
        end=second_end,
        trade_no="INTEGRATION-TRADE-002",
    )

    assert second_booking_id != first_booking_id

    return_unit(
        environment,
        second_booking_id,
        now=second_end,
    )

    assert get_unit_state(engine) == (
        "maintenance",
        2,
        second_end,
    )

    # 第一次檢查不能用於第二次歸還
    with pytest.raises(
        MaintenanceServiceError
    ) as error:

        release_unit(engine)

    assert error.value.error_code == (
        "inspection_cycle_mismatch"
    )

    second_inspection = inspect_unit(engine)

    assert second_inspection.maintenance_cycle == 2

    release_unit(engine)

    assert get_unit_state(engine) == (
        "available",
        2,
        None,
    )

    assert count_return_events(engine) == 2

    with Session(engine) as db:

        inspections = db.scalars(
            select(Inspection).order_by(
                Inspection.inspection_id
            )
        ).all()

        assert len(inspections) == 2

        assert [
            item.maintenance_cycle
            for item in inspections
        ] == [1, 2]


from datetime import datetime, timedelta

import pytest

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import Base, make_engine
from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Rental,
    Role,
    User,
)

from app.schemas.equipment_unit import UnitStatus

from app.services.equipment_unit_service import (
    EquipmentUnitServiceError,
    create_equipment_unit,
    get_equipment_unit,
    list_equipment_units,
    update_equipment_unit_status,
)


@pytest.fixture
def db(tmp_path):

    url = f"sqlite:///{tmp_path / 'equipment_units.db'}"

    engine = make_engine(url)

    Base.metadata.create_all(engine)

    with Session(engine) as session:

        session.add_all([
            Equipment(
                equipment_id=1,
                name="Camera A",
                category="Camera",
                daily_rate=600,
                description="Test camera",
                is_listed=True,
            ),
            Equipment(
                equipment_id=2,
                name="Camera B",
                category="Camera",
                daily_rate=800,
                description="Test camera",
                is_listed=True,
            ),
        ])

        session.commit()

        yield session

    engine.dispose()


def make_unit(db, asset_tag="CAM-001", equipment_id=1):

    unit = create_equipment_unit(
        db,
        equipment_id,
        asset_tag,
    )

    unit_id = unit.unit_id

    # 結束 refresh 所開啟的讀取交易
    db.commit()

    return unit_id


def make_rental(db, unit_id, status="confirmed"):

    role = Role(name="Customer")

    db.add(role)
    db.flush()

    user = User(
        username="rental_test_user",
        role_id=role.id,
        password_hash=None,
        is_active=True,
    )

    db.add(user)
    db.flush()

    booking = Booking(
        booking_number="TEST-BOOKING-001",
        user_id=user.id,
        total_amount=600,
        status="confirmed",
    )

    db.add(booking)
    db.flush()

    start_at = datetime(2030, 1, 1, 10, 0)

    rental = Rental(
        booking_id=booking.booking_id,
        unit_id=unit_id,
        daily_rate_at_booking=600,
        start_at=start_at,
        end_at=start_at + timedelta(days=1),
        rental_days=1,
        rental_amount=600,
        status=status,
    )

    db.add(rental)
    db.commit()


def test_create_equipment_unit(db):

    unit = create_equipment_unit(
        db,
        1,
        "CAM-001",
    )

    assert unit.unit_id is not None
    assert unit.equipment_id == 1
    assert unit.asset_tag == "CAM-001"
    assert unit.unit_status == "available"


def test_asset_tag_whitespace_removed(db):

    unit = create_equipment_unit(
        db,
        1,
        "  CAM-001  ",
    )

    assert unit.asset_tag == "CAM-001"


def test_duplicate_asset_tag_rejected(db):

    make_unit(db)

    with pytest.raises(EquipmentUnitServiceError) as exc:

        create_equipment_unit(
            db,
            2,
            "CAM-001",
        )

    assert exc.value.status_code == 409
    assert exc.value.error_code == "duplicate_asset_tag"


def test_missing_equipment_rejected(db):

    with pytest.raises(EquipmentUnitServiceError) as exc:

        create_equipment_unit(
            db,
            999,
            "CAM-001",
        )

    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    "asset_tag",
    ["", "   ", "A" * 101],
)
def test_invalid_asset_tag_rejected(db, asset_tag):

    with pytest.raises(EquipmentUnitServiceError) as exc:

        create_equipment_unit(
            db,
            1,
            asset_tag,
        )

    assert exc.value.status_code == 422


def test_list_equipment_units(db):

    make_unit(db, "CAM-001")
    make_unit(db, "CAM-002")

    units = list_equipment_units(db)

    assert len(units) == 2


def test_filter_by_equipment_id(db):

    make_unit(db, "CAM-001", 1)
    make_unit(db, "CAM-002", 2)

    units = list_equipment_units(
        db,
        equipment_id=1,
    )

    assert len(units) == 1
    assert units[0].asset_tag == "CAM-001"


def test_filter_by_unit_status(db):

    unit_id = make_unit(db, "CAM-001")

    make_unit(db, "CAM-002")

    update_equipment_unit_status(
        db,
        unit_id,
        UnitStatus.MAINTENANCE,
    )

    units = list_equipment_units(
        db,
        unit_status=UnitStatus.MAINTENANCE,
    )

    assert len(units) == 1
    assert units[0].asset_tag == "CAM-001"


def test_get_equipment_unit(db):

    unit_id = make_unit(db)

    unit = get_equipment_unit(
        db,
        unit_id,
    )

    assert unit.asset_tag == "CAM-001"


def test_missing_unit_rejected(db):

    with pytest.raises(EquipmentUnitServiceError) as exc:

        get_equipment_unit(db, 999)

    assert exc.value.status_code == 404


def test_available_to_maintenance(db):

    unit_id = make_unit(db)

    unit = update_equipment_unit_status(
        db,
        unit_id,
        UnitStatus.MAINTENANCE,
    )

    assert unit.unit_status == "maintenance"


def test_available_to_retired(db):

    unit_id = make_unit(db)

    unit = update_equipment_unit_status(
        db,
        unit_id,
        UnitStatus.RETIRED,
    )

    assert unit.unit_status == "retired"


def test_maintenance_to_retired(db):

    unit_id = make_unit(db)

    update_equipment_unit_status(
        db,
        unit_id,
        UnitStatus.MAINTENANCE,
    )

    db.commit()

    unit = update_equipment_unit_status(
        db,
        unit_id,
        UnitStatus.RETIRED,
    )

    assert unit.unit_status == "retired"


def test_maintenance_requires_inspection(db):

    unit_id = make_unit(db)

    update_equipment_unit_status(
        db,
        unit_id,
        UnitStatus.MAINTENANCE,
    )

    db.commit()

    with pytest.raises(EquipmentUnitServiceError) as exc:

        update_equipment_unit_status(
            db,
            unit_id,
            UnitStatus.AVAILABLE,
        )

    assert exc.value.error_code == "inspection_required"

    assert db.get(
        EquipmentUnit,
        unit_id,
    ).unit_status == "maintenance"


@pytest.mark.parametrize(
    "new_status",
    [
        UnitStatus.AVAILABLE,
        UnitStatus.MAINTENANCE,
    ],
)
def test_retired_unit_cannot_reactivate(db, new_status):

    unit_id = make_unit(db)

    update_equipment_unit_status(
        db,
        unit_id,
        UnitStatus.RETIRED,
    )

    db.commit()

    with pytest.raises(EquipmentUnitServiceError) as exc:

        update_equipment_unit_status(
            db,
            unit_id,
            new_status,
        )

    assert exc.value.error_code == "equipment_unit_retired"


def test_same_status_allowed(db):

    unit_id = make_unit(db)

    unit = update_equipment_unit_status(
        db,
        unit_id,
        UnitStatus.AVAILABLE,
    )

    assert unit.unit_status == "available"


@pytest.mark.parametrize(
    "rental_status",
    ["pending", "confirmed", "checked_out"],
)
@pytest.mark.parametrize(
    "new_status",
    [
        UnitStatus.MAINTENANCE,
        UnitStatus.RETIRED,
    ],
)
def test_unfinished_rental_blocks_status_change(
    db,
    rental_status,
    new_status,
):

    unit_id = make_unit(db)

    make_rental(
        db,
        unit_id,
        rental_status,
    )

    with pytest.raises(EquipmentUnitServiceError) as exc:

        update_equipment_unit_status(
            db,
            unit_id,
            new_status,
        )

    assert exc.value.error_code == (
        "equipment_unit_has_active_rentals"
    )

    assert db.get(
        EquipmentUnit,
        unit_id,
    ).unit_status == "available"


@pytest.mark.parametrize(
    "rental_status",
    ["returned", "canceled"],
)
def test_finished_rental_allows_status_change(
    db,
    rental_status,
):

    unit_id = make_unit(db)

    make_rental(
        db,
        unit_id,
        rental_status,
    )

    unit = update_equipment_unit_status(
        db,
        unit_id,
        UnitStatus.RETIRED,
    )

    assert unit.unit_status == "retired"


def test_failed_create_preserves_existing_data(db):

    make_unit(db)

    with pytest.raises(EquipmentUnitServiceError):

        create_equipment_unit(
            db,
            1,
            "CAM-001",
        )

    units = db.scalars(
        select(EquipmentUnit)
    ).all()

    assert len(units) == 1
    assert units[0].asset_tag == "CAM-001"

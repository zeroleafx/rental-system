# ruff: noqa: F811
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

import pytest

from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole

from app.models import (
    Booking,
    EquipmentUnit,
    Payment,
    Rental,
    RentalEvent,
    User,
)

from app.services import (
    availability_service,
    rental_service,
)

from app.services.rental_service import (
    BookingServiceError,
    return_booking,
)

from test_checkout_service import (
    engine,  # noqa: F401
    prepared,  # noqa: F401
    make_identity,
    checkout,
    snapshot,
    update_record,
    get_rental_ids,
    get_unit_ids,
    START_UTC,
    END_UTC,
)


# 建立具有歸還權限的管理員

def make_return_admin():

    return make_identity(
        number=400,
        role=UserRole.ADMIN,
        permissions=["return_rentals"],
    )


def make_return_owner():

    return make_identity(
        number=500,
        role=UserRole.OWNER,
    )


# 建立已完成付款及借出的訂單

@pytest.fixture
def checked_out_booking(
    engine,
    prepared,
    monkeypatch,
):

    booking_id, payment_id = prepared

    checkout(
        engine,
        booking_id,
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: END_UTC,
    )

    return booking_id, payment_id


# 執行器材歸還

def execute_return(
    engine,
    booking_id,
    identity=None,
):

    if identity is None:

        identity = make_return_admin()

    with Session(engine) as db:

        return return_booking(
            db,
            identity,
            booking_id,
        )


# 驗證錯誤代碼

def assert_return_error(
    engine,
    booking_id,
    expected_code,
    identity=None,
):

    with pytest.raises(BookingServiceError) as error:

        execute_return(
            engine,
            booking_id,
            identity,
        )

    assert error.value.error_code == expected_code

    return error.value


# 計算歸還事件數量

def count_return_events(engine):

    with Session(engine) as db:

        return db.scalar(
            select(func.count(RentalEvent.event_id))
            .where(
                RentalEvent.event_type == "returned"
            )
        )


# 第一組：正常歸還

def test_normal_return(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    result = execute_return(
        engine,
        booking_id,
    )

    assert result.status == "completed"

    assert len(result.rentals) == 2

    assert all(
        rental.status == "returned"
        for rental in result.rentals
    )


def test_booking_status_completed(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    execute_return(engine, booking_id)

    with Session(engine) as db:

        booking = db.get(
            Booking,
            booking_id,
        )

        assert booking.status == "completed"


def test_all_units_enter_maintenance(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    unit_ids = get_unit_ids(
        engine,
        booking_id,
    )

    execute_return(engine, booking_id)

    with Session(engine) as db:

        for unit_id in unit_ids:

            unit = db.get(
                EquipmentUnit,
                unit_id,
            )

            assert unit.unit_status == "maintenance"


def test_return_preserves_payment(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    before = snapshot(engine)["payments"]

    execute_return(engine, booking_id)

    assert snapshot(engine)["payments"] == before


def test_return_preserves_total_amount(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    with Session(engine) as db:

        original_amount = db.get(
            Booking,
            booking_id,
        ).total_amount

    result = execute_return(
        engine,
        booking_id,
    )

    assert result.total_amount == original_amount


def test_return_preserves_unit_assignment(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    before = get_unit_ids(
        engine,
        booking_id,
    )

    execute_return(engine, booking_id)

    assert get_unit_ids(
        engine,
        booking_id,
    ) == before


def test_unrelated_units_unchanged(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    rented_unit_ids = get_unit_ids(
        engine,
        booking_id,
    )

    execute_return(engine, booking_id)

    with Session(engine) as db:

        units = db.scalars(
            select(EquipmentUnit)
            .where(
                EquipmentUnit.unit_id.not_in(
                    rented_unit_ids
                )
            )
        ).all()

        assert len(units) == 2

        assert all(
            unit.unit_status == "available"
            for unit in units
        )


# 第二組：操作權限

def test_owner_can_return(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    result = execute_return(
        engine,
        booking_id,
        make_return_owner(),
    )

    assert result.status == "completed"


@pytest.mark.parametrize(
    "role,permissions",
    [
        (UserRole.CUSTOMER, []),
        (UserRole.CUSTOMER, ["return_rentals"]),
        (UserRole.ADMIN, []),
        (UserRole.ADMIN, ["view_rentals"]),
        (UserRole.ADMIN, ["checkout_rentals"]),
    ],
)
def test_return_permission_denied(
    engine,
    checked_out_booking,
    role,
    permissions,
):

    booking_id, _ = checked_out_booking

    identity = make_identity(
        number=600,
        role=role,
        permissions=permissions,
    )

    before = snapshot(engine)

    error = assert_return_error(
        engine,
        booking_id,
        "permission_denied",
        identity,
    )

    assert error.status_code == 403

    assert snapshot(engine) == before


@pytest.mark.parametrize(
    "role",
    [
        UserRole.CUSTOMER,
        UserRole.ADMIN,
        UserRole.OWNER,
    ],
)
def test_inactive_account_cannot_return(
    engine,
    checked_out_booking,
    role,
):

    booking_id, _ = checked_out_booking

    identity = make_identity(
        number=600,
        role=role,
        permissions=["return_rentals"],
        is_active=False,
    )

    before = snapshot(engine)

    error = assert_return_error(
        engine,
        booking_id,
        "account_inactive",
        identity,
    )

    assert error.status_code == 403

    assert snapshot(engine) == before


def test_return_operator_identity_conflict(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    identity = AuthenticatedUser(
        external_user_id="different-external-id",
        username="user-1",
        role=UserRole.ADMIN,
        is_active=True,
        permissions=frozenset(["return_rentals"]),
    )

    before = snapshot(engine)

    assert_return_error(
        engine,
        booking_id,
        "user_identity_conflict",
        identity,
    )

    assert snapshot(engine) == before


# 第三組：訂單狀態

def test_booking_not_found(
    engine,
    checked_out_booking,
):

    error = assert_return_error(
        engine,
        99999,
        "booking_not_found",
    )

    assert error.status_code == 404


@pytest.mark.parametrize(
    "status",
    [
        "pending_payment",
        "payment_verifying",
        "cancel_requested",
        "cancel_rejected",
        "refunding",
        "canceled",
        "expired",
        "completed",
    ],
)
def test_invalid_booking_status(
    engine,
    checked_out_booking,
    status,
):

    booking_id, _ = checked_out_booking

    update_record(
        engine,
        Booking,
        booking_id,
        status=status,
    )

    before = snapshot(engine)

    assert_return_error(
        engine,
        booking_id,
        "booking_not_returnable",
    )

    assert snapshot(engine) == before


def test_confirmed_but_not_checked_out(
    engine,
    prepared,
):

    booking_id, _ = prepared

    before = snapshot(engine)

    assert_return_error(
        engine,
        booking_id,
        "invalid_rental_status",
    )

    assert snapshot(engine) == before


def test_booking_has_no_rentals(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    with Session(engine) as db:

        rentals = db.scalars(
            select(Rental).where(
                Rental.booking_id == booking_id
            )
        ).all()

        for rental in rentals:

            events = db.scalars(
                select(RentalEvent).where(
                    RentalEvent.rental_id
                    == rental.rental_id
                )
            ).all()

            for item in events:

                db.delete(item)

        db.flush()

        for rental in rentals:

            db.delete(rental)

        db.commit()

    assert_return_error(
        engine,
        booking_id,
        "booking_has_no_rentals",
    )


# 第四組：租借項目狀態

@pytest.mark.parametrize(
    "status",
    [
        "pending",
        "confirmed",
        "returned",
        "canceled",
    ],
)
def test_mixed_rental_status(
    engine,
    checked_out_booking,
    status,
):

    booking_id, _ = checked_out_booking

    rental_ids = get_rental_ids(
        engine,
        booking_id,
    )

    update_record(
        engine,
        Rental,
        rental_ids[1],
        status=status,
    )

    before = snapshot(engine)

    assert_return_error(
        engine,
        booking_id,
        "invalid_rental_status",
    )

    assert snapshot(engine) == before


def test_duplicate_reserved_unit(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    rental_ids = get_rental_ids(
        engine,
        booking_id,
    )

    unit_ids = get_unit_ids(
        engine,
        booking_id,
    )

    update_record(
        engine,
        Rental,
        rental_ids[1],
        unit_id=unit_ids[0],
    )

    before = snapshot(engine)

    assert_return_error(
        engine,
        booking_id,
        "duplicate_reserved_unit",
    )

    assert snapshot(engine) == before


# 第五組：歸還時間

@pytest.mark.parametrize(
    "current_time",
    [
        START_UTC,
        START_UTC + timedelta(seconds=1),
        START_UTC + timedelta(hours=1),
        START_UTC + timedelta(days=1),
        END_UTC - timedelta(seconds=1),
        END_UTC,
    ],
)
def test_on_time_return(
    engine,
    checked_out_booking,
    monkeypatch,
    current_time,
):

    booking_id, _ = checked_out_booking

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: current_time,
    )

    result = execute_return(
        engine,
        booking_id,
    )

    assert result.status == "completed"

    with Session(engine) as db:

        events = db.scalars(
            select(RentalEvent).where(
                RentalEvent.event_type == "returned"
            )
        ).all()

        assert len(events) == 2

        for item in events:

            assert item.occurred_at == current_time

            assert "期限內歸還" in item.notes

            assert "逾期歸還" not in item.notes


@pytest.mark.parametrize(
    "seconds",
    [
        1,
        60,
        3600,
        86400,
        86400 * 30,
    ],
)
def test_overdue_return(
    engine,
    checked_out_booking,
    monkeypatch,
    seconds,
):

    booking_id, _ = checked_out_booking

    current_time = (
        END_UTC + timedelta(seconds=seconds)
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: current_time,
    )

    result = execute_return(
        engine,
        booking_id,
    )

    assert result.status == "completed"

    with Session(engine) as db:

        events = db.scalars(
            select(RentalEvent).where(
                RentalEvent.event_type == "returned"
            )
        ).all()

        assert len(events) == 2

        for item in events:

            assert "逾期歸還" in item.notes

            assert item.occurred_at == current_time


def test_different_rental_end_times(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    rental_ids = get_rental_ids(
        engine,
        booking_id,
    )

    update_record(
        engine,
        Rental,
        rental_ids[0],
        end_at=END_UTC - timedelta(hours=1),
    )

    execute_return(engine, booking_id)

    with Session(engine) as db:

        events = db.scalars(
            select(RentalEvent)
            .where(
                RentalEvent.event_type == "returned"
            )
            .order_by(RentalEvent.rental_id)
        ).all()

        assert "逾期歸還" in events[0].notes

        assert "期限內歸還" in events[1].notes


# 第六組：付款狀態獨立性

@pytest.mark.parametrize(
    "status",
    [
        "pending",
        "failed",
        "expired",
        "refunding",
        "refunded",
        "refund_failed",
    ],
)
def test_payment_status_does_not_block_return(
    engine,
    checked_out_booking,
    status,
):

    booking_id, payment_id = checked_out_booking

    update_record(
        engine,
        Payment,
        payment_id,
        status=status,
    )

    before = snapshot(engine)["payments"]

    result = execute_return(
        engine,
        booking_id,
    )

    assert result.status == "completed"

    assert snapshot(engine)["payments"] == before


def test_missing_payment_does_not_block_return(
    engine,
    checked_out_booking,
):

    booking_id, payment_id = checked_out_booking

    with Session(engine) as db:

        payment = db.get(
            Payment,
            payment_id,
        )

        db.delete(payment)

        db.commit()

    result = execute_return(
        engine,
        booking_id,
    )

    assert result.status == "completed"


# 第七組：器材狀態

@pytest.mark.parametrize(
    "old_status,expected_status",
    [
        ("available", "maintenance"),
        ("maintenance", "maintenance"),
        ("retired", "retired"),
    ],
)
def test_return_unit_status(
    engine,
    checked_out_booking,
    old_status,
    expected_status,
):

    booking_id, _ = checked_out_booking

    unit_ids = get_unit_ids(
        engine,
        booking_id,
    )

    update_record(
        engine,
        EquipmentUnit,
        unit_ids[0],
        unit_status=old_status,
    )

    execute_return(engine, booking_id)

    with Session(engine) as db:

        unit = db.get(
            EquipmentUnit,
            unit_ids[0],
        )

        assert unit.unit_status == expected_status


def test_retired_unit_event_notes(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    unit_ids = get_unit_ids(
        engine,
        booking_id,
    )

    rental_ids = get_rental_ids(
        engine,
        booking_id,
    )

    update_record(
        engine,
        EquipmentUnit,
        unit_ids[0],
        unit_status="retired",
    )

    execute_return(engine, booking_id)

    with Session(engine) as db:

        item = db.scalar(
            select(RentalEvent).where(
                RentalEvent.rental_id == rental_ids[0],
                RentalEvent.event_type == "returned",
            )
        )

        assert "保留退役狀態" in item.notes


def test_returned_units_not_available_before_inspection(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    execute_return(engine, booking_id)

    with Session(engine) as db:

        result = availability_service.check_availability(
            db,
            equipment_id=1,
            start_at=datetime.fromisoformat(
                "2030-01-13T10:00:00+08:00"
            ),
            end_at=datetime.fromisoformat(
                "2030-01-14T10:00:00+08:00"
            ),
            quantity=3,
        )

        assert result["total_units"] == 4

        assert result["available_quantity"] == 2

        assert result["can_rent"] is False


# 第八組：操作歷程

def test_return_events_created(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    execute_return(engine, booking_id)

    with Session(engine) as db:

        events = db.scalars(
            select(RentalEvent).where(
                RentalEvent.event_type == "returned"
            )
        ).all()

        assert len(events) == 2

        assert {
            item.rental_id
            for item in events
        } == set(
            get_rental_ids(engine, booking_id)
        )


def test_return_operator_recorded(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    execute_return(engine, booking_id)

    with Session(engine) as db:

        operator = db.scalar(
            select(User).where(
                User.external_user_id
                == "external-user-400"
            )
        )

        assert operator is not None

        events = db.scalars(
            select(RentalEvent).where(
                RentalEvent.event_type == "returned"
            )
        ).all()

        for item in events:

            assert (
                f"操作人員 ID：{operator.id}"
                in item.notes
            )

            assert "等待器材檢查" in item.notes


def test_complete_rental_event_sequence(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    execute_return(engine, booking_id)

    rental_ids = get_rental_ids(
        engine,
        booking_id,
    )

    with Session(engine) as db:

        for rental_id in rental_ids:

            events = db.scalars(
                select(RentalEvent)
                .where(
                    RentalEvent.rental_id == rental_id
                )
                .order_by(RentalEvent.event_id)
            ).all()

            assert [
                item.event_type
                for item in events
            ] == [
                "confirmed",
                "checked_out",
                "returned",
            ]


# 第九組：重複歸還

def test_repeated_return_is_idempotent(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    execute_return(engine, booking_id)

    before = snapshot(engine)

    for _ in range(3):

        result = execute_return(
            engine,
            booking_id,
        )

        assert result.status == "completed"

    assert count_return_events(engine) == 2

    assert snapshot(engine) == before


def test_repeated_return_preserves_original_time(
    engine,
    checked_out_booking,
    monkeypatch,
):

    booking_id, _ = checked_out_booking

    execute_return(engine, booking_id)

    before = snapshot(engine)

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: END_UTC + timedelta(days=10),
    )

    execute_return(engine, booking_id)

    assert snapshot(engine) == before


def test_repeated_return_does_not_reset_inspected_unit(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    execute_return(engine, booking_id)

    unit_ids = get_unit_ids(
        engine,
        booking_id,
    )

    # 模擬後續檢查完成後恢復可用

    update_record(
        engine,
        EquipmentUnit,
        unit_ids[0],
        unit_status="available",
    )

    before = snapshot(engine)

    execute_return(engine, booking_id)

    assert snapshot(engine) == before


def test_unauthorized_repeated_return(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    execute_return(engine, booking_id)

    before = snapshot(engine)

    assert_return_error(
        engine,
        booking_id,
        "permission_denied",
        make_identity(number=600),
    )

    assert snapshot(engine) == before


# 第十組：交易原子性

def fail_return_event(
    mapper,
    connection,
    target,
):

    if target.event_type == "returned":

        raise IntegrityError(
            "Simulated return event failure",
            {},
            RuntimeError("Simulated database error"),
        )


def test_return_event_failure_rolls_back(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    before = snapshot(engine)

    event.listen(
        RentalEvent,
        "before_insert",
        fail_return_event,
    )

    try:

        assert_return_error(
            engine,
            booking_id,
            "booking_return_conflict",
        )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_return_event,
        )

    assert snapshot(engine) == before

    assert count_return_events(engine) == 0


def test_return_response_failure_rolls_back(
    engine,
    checked_out_booking,
    monkeypatch,
):

    booking_id, _ = checked_out_booking

    before = snapshot(engine)

    def fail_response(*args, **kwargs):

        raise RuntimeError(
            "Simulated response failure"
        )

    monkeypatch.setattr(
        rental_service,
        "build_booking_detail",
        fail_response,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated response failure",
    ):

        execute_return(engine, booking_id)

    assert snapshot(engine) == before


def test_return_commit_failure_rolls_back(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    before = snapshot(engine)

    def fail_commit(session):

        raise RuntimeError(
            "Simulated commit failure"
        )

    with Session(engine) as db:

        event.listen(
            db,
            "before_commit",
            fail_commit,
        )

        try:

            with pytest.raises(
                RuntimeError,
                match="Simulated commit failure",
            ):

                return_booking(
                    db,
                    make_return_admin(),
                    booking_id,
                )

        finally:

            event.remove(
                db,
                "before_commit",
                fail_commit,
            )

        assert not db.in_transaction()

    assert snapshot(engine) == before


def test_return_can_retry_after_failure(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    event.listen(
        RentalEvent,
        "before_insert",
        fail_return_event,
    )

    try:

        assert_return_error(
            engine,
            booking_id,
            "booking_return_conflict",
        )

    finally:

        event.remove(
            RentalEvent,
            "before_insert",
            fail_return_event,
        )

    result = execute_return(
        engine,
        booking_id,
    )

    assert result.status == "completed"

    assert count_return_events(engine) == 2


# 第十一組：並行歸還

def test_concurrent_duplicate_return(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    barrier = Barrier(2)

    def worker():

        barrier.wait(timeout=10)

        result = execute_return(
            engine,
            booking_id,
        )

        return result.status

    with ThreadPoolExecutor(max_workers=2) as pool:

        first = pool.submit(worker)

        second = pool.submit(worker)

        results = [
            first.result(timeout=20),
            second.result(timeout=20),
        ]

    assert results == [
        "completed",
        "completed",
    ]

    assert count_return_events(engine) == 2


def test_concurrent_return_by_different_operators(
    engine,
    checked_out_booking,
):

    booking_id, _ = checked_out_booking

    barrier = Barrier(2)

    def worker(identity):

        barrier.wait(timeout=10)

        result = execute_return(
            engine,
            booking_id,
            identity,
        )

        return result.status

    with ThreadPoolExecutor(max_workers=2) as pool:

        first = pool.submit(
            worker,
            make_return_admin(),
        )

        second = pool.submit(
            worker,
            make_return_owner(),
        )

        results = [
            first.result(timeout=20),
            second.result(timeout=20),
        ]

    assert results == [
        "completed",
        "completed",
    ]

    assert count_return_events(engine) == 2

    with Session(engine) as db:

        events = db.scalars(
            select(RentalEvent).where(
                RentalEvent.event_type == "returned"
            )
        ).all()

        assert len(events) == 2

        assert events[0].notes == events[1].notes

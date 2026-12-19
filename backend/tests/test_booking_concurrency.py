
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier, Event

import pytest

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.database import Base, make_engine

from app.auth.schemas import (
    AuthenticatedUser,
    UserRole,
)

from app.models import (
    Booking,
    Equipment,
    EquipmentUnit,
    Rental,
    RentalEvent,
    User,
)

from app.schemas.booking import BookingCreate

from app.services import availability_service

from app.services.rental_service import (
    BookingServiceError,
    create_booking,
)

from accounts import SEEDED_ACCOUNTS, account_id, seed_accounts


NOW = datetime(2030, 1, 1, 0, 0)

START = "2030-01-10T10:00:00+08:00"

END = "2030-01-12T10:00:00+08:00"


@pytest.fixture
def engine(tmp_path, monkeypatch):

    test_engine = make_engine(
        f"sqlite:///{tmp_path / 'concurrency_test.db'}"
    )

    Base.metadata.create_all(test_engine)
    seed_accounts(test_engine, "customer-{}")

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW,
    )

    with Session(test_engine) as db:

        db.add_all([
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
                name="Lens A",
                category="Lens",
                daily_rate=400,
                description="Test lens",
                is_listed=True,
            ),
        ])

        db.commit()

    yield test_engine

    test_engine.dispose()


def make_identity(number):

    return AuthenticatedUser(
        user_id=account_id(number),
        username=f"customer-{number}",
        role=UserRole.CUSTOMER,
        is_active=True,
    )


def make_item(
    equipment_id=1,
    quantity=1,
    start_at=START,
    end_at=END,
):

    return {
        "equipment_id": equipment_id,
        "quantity": quantity,
        "start_at": start_at,
        "end_at": end_at,
    }


def make_booking_data(
    quantity=1,
    start_at=START,
    end_at=END,
):

    return BookingCreate(
        items=[
            make_item(
                quantity=quantity,
                start_at=start_at,
                end_at=end_at,
            )
        ]
    )


def add_units(
    engine,
    quantity,
    equipment_id=1,
):

    with Session(engine) as db:

        for number in range(1, quantity + 1):

            db.add(
                EquipmentUnit(
                    equipment_id=equipment_id,
                    asset_tag=(
                        f"EQ-{equipment_id}-{number}"
                    ),
                    unit_status="available",
                )
            )

        db.commit()


def count_records(engine, model):

    with Session(engine) as db:

        return db.scalar(
            select(func.count()).select_from(model)
        )


def get_rentals(engine):

    with Session(engine) as db:

        return db.scalars(
            select(Rental)
            .order_by(Rental.rental_id)
        ).all()


def submit_booking(
    engine,
    identity,
    booking_data,
):

    with Session(engine) as db:

        return create_booking(
            db,
            identity,
            booking_data,
        )


def run_concurrent_bookings(
    engine,
    requests,
):

    worker_count = len(requests)

    barrier = Barrier(worker_count)

    def worker(identity, booking_data):

        with Session(engine) as db:

            # 等待所有執行緒準備完成

            barrier.wait(timeout=10)

            try:

                result = create_booking(
                    db,
                    identity,
                    booking_data,
                )

                return {
                    "success": True,
                    "booking_id": result.booking_id,
                    "total_amount": result.total_amount,
                }

            except BookingServiceError as exc:

                return {
                    "success": False,
                    "status_code": exc.status_code,
                    "error_code": exc.error_code,
                }

    with ThreadPoolExecutor(
        max_workers=worker_count
    ) as executor:

        futures = []

        for identity, booking_data in requests:

            future = executor.submit(
                worker,
                identity,
                booking_data,
            )

            futures.append(future)

        results = []

        for future in futures:

            results.append(
                future.result(timeout=30)
            )

    return results


def assert_results(
    results,
    expected_success,
    expected_failure,
):

    successful = [
        result
        for result in results
        if result["success"]
    ]

    failed = [
        result
        for result in results
        if not result["success"]
    ]

    assert len(successful) == expected_success

    assert len(failed) == expected_failure

    for result in failed:

        assert result["status_code"] == 409

        assert result["error_code"] == (
            "insufficient_inventory"
        )


def assert_no_overlapping_rentals(engine):

    rentals = get_rentals(engine)

    active_rentals = [
        rental
        for rental in rentals
        if rental.status in (
            "pending",
            "confirmed",
            "checked_out",
        )
    ]

    for i in range(len(active_rentals)):

        first = active_rentals[i]

        for j in range(
            i + 1,
            len(active_rentals),
        ):

            second = active_rentals[j]

            if first.unit_id != second.unit_id:

                continue

            overlapping = (
                first.start_at < second.end_at
                and first.end_at > second.start_at
            )

            assert not overlapping, (
                "同一台器材出現重疊租借："
                f"unit_id={first.unit_id}, "
                f"rental_id={first.rental_id}, "
                f"rental_id={second.rental_id}"
            )


# 測試 1：兩人同時預約最後一台器材


@pytest.mark.parametrize("attempt", range(5))
def test_two_customers_compete_for_one_unit(
    engine,
    attempt,
):

    add_units(engine, 1)

    requests = [
        (
            make_identity(1),
            make_booking_data(),
        ),
        (
            make_identity(2),
            make_booking_data(),
        ),
    ]

    results = run_concurrent_bookings(
        engine,
        requests,
    )

    assert_results(results, 1, 1)

    assert count_records(engine, Booking) == 1
    assert count_records(engine, Rental) == 1
    assert count_records(engine, User) == SEEDED_ACCOUNTS

    assert_no_overlapping_rentals(engine)


# 測試 2：五人搶租兩台器材


def test_five_customers_compete_for_two_units(
    engine,
):

    add_units(engine, 2)

    requests = [
        (
            make_identity(number),
            make_booking_data(),
        )
        for number in range(1, 6)
    ]

    results = run_concurrent_bookings(
        engine,
        requests,
    )

    assert_results(results, 2, 3)

    assert count_records(engine, Booking) == 2
    assert count_records(engine, Rental) == 2
    assert count_records(engine, User) == SEEDED_ACCOUNTS

    assert_no_overlapping_rentals(engine)


# 測試 3：庫存足夠時所有顧客都成功


def test_all_customers_succeed_when_stock_is_enough(
    engine,
):

    add_units(engine, 5)

    requests = [
        (
            make_identity(number),
            make_booking_data(),
        )
        for number in range(1, 6)
    ]

    results = run_concurrent_bookings(
        engine,
        requests,
    )

    assert_results(results, 5, 0)

    assert count_records(engine, Booking) == 5
    assert count_records(engine, Rental) == 5

    assert_no_overlapping_rentals(engine)


# 測試 4：兩人各租兩台，但只有三台


def test_concurrent_multi_quantity_booking(
    engine,
):

    add_units(engine, 3)

    requests = [
        (
            make_identity(1),
            make_booking_data(quantity=2),
        ),
        (
            make_identity(2),
            make_booking_data(quantity=2),
        ),
    ]

    results = run_concurrent_bookings(
        engine,
        requests,
    )

    assert_results(results, 1, 1)

    assert count_records(engine, Booking) == 1
    assert count_records(engine, Rental) == 2

    successful = [
        result
        for result in results
        if result["success"]
    ]

    assert successful[0]["total_amount"] == 2400

    assert_no_overlapping_rentals(engine)


# 測試 5：相鄰時段允許租借同一台器材


def test_concurrent_adjacent_periods(
    engine,
):

    add_units(engine, 1)

    requests = [
        (
            make_identity(1),
            make_booking_data(),
        ),
        (
            make_identity(2),
            make_booking_data(
                start_at=END,
                end_at=(
                    "2030-01-14T10:00:00+08:00"
                ),
            ),
        ),
    ]

    results = run_concurrent_bookings(
        engine,
        requests,
    )

    assert_results(results, 2, 0)

    assert count_records(engine, Booking) == 2
    assert count_records(engine, Rental) == 2

    rentals = get_rentals(engine)

    assert rentals[0].unit_id == rentals[1].unit_id

    assert_no_overlapping_rentals(engine)


# 測試 6：同一個帳號同時建立訂單


def test_same_user_concurrent_bookings(
    engine,
):

    add_units(engine, 2)

    identity = make_identity(1)

    requests = [
        (
            identity,
            make_booking_data(),
        ),
        (
            identity,
            make_booking_data(),
        ),
    ]

    results = run_concurrent_bookings(
        engine,
        requests,
    )

    assert_results(results, 2, 0)

    assert count_records(engine, User) == SEEDED_ACCOUNTS
    assert count_records(engine, Booking) == 2
    assert count_records(engine, Rental) == 2

    with Session(engine) as db:

        bookings = db.scalars(
            select(Booking)
        ).all()

        assert bookings[0].user_id == (
            bookings[1].user_id
        )

    assert_no_overlapping_rentals(engine)


# 測試 7：多種器材的並行預約原子性


def test_concurrent_multi_equipment_atomicity(
    engine,
):

    add_units(
        engine,
        quantity=2,
        equipment_id=1,
    )

    add_units(
        engine,
        quantity=1,
        equipment_id=2,
    )

    requests = [
        (
            make_identity(number),
            BookingCreate(
                items=[
                    make_item(1),
                    make_item(2),
                ]
            ),
        )
        for number in range(1, 3)
    ]

    results = run_concurrent_bookings(
        engine,
        requests,
    )

    assert_results(results, 1, 1)

    assert count_records(engine, Booking) == 1
    assert count_records(engine, Rental) == 2
    assert count_records(engine, User) == SEEDED_ACCOUNTS

    assert_no_overlapping_rentals(engine)


# 測試 8：逾期器材只能被重新分配一次


def test_concurrent_expired_booking_reallocation(
    engine,
    monkeypatch,
):

    add_units(engine, 1)

    old_booking = submit_booking(
        engine,
        make_identity(1),
        make_booking_data(),
    )

    monkeypatch.setattr(
        availability_service,
        "utc_now",
        lambda: NOW + timedelta(minutes=16),
    )

    requests = [
        (
            make_identity(2),
            make_booking_data(),
        ),
        (
            make_identity(3),
            make_booking_data(),
        ),
    ]

    results = run_concurrent_bookings(
        engine,
        requests,
    )

    assert_results(results, 1, 1)

    assert count_records(engine, Booking) == 2
    assert count_records(engine, Rental) == 2
    assert count_records(engine, RentalEvent) == 1

    with Session(engine) as db:

        booking = db.get(
            Booking,
            old_booking.booking_id,
        )

        assert booking.status == "expired"

        old_rental = db.scalar(
            select(Rental).where(
                Rental.booking_id
                == old_booking.booking_id
            )
        )

        assert old_rental.status == "canceled"

    assert_no_overlapping_rentals(engine)


# 測試 9：確認第二筆預約不能越過寫入鎖


def test_second_booking_waits_for_write_lock(
    engine,
    monkeypatch,
):

    add_units(engine, 1)

    first_has_lock = Event()
    second_started = Event()
    release_first = Event()
    second_reached_inventory = Event()

    original_get_available_units = (
        availability_service.get_available_units
    )

    def controlled_get_available_units(
        db,
        equipment_id,
        start_at,
        end_at,
        now,
    ):

        if not first_has_lock.is_set():

            first_has_lock.set()

            if not release_first.wait(timeout=3):

                raise RuntimeError(
                    "Timed out waiting to release first booking"
                )

        else:

            second_reached_inventory.set()

        return original_get_available_units(
            db,
            equipment_id,
            start_at,
            end_at,
            now,
        )

    monkeypatch.setattr(
        availability_service,
        "get_available_units",
        controlled_get_available_units,
    )

    def second_worker():

        second_started.set()

        try:

            submit_booking(
                engine,
                make_identity(2),
                make_booking_data(),
            )

            return "success"

        except BookingServiceError as exc:

            return exc.error_code

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        first_future = executor.submit(
            submit_booking,
            engine,
            make_identity(1),
            make_booking_data(),
        )

        try:

            assert first_has_lock.wait(timeout=2)

            second_future = executor.submit(
                second_worker
            )

            assert second_started.wait(timeout=1)

            # 第一筆交易尚未提交，
            # 第二筆不應進入庫存查詢。

            assert not second_reached_inventory.wait(
                timeout=0.3
            )

        finally:

            release_first.set()

        first_result = first_future.result(
            timeout=10
        )

        second_result = second_future.result(
            timeout=10
        )

    assert first_result.booking_id > 0

    assert second_reached_inventory.is_set()

    assert second_result == "insufficient_inventory"

    assert count_records(engine, Booking) == 1
    assert count_records(engine, Rental) == 1

    assert_no_overlapping_rentals(engine)

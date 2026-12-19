"""Regression coverage for the actual paginated overdue scanner."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event, get_ident

import pytest
from sqlalchemy import event, insert, select, text
from sqlalchemy.orm import Session

from app.database import Base, make_engine
from app.models import Alert, Booking, Equipment, EquipmentUnit, Payment, Rental, Role, User
from app.services import availability_service, risk_events

NOW = datetime(2026, 12, 8, 12)
MESSAGE = '器材超過預定歸還期限'


@pytest.fixture
def engine(tmp_path, monkeypatch):
    engine = make_engine(f'sqlite:///{tmp_path / "overdue.db"}')
    Base.metadata.create_all(engine)
    monkeypatch.setattr(availability_service, 'utc_now', lambda: NOW)
    with engine.begin() as c:
        c.execute(insert(Role), {'id': 1, 'name': 'Customer'})
        c.execute(insert(User), {'id': 1, 'username': 'synthetic', 'role_id': 1})
        c.execute(insert(Equipment), {'equipment_id': 1, 'name': 'Camera',
                                      'category': 'camera', 'daily_rate': 1, 'description': ''})
        c.execute(insert(Booking), {'booking_id': 1, 'booking_number': 'B1',
                                    'user_id': 1, 'total_amount': 1, 'status': 'confirmed'})
    yield engine
    engine.dispose()


def seed(engine, ids):
    if not ids:
        return
    with engine.begin() as c:
        c.execute(insert(EquipmentUnit), [
            {'unit_id': i, 'equipment_id': 1, 'asset_tag': f'T{i}'} for i in ids
        ])
        c.execute(insert(Rental), [
            {'rental_id': i, 'booking_id': 1, 'unit_id': i, 'daily_rate_at_booking': 1,
             'start_at': NOW-timedelta(days=2), 'end_at': NOW-timedelta(days=1),
             'rental_days': 1, 'rental_amount': 1, 'status': 'checked_out'}
            for i in ids
        ])


def scan(engine):
    with Session(engine) as db:
        return risk_events.scan_risks(db)


def result(n, overlap=0, due=0):
    return {'overdue_created': n, 'overlap_created': overlap, 'service_due_created': due}


def projection(engine):
    with Session(engine) as db:
        return db.execute(select(Alert.rental_id, Alert.unit_id, Alert.alert_type,
                                 Alert.status, Alert.severity, Alert.message)
                          .order_by(Alert.alert_id)).all()


@pytest.mark.parametrize('n', [0, 1, 499, 500, 501, 1000, 1001])
def test_page_boundaries_and_query_count(engine, n):
    # Sparse IDs (including a nonpositive first key) must not be skipped.
    ids = [2*i-1 for i in range(n)]
    seed(engine, ids)
    statements = []

    def count(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith('SELECT'):
            statements.append((statement.upper(), parameters))

    event.listen(engine, 'before_cursor_execute', count)
    try:
        assert scan(engine) == result(n)
    finally:
        event.remove(engine, 'before_cursor_execute', count)

    pages = [(sql, params) for sql, params in statements
             if 'NOT (EXISTS' in sql and 'ORDER BY RENTALS.RENTAL_ID' in sql]
    assert len(pages) == (n+499)//500 + 1
    assert all('LIMIT' in sql and params[-2:] == (500, 0) for sql, params in pages)
    assert 'RENTALS.RENTAL_ID >' not in pages[0][0]
    for sql, params in pages[1:]:
        assert 'RENTALS.RENTAL_ID >' in sql
    # Closing ended rentals, overlap and service-due have one SELECT each on this fixture.
    # No SELECT per overdue rental is allowed.
    assert len(statements) == len(pages) + 3
    assert projection(engine) == [(i, i, 'overdue', 'open', 'medium', MESSAGE) for i in ids]
    assert scan(engine) == result(0)


def test_legacy_equal_time_whole_page_and_other_statuses(engine):
    ids = list(range(1, 507))
    seed(engine, ids)
    with engine.begin() as c:
        # SQLite's lexical comparison admits these equal-second timestamps,
        # while SQLAlchemy returns datetimes equal to NOW.
        c.execute(text('UPDATE rentals SET end_at=:stamp WHERE rental_id <= 500'),
                  {'stamp': NOW.isoformat(sep=' ', timespec='seconds')})
        c.execute(text('UPDATE rentals SET end_at=:stamp WHERE rental_id=501'),
                  {'stamp': (NOW-timedelta(microseconds=1)).isoformat(sep=' ')})
        c.execute(text('UPDATE rentals SET end_at=:stamp WHERE rental_id=502'),
                  {'stamp': (NOW+timedelta(microseconds=1)).isoformat(sep=' ')})
        for i, status in enumerate(('returned', 'confirmed', 'pending', 'canceled'), 503):
            c.execute(text('UPDATE rentals SET status=:status WHERE rental_id=:i'),
                      {'status': status, 'i': i})
        assert c.execute(select(Rental.rental_id).where(
            Rental.status == 'checked_out', Rental.end_at < NOW).order_by(Rental.rental_id)).all() == [
                (i,) for i in range(1, 502)
            ]
    assert scan(engine) == result(1)
    assert projection(engine) == [(501, 501, 'overdue', 'open', 'medium', MESSAGE)]
    assert scan(engine) == result(0)


def test_dedup_exact_tuple_all_statuses_and_other_alerts(engine):
    seed(engine, list(range(1, 1008)))
    existing = [
        {'unit_id': i, 'rental_id': i, 'alert_type': 'overdue',
         'status': ('open', 'investigating', 'resolved')[i % 3],
         'severity': 'high', 'message': 'historical'}
        for i in range(1, 504)
    ]
    # Same rental with another unit, a damage type, or a missing rental
    # target must not suppress the correct overdue alert.
    existing += [
        {'unit_id': 1, 'rental_id': 504, 'alert_type': 'overdue',
         'status': 'resolved', 'severity': 'medium', 'message': 'different unit'},
        {'unit_id': 505, 'rental_id': 505, 'alert_type': 'damage',
         'status': 'open', 'severity': 'medium', 'message': 'damage'},
        {'unit_id': 506, 'rental_id': None, 'alert_type': 'overdue',
         'status': 'open', 'severity': 'medium', 'message': 'unit only'},
        {'unit_id': None, 'rental_id': 507, 'alert_type': 'overdue',
         'status': 'open', 'severity': 'medium', 'message': 'rental only'},
    ]
    with engine.begin() as c:
        c.execute(insert(Alert), existing)
    before = projection(engine)
    assert scan(engine) == result(504)
    after = projection(engine)
    assert after[:len(before)] == before
    assert after[len(before):] == [
        (i, i, 'overdue', 'open', 'medium', MESSAGE) for i in range(504, 1008)
    ]
    assert scan(engine) == result(0)
    assert projection(engine) == after


@pytest.mark.parametrize('failed_stage', ['second_batch', 'later_scan'])
def test_rollback_across_flushed_batches(engine, monkeypatch, failed_stage):
    seed(engine, list(range(1, 1003)))
    with engine.begin() as c:
        c.execute(insert(Alert), {'unit_id': 1, 'rental_id': 1, 'alert_type': 'overdue',
                                  'status': 'resolved', 'severity': 'medium', 'message': 'history'})
    before = projection(engine)
    writes = 0

    def fail_insert(conn, cursor, statement, parameters, context, executemany):
        nonlocal writes
        if statement.upper().startswith('INSERT INTO ALERTS'):
            writes += 1
            if writes == 501:
                raise RuntimeError('simulated second-batch failure')

    def fail_later(db, now):
        assert len(db.scalars(select(Alert)).all()) == 1002
        raise RuntimeError('simulated later scan failure')

    original_due = risk_events.due_units
    if failed_stage == 'second_batch':
        event.listen(engine, 'before_cursor_execute', fail_insert)
    else:
        monkeypatch.setattr(risk_events, 'due_units', fail_later)
    try:
        with Session(engine) as db, pytest.raises(RuntimeError, match='simulated'):
            risk_events.scan_risks(db)
    finally:
        if failed_stage == 'second_batch':
            event.remove(engine, 'before_cursor_execute', fail_insert)
    assert projection(engine) == before
    monkeypatch.setattr(risk_events, 'due_units', original_due)
    assert scan(engine) == result(1001)


@pytest.mark.parametrize('payment_status,overlap', [
    (None, 0), ('failed', 0), ('expired', 0), ('pending', 1), ('paid', 1),
    ('refunding', 1), ('refunded', 1), ('refund_failed', 1),
])
def test_payment_occupancy_scan_contract(engine, payment_status, overlap):
    seed(engine, [1])
    with engine.begin() as c:
        c.execute(insert(Booking), {'booking_id': 2, 'booking_number': 'B2',
                                    'user_id': 1, 'total_amount': 1, 'status': 'pending_payment',
                                    'payment_deadline_at': NOW-timedelta(hours=1)})
        c.execute(insert(Rental), {'rental_id': 2, 'booking_id': 2, 'unit_id': 1,
                                   'daily_rate_at_booking': 1, 'start_at': NOW-timedelta(days=2),
                                   'end_at': NOW, 'rental_days': 2, 'rental_amount': 1, 'status': 'pending'})
        if payment_status:
            c.execute(insert(Payment), {'booking_id': 2, 'merchant_trade_no': 'synthetic-order',
                                        'amount': 1, 'status': payment_status})
    assert scan(engine) == result(1, overlap=overlap)
    assert scan(engine) == result(0)
    with Session(engine) as db:
        assert db.get(Booking, 2).status == 'pending_payment'
        assert db.get(Rental, 2).status == 'pending'


@pytest.mark.security
def test_concurrent_scans_dedupe_after_commit(engine, monkeypatch):
    seed(engine, list(range(1, 502)))
    a_flushed = Event()
    b_attempting = Event()
    release_a = Event()
    original = risk_events._scan_overdue
    connections = set()
    a_thread = []

    def run_a():
        a_thread.append(get_ident())
        return scan(engine)

    def controlled(db, now):
        created = original(db, now)
        if get_ident() == a_thread[0]:
            a_flushed.set()
            assert release_a.wait(5)
        return created

    def at_begin(conn, cursor, statement, parameters, context, executemany):
        if statement.strip().upper() == 'BEGIN IMMEDIATE':
            connections.add(id(conn.connection.driver_connection))
            if get_ident() != a_thread[0]:
                b_attempting.set()

    monkeypatch.setattr(risk_events, '_scan_overdue', controlled)
    event.listen(engine, 'before_cursor_execute', at_begin)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(run_a)
            try:
                assert a_flushed.wait(5)
                b = pool.submit(scan, engine)
                assert b_attempting.wait(5)
                assert not b.done()
            finally:
                release_a.set()
            assert a.result(timeout=10) == result(501)
            assert b.result(timeout=10) == result(0)
    finally:
        event.remove(engine, 'before_cursor_execute', at_begin)
    assert len(connections) == 2
    assert len(projection(engine)) == 501

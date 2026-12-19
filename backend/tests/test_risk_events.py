from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import Base, make_engine
from app.models import Alert, Booking, Equipment, EquipmentUnit, Inspection, Rental, Role, User
from app.services import availability_service
from app.services.risk_events import record_damage, record_overdue, resolve_finished_rentals, scan_risks
from app.services.transaction_service import begin_write_transaction

NOW = datetime(2026, 12, 8, 12)


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = make_engine(f'sqlite:///{tmp_path / "events.db"}')
    Base.metadata.create_all(engine)
    monkeypatch.setattr(availability_service, 'utc_now', lambda: NOW)
    with Session(engine) as session:
        session.add_all([Role(id=1, name='Customer'), Equipment(equipment_id=1, name='Camera', category='camera', daily_rate=1, description='')])
        session.flush()
        session.add_all([User(id=1, username='test', role_id=1), EquipmentUnit(unit_id=1, equipment_id=1, asset_tag='T1')])
        session.commit()
        yield session
    engine.dispose()


def rental(db, i, start, end, status='confirmed', booking_status='confirmed', deadline=None):
    db.add(Booking(booking_id=i, booking_number=f'B{i}', user_id=1, total_amount=1,
                   status=booking_status, payment_deadline_at=deadline))
    db.flush()
    db.add(Rental(rental_id=i, booking_id=i, unit_id=1, daily_rate_at_booking=1,
                  start_at=start, end_at=end, rental_days=1, rental_amount=1, status=status))
    db.commit()


def test_scan_overlap_overdue_and_dedup(db):
    rental(db, 1, NOW-timedelta(days=2), NOW-timedelta(days=1), 'checked_out')
    rental(db, 2, NOW-timedelta(days=2), NOW, 'confirmed')
    rental(db, 3, NOW, NOW+timedelta(days=1))
    rental(db, 4, NOW-timedelta(days=2), NOW, 'pending', 'pending_payment', NOW-timedelta(hours=1))
    assert scan_risks(db) == {'overdue_created': 1, 'overlap_created': 1, 'service_due_created': 0}
    for alert in db.scalars(select(Alert)):
        alert.status = 'resolved'
    db.commit()
    assert scan_risks(db) == {'overdue_created': 0, 'overlap_created': 0, 'service_due_created': 0}


def test_overdue_boundary_and_rollback(db):
    rental(db, 1, NOW-timedelta(days=1), NOW, 'checked_out')
    begin_write_transaction(db)
    item = db.get(Rental, 1)
    assert not record_overdue(db, item, NOW)
    assert record_overdue(db, item, NOW+timedelta(seconds=1))
    db.rollback()
    assert db.scalars(select(Alert)).all() == []


@pytest.mark.parametrize('level,severity', [(0,None),(1,None),(2,'medium'),(3,'high')])
def test_damage(db, level, severity):
    begin_write_transaction(db)
    item = Inspection(unit_id=1, inspector_id=1, inspected_at=NOW,
                      inspection_result='failed', damage_level=level, maintenance_cycle=1)
    db.add(item)
    db.flush()
    assert record_damage(db, item) == bool(severity)
    assert not record_damage(db, item)
    db.commit()
    alerts = db.scalars(select(Alert)).all()
    assert [a.severity for a in alerts] == ([severity] if severity else [])


def statuses(db):
    return dict(db.execute(select(Alert.alert_type, Alert.status)).all())


@pytest.mark.parametrize('ended', ['returned', 'canceled'])
@pytest.mark.parametrize('rental_id', [1, 2])
def test_scan_closes_overlap_when_either_rental_ends(db, rental_id, ended):
    rental(db, 1, NOW, NOW+timedelta(days=2))
    rental(db, 2, NOW+timedelta(days=1), NOW+timedelta(days=3))
    assert scan_risks(db)['overlap_created'] == 1
    db.scalar(select(Alert)).status = 'investigating'
    db.commit()
    scan_risks(db)
    assert statuses(db) == {'overlap': 'investigating'}  # both are still active
    db.get(Rental, rental_id).status = ended
    db.commit()
    assert scan_risks(db)['overlap_created'] == 0
    assert statuses(db) == {'overlap': 'resolved'}


def test_only_the_ended_pair_is_closed(db):
    for i in (1, 2, 3):
        rental(db, i, NOW, NOW+timedelta(days=1))
    assert scan_risks(db)['overlap_created'] == 3
    db.get(Rental, 3).status = 'canceled'
    db.commit()
    scan_risks(db)
    rows = db.execute(select(Alert.message).where(Alert.status == 'open')).all()
    assert [row.message for row in rows] == ['有效租借時段重疊：1 / 2']


def test_overdue_closes_after_return_but_damage_and_service_stay(db):
    rental(db, 1, NOW-timedelta(days=2), NOW-timedelta(days=1), 'checked_out')
    scan_risks(db)
    db.add_all([Alert(alert_type=kind, severity='medium', unit_id=1, rental_id=1, message='x', status='open')
                for kind in ('damage', 'service_due')])
    db.commit()
    scan_risks(db)
    assert set(statuses(db).values()) == {'open'}
    db.commit()
    begin_write_transaction(db)
    db.get(Rental, 1).status = 'returned'
    resolve_finished_rentals(db)
    assert statuses(db) == {'overdue': 'resolved', 'damage': 'open', 'service_due': 'open'}
    db.rollback()  # closing belongs to the caller's transaction
    assert set(statuses(db).values()) == {'open'}

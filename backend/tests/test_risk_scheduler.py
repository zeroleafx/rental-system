"""The background scheduler must detect anomalies without a manual scan."""
import threading
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from sqlalchemy.orm import Session, sessionmaker

from app import main
from app.database import Base, make_engine
from app.models import Alert, Booking, Equipment, EquipmentUnit, Rental, Role, User
from app.services import availability_service, risk_scheduler
from app.services.risk_scheduler import RiskScanScheduler, configured_interval

NOW = datetime(2026, 12, 8, 12)


@pytest.fixture
def engine(tmp_path, monkeypatch):
    engine = make_engine(f'sqlite:///{tmp_path / "scheduler.db"}')
    Base.metadata.create_all(engine)
    monkeypatch.setattr(availability_service, 'utc_now', lambda: NOW)
    with engine.begin() as c:
        c.execute(insert(Role), {'id': 1, 'name': 'Customer'})
        c.execute(insert(User), {'id': 1, 'username': 'synthetic', 'role_id': 1})
        c.execute(insert(Equipment), {'equipment_id': 1, 'name': 'Camera',
                                      'category': 'camera', 'daily_rate': 1, 'description': ''})
        c.execute(insert(Booking), {'booking_id': 1, 'booking_number': 'B1',
                                    'user_id': 1, 'total_amount': 1, 'status': 'confirmed'})
        c.execute(insert(EquipmentUnit), {'unit_id': 1, 'equipment_id': 1, 'asset_tag': 'T1'})
        c.execute(insert(Rental), {
            'rental_id': 1, 'booking_id': 1, 'unit_id': 1, 'daily_rate_at_booking': 1,
            'start_at': NOW - timedelta(days=2), 'end_at': NOW - timedelta(days=1),
            'rental_days': 1, 'rental_amount': 1, 'status': 'checked_out'})
    yield engine
    engine.dispose()


def overdue_alerts(engine):
    with Session(engine) as db:
        return db.scalars(select(Alert.rental_id).where(Alert.alert_type == 'overdue')).all()


@pytest.mark.parametrize('raw, expected', [
    (None, 300), ('', 300), ('60', 60), (' 15 ', 15), ('0', 0), ('-5', 0), ('abc', 300),
])
def test_configured_interval(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv('RISK_SCAN_INTERVAL_SECONDS', raising=False)
    else:
        monkeypatch.setenv('RISK_SCAN_INTERVAL_SECONDS', raw)
    assert configured_interval() == expected


def test_run_once_detects_overdue_and_dedupes(engine):
    scheduler = RiskScanScheduler(sessionmaker(bind=engine), 60)
    assert scheduler.run_once() == {
        'overdue_created': 1, 'overlap_created': 0, 'service_due_created': 0}
    assert scheduler.run_once()['overdue_created'] == 0
    assert overdue_alerts(engine) == [1]


def test_run_once_logs_failures_instead_of_raising(engine, caplog):
    def broken(db):
        raise RuntimeError('database is locked')

    scheduler = RiskScanScheduler(sessionmaker(bind=engine), 60, scan=broken)
    assert scheduler.run_once() is None
    assert 'Scheduled risk scan failed' in caplog.text


def test_disabled_scheduler_never_starts(engine):
    scheduler = RiskScanScheduler(sessionmaker(bind=engine), 0)
    assert scheduler.start() is False
    assert not scheduler.running
    assert overdue_alerts(engine) == []


def test_thread_scans_on_start_repeats_and_stops(engine):
    calls = []
    second_scan = threading.Event()

    def counting(db):
        calls.append(1)
        if len(calls) >= 2:
            second_scan.set()
        return risk_scheduler.scan_risks(db)

    scheduler = RiskScanScheduler(sessionmaker(bind=engine), 0.05, scan=counting)
    assert scheduler.start() is True
    assert scheduler.start() is False  # never two threads
    assert second_scan.wait(5)
    scheduler.stop()
    assert not scheduler.running
    stopped_at = len(calls)
    second_scan.clear()
    assert not second_scan.wait(0.2) and len(calls) == stopped_at
    assert overdue_alerts(engine) == [1]


def test_app_lifespan_runs_scheduled_scan(engine, monkeypatch):
    monkeypatch.setenv('RISK_SCAN_INTERVAL_SECONDS', '3600')
    monkeypatch.setattr(main, 'SessionLocal', sessionmaker(bind=engine))
    scanned = threading.Event()
    real_run_once = RiskScanScheduler.run_once

    def run_once(self):
        result = real_run_once(self)
        scanned.set()
        return result

    monkeypatch.setattr(RiskScanScheduler, 'run_once', run_once)
    with TestClient(main.app):
        assert scanned.wait(5)
    assert overdue_alerts(engine) == [1]

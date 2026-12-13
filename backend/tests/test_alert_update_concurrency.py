from concurrent.futures import ThreadPoolExecutor
from threading import Event
import pytest
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient
from app.auth import local
from app.main import app
from app.models import AdminPermission, Alert, Equipment, EquipmentUnit
from app.services import risk_service
from test_local_auth_api import setup as auth_setup, seed_local_session, HEADERS, AUTH  # noqa: F401


@pytest.fixture(name="setup")
def concurrency_setup(request):
    return request.getfixturevalue("auth_setup")


@pytest.mark.parametrize('first,second,expected', [('resolved','investigating',409),('investigating','resolved',409),('resolved','resolved',409)])
def test_state(setup,monkeypatch,first,second,expected):
    _,engine=setup
    with Session(engine) as db:
        db.add(Equipment(equipment_id=1,name='Camera',category='camera',daily_rate=1,description=''))
        db.flush()
        db.add(EquipmentUnit(unit_id=1,equipment_id=1,asset_tag='TEST'))
        db.flush()
        db.add(Alert(alert_id=1,unit_id=1,alert_type='damage',severity='medium',status='open',message='test'))
        db.commit()
    from app.services.transaction_service import begin_write_transaction
    locked=Event()
    attempt=Event()
    release=Event()
    def gate(db):
        if not locked.is_set():
            begin_write_transaction(db)
            locked.set()
            assert release.wait(5)
        else:
            attempt.set()
            begin_write_transaction(db)
    monkeypatch.setattr(risk_service,'begin_write_transaction',gate)
    def run(status):
        with Session(engine) as db:
            try:
                return risk_service.update_alert(db,1,status,expected_status='open').status
            except risk_service.RiskError as e:
                return e.status
    with ThreadPoolExecutor(2) as pool:
        a=pool.submit(run,first)
        assert locked.wait(5)
        b=pool.submit(run,second)
        assert attempt.wait(5)
        release.set()
        assert a.result(5)==first
        assert b.result(5)==(second if expected==200 else expected)
    with Session(engine) as db:
        assert db.get(Alert,1).status==first

@pytest.mark.parametrize('change',['revoke','logout'])
def test_auth_race(setup,monkeypatch,change):
    _,engine=setup
    with Session(engine) as db:
        owner=seed_local_session(db,10,'Owner','o')
        admin=seed_local_session(db,11,'admin','a')
        db.add_all([AdminPermission(user_id=11,permission_key=k) for k in ('view_risks','manage_risks')])
        db.add(Equipment(equipment_id=1,name='Camera',category='camera',daily_rate=1,description=''))
        db.flush()
        db.add(EquipmentUnit(unit_id=1,equipment_id=1,asset_tag='TEST'))
        db.flush()
        db.add(Alert(alert_id=1,unit_id=1,alert_type='damage',severity='medium',status='open',message='test'))
        db.commit()
    ready=Event()
    release=Event()
    original=risk_service.begin_write_transaction
    def gate(db):
        ready.set()
        assert release.wait(5)
        original(db)
    monkeypatch.setattr(risk_service,'begin_write_transaction',gate)
    with TestClient(app) as a, TestClient(app) as b, ThreadPoolExecutor(1) as pool:
        a.cookies.set(local.COOKIE_NAME,admin)
        b.cookies.set(local.COOKIE_NAME,owner if change=='revoke' else admin)
        future=pool.submit(a.patch,'/api/v1/alerts/1',json={'status':'resolved','expected_status':'open'},headers=HEADERS)
        try:
            assert ready.wait(5)
            response=b.put(AUTH+'/admin-permissions/11',json={'permissions':['view_risks']},headers=HEADERS) if change=='revoke' else b.post(AUTH+'/logout',headers=HEADERS)
            assert response.status_code==(200 if change=='revoke' else 204),response.text
        finally:
            release.set()
        result=future.result(5)
        assert result.status_code == (403 if change == 'revoke' else 401)
    with Session(engine) as db:
        assert db.get(Alert,1).status=='open'

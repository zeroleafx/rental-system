"""Only temporary SQLite fixtures. No real accounts, tokens, or project data."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from fastapi import FastAPI, HTTPException, Header
from fastapi.testclient import TestClient
from sqlalchemy import Table, Column, Integer, String, DateTime, select, event
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from app.database import Base, make_engine
from app.risk_models import Alert, Inspection
from app.schemas.risks import InspectionCreate
from app.services.risk_rules import is_overdue, RiskInput, MaintenanceThresholds, assess_risk
from app.services.risk_service import AlertPolicy, scan_overdue, record_overlap, record_service_risk
from app.routers.risks import create_risks_router

NOW = datetime(2026, 11, 26, 12, tzinfo=timezone.utc)
POLICY = AlertPolicy(False, {2:'medium', 3:'high'}, 'medium', 'medium', 'medium',
                     {'open':frozenset({'investigating','resolved'}), 'investigating':frozenset({'resolved'}), 'resolved':frozenset()}, 100)
THRESHOLDS = {'camera': MaintenanceThresholds(90, 30)}


@pytest.fixture
def env(tmp_path):
    # If real rental models have since been registered, do not replace them or
    # silently pretend this fixture represents those models. Run in isolation.
    if 'equipment_units' in Base.metadata.tables or 'rentals' in Base.metadata.tables:
        pytest.fail('此測試需獨立的 metadata；請先協調新租借模型的正式測試 fixture')
    units = Table('equipment_units', Base.metadata, Column('unit_id', Integer, primary_key=True))
    rentals = Table('rentals', Base.metadata, Column('rental_id', Integer, primary_key=True),
                    Column('unit_id', Integer, nullable=False), Column('end_at', DateTime, nullable=False),
                    Column('status', String, nullable=False))
    engine = make_engine(f'sqlite:///{tmp_path}/test.db')
    try:
        Base.metadata.create_all(engine, tables=[units, rentals, Inspection.__table__, Alert.__table__])
        with engine.begin() as c:
            c.execute(units.insert(), [{'unit_id':1},{'unit_id':2}])
            c.execute(rentals.insert(), [{'rental_id':1,'unit_id':1,'end_at':(NOW-timedelta(hours=1)).replace(tzinfo=None),'status':'checked_out'}])
        def get_test_db():
            with Session(engine) as db:
                yield db
        # Test-only dependency; no such bypass in application code.
        def test_admin(x_test_role: str | None = Header(default=None)):
            if x_test_role is None:
                raise HTTPException(401)
            if x_test_role != 'admin':
                raise HTTPException(403)
        app = FastAPI()
        app.include_router(create_risks_router(require_admin=test_admin, policy=POLICY, db_dependency=get_test_db))
        with TestClient(app, headers={'X-Test-Role':'admin'}) as client:
            yield SimpleNamespace(engine=engine, client=client, units=units, rentals=rentals)
    finally:
        engine.dispose()
        Base.metadata.remove(rentals)
        Base.metadata.remove(units)


def payload(**kwargs):
    return dict(unit_id=1, rental_id=1, inspected_at=NOW.isoformat(), damage_level=2,
                notes='測試', usage_days_since_service=4) | kwargs


@pytest.mark.parametrize('offset,status,expected', [(1,'checked_out',False),(-1,'checked_out',True),
    (0,'checked_out',False),(-1,'returned',False),(-1,'canceled',False),(-1,'confirmed',False)],
    ids=['T01','T02','T03','T04','T05','confirmed'])
def test_overdue_rule(offset,status,expected):
    assert is_overdue(status=status,end_at=NOW+timedelta(hours=offset),now=NOW) is expected


@pytest.mark.parametrize('level,expected', [(0,0),(1,0),(2,1),(3,1)],ids=['T06','T07_provisional','T08','T09'])
def test_damage(env,level,expected):
    response = env.client.post('/api/v1/inspections',json=payload(damage_level=level))
    assert response.status_code == 201
    assert response.json()['inspected_at'].endswith('Z') or response.json()['inspected_at'].endswith('+00:00')
    with Session(env.engine) as db:
        alerts = list(db.scalars(select(Alert)))
        assert len(alerts)==expected
        if expected:
            assert alerts[0].alert_type=='damage' and '人工檢查' in alerts[0].message
        assert db.get(Inspection,response.json()['inspection_id']).damage_level==level
        assert db.execute(select(env.rentals.c.status)).scalar_one()=='checked_out'


@pytest.mark.parametrize('changes,code', [({'damage_level':-1},422),({'damage_level':4},422),
    ({'usage_days_since_service':-1},422),({'unit_id':99},404),({'rental_id':99},404),({'unit_id':2},400),
    ({'damage_level':True},422),({'damage_level':1.0},422),({'inspected_at':'2026-11-26T12:00:00'},422),
    ({'status':'maintenance'},422)], ids=['T10','T11','T12','T13','T14','T15','bool','float','naive_time','extra'])
def test_invalid_inspection(env,changes,code):
    r=env.client.post('/api/v1/inspections',json=payload(**changes))
    assert r.status_code==code
    assert set(r.json())=={'error_code','message','details'}
    with Session(env.engine) as db:
        assert not list(db.scalars(select(Inspection))) and not list(db.scalars(select(Alert)))


def test_T18_scan_twice(env):
    with Session(env.engine) as db:
        first=scan_overdue(db,NOW,POLICY); assert len(first)==1 and first[0].alert_type=='overdue'
        db.commit(); assert scan_overdue(db,NOW,POLICY)==[]


@pytest.mark.parametrize('rid',[1,None],ids=['T19','T20'])
def test_overlap(env,rid):
    with Session(env.engine) as db:
        alert=record_overlap(db,unit_id=1,rental_id=rid,event_key='event_1',now=NOW,policy=POLICY)
        aid=alert.alert_id; db.commit()
        assert record_overlap(db,unit_id=1,rental_id=rid,event_key='event_1',now=NOW,policy=POLICY).alert_id==aid
        assert record_overlap(db,unit_id=1,rental_id=rid,event_key='event_2',now=NOW,policy=POLICY).alert_id!=aid
        assert alert.alert_type=='overlap' and alert.rental_id==rid


def test_T16_service_due(env):
    with Session(env.engine) as db:
        kwargs=dict(unit_id=1,service_cycle_key='cycle_1',data=RiskInput('camera',91,20,0,0,'available'),thresholds=THRESHOLDS,now=NOW,policy=POLICY)
        assert record_service_risk(db,**kwargs).service_due
        db.commit(); record_service_risk(db,**kwargs)
        rows=list(db.scalars(select(Alert))); assert len(rows)==1 and rows[0].alert_type=='service_due'


def test_T17_missing():
    result=assess_risk(RiskInput('camera',None,0,0,0,'available'),THRESHOLDS)
    assert result.level is None and 'calendar_days_since_service' in result.missing


def test_T30_risk_threshold():
    result=assess_risk(RiskInput('camera',90,31,0,0,'available'),THRESHOLDS)
    assert result.level=='medium' and result.reasons==('usage_threshold_exceeded',)
    assert assess_risk(RiskInput('camera',90,30,0,0,'available'),THRESHOLDS).level=='low'
    assert assess_risk(RiskInput('camera',1,1,2,2,'available'),THRESHOLDS).level=='high'


def test_T21_T22_alert_list_patch(env):
    assert env.client.post('/api/v1/inspections',json=payload()).status_code==201
    r=env.client.get('/api/v1/alerts'); assert r.status_code==200
    item=r.json()[0]; assert item['status']=='open' and item['alert_type']=='damage'
    r=env.client.patch(f"/api/v1/alerts/{item['alert_id']}",json={'status':'investigating'})
    assert r.status_code==200 and r.json()['status']=='investigating'
    r=env.client.patch(f"/api/v1/alerts/{item['alert_id']}",json={'status':'resolved'})
    assert r.status_code==200
    assert env.client.patch(f"/api/v1/alerts/{item['alert_id']}",json={'status':'open'}).status_code==400


def test_T23_T24_alert_errors(env):
    assert env.client.patch('/api/v1/alerts/99',json={'status':'unknown'}).status_code==422
    assert env.client.patch('/api/v1/alerts/99',json={'status':'resolved'}).status_code==404


@pytest.mark.parametrize('role,code', [(None,401),('customer',403)],ids=['T25_mock','T26_mock'])
def test_auth(env,role,code):
    env.client.headers.clear()
    if role: env.client.headers['X-Test-Role']=role
    assert env.client.get('/api/v1/alerts').status_code==code
    assert env.client.post('/api/v1/inspections',json=payload()).status_code==code
    assert env.client.patch('/api/v1/alerts/1',json={'status':'resolved'}).status_code==code


def test_T27_timezone():
    assert not is_overdue(status='checked_out',end_at=NOW.astimezone(timezone(timedelta(hours=8))),now=NOW)


def test_T28_valid(env):
    r=env.client.post('/api/v1/inspections',json=payload(rental_id=None,damage_level=0))
    assert r.status_code==201 and r.json()['rental_id'] is None


def test_T29_rollback(env):
    def fail_alert(mapper,conn,target):
        raise IntegrityError('test-only',{},Exception('test failure'))
    event.listen(Alert,'before_insert',fail_alert)
    try:
        r=env.client.post('/api/v1/inspections',json=payload())
        assert r.status_code==500 and r.json()['error_code']=='database_error'
    finally:
        event.remove(Alert,'before_insert',fail_alert)
    with Session(env.engine) as db:
        assert not list(db.scalars(select(Inspection))) and not list(db.scalars(select(Alert)))


def test_current_schema_fails_closed(tmp_path):
    engine=make_engine(f'sqlite:///{tmp_path}/old.db')
    def db_dep():
        with Session(engine) as db: yield db
    def admin_test(): return None
    app=FastAPI(); app.include_router(create_risks_router(require_admin=admin_test,policy=POLICY,db_dependency=db_dep))
    try:
        with TestClient(app) as c:
            r=c.get('/api/v1/alerts'); assert r.status_code==503 and r.json()['error_code']=='risks_schema_unavailable'
    finally: engine.dispose()


def test_upstream_equipment_coexists(tmp_path):
    from app.models import Equipment
    from app.routers import equipment
    from app.database import get_db
    engine = make_engine(f'sqlite:///{tmp_path}/catalog.db')
    Equipment.__table__.create(engine)
    try:
        with Session(engine) as db:
            db.add(Equipment(equipment_id=1,name='Camera',category='camera',daily_rate=100,description='',is_listed=True))
            db.commit()
        def db_dep():
            with Session(engine) as db: yield db
        def admin_test(): return None
        app = FastAPI()
        app.include_router(equipment.router)
        app.include_router(create_risks_router(require_admin=admin_test,policy=POLICY,db_dependency=db_dep))
        app.dependency_overrides[get_db]=db_dep
        with TestClient(app) as c:
            assert c.get('/api/v1/equipment').json()[0]['equipment_id']==1
            assert c.get('/api/v1/equipment/1').status_code==200
            assert c.get('/api/v1/equipment/99').status_code==404
            assert c.get('/api/v1/alerts').status_code==503
            assert c.get('/api/v1/equipment/1').status_code==200
    finally:
        engine.dispose()


def test_overdue_database_boundaries_and_batch(env):
    from app.services.risk_service import serialized_alert_session
    with env.engine.begin() as c:
        c.execute(env.rentals.insert(), [dict(rental_id=rid,unit_id=1,end_at=(NOW+timedelta(hours=offset)).replace(tzinfo=None),status=status)
            for rid,offset,status in [(2,0,'checked_out'),(3,1,'checked_out'),(4,-1,'returned'),(5,-1,'canceled'),(6,-1,'checked_out')]])
    with serialized_alert_session(env.engine) as db:
        assert [a.rental_id for a in scan_overdue(db,NOW,POLICY,batch_size=1)]==[1]
    with serialized_alert_session(env.engine) as db:
        assert [a.rental_id for a in scan_overdue(db,NOW,POLICY,batch_size=1)]==[6]
    with serialized_alert_session(env.engine) as db:
        assert scan_overdue(db,NOW,POLICY)==[]


def test_concurrent_dedup(env):
    from concurrent.futures import ThreadPoolExecutor
    from app.services.risk_service import serialized_alert_session
    def worker():
        with serialized_alert_session(env.engine) as db:
            return record_overlap(db,unit_id=1,rental_id=None,event_key='same_event',now=NOW,policy=POLICY).alert_id
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert len(set(pool.map(lambda _:worker(), range(2))))==1
    with Session(env.engine) as db:
        assert len(list(db.scalars(select(Alert))))==1


@pytest.mark.parametrize('value',['1760000000','0001-01-01T00:00:00+08:00','9999-12-31T23:59:59-08:00'],ids=['epoch-string','utc-underflow','utc-overflow'])
def test_R04_strict_timestamp(env,value):
    with TestClient(env.client.app,headers={'X-Test-Role':'admin'},raise_server_exceptions=False) as c:
        r=c.post('/api/v1/inspections',json=payload(inspected_at=value))
    assert r.status_code==422
    with Session(env.engine) as db:
        assert not list(db.scalars(select(Inspection))) and not list(db.scalars(select(Alert)))


def test_R05_stale_status_update(env):
    from app.schemas.risks import AlertUpdate
    from app.services.risk_service import update_alert, RiskError
    assert env.client.post('/api/v1/inspections',json=payload()).status_code==201
    with Session(env.engine) as stale:
        old=stale.get(Alert,1)
        assert old.status=='open'
        assert env.client.patch('/api/v1/alerts/1',json={'status':'resolved'}).status_code==200
        with pytest.raises(RiskError) as exc:
            update_alert(stale,1,AlertUpdate(status='investigating'),POLICY)
        assert exc.value.status == 400 and exc.value.code == 'invalid_status_transition'
        stale.rollback()
    assert env.client.get('/api/v1/alerts').json()[0]['status']=='resolved'


def test_R06_sql_text_is_literal(env):
    text="<script>alert(1)</script> ' OR 1=1 --"
    r=env.client.post('/api/v1/inspections',json=payload(notes=text))
    assert r.status_code==201 and r.json()['notes']==text
    with Session(env.engine) as db:
        assert db.get(Inspection,r.json()['inspection_id']).notes==text
        assert len(list(db.scalars(select(Inspection))))==1


def test_R07_extra_patch_fields(env):
    assert env.client.post('/api/v1/inspections',json=payload()).status_code==201
    assert env.client.patch('/api/v1/alerts/1',json={'status':'resolved','severity':'low','role':'admin'}).status_code==422
    assert env.client.get('/api/v1/alerts').json()[0]['status']=='open'

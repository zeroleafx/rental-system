import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from app.auth.provider import AuthProvider, get_auth_provider
from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import Base, get_db, make_engine
from app.models import Alert, Equipment, EquipmentUnit
from app.routers.risks import router


class Provider(AuthProvider):
    def __init__(self, identity):
        self.identity = identity

    def authenticate(self, request):
        return self.identity


@pytest.fixture
def setup(tmp_path):
    engine = make_engine(f'sqlite:///{tmp_path / "risks.db"}')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Equipment(equipment_id=1, name='Camera', category='camera', daily_rate=1, description=''))
        db.flush()
        db.add(EquipmentUnit(unit_id=1, equipment_id=1, asset_tag='TEST-1'))
        db.flush()
        for i in range(1, 4):
            db.add(Alert(alert_id=i, unit_id=1, alert_type='damage' if i != 2 else 'overdue',
                         severity='medium', status='open', message='test'))
        db.commit()
    app = FastAPI()
    app.include_router(router)
    def session():
        with Session(engine) as db:
            yield db
    app.dependency_overrides[get_db] = session
    def client(role=UserRole.OWNER, permissions=(), active=True):
        identity = None if role is None else AuthenticatedUser(external_user_id='test', username='test', role=role, is_active=active, permissions=frozenset(permissions))
        app.dependency_overrides[get_auth_provider] = lambda: Provider(identity)
        return TestClient(app)
    yield client, engine
    engine.dispose()


@pytest.mark.security
@pytest.mark.parametrize('role,permissions,active,read,write', [
    (None, (), True, 401, 401),
    (UserRole.CUSTOMER, ('view_risks','manage_risks'), True, 403, 403),
    (UserRole.ADMIN, (), True, 403, 403),
    (UserRole.ADMIN, ('manage_risks',), True, 403, 403),
    (UserRole.ADMIN, ('view_risks',), True, 200, 403),
    (UserRole.ADMIN, ('view_risks','manage_risks'), True, 200, 200),
    (UserRole.OWNER, (), True, 200, 200),
    (UserRole.OWNER, (), False, 403, 403),
])
def test_permissions(setup, role, permissions, active, read, write):
    client, engine = setup
    with client(role, permissions, active) as c:
        assert c.get('/api/v1/alerts').status_code == read
        assert c.patch('/api/v1/alerts/1', json={'status':'resolved'}).status_code == write
    with Session(engine) as db:
        assert db.get(Alert, 1).status == ('resolved' if write == 200 else 'open')


@pytest.mark.contract
def test_pagination(setup):
    client, _ = setup
    with client() as c:
        response = c.get('/api/v1/alerts?limit=1&alert_type=damage')
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        page = response.json()
        assert page['items'][0]['alert_id'] == 3
        assert page['items'][0]['created_at'].endswith('Z')
        assert page['next_cursor'] == 3
        page = c.get('/api/v1/alerts?limit=1&alert_type=damage&cursor=3').json()
        assert page['items'][0]['alert_id'] == 1
        assert page['next_cursor'] is None


@pytest.mark.parametrize('query', ['limit=0','limit=101','cursor=0','status=unknown','alert_type=unknown'])
def test_invalid_query(setup, query):
    client, _ = setup
    with client() as c:
        assert c.get('/api/v1/alerts?' + query).status_code == 422


def test_transitions(setup):
    client, engine = setup
    with client() as c:
        for status, expected in [('investigating',200),('open',409),('resolved',200),('resolved',200),('investigating',409)]:
            assert c.patch('/api/v1/alerts/1', json={'status':status}).status_code == expected
        assert c.patch('/api/v1/alerts/999', json={'status':'resolved'}).status_code == 404
        assert c.patch('/api/v1/alerts/2', json={'status':'resolved','unit_id':2}).status_code == 422
        assert c.post('/api/v1/inspections', json={}).status_code == 404
    with Session(engine) as db:
        assert db.get(Alert, 1).status == 'resolved'
        assert db.get(EquipmentUnit, 1).unit_status == 'available'

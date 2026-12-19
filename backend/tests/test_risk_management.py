import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from app.auth import local
from app.auth.provider import AuthProvider, get_auth_provider
from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import Base, get_db, make_engine
from app.models import AdminPermission, Alert, AuthSession, Equipment, EquipmentUnit, User
from app.routers.risks import router
from app.services.user_service import get_or_create_role


class Provider(AuthProvider):
    def __init__(self, identity):
        self.identity = identity

    def authenticate(self, request):
        return self.identity


def sign_in(engine, identity):
    """Store the account, grants and session that alert updates check again."""
    token = 't' * 43
    with Session(engine) as db:
        db.add(User(id=identity.user_id, username=identity.username, password_hash='test-only',
                    role_id=get_or_create_role(db, identity.role.value).id, is_active=identity.is_active))
        db.flush()
        db.add_all(AdminPermission(user_id=identity.user_id, permission_key=key) for key in identity.permissions)
        db.add(AuthSession(token_hash=local.token_digest(token), user_id=identity.user_id,
                           expires_at=int(time.time()) + 300))
        db.commit()
    return token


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
        identity = None if role is None else AuthenticatedUser(user_id=1, username='test', role=role, is_active=active, permissions=frozenset(permissions))
        app.dependency_overrides[get_auth_provider] = lambda: Provider(identity)
        client = TestClient(app)
        if identity is not None:
            client.cookies.set(local.COOKIE_NAME, sign_in(engine, identity))
        return client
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
        assert c.get('/api/v1/alerts?severity=medium').status_code == read
        assert c.patch('/api/v1/alerts/1', json={'status':'resolved','expected_status':'open'}).status_code == write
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


@pytest.mark.parametrize('query', [
    'limit=0', 'limit=101', 'cursor=0', 'status=unknown', 'alert_type=unknown',
    'severity=unknown', 'severity=HIGH', 'severity=', 'severity=%20high', 'severity=__proto__',
])
def test_invalid_query(setup, query):
    client, _ = setup
    with client() as c:
        assert c.get('/api/v1/alerts?' + query).status_code == 422


@pytest.mark.contract
def test_severity_filter_before_pagination(setup):
    client, engine = setup
    with Session(engine) as db:
        for i, kind, severity, status in [
            (4, 'damage', 'high', 'open'),
            (5, 'overdue', 'high', 'open'),
            (6, 'damage', 'high', 'resolved'),
            (7, 'damage', 'low', 'open'),
            (8, 'damage', 'high', 'open'),
            (9, 'damage', 'medium', 'open'),
            (10, 'damage', 'legacy', 'open'),
        ]:
            db.add(Alert(alert_id=i, unit_id=1, alert_type=kind, severity=severity,
                         status=status, message='test'))
        db.commit()
    with client(UserRole.ADMIN, ('view_risks',)) as c:
        def get_page(query):
            response = c.get('/api/v1/alerts?' + query)
            assert response.status_code == 200
            assert response.headers['cache-control'] == 'no-store'
            return response.json()

        filters = 'severity=high&alert_type=damage&status=open&limit=1'
        page = get_page(filters)
        assert [row['alert_id'] for row in page['items']] == [8]
        assert page['next_cursor'] == 8
        page = get_page(filters + '&cursor=8')
        assert [row['alert_id'] for row in page['items']] == [4]
        assert page['next_cursor'] is None
        assert get_page(filters + '&cursor=4') == {'items': [], 'next_cursor': None}
        assert [r['alert_id'] for r in get_page('severity=low')['items']] == [7]
        assert [r['alert_id'] for r in get_page('severity=medium')['items']] == [9, 3, 2, 1]
        assert get_page('severity=high&alert_type=service_due') == {'items': [], 'next_cursor': None}
        # The optional filter must not hide legacy severities from old clients.
        all_rows = get_page('')['items']
        assert [r['alert_id'] for r in all_rows] == list(range(10, 0, -1))
        assert all_rows[0]['severity'] == 'legacy'
    with Session(engine) as db:
        assert len(db.query(Alert).all()) == 10
        assert db.get(Alert, 4).status == 'open'


def test_transitions(setup):
    client, engine = setup
    with client() as c:
        for before, status, expected in [('open','investigating',200), ('open','resolved',409), ('investigating','open',409), ('investigating','resolved',200), ('resolved','resolved',200), ('resolved','investigating',409)]:
            response = c.patch('/api/v1/alerts/1', json={'status':status, 'expected_status':before})
            assert response.status_code == expected
            if before == 'open' and status == 'resolved':
                assert response.json()['error_code'] == 'alert_status_changed'
        assert c.patch('/api/v1/alerts/999', json={'status':'resolved','expected_status':'open'}).status_code == 404
        assert c.patch('/api/v1/alerts/2', json={'status':'resolved','unit_id':2}).status_code == 422
        assert c.post('/api/v1/inspections', json={}).status_code == 404
    with Session(engine) as db:
        assert db.get(Alert, 1).status == 'resolved'
        assert db.get(EquipmentUnit, 1).unit_status == 'available'

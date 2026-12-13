"""SQLAlchemy services. Caller owns commit/rollback and serializes alert writers.
Never creates tables, changes rental/unit status, or makes a reservation decision.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from sqlalchemy import MetaData, Table, inspect, select, update
from sqlalchemy.orm import Session
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from risk_reference.models import Alert, Inspection
from risk_reference.schemas import InspectionCreate, AlertUpdate, utc_from_db
from app.services.risk_rules import to_utc, is_overdue, RiskInput, MaintenanceThresholds, assess_risk


class RiskError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


@dataclass(frozen=True)
class AlertPolicy:
    # Explicit choices required; these are NOT approved team defaults.
    damage_1: bool
    damage_severity: dict[int, str]
    overdue_severity: str
    overlap_severity: str
    service_severity: str
    transitions: dict[str, frozenset[str]]
    list_limit: int

    def __post_init__(self):
        expected = {1, 2, 3} if self.damage_1 else {2, 3}
        if not expected <= self.damage_severity.keys():
            raise ValueError('缺少損耗警示嚴重程度')
        for v in (*self.damage_severity.values(), self.overdue_severity, self.overlap_severity, self.service_severity):
            if not isinstance(v, str) or not v.strip() or len(v) > 50:
                raise ValueError('警示嚴重程度必須是有效字串')
        statuses = {'open', 'investigating', 'resolved'}
        if set(self.transitions) != statuses or any(not set(v) <= statuses for v in self.transitions.values()):
            raise ValueError('必須提供有效的狀態轉換規則')
        if type(self.list_limit) is not int or not 1 <= self.list_limit <= 10000:
            raise ValueError('警示列表上限不合法')


def naive_utc(value: datetime) -> datetime:
    return to_utc(value).replace(tzinfo=None)


def require_schema(db: Session, *names: str) -> None:
    required = {
        'equipment_units': {'unit_id'},
        'rentals': {'rental_id', 'unit_id', 'end_at', 'status'},
        'inspections': {c.name for c in Inspection.__table__.columns},
        'alerts': {c.name for c in Alert.__table__.columns},
    }
    inspector = inspect(db.connection())
    for name in names:
        if not inspector.has_table(name) or not required[name] <= {c['name'] for c in inspector.get_columns(name)}:
            raise RiskError(503, 'risks_schema_unavailable', '異常模組資料表尚未完成整合')
    if 'inspections' in names:
        require_inspection_key(db)


def require_inspection_key(db: Session) -> None:
    """Verify the *actual* SQLite conflict target, not ORM metadata.

    Call require_schema with all four tables during integration readiness.
    On each inspection write, a single lightweight catalog query also catches
    missing/changed indexes without caching stale schema readiness or reflecting
    the entire table. Never auto-migrate; DB errors propagate normally.
    """
    connection = db.connection()
    if connection.dialect.name != 'sqlite':
        raise RiskError(503, 'risks_schema_unavailable', '尚未確認資料庫重送協定')
    # Exclude partial, composite and expression indexes: none can guarantee
    # uniqueness of request_key for every non-null key or match ON CONFLICT.
    unique_key = connection.exec_driver_sql("""
        SELECT 1 FROM pragma_index_list('inspections') AS idx
        WHERE idx."unique" = 1 AND idx.partial = 0
          AND (SELECT count(*) FROM pragma_index_info(idx.name)) = 1
          AND EXISTS (SELECT 1 FROM pragma_index_info(idx.name) AS col
                      WHERE col.name = 'request_key')
        LIMIT 1
    """).scalar()
    if unique_key is None:
        raise RiskError(503, 'risks_schema_unavailable', '檢查請求識別碼唯一約束尚未完成整合')


def table(db: Session, name: str) -> Table:
    return Table(name, MetaData(), autoload_with=db.connection(), resolve_fks=False)


def validate_target(db: Session, unit_id: int, rental_id: int | None) -> None:
    require_schema(db, 'equipment_units', 'rentals')
    units = table(db, 'equipment_units')
    if db.execute(select(units.c.unit_id).where(units.c.unit_id == unit_id)).first() is None:
        raise RiskError(404, 'unit_not_found', '找不到實體器材')
    if rental_id is not None:
        rentals = table(db, 'rentals')
        row = db.execute(select(rentals.c.unit_id).where(rentals.c.rental_id == rental_id)).first()
        if row is None:
            raise RiskError(404, 'rental_not_found', '找不到租借紀錄')
        if row[0] != unit_id:
            raise RiskError(400, 'rental_unit_mismatch', '租借與實體器材不一致')


def add_alert(db: Session, *, kind: str, severity: str, unit_id: int,
              rental_id: int | None, message: str, now: datetime) -> Alert:
    alert = Alert(alert_type=kind, severity=severity, unit_id=unit_id, rental_id=rental_id,
                  message=message, status='open', created_at=naive_utc(now))
    db.add(alert)
    db.flush()
    return alert


def existing_event(db: Session, kind: str, unit_id: int, rental_id: int | None, message: str | None = None) -> Alert | None:
    q = select(Alert).where(Alert.alert_type == kind, Alert.unit_id == unit_id, Alert.rental_id == rental_id)
    if message is not None:
        q = q.where(Alert.message == message)
    return db.scalars(q.order_by(Alert.alert_id).limit(1)).first()


def create_inspection(db: Session, data: InspectionCreate, policy: AlertPolicy,
                      now: datetime, request_key: str) -> Inspection:
    require_schema(db, 'inspections', 'alerts')
    values = data.model_dump()
    values['inspected_at'] = naive_utc(data.inspected_at)
    # SQLite unique key arbitrates concurrent submissions, including across processes.
    # The caller commits inspection and its alert together, or rolls both back.
    validate_target(db, data.unit_id, data.rental_id)
    statement = (sqlite_insert(Inspection).values(**values, request_key=request_key)
                 .on_conflict_do_nothing(index_elements=['request_key'])
                 .returning(Inspection.inspection_id))
    inserted_id = db.execute(statement).scalar_one_or_none()
    if inserted_id is None:
        item = db.scalars(select(Inspection).where(Inspection.request_key == request_key)).one()
        if any(getattr(item, key) != value for key, value in values.items()):
            raise RiskError(409, 'idempotency_conflict', '同一請求識別碼不可用於不同檢查內容')
        return item
    item = db.get(Inspection, inserted_id)
    if data.damage_level >= 2 or (data.damage_level == 1 and policy.damage_1):
        message = f'檢查 #{item.inspection_id}：損耗等級 {data.damage_level}；' + ('需人工檢查' if data.damage_level >= 2 else '輕微損耗')
        add_alert(db, kind='damage', severity=policy.damage_severity[data.damage_level], unit_id=data.unit_id,
                  rental_id=data.rental_id, message=message, now=now)
    return item


@contextmanager
def serialized_alert_session(engine: Engine):
    """Fresh SQLite transaction for background/event writers, never reuse a rental transaction.

    All deduplicating writers must follow this protocol (or an approved DB unique
    event key) for cross-process deduplication. Do not call inside a rental transaction.
    """
    if engine.dialect.name != 'sqlite':
        raise ValueError('此交易協定僅支援 SQLite')
    with Session(engine) as db:
        try:
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise


def scan_overdue(db: Session, now: datetime, policy: AlertPolicy, *, batch_size: int = 500) -> list[Alert]:
    """One bounded batch of previously unreported overdue rentals; repeat until empty."""
    if type(batch_size) is not int or not 1 <= batch_size <= 10000:
        raise ValueError('batch_size 必須介於 1 到 10000')
    require_schema(db, 'rentals', 'equipment_units', 'alerts')
    rentals = table(db, 'rentals')
    # UTC naive datetime in the shared SQLite contract. Dedup across all statuses.
    already_reported = select(Alert.alert_id).where(
        Alert.alert_type == 'overdue', Alert.rental_id == rentals.c.rental_id,
        Alert.unit_id == rentals.c.unit_id).exists()
    q = select(rentals.c.rental_id, rentals.c.unit_id, rentals.c.end_at).where(
        rentals.c.status == 'checked_out', rentals.c.end_at < naive_utc(now),
        ~already_reported).order_by(rentals.c.rental_id).limit(batch_size)
    result = []
    for rid, uid, end_at in db.execute(q).tuples().all():
        if not is_overdue(status='checked_out', end_at=utc_from_db(end_at), now=now):
            continue
        result.append(add_alert(db, kind='overdue', severity=policy.overdue_severity, unit_id=uid, rental_id=rid,
                                message=f'租借 #{rid} 已超過歸還期限', now=now))
    return result


def record_overlap(db: Session, *, unit_id: int, rental_id: int | None, event_key: str,
                   now: datetime, policy: AlertPolicy) -> Alert:
    """Called only after the rental module detects a conflict and ends its transaction."""
    if not isinstance(event_key, str) or not 1 <= len(event_key) <= 100 or not all(c.isascii() and (c.isalnum() or c in '-_') for c in event_key):
        raise RiskError(422, 'invalid_event_key', '衝突事件識別碼不合法')
    require_schema(db, 'alerts')
    validate_target(db, unit_id, rental_id)
    message = f'預約衝突事件：{event_key}'
    return existing_event(db, 'overlap', unit_id, rental_id, message) or add_alert(
        db, kind='overlap', severity=policy.overlap_severity, unit_id=unit_id,
        rental_id=rental_id, message=message, now=now)


def record_service_risk(db: Session, *, unit_id: int, service_cycle_key: str, data: RiskInput,
                        thresholds: dict[str, MaintenanceThresholds], now: datetime, policy: AlertPolicy):
    """Inputs come from confirmed external data; no guessed service history."""
    result = assess_risk(data, thresholds)
    if result.service_due:
        if not isinstance(service_cycle_key, str) or not 1 <= len(service_cycle_key) <= 100 or not all(c.isascii() and (c.isalnum() or c in '-_') for c in service_cycle_key):
            raise RiskError(422, 'invalid_service_cycle', '保養週期識別碼不合法')
        require_schema(db, 'alerts')
        validate_target(db, unit_id, None)
        message = f'保養門檻已超過；週期：{service_cycle_key}'
        if existing_event(db, 'service_due', unit_id, None, message) is None:
            add_alert(db, kind='service_due', severity=policy.service_severity, unit_id=unit_id,
                      rental_id=None, message=message, now=now)
    return result


def list_alerts(db: Session, policy: AlertPolicy) -> list[Alert]:
    require_schema(db, 'alerts', 'equipment_units', 'rentals')
    rows = list(db.scalars(select(Alert).order_by(Alert.alert_id.desc()).limit(policy.list_limit + 1)))
    if len(rows) > policy.list_limit:
        raise RiskError(503, 'pagination_required', '警示數量已超出列表上限，需確認分頁規格')
    return rows


def page_alerts(db: Session, policy: AlertPolicy, *, limit: int, before_id: int | None = None,
                alert_type: str | None = None, status: str | None = None,
                severity: str | None = None) -> tuple[list[Alert], int | None]:
    require_schema(db, 'alerts', 'equipment_units', 'rentals')
    limit = min(limit, policy.list_limit)
    query = select(Alert)
    if before_id is not None:
        query = query.where(Alert.alert_id < before_id)
    for column, value in ((Alert.alert_type, alert_type), (Alert.status, status), (Alert.severity, severity)):
        if value is not None:
            query = query.where(column == value)
    rows = list(db.scalars(query.order_by(Alert.alert_id.desc()).limit(limit + 1)))
    return rows[:limit], rows[limit - 1].alert_id if len(rows) > limit else None


def update_alert(db: Session, alert_id: int, data: AlertUpdate, policy: AlertPolicy) -> Alert:
    require_schema(db, 'alerts', 'equipment_units', 'rentals')
    item = db.get(Alert, alert_id)
    if item is None:
        raise RiskError(404, 'alert_not_found', '找不到警示')
    if data.status != item.status and data.status not in policy.transitions.get(item.status, frozenset()):
        raise RiskError(400, 'invalid_status_transition', '不允許此警示狀態轉換')
    # Compare-and-swap: a stale session must not overwrite a newer decision.
    previous = item.status
    changed = db.execute(update(Alert).where(Alert.alert_id == alert_id, Alert.status == previous)
                         .values(status=data.status).execution_options(synchronize_session=False))
    if changed.rowcount != 1:
        raise RiskError(400, 'invalid_status_transition', '警示狀態已變更，請重新查詢')
    db.refresh(item)
    return item

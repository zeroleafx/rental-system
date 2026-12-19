"""Adapted alert query and transition logic from feature/risks (744d1d4)."""
from collections.abc import Callable
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.models import Alert
from app.schemas.risks import AlertPage, AlertRead, AlertSeverityFilter, AlertStatus, AlertType
from app.services.transaction_service import begin_write_transaction

TRANSITIONS = {
    'open': frozenset({'investigating', 'resolved'}),
    'investigating': frozenset({'resolved'}),
    'resolved': frozenset(),
}


class RiskError(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


def unresolved_alerts():
    return Alert.status.in_(("open", "investigating"))


def list_alerts(db: Session, *, limit: int, cursor: int | None,
                status: AlertStatus | None, alert_type: AlertType | None,
                severity: AlertSeverityFilter | None = None,
                unresolved: bool = False, unit_id: int | None = None) -> AlertPage:
    query = select(Alert)
    if unresolved:
        query = query.where(unresolved_alerts())
    if status is not None:
        query = query.where(Alert.status == status)
    if alert_type is not None:
        query = query.where(Alert.alert_type == alert_type)
    if unit_id is not None:
        query = query.where(Alert.unit_id == unit_id)
    if severity is not None:
        query = query.where(Alert.severity == severity)
    total = db.scalar(query.with_only_columns(func.count(Alert.alert_id))) if unresolved else None
    if cursor is not None:
        query = query.where(Alert.alert_id < cursor)
    rows = list(db.scalars(query.order_by(Alert.alert_id.desc()).limit(limit + 1)))
    return AlertPage(items=[AlertRead.model_validate(row) for row in rows[:limit]],
                     next_cursor=rows[limit - 1].alert_id if len(rows) > limit else None,
                     **({"total": total} if unresolved else {}))


def update_alert(db: Session, alert_id: int, status: AlertStatus, *,
                 expected_status: AlertStatus, authorize: Callable[[], None] | None = None) -> AlertRead:
    # Serialize read/validate/write with the existing SQLite transaction strategy.
    try:
        begin_write_transaction(db)
        if authorize is not None:
            authorize()
        item = db.get(Alert, alert_id)
        if item is None:
            raise RiskError(404, 'alert_not_found', '找不到警示')
        if item.status != expected_status:
            raise RiskError(409, "alert_status_changed", "警示狀態已變更，請重新載入")
        if status != item.status and status not in TRANSITIONS[item.status]:
            raise RiskError(409, 'invalid_status_transition', '不允許此警示狀態轉換')
        item.status = status
        db.flush()
        result = AlertRead.model_validate(item)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise

"""Risk events share the caller's transaction; scanners own their transaction."""
import re

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models import Alert, Booking, Inspection, Rental
from app.services import availability_service as availability
from app.services.maintenance_risk_service import due_units
from app.services.risk_service import unresolved_alerts
from app.services.payment_guard_service import safely_expirable_booking_condition
from app.services.transaction_service import begin_write_transaction


def _record(db, *, kind, severity, unit_id, rental_id, message, match_message=False):
    # Caller holds BEGIN IMMEDIATE. Include resolved alerts in deduplication.
    query = select(Alert.alert_id).where(
        Alert.alert_type == kind, Alert.unit_id == unit_id,
        Alert.rental_id == rental_id,
    )
    if match_message:
        query = query.where(Alert.message == message)
    if db.scalar(query.limit(1)) is not None:
        return False
    db.add(Alert(alert_type=kind, severity=severity, unit_id=unit_id,
                 rental_id=rental_id, message=message, status='open'))
    db.flush()
    return True


def record_overdue(db: Session, rental: Rental, now):
    if rental.status != 'checked_out' or now <= rental.end_at:
        return False
    return _record(db, kind='overdue', severity='medium', unit_id=rental.unit_id,
                   rental_id=rental.rental_id, message='器材超過預定歸還期限')


_OVERDUE_BATCH_SIZE = 500


def _scan_overdue(db: Session, now):
    """Scan under the caller's write lock, without per-rental dedup queries."""
    already_reported = select(Alert.alert_id).where(
        Alert.alert_type == 'overdue',
        Alert.unit_id == Rental.unit_id,
        Alert.rental_id == Rental.rental_id,
    ).correlate(Rental).exists()
    candidates = select(Rental.rental_id, Rental.unit_id, Rental.end_at).where(
        Rental.status == 'checked_out', Rental.end_at < now, ~already_reported,
    ).order_by(Rental.rental_id)
    last_id = None
    created = 0
    while True:
        page = candidates.limit(_OVERDUE_BATCH_SIZE)
        if last_id is not None:
            page = page.where(Rental.rental_id > last_id)
        rows = db.execute(page).all()
        if not rows:
            return created

        # SQLite can compare legacy timestamp strings with different precision
        # lexically. Preserve record_overdue's strict Python time boundary.
        alerts = [
            Alert(alert_type='overdue', severity='medium', unit_id=unit_id,
                  rental_id=rental_id, message='器材超過預定歸還期限', status='open')
            for rental_id, unit_id, end_at in rows if end_at < now
        ]
        db.add_all(alerts)
        db.flush()
        created += len(alerts)
        # Advance even when every row in this page was excluded by Python.
        last_id = rows[-1].rental_id


def record_damage(db: Session, inspection: Inspection):
    if inspection.damage_level < 2:
        return False
    # One alert per actual inspection, not per unit or maintenance cycle.
    return _record(db, kind='damage', severity='high' if inspection.damage_level == 3 else 'medium',
                   unit_id=inspection.unit_id, rental_id=inspection.rental_id,
                   message=f'器材損耗等級 {inspection.damage_level}；檢查 ID：{inspection.inspection_id}',
                   match_message=True)


_OVERLAP_PAIR = re.compile(r'有效租借時段重疊：(\d+) / (\d+)')


def resolve_finished_rentals(db: Session):
    """Close overdue and overlap alerts once a rental involved has ended.

    Returned and canceled rentals never become active again and their period
    is never edited, so the condition cannot come back after closing. The
    caller holds the write lock and commits.
    """
    db.flush()
    involved = {}
    for alert in db.scalars(select(Alert).where(
            Alert.alert_type.in_(('overdue', 'overlap')), unresolved_alerts())):
        pair = _OVERLAP_PAIR.fullmatch(alert.message) if alert.alert_type == 'overlap' else None
        involved[alert] = {int(i) for i in pair.groups()} if pair else {alert.rental_id}
    rental_ids = sorted({i for ids in involved.values() for i in ids if i is not None})
    ended = set()
    for start in range(0, len(rental_ids), 500):  # stay below SQLite's variable limit
        ended.update(db.scalars(select(Rental.rental_id).where(
            Rental.rental_id.in_(rental_ids[start:start + 500]),
            Rental.status.in_(('returned', 'canceled')))))
    for alert, ids in involved.items():
        if ids & ended:
            alert.status = 'resolved'
    db.flush()


def scan_risks(db: Session):
    """Scan persisted occupancy only, never create alerts for rejected requests."""
    try:
        begin_write_transaction(db)
        now = availability.utc_now()
        resolve_finished_rentals(db)
        overdue = _scan_overdue(db, now)
        overlap = 0
        active = or_(Rental.status == 'checked_out', and_(
            Rental.status.in_(availability.OCCUPYING_RENTAL_STATUSES),
            Booking.status.in_(availability.OCCUPYING_BOOKING_STATUSES),
            ~safely_expirable_booking_condition(now),
        ))
        # Use a subquery to apply the same occupancy rule to both sides.
        occupied = select(Rental.rental_id, Rental.unit_id, Rental.start_at,
                          Rental.end_at).join(Booking).where(active).subquery()
        left, right = occupied.alias('left_rental'), occupied.alias('right_rental')
        pairs = select(left.c.rental_id, right.c.rental_id, left.c.unit_id).join(
            right, and_(left.c.unit_id == right.c.unit_id,
                        left.c.rental_id < right.c.rental_id,
                        left.c.start_at < right.c.end_at,
                        right.c.start_at < left.c.end_at))
        for first, second, unit in db.execute(pairs):
            overlap += _record(db, kind='overlap', severity='medium', unit_id=unit,
                               rental_id=first, message=f'有效租借時段重疊：{first} / {second}',
                               match_message=True)
        service_due = 0
        for unit_id, maintenance_id in due_units(db, now):
            service_due += _record(db, kind='service_due', severity='medium', unit_id=unit_id,
                                   rental_id=None, message=f'器材超過保養門檻；保養 ID：{maintenance_id}',
                                   match_message=True)
        db.commit()
        return {'overdue_created': overdue, 'overlap_created': overlap, 'service_due_created': service_due}
    except Exception:
        db.rollback()
        raise

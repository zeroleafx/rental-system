"""Risk events share the caller's transaction; scanners own their transaction."""
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models import Alert, Booking, Inspection, Rental
from app.services import availability_service as availability
from app.services.maintenance_risk_service import due_units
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


def record_damage(db: Session, inspection: Inspection):
    if inspection.damage_level < 2:
        return False
    # One alert per actual inspection, not per unit or maintenance cycle.
    return _record(db, kind='damage', severity='high' if inspection.damage_level == 3 else 'medium',
                   unit_id=inspection.unit_id, rental_id=inspection.rental_id,
                   message=f'器材損耗等級 {inspection.damage_level}；檢查 ID：{inspection.inspection_id}',
                   match_message=True)


def scan_risks(db: Session):
    """Scan persisted occupancy only, never create alerts for rejected requests."""
    try:
        begin_write_transaction(db)
        now = availability.utc_now()
        overdue = overlap = 0
        for rental in db.scalars(select(Rental).where(
            Rental.status == 'checked_out', Rental.end_at < now
        )).all():
            overdue += record_overdue(db, rental, now)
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

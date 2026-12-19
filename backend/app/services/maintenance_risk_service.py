"""Physical servicing records and evidence-based risk projection."""
from datetime import timezone

from sqlalchemy import literal, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from app.models import Equipment, EquipmentMaintenancePolicy, EquipmentUnit, Inspection, MaintenancePolicy, MaintenanceRecord, Rental, RentalEvent
from app.schemas.maintenance_risks import EquipmentPolicyRead, PolicyRead, RecordPage, RecordRead, RiskAssessment
from app.services import availability_service
from app.services.risk_rules import MaintenanceThresholds, RiskInput, assess_risk
from app.services.risk_service import RiskError
from app.services.transaction_service import begin_write_transaction
from app.services.user_service import UserIdentityError, sync_authenticated_user


def get_unit(db, unit_id):
    unit = db.get(EquipmentUnit, unit_id)
    if unit is None:
        raise RiskError(404, "equipment_unit_not_found", "找不到實體器材")
    return unit


def actor_id(db, identity):
    try:
        return sync_authenticated_user(db, identity).id
    except UserIdentityError as exc:
        raise RiskError(409, "user_identity_conflict", str(exc)) from exc


def list_policies(db):
    rows = db.scalars(select(MaintenancePolicy).order_by(MaintenancePolicy.category))
    return [PolicyRead.model_validate(row) for row in rows]


def put_policy(db, category, data, identity):
    try:
        begin_write_transaction(db)
        if db.scalar(select(Equipment.equipment_id).where(Equipment.category == category).limit(1)) is None:
            raise RiskError(404, "equipment_category_not_found", "找不到器材分類")
        actor = actor_id(db, identity)
        row = db.get(MaintenancePolicy, category)
        if row is None:
            row = MaintenancePolicy(category=category)
            db.add(row)
        row.calendar_days = data.calendar_days
        row.usage_days = data.usage_days
        row.updated_by = actor
        row.updated_at = availability_service.utc_now()
        # Older clients may initialize models that have no policy of their own.
        db.execute(insert(EquipmentMaintenancePolicy).from_select(
            ["equipment_id", "calendar_days", "usage_days", "updated_by", "updated_at"],
            select(Equipment.equipment_id, literal(row.calendar_days), literal(row.usage_days),
                   literal(actor), literal(row.updated_at)).where(Equipment.category == category),
        ).on_conflict_do_nothing(index_elements=["equipment_id"]))
        db.flush()
        result = PolicyRead.model_validate(row)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def model_policy_read(equipment, policy):
    return PolicyRead(
        category=equipment.category, calendar_days=policy.calendar_days, usage_days=policy.usage_days,
        updated_by=policy.updated_by, updated_at=policy.updated_at,
    ) if policy else None


def equipment_policy_read(equipment, policy):
    return EquipmentPolicyRead(equipment_id=equipment.equipment_id, name=equipment.name,
                               category=equipment.category, policy=model_policy_read(equipment, policy))


def list_equipment_policies(db):
    rows = db.execute(select(Equipment, EquipmentMaintenancePolicy).outerjoin(EquipmentMaintenancePolicy)
                      .order_by(Equipment.category, Equipment.name, Equipment.equipment_id))
    return [equipment_policy_read(equipment, policy) for equipment, policy in rows]


def put_equipment_policy(db, equipment_id, data, identity):
    try:
        begin_write_transaction(db)
        equipment = db.get(Equipment, equipment_id)
        if equipment is None:
            raise RiskError(404, "equipment_not_found", "找不到器材型號")
        actor = actor_id(db, identity)
        row = db.get(EquipmentMaintenancePolicy, equipment_id)
        if row is None:
            row = EquipmentMaintenancePolicy(equipment_id=equipment_id)
            db.add(row)
        row.calendar_days = data.calendar_days
        row.usage_days = data.usage_days
        row.updated_by = actor
        row.updated_at = availability_service.utc_now()
        result = equipment_policy_read(equipment, row)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def delete_equipment_policy(db, equipment_id):
    """Stop service reminders for one model; existing alerts and records are kept."""
    try:
        begin_write_transaction(db)
        equipment = db.get(Equipment, equipment_id)
        if equipment is None:
            raise RiskError(404, "equipment_not_found", "找不到器材型號")
        row = db.get(EquipmentMaintenancePolicy, equipment_id)
        if row is not None:
            db.delete(row)
        result = equipment_policy_read(equipment, None)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def latest_record(db, unit_id):
    return db.scalar(select(MaintenanceRecord).where(MaintenanceRecord.unit_id == unit_id)
                     .order_by(MaintenanceRecord.serviced_at.desc(), MaintenanceRecord.maintenance_id.desc()).limit(1))


def list_records(db, unit_id, limit, cursor):
    get_unit(db, unit_id)
    query = select(MaintenanceRecord).where(MaintenanceRecord.unit_id == unit_id)
    if cursor is not None:
        query = query.where(MaintenanceRecord.maintenance_id < cursor)
    rows = list(db.scalars(query.order_by(MaintenanceRecord.maintenance_id.desc()).limit(limit + 1)))
    return RecordPage(items=[RecordRead.model_validate(row) for row in rows[:limit]],
                      next_cursor=rows[limit - 1].maintenance_id if len(rows) > limit else None)


def add_record(db, unit_id, data, identity):
    try:
        begin_write_transaction(db)
        unit = get_unit(db, unit_id)
        now = availability_service.utc_now()
        serviced = data.serviced_at.astimezone(timezone.utc).replace(tzinfo=None)
        previous = db.scalar(select(MaintenanceRecord).where(
            MaintenanceRecord.unit_id == unit_id, MaintenanceRecord.serviced_at == serviced))
        if previous is not None:
            # Exact replay of the same actor/content only; no new mutation.
            actor = actor_id(db, identity)
            if previous.notes != data.notes or previous.performed_by != actor:
                raise RiskError(409, "maintenance_record_conflict", "此保養時間已有不同紀錄")
            result = RecordRead.model_validate(previous)
            db.rollback()
            return result
        if unit.unit_status != "maintenance" or unit.maintenance_started_at is None:
            raise RiskError(409, "maintenance_record_not_allowed", "器材必須在已知維護週期中")
        if serviced < unit.maintenance_started_at or serviced > now:
            raise RiskError(422, "invalid_service_time", "保養時間必須在本次維護開始後且不得晚於現在")
        last = latest_record(db, unit_id)
        if last is not None and serviced <= last.serviced_at:
            raise RiskError(409, "maintenance_record_conflict", "保養時間必須晚於最近紀錄")
        if db.scalar(select(Rental.rental_id).where(
                Rental.unit_id == unit_id, Rental.status == "checked_out").limit(1)) is not None:
            raise RiskError(409, "maintenance_record_not_allowed", "器材尚未歸還")
        # Actual use after the claimed service time makes backdating unsafe.
        if db.scalar(select(RentalEvent.event_id).join(Rental).where(
                Rental.unit_id == unit_id,
                RentalEvent.event_type.in_(("checked_out", "returned")),
                RentalEvent.occurred_at > serviced).limit(1)) is not None:
            raise RiskError(409, "invalid_service_time", "保養時間早於已記錄的實際租借活動")
        row = MaintenanceRecord(unit_id=unit_id, performed_by=actor_id(db, identity),
                                serviced_at=serviced, notes=data.notes)
        db.add(row)
        db.flush()
        result = RecordRead.model_validate(row)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def actual_usage_days(db, unit_id, baseline, now):
    """Return None on incomplete or contradictory physical occupancy evidence."""
    if baseline is None or baseline > now:
        return None
    rentals = db.scalars(select(Rental).where(Rental.unit_id == unit_id)).all()
    events = db.execute(select(RentalEvent.rental_id, RentalEvent.event_type, RentalEvent.occurred_at)
                        .join(Rental).where(Rental.unit_id == unit_id,
                                           RentalEvent.event_type.in_(("checked_out", "returned"))))
    by_rental = {}
    for rid, kind, when in events:
        by_rental.setdefault(rid, {}).setdefault(kind, []).append(when)
    intervals = []
    for rental in rentals:
        evidence = by_rental.get(rental.rental_id, {})
        starts, ends = evidence.get("checked_out", []), evidence.get("returned", [])
        if rental.status not in ("checked_out", "returned"):
            if starts or ends:
                return None
            continue
        # A single trustworthy return before baseline proves no post-service use.
        if rental.status == "returned" and len(ends) == 1 and ends[0] <= baseline:
            if not starts or (len(starts) == 1 and starts[0] <= ends[0]):
                continue
        if len(starts) != 1 or (rental.status == "returned" and len(ends) != 1):
            return None
        if rental.status == "checked_out" and ends:
            return None
        start, end = starts[0], ends[0] if ends else now
        if start > end or end > now:
            return None
        if end > baseline:
            intervals.append((max(start, baseline), end))
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return int(sum((end - start).total_seconds() for start, end in merged) // 86400)


def assessment(db, unit_id, now=None):
    unit = get_unit(db, unit_id)
    now = now if now is not None else availability_service.utc_now()
    equipment = db.get(Equipment, unit.equipment_id)
    category = equipment.category
    policy = db.get(EquipmentMaintenancePolicy, unit.equipment_id)
    last = latest_record(db, unit_id)
    baseline = last.serviced_at if last is not None else None
    calendar = (now - baseline).days if baseline is not None and baseline <= now else None
    usage = actual_usage_days(db, unit_id, baseline, now)
    inspections = db.scalars(select(Inspection).where(Inspection.unit_id == unit_id)
                            .order_by(Inspection.inspected_at.desc(), Inspection.inspection_id.desc())).all()
    recent = inspections[0].damage_level if inspections else None
    maximum = max((row.damage_level for row in inspections), default=None)
    # Damage found before the latest service stops raising the level only once the
    # unit has been inspected again; a service record alone proves nothing.
    since_service = [row.damage_level for row in inspections
                     if baseline is not None and row.inspected_at >= baseline]
    current_maximum = max(since_service, default=maximum)
    policies = {category: MaintenanceThresholds(policy.calendar_days, policy.usage_days)} if policy else {}
    result = assess_risk(RiskInput(category, calendar, usage, recent, current_maximum, unit.unit_status), policies)
    return RiskAssessment(unit_id=unit_id, equipment_name=equipment.name, asset_tag=unit.asset_tag,
                          category=category, unit_status=unit.unit_status,
                          as_of=now.replace(tzinfo=timezone.utc), maintenance_id=last.maintenance_id if last else None,
                          maintenance_cycle=unit.maintenance_cycle,
                          maintenance_started_at=(unit.maintenance_started_at.replace(tzinfo=timezone.utc)
                                                  if unit.maintenance_started_at is not None else None),
                          last_serviced_at=baseline.replace(tzinfo=timezone.utc) if baseline else None,
                          calendar_days_since_service=calendar, usage_days_since_service=usage,
                          recent_damage=recent, historical_max_damage=maximum,
                          policy=model_policy_read(equipment, policy),
                          level=result.level, reasons=result.reasons, missing=result.missing,
                          service_due=result.service_due, recommendation=result.recommendation)


def due_units(db: Session, now):
    # Only units with a real baseline and a configured model can be due.
    ids = db.scalars(select(EquipmentUnit.unit_id)
                     .join(EquipmentMaintenancePolicy, EquipmentMaintenancePolicy.equipment_id == EquipmentUnit.equipment_id)
                     .where(EquipmentUnit.unit_status != "retired",
                            select(MaintenanceRecord.maintenance_id).where(
                                MaintenanceRecord.unit_id == EquipmentUnit.unit_id).exists())).all()
    for unit_id in ids:
        value = assessment(db, unit_id, now)
        if value.service_due and value.maintenance_id is not None:
            yield unit_id, value.maintenance_id

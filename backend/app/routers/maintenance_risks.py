"""Maintenance policy, service record and risk assessment API."""
from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from app.auth.dependencies import require_permission
from app.auth.schemas import AuthenticatedUser
from app.database import get_db
from app.routers.risks import RisksRoute
from app.schemas.maintenance_risks import EquipmentPolicyRead, PolicyRead, PolicyWrite, RecordPage, RecordRead, RecordWrite, RiskAssessment
from app.services import maintenance_risk_service as service

router = APIRouter(prefix="/api/v1", tags=["maintenance-risks"], route_class=RisksRoute,
                   dependencies=[Depends(require_permission("view_risks"))])


@router.get("/maintenance-policies", response_model=list[PolicyRead])
def get_policies(db: Session = Depends(get_db)):
    return service.list_policies(db)


@router.get("/equipment-maintenance-policies", response_model=list[EquipmentPolicyRead])
def get_equipment_policies(db: Session = Depends(get_db)):
    return service.list_equipment_policies(db)


@router.put("/equipment-maintenance-policies/{equipment_id}", response_model=EquipmentPolicyRead)
def put_equipment_policy(
    data: PolicyWrite,
    equipment_id: int = Path(ge=1, le=2**63 - 1),
    identity: AuthenticatedUser = Depends(require_permission("manage_risks")),
    db: Session = Depends(get_db),
):
    return service.put_equipment_policy(db, equipment_id, data, identity)


@router.delete("/equipment-maintenance-policies/{equipment_id}", response_model=EquipmentPolicyRead,
               dependencies=[Depends(require_permission("manage_risks"))])
def delete_equipment_policy(equipment_id: int = Path(ge=1, le=2**63 - 1), db: Session = Depends(get_db)):
    return service.delete_equipment_policy(db, equipment_id)


@router.put("/maintenance-policies/{category}", response_model=PolicyRead)
def put_policy(data: PolicyWrite,
               category: str = Path(min_length=1, max_length=100),
               identity: AuthenticatedUser = Depends(require_permission("manage_risks")),
               db: Session = Depends(get_db)):
    return service.put_policy(db, category, data, identity)


@router.get("/equipment-units/{unit_id}/maintenance-records", response_model=RecordPage)
def get_records(unit_id: int = Path(ge=1, le=2**63-1),
                limit: int = Query(50, ge=1, le=100),
                cursor: int | None = Query(None, ge=1, le=2**63-1),
                db: Session = Depends(get_db)):
    return service.list_records(db, unit_id, limit, cursor)


@router.post("/equipment-units/{unit_id}/maintenance-records", response_model=RecordRead,
             dependencies=[Depends(require_permission("view_products_inventory")),
                           Depends(require_permission("update_equipment"))])
def post_record(data: RecordWrite, unit_id: int = Path(ge=1, le=2**63-1),
                identity: AuthenticatedUser = Depends(require_permission("manage_risks")),
                db: Session = Depends(get_db)):
    return service.add_record(db, unit_id, data, identity)


@router.get("/equipment-units/{unit_id}/risk-assessment", response_model=RiskAssessment)
def get_assessment(unit_id: int = Path(ge=1, le=2**63-1), db: Session = Depends(get_db)):
    return service.assessment(db, unit_id)

"""Router factory: requires the team's real admin dependency and approved policy.
No default auth bypass, global exception handler, or automatic router registration.
"""
from collections.abc import Callable
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from uuid import UUID
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.database import get_db
from risk_reference.schemas import InspectionCreate, InspectionRead, AlertRead, AlertUpdate, AlertPage, AlertStatus, AlertType
from risk_reference.service import AlertPolicy, RiskError, create_inspection, list_alerts, page_alerts, update_alert


def error(status: int, code: str, message: str, headers=None):
    return JSONResponse(status_code=status, content={'error_code': code, 'message': message, 'details': {}}, headers={"Cache-Control": "no-store", **(headers or {})})


class RisksRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def handler(request: Request):
            try:
                response = await handle(request)
                response.headers["Cache-Control"] = "no-store"
                return response
            except RequestValidationError:
                return error(422, 'validation_error', '輸入欄位格式不符')
            except RiskError as exc:
                return error(exc.status, exc.code, exc.message)
            except HTTPException as exc:
                if exc.status_code == 401:
                    return error(401, 'unauthenticated', '請先登入')
                if exc.status_code == 403:
                    return error(403, 'forbidden', '權限不足')
                return error(exc.status_code, 'request_rejected', '請求遭拒絕')
            except SQLAlchemyError:
                return error(500, 'database_error', '資料庫操作失敗')
        return handler


def require_risk_write_header(x_auth_request: str | None = Header(default=None)):
    # Same candidate CSRF contract as main's auth.require_request_header.
    if x_auth_request != '1':
        raise HTTPException(403)


def create_risks_router(*, require_admin: Callable, policy: AlertPolicy, db_dependency: Callable = get_db,
                        require_write_header: Callable = require_risk_write_header) -> APIRouter:
    if not callable(require_admin) or not callable(require_write_header):
        raise ValueError('必須提供小組正式管理員權限驗證函式')
    router = APIRouter(prefix='/api/v1', tags=['risks'], route_class=RisksRoute,
                       dependencies=[Depends(require_admin)])

    @router.post('/inspections', response_model=InspectionRead, status_code=201,
                 dependencies=[Depends(require_write_header)])
    def post_inspection(data: InspectionCreate, idempotency_key: UUID = Header(),
                        db: Session = Depends(db_dependency)):
        try:
            item = create_inspection(db, data, policy, datetime.now(timezone.utc), str(idempotency_key))
            response = InspectionRead.model_validate(item)
            db.commit()
            return response
        except Exception:
            db.rollback()
            raise

    @router.get('/alerts', response_model=list[AlertRead])
    def get_alerts(db: Session = Depends(db_dependency)):
        return [AlertRead.model_validate(item) for item in list_alerts(db, policy)]

    @router.get('/alerts/page', response_model=AlertPage)
    def get_alert_page(limit: int = Query(default=50, ge=1, le=100),
                       before_id: int | None = Query(default=None, ge=1, le=2**63-1),
                       alert_type: AlertType | None = None, status: AlertStatus | None = None,
                       severity: str | None = Query(default=None, min_length=1, max_length=50),
                       db: Session = Depends(db_dependency)):
        rows, cursor = page_alerts(db, policy, limit=limit, before_id=before_id,
                                   alert_type=alert_type, status=status, severity=severity)
        return AlertPage(items=[AlertRead.model_validate(item) for item in rows], next_before_id=cursor)

    @router.patch('/alerts/{alert_id}', response_model=AlertRead,
                  dependencies=[Depends(require_write_header)])
    def patch_alert(data: AlertUpdate, alert_id: int = Path(ge=1, le=2**63-1), db: Session = Depends(db_dependency)):
        try:
            response = AlertRead.model_validate(update_alert(db, alert_id, data, policy))
            db.commit()
            return response
        except Exception:
            db.rollback()
            raise
    return router

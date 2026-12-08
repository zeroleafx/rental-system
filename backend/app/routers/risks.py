"""Authenticated alert management, without a second inspection writer."""
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.auth.dependencies import require_permission
from app.database import get_db
from app.schemas.risks import AlertPage, AlertRead, AlertStatus, AlertType, AlertUpdate
from app.services.risk_events import scan_risks
from app.services.risk_service import RiskError, list_alerts, update_alert


class RisksRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            headers = {'Cache-Control': 'no-store'}
            try:
                response = await handler(request)
                response.headers.update(headers)
                return response
            except HTTPException as exc:
                if isinstance(exc.detail, dict) and 'error_code' in exc.detail:
                    return JSONResponse(exc.detail, status_code=exc.status_code,
                                        headers={**(exc.headers or {}), **headers})
                raise
            except RequestValidationError:
                status, code, message = 422, 'validation_error', '輸入欄位格式不符'
            except RiskError as exc:
                status, code, message = exc.status, exc.code, exc.message
            except SQLAlchemyError:
                status, code, message = 503, 'database_unavailable', '資料庫操作失敗'
            return JSONResponse({'error_code': code, 'message': message, 'details': {}},
                                status_code=status, headers=headers)
        return handle


router = APIRouter(prefix='/api/v1/alerts', tags=['risks'], route_class=RisksRoute,
                   dependencies=[Depends(require_permission('view_risks'))])


@router.get('', response_model=AlertPage)
def get_alerts(db: Session = Depends(get_db), limit: int = Query(50, ge=1, le=100),
               cursor: int | None = Query(None, ge=1, le=2**63-1),
               status: AlertStatus | None = None, alert_type: AlertType | None = None):
    return list_alerts(db, limit=limit, cursor=cursor, status=status, alert_type=alert_type)


@router.patch('/{alert_id}', response_model=AlertRead,
              dependencies=[Depends(require_permission('manage_risks'))])
def patch_alert(data: AlertUpdate, alert_id: int = Path(ge=1, le=2**63-1),
                db: Session = Depends(get_db)):
    return update_alert(db, alert_id, data.status)


@router.post('/scan', response_model=dict[str, int],
             dependencies=[Depends(require_permission('manage_risks'))])
def post_scan(db: Session = Depends(get_db)):
    return scan_risks(db)

"""Browser-visible identity summary, never an authorization input."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel

from app.auth.dependencies import get_current_user
from app.auth.schemas import AuthenticatedUser, UserRole


class SessionRead(BaseModel):
    username: str
    role: UserRole
    permissions: list[str]


class SessionRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except HTTPException as exc:
                if isinstance(exc.detail, dict) and "error_code" in exc.detail:
                    return JSONResponse(
                        status_code=exc.status_code,
                        content=exc.detail,
                        headers={"Cache-Control": "no-store"},
                    )
                raise

        return handle


router = APIRouter(prefix="/api/v1/auth", tags=["auth"], route_class=SessionRoute)


@router.get("/me", response_model=SessionRead)
def session_summary(
    response: Response,
    user: AuthenticatedUser = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "no-store"
    return SessionRead(
        username=user.username,
        role=user.role,
        permissions=sorted(user.permissions),
    )

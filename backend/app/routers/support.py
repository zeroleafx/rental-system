"""Customer support chat: FAQ bot, handoff to humans, and the agent desk."""
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth.dependencies import require_permission, require_roles
from app.auth.schemas import AuthenticatedUser, UserRole
from app.database import get_db
from app.auth.attempts import attempt_limits
from app.services import support_service
from app.services.rental_service import BookingServiceError


class SupportRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await handle(request)
            except RequestValidationError:
                return JSONResponse(status_code=422, content={
                    "error_code": "validation_error", "message": "客服訊息格式錯誤", "details": {}})
            except BookingServiceError as exc:
                return JSONResponse(status_code=exc.status_code, content={
                    "error_code": exc.error_code, "message": exc.message, "details": {}})
            except HTTPException as exc:
                if isinstance(exc.detail, dict) and "error_code" in exc.detail:
                    return JSONResponse(status_code=exc.status_code, content=exc.detail)
                raise

        return handler


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BotQuestion(Strict):
    message: str = Field(max_length=support_service.MAX_BODY)


class BotAnswer(BaseModel):
    answer: str
    suggestions: list[str]
    handoff_suggested: bool


class TranscriptLine(Strict):
    sender: Literal["customer", "bot"]
    body: str = Field(max_length=support_service.MAX_BODY)


class HandoffRequest(Strict):
    transcript: list[TranscriptLine] = Field(default_factory=list, max_length=50)
    message: str | None = Field(default=None, max_length=support_service.MAX_BODY)


class MessageRequest(Strict):
    body: str = Field(max_length=support_service.MAX_BODY)


class MessageRead(BaseModel):
    message_id: int
    sender: Literal["customer", "bot", "agent", "system"]
    body: str
    agent_name: str | None
    created_at: datetime


class ConversationRead(BaseModel):
    conversation_id: int
    status: Literal["waiting", "active", "closed"]
    username: str | None
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None
    messages: list[MessageRead]


class CurrentConversation(BaseModel):
    conversation: ConversationRead | None


class ConversationSummary(BaseModel):
    conversation_id: int
    status: Literal["waiting", "active", "closed"]
    username: str
    updated_at: datetime
    last_message: str
    awaiting_reply: bool


DatabaseSession = Annotated[Session, Depends(get_db)]
CustomerIdentity = Annotated[AuthenticatedUser, Depends(require_roles(UserRole.CUSTOMER))]
AgentIdentity = Annotated[AuthenticatedUser, Depends(require_permission("handle_support"))]
ConversationId = Annotated[int, Path(ge=1, le=2**63 - 1)]

router = APIRouter(prefix="/api/v1/support", tags=["support"], route_class=SupportRoute)
admin_router = APIRouter(prefix="/api/v1/admin/support", tags=["support"], route_class=SupportRoute)


@router.post("/bot", response_model=BotAnswer, summary="詢問客服機器人（公開）")
def ask_bot(payload: BotQuestion, request: Request):
    attempt_limits(request).check("support_bot", request.client.host if request.client else "local", 30)
    return support_service.answer(payload.message)


@router.get("/faq", response_model=list[str], summary="常見問題")
def faq():
    return list(support_service.SUGGESTIONS)


@router.get("/conversation", response_model=CurrentConversation, summary="目前的真人客服對話")
def my_conversation(identity: CustomerIdentity, db: DatabaseSession):
    return {"conversation": support_service.current_conversation(db, identity)}


@router.post("/conversation", response_model=ConversationRead, summary="轉真人客服")
def handoff(request: Request, payload: HandoffRequest, identity: CustomerIdentity, db: DatabaseSession):
    attempt_limits(request).check("handoff", str(identity.user_id), 6)
    return support_service.start_conversation(db, identity, payload.transcript, payload.message)


@router.post("/conversation/messages", response_model=ConversationRead, summary="傳訊息給客服")
def send_message(request: Request, payload: MessageRequest, identity: CustomerIdentity, db: DatabaseSession):
    attempt_limits(request).check("send_message", str(identity.user_id), 30)
    return support_service.customer_message(db, identity, payload.body)


@router.post("/conversation/close", response_model=ConversationRead, summary="結束客服對話")
def close_mine(identity: CustomerIdentity, db: DatabaseSession):
    return support_service.customer_close(db, identity)


@admin_router.get("/conversations", response_model=list[ConversationSummary], summary="客服對話列表")
def list_conversations(identity: AgentIdentity, db: DatabaseSession,
                       status: Annotated[Literal["open", "closed"], Query()] = "open"):
    return support_service.list_conversations(db, status)


@admin_router.get("/conversations/{conversation_id}", response_model=ConversationRead, summary="客服對話")
def get_conversation(conversation_id: ConversationId, identity: AgentIdentity, db: DatabaseSession):
    return support_service.get_conversation(db, conversation_id)


@admin_router.post("/conversations/{conversation_id}/messages", response_model=ConversationRead,
                   summary="客服回覆")
def reply(request: Request, conversation_id: ConversationId, payload: MessageRequest, identity: AgentIdentity,
          db: DatabaseSession):
    attempt_limits(request).check("reply", str(identity.user_id), 60)
    return support_service.agent_message(db, identity, conversation_id, payload.body)


@admin_router.post("/conversations/{conversation_id}/close", response_model=ConversationRead,
                   summary="結束客服對話")
def close(conversation_id: ConversationId, identity: AgentIdentity, db: DatabaseSession):
    return support_service.agent_close(db, identity, conversation_id)

"""Customer support: a rule-based FAQ bot with handoff to human agents.

The bot answers from a fixed FAQ by keyword matching; it never sees or
changes bookings. When it cannot help, or the customer asks for a person,
the customer opens a conversation that admins with ``handle_support``
answer from the back office. Customers poll their open conversation.
"""

import re
import unicodedata

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import AuthenticatedUser, UserRole
from app.models import SupportConversation, SupportMessage, User
from app.services import availability_service
from app.services.rental_service import BookingServiceError
from app.services.transaction_service import begin_write_transaction
from app.services.user_service import UserIdentityError, sync_authenticated_user

MAX_BODY = 1000
MAX_TRANSCRIPT = 20
MAX_MESSAGES = 300
OPEN_STATUSES = ("waiting", "active")

HANDOFF_WORDS = ("真人", "人工", "客服人員", "專人", "找人", "轉接", "agent", "human")

# (id, quick question shown as a chip, keywords, answer)
FAQ = (
    ("book", "怎麼預約器材？", ("預約", "租借", "怎麼租", "借器材", "下單", "租"),
     "在「瀏覽器材」選擇器材與租借時段後送出預約即可。預約成功後會進入待付款，可在「我的預約」查看。"),
    ("price", "租金怎麼計算？", ("租金", "價格", "費用", "多少錢", "計費", "收費", "價錢"),
     "租金依租借時數計算，金額會在預約時顯示，並以預約當下的價格為準。"),
    ("pay", "要怎麼付款？", ("付款", "付錢", "繳費", "信用卡", "綠界", "ecpay", "刷卡"),
     "預約後在「我的預約」打開該筆預約，按「前往綠界付款」，以信用卡付款。付款完成後預約會自動確認。"),
    ("deadline", "付款期限多久？", ("期限", "逾期", "過期", "多久內", "來不及", "expired"),
     "預約成立後需在付款期限內完成付款，期限顯示在預約詳情中。逾期未付款的預約會自動取消並釋放器材。"),
    ("stuck", "付款視窗關掉了怎麼辦？", ("關掉", "關閉", "付款確認中", "卡住", "白畫面", "沒反應", "重新付款"),
     "在預約詳情按「向綠界查詢付款結果」；若沒有付款，按「放棄這次付款」後就能重新付款或取消預約。若舊的付款頁之後仍被付款，系統會自動退款。"),
    ("cancel", "怎麼取消預約？", ("取消", "不租", "不要了", "退訂"),
     "未付款的預約可在預約詳情直接取消。已付款的預約需提出取消申請，由店家審核；核准後會退款並取消預約。已借出的預約無法取消。"),
    ("refund", "退款多久會到？", ("退款", "退費", "退刷", "錢退"),
     "取消申請核准後，信用卡付款會直接退刷，實際入帳時間依發卡銀行作業而定。"),
    ("pickup", "要去哪裡取件？", ("取件", "取貨", "借出", "領取", "拿器材", "到店"),
     "請依預約時間到店取件，店員確認後會辦理借出。取件地點與營業時間請洽真人客服。"),
    ("return", "怎麼歸還器材？", ("歸還", "還器材", "還機", "退還", "逾時", "晚還"),
     "請在租借結束前將器材帶回店內，由店員檢查後辦理歸還。若可能延遲歸還，請先聯絡真人客服。"),
    ("account", "忘記密碼或想改帳號？", ("密碼", "帳號", "登入", "註冊", "使用者名稱", "改名"),
     "登入後可在帳戶頁修改使用者名稱與密碼。若無法登入，請轉真人客服協助。"),
)
SUGGESTIONS = tuple(question for _, question, _, _ in FAQ[:6])
FALLBACK = "抱歉，我還不太懂這個問題。你可以換個說法，或按「轉真人客服」由專人協助。"


def _normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).lower()
    return re.sub(r"\s+", "", value)


def _keyword_weights():
    """A keyword counts less the more FAQ entries mention it (預約, 付款 ...)."""
    corpus = [_normalize(question + entry_answer) for _, question, _, entry_answer in FAQ]
    weights = {}
    for _, _, keywords, _ in FAQ:
        for word in keywords:
            word = _normalize(word)
            mentions = max(1, sum(word in text for text in corpus))
            weights[word] = len(word) / mentions
    return weights


def answer(message: str) -> dict:
    """Pick the FAQ entry whose keywords match the message best."""
    text = _normalize(message)
    if not text:
        return {"answer": "請輸入你的問題。", "suggestions": list(SUGGESTIONS), "handoff_suggested": False}
    if any(word in text for word in HANDOFF_WORDS):
        return {"answer": "沒問題，按下方「轉真人客服」就會由專人回覆你。",
                "suggestions": [], "handoff_suggested": True}
    best, best_score = None, 0
    for entry in FAQ:
        _, question, keywords, _ = entry
        score = 10 * (text == _normalize(question)) + sum(
            WEIGHTS[_normalize(word)] for word in keywords if _normalize(word) in text)
        if score > best_score:
            best, best_score = entry, score
    if best is None:
        return {"answer": FALLBACK, "suggestions": list(SUGGESTIONS), "handoff_suggested": True}
    related = [question for _, question, _, _ in FAQ if question != best[1]][:3]
    return {"answer": best[3], "suggestions": related, "handoff_suggested": False}


WEIGHTS = _keyword_weights()


# --- conversations ------------------------------------------------------------

def _clean(body: str) -> str:
    body = unicodedata.normalize("NFC", body or "").strip()
    if not body or len(body) > MAX_BODY:
        raise BookingServiceError(422, "validation_error", f"訊息需為 1 到 {MAX_BODY} 個字")
    return body


def _require_customer(identity: AuthenticatedUser):
    if not identity.is_active:
        raise BookingServiceError(403, "account_inactive", "此帳號已停用")
    if identity.role != UserRole.CUSTOMER:
        raise BookingServiceError(403, "permission_denied", "只有顧客可以使用真人客服")


def _find_user_id(db: Session, identity: AuthenticatedUser) -> int | None:
    if identity.local_user_id is not None:
        return identity.local_user_id
    return db.scalar(select(User.id).where(User.external_user_id == identity.external_user_id))


def _open_conversation(db: Session, user_id: int):
    return db.scalar(select(SupportConversation).where(
        SupportConversation.user_id == user_id,
        SupportConversation.status.in_(OPEN_STATUSES)))


def _detail(db: Session, conversation: SupportConversation, *, username: str | None = None) -> dict:
    messages = db.scalars(select(SupportMessage)
                          .where(SupportMessage.conversation_id == conversation.conversation_id)
                          .order_by(SupportMessage.message_id)).all()
    if username is None:
        username = db.scalar(select(User.username).where(User.id == conversation.user_id))
    return {
        "conversation_id": conversation.conversation_id,
        "status": conversation.status,
        "username": username,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
        "closed_at": conversation.closed_at,
        "messages": [{"message_id": m.message_id, "sender": m.sender, "body": m.body,
                      "agent_name": m.agent_name, "created_at": m.created_at} for m in messages],
    }


def _add(db, conversation, sender, body, now, agent_name=None):
    count = db.scalar(select(func.count()).select_from(SupportMessage)
                      .where(SupportMessage.conversation_id == conversation.conversation_id))
    if count >= MAX_MESSAGES:
        raise BookingServiceError(409, "support_conversation_full",
                                  "這段對話訊息已達上限，請結束後重新開啟")
    db.add(SupportMessage(conversation_id=conversation.conversation_id, sender=sender,
                          body=body, agent_name=agent_name, created_at=now))
    conversation.updated_at = now


def _write(db: Session, work):
    try:
        begin_write_transaction(db)
        result = work()
        db.commit()
        return result
    except IntegrityError as exc:
        db.rollback()
        raise BookingServiceError(409, "support_conflict", "客服對話已有變動，請重新整理") from exc
    except Exception:
        db.rollback()
        raise


def current_conversation(db: Session, identity: AuthenticatedUser):
    _require_customer(identity)
    try:
        user_id = _find_user_id(db, identity)
        conversation = None if user_id is None else _open_conversation(db, user_id)
        return None if conversation is None else _detail(db, conversation, username=identity.username)
    finally:
        db.rollback()


def start_conversation(db: Session, identity: AuthenticatedUser, transcript, message: str | None):
    """Hand off to a person. The bot chat so far is kept for the agent's context."""
    _require_customer(identity)
    body = _clean(message) if message else None
    lines = []
    for item in (transcript or [])[-MAX_TRANSCRIPT:]:
        text = unicodedata.normalize("NFC", item.body or "").strip()[:MAX_BODY]
        if text:
            lines.append(("顧客：" if item.sender == "customer" else "機器人：") + text)

    def work():
        now = availability_service.utc_now()
        try:
            user = sync_authenticated_user(db, identity)
        except UserIdentityError as exc:
            raise BookingServiceError(409, "user_identity_conflict", str(exc)) from exc
        conversation = _open_conversation(db, user.id)
        if conversation is None:
            conversation = SupportConversation(user_id=user.id, status="waiting",
                                               created_at=now, updated_at=now)
            db.add(conversation)
            db.flush()
            if lines:
                _add(db, conversation, "system", "轉接前與機器人的對話：\n" + "\n".join(lines), now)
            _add(db, conversation, "system", "已轉接真人客服，請稍候，客服人員回覆後會顯示在這裡。", now)
        if body:
            _add(db, conversation, "customer", body, now)
        db.flush()
        return _detail(db, conversation, username=identity.username)

    return _write(db, work)


def customer_message(db: Session, identity: AuthenticatedUser, body: str):
    _require_customer(identity)
    body = _clean(body)

    def work():
        user_id = _find_user_id(db, identity)
        conversation = None if user_id is None else _open_conversation(db, user_id)
        if conversation is None:
            raise BookingServiceError(409, "support_not_open", "目前沒有進行中的真人客服對話")
        _add(db, conversation, "customer", body, availability_service.utc_now())
        db.flush()
        return _detail(db, conversation, username=identity.username)

    return _write(db, work)


def customer_close(db: Session, identity: AuthenticatedUser):
    _require_customer(identity)

    def work():
        user_id = _find_user_id(db, identity)
        conversation = None if user_id is None else _open_conversation(db, user_id)
        if conversation is None:
            raise BookingServiceError(409, "support_not_open", "目前沒有進行中的真人客服對話")
        now = availability_service.utc_now()
        _add(db, conversation, "system", "顧客已結束對話。", now)
        conversation.status, conversation.closed_at = "closed", now
        db.flush()
        return _detail(db, conversation, username=identity.username)

    return _write(db, work)


# --- agents -----------------------------------------------------------------

def list_conversations(db: Session, status: str):
    statuses = OPEN_STATUSES if status == "open" else ("closed",)
    try:
        last_body = (select(SupportMessage.body)
                     .where(SupportMessage.conversation_id == SupportConversation.conversation_id)
                     .order_by(SupportMessage.message_id.desc()).limit(1).scalar_subquery())
        last_sender = (select(SupportMessage.sender)
                       .where(SupportMessage.conversation_id == SupportConversation.conversation_id)
                       .order_by(SupportMessage.message_id.desc()).limit(1).scalar_subquery())
        rows = db.execute(
            select(SupportConversation, User.username, last_body, last_sender)
            .join(User, User.id == SupportConversation.user_id)
            .where(SupportConversation.status.in_(statuses))
            # Waiting customers first, then the most recently active.
            .order_by((SupportConversation.status != "waiting"), SupportConversation.updated_at.desc())
            .limit(100)).all()
        return [{"conversation_id": c.conversation_id, "status": c.status, "username": username,
                 "updated_at": c.updated_at, "last_message": (body or "")[:120],
                 "awaiting_reply": sender == "customer" or c.status == "waiting"}
                for c, username, body, sender in rows]
    finally:
        db.rollback()


def _conversation(db: Session, conversation_id: int):
    conversation = db.get(SupportConversation, conversation_id)
    if conversation is None:
        raise BookingServiceError(404, "support_not_found", "找不到這段客服對話")
    return conversation


def get_conversation(db: Session, conversation_id: int):
    try:
        return _detail(db, _conversation(db, conversation_id))
    finally:
        db.rollback()


def agent_message(db: Session, identity: AuthenticatedUser, conversation_id: int, body: str):
    body = _clean(body)

    def work():
        conversation = _conversation(db, conversation_id)
        if conversation.status == "closed":
            raise BookingServiceError(409, "support_closed", "這段對話已結束")
        _add(db, conversation, "agent", body, availability_service.utc_now(), agent_name=identity.username)
        conversation.status = "active"
        db.flush()
        return _detail(db, conversation)

    return _write(db, work)


def agent_close(db: Session, identity: AuthenticatedUser, conversation_id: int):
    def work():
        conversation = _conversation(db, conversation_id)
        if conversation.status == "closed":
            raise BookingServiceError(409, "support_closed", "這段對話已結束")
        now = availability_service.utc_now()
        _add(db, conversation, "system", f"客服人員 {identity.username} 已結束對話。", now)
        conversation.status, conversation.closed_at = "closed", now
        db.flush()
        return _detail(db, conversation)

    return _write(db, work)

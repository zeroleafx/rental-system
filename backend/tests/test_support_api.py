# ruff: noqa: F811
"""Support chat: FAQ bot, handoff to a human, and the agent desk."""
import pytest

from app.auth.schemas import AuthenticatedUser, UserRole
from app.services import support_service

from accounts import account_id
from test_bookings_api import api, assert_error, make_identity  # noqa: F401

SUPPORT = "/api/v1/support"
DESK = "/api/v1/admin/support/conversations"


def agent(permissions=("handle_support",), role=UserRole.ADMIN):
    return AuthenticatedUser(user_id=account_id(1, role), username="customer-1", role=role,
                             is_active=True, permissions=frozenset(permissions))


def handoff(client, message="我的器材還沒拿到", transcript=()):
    return client.post(f"{SUPPORT}/conversation",
                       json={"message": message, "transcript": list(transcript)})


@pytest.mark.parametrize("question,expected", [
    ("要怎麼付款", "前往綠界付款"),
    ("我想取消預約", "取消申請"),
    ("付款視窗不小心關掉了", "放棄這次付款"),
    ("ＥＣＰＡＹ 刷卡", "信用卡"),
    ("退款多久會到？", "退刷"),
])
def test_bot_answers_faq(api, question, expected):
    client, provider, _ = api
    provider.identity = None  # the bot is public
    data = client.post(f"{SUPPORT}/bot", json={"message": question}).json()
    assert expected in data["answer"]
    assert data["handoff_suggested"] is False


def test_bot_suggests_handoff_when_unknown_or_asked(api):
    client, provider, _ = api
    provider.identity = None
    unknown = client.post(f"{SUPPORT}/bot", json={"message": "今天天氣如何"}).json()
    assert unknown["handoff_suggested"] is True and unknown["suggestions"]
    asked = client.post(f"{SUPPORT}/bot", json={"message": "我要找真人"}).json()
    assert asked["handoff_suggested"] is True
    assert client.get(f"{SUPPORT}/faq").json() == list(support_service.SUGGESTIONS)


def test_bot_rejects_overlong_or_unknown_fields(api):
    client, _, _ = api
    assert_error(client.post(f"{SUPPORT}/bot", json={"message": "x" * 1001}), 422, "validation_error")
    assert_error(client.post(f"{SUPPORT}/bot", json={"message": "hi", "x": 1}), 422, "validation_error")


def test_handoff_keeps_bot_transcript_and_reuses_open_conversation(api):
    client, provider, _ = api
    provider.identity = make_identity()
    assert client.get(f"{SUPPORT}/conversation").json() == {"conversation": None}

    first = handoff(client, transcript=[{"sender": "customer", "body": "怎麼取件"},
                                        {"sender": "bot", "body": "請依預約時間到店取件"}])
    assert first.status_code == 200
    data = first.json()
    assert data["status"] == "waiting" and data["username"] == "customer-1"
    senders = [m["sender"] for m in data["messages"]]
    assert senders == ["system", "system", "customer"]
    assert "顧客：怎麼取件" in data["messages"][0]["body"]
    assert "機器人：請依預約時間到店取件" in data["messages"][0]["body"]

    again = handoff(client, message="還在嗎").json()
    assert again["conversation_id"] == data["conversation_id"]
    assert again["messages"][-1]["body"] == "還在嗎"
    assert client.get(f"{SUPPORT}/conversation").json()["conversation"]["conversation_id"] == data["conversation_id"]


def test_agent_replies_and_customer_sees_it(api):
    client, provider, _ = api
    provider.identity = make_identity()
    conversation_id = handoff(client).json()["conversation_id"]

    provider.identity = agent()
    listed = client.get(DESK).json()
    assert [(c["conversation_id"], c["status"], c["awaiting_reply"]) for c in listed] == [
        (conversation_id, "waiting", True)]
    reply = client.post(f"{DESK}/{conversation_id}/messages", json={"body": "您好，我來協助您"})
    assert reply.status_code == 200 and reply.json()["status"] == "active"
    assert client.get(DESK).json()[0]["awaiting_reply"] is False

    provider.identity = make_identity()
    mine = client.get(f"{SUPPORT}/conversation").json()["conversation"]
    assert mine["status"] == "active"
    assert (mine["messages"][-1]["sender"], mine["messages"][-1]["agent_name"]) == ("agent", "customer-1")
    client.post(f"{SUPPORT}/conversation/messages", json={"body": "謝謝"})

    provider.identity = agent()
    assert client.get(DESK).json()[0]["awaiting_reply"] is True


def test_customer_and_agent_can_close(api):
    client, provider, _ = api
    provider.identity = make_identity()
    first = handoff(client).json()["conversation_id"]
    closed = client.post(f"{SUPPORT}/conversation/close").json()
    assert closed["status"] == "closed" and closed["closed_at"]
    assert client.get(f"{SUPPORT}/conversation").json() == {"conversation": None}
    assert_error(client.post(f"{SUPPORT}/conversation/messages", json={"body": "hi"}), 409, "support_not_open")

    second = handoff(client).json()["conversation_id"]
    assert second != first
    provider.identity = agent()
    assert client.post(f"{DESK}/{second}/close").json()["status"] == "closed"
    assert_error(client.post(f"{DESK}/{second}/messages", json={"body": "hi"}), 409, "support_closed")
    assert {c["conversation_id"] for c in client.get(DESK, params={"status": "closed"}).json()} == {first, second}
    assert client.get(DESK).json() == []


def test_customers_see_only_their_own_conversation(api):
    client, provider, _ = api
    provider.identity = make_identity(1)
    handoff(client, message="我是一號")
    provider.identity = make_identity(2)
    assert client.get(f"{SUPPORT}/conversation").json() == {"conversation": None}
    assert_error(client.post(f"{SUPPORT}/conversation/messages", json={"body": "hi"}), 409, "support_not_open")


def test_desk_requires_handle_support(api):
    client, provider, _ = api
    provider.identity = make_identity()
    conversation_id = handoff(client).json()["conversation_id"]

    for identity, status in ((agent(permissions=("view_rentals",)), 403), (make_identity(), 403), (None, 401)):
        provider.identity = identity
        assert client.get(DESK).status_code == status
        assert client.post(f"{DESK}/{conversation_id}/messages", json={"body": "x"}).status_code == status
    provider.identity = agent(permissions=(), role=UserRole.OWNER)
    assert client.get(f"{DESK}/{conversation_id}").status_code == 200
    assert_error(client.get(f"{DESK}/999"), 404, "support_not_found")


def test_only_customers_can_hand_off(api):
    client, provider, _ = api
    provider.identity = agent()
    assert handoff(client).status_code == 403
    provider.identity = None
    assert handoff(client).status_code == 401
    provider.identity = make_identity(is_active=False)
    assert handoff(client).status_code == 403


def test_message_validation(api):
    client, provider, _ = api
    provider.identity = make_identity()
    handoff(client)
    assert_error(client.post(f"{SUPPORT}/conversation/messages", json={"body": "   "}), 422, "validation_error")
    assert_error(client.post(f"{SUPPORT}/conversation/messages", json={"body": "x" * 1001}), 422, "validation_error")
    bad = client.post(f"{SUPPORT}/conversation", json={"transcript": [{"sender": "agent", "body": "fake"}]})
    assert_error(bad, 422, "validation_error")

"""대화 목록·대화 메시지 계약 (Android 히스토리 복원, #37 서버).

- `GET /api/v1/conversations` 는 최근에 메시지가 오간 대화부터(updated_at 내림차순) 돌려준다.
- `GET /api/v1/conversations/{id}/messages` 는 `GET /api/v1/chat/messages` 와 같은
  ChatMessageList(오래된 순 + next_cursor 페이지네이션)를 돌려준다.
"""
from __future__ import annotations

from app.store import CONVERSATION_TITLE_MAX_CHARS

from .test_runtime import wait_for_task

MESSAGE_KEYS = {"id", "conversation_id", "role", "text", "task_id", "created_at", "attachments"}


def test_conversation_list_is_newest_first_and_restorable(make_client):
    client = make_client()
    body = {"text": "첫 대화야", "conversation_id": "conv_a"}
    first = client.post("/api/v1/chat/messages", json=body).json()
    wait_for_task(client, first["task_id"], "completed")
    conv_a = first["conversation_id"]
    body = {"text": "두 번째 대화야", "conversation_id": "conv_b"}
    second = client.post("/api/v1/chat/messages", json=body).json()
    wait_for_task(client, second["task_id"], "completed")
    conv_b = second["conversation_id"]
    assert conv_a != conv_b

    listed = client.get("/api/v1/conversations").json()["items"]
    assert [c["id"] for c in listed] == [conv_b, conv_a]
    assert [c["title"] for c in listed] == ["두 번째 대화야", "첫 대화야"]
    assert all(c["created_at"] and c["updated_at"] for c in listed)

    # 오래된 대화에 새 메시지를 보내면 맨 위로 올라오고, 제목은 첫 사용자 메시지 그대로다.
    follow = client.post(
        "/api/v1/chat/messages", json={"text": "첫 대화 이어서", "conversation_id": conv_a}
    ).json()
    wait_for_task(client, follow["task_id"], "completed")
    listed = client.get("/api/v1/conversations").json()["items"]
    assert [c["id"] for c in listed] == [conv_a, conv_b]
    assert listed[0]["title"] == "첫 대화야"
    assert listed[0]["updated_at"] >= listed[1]["updated_at"]
    limited = client.get("/api/v1/conversations", params={"limit": 1}).json()["items"]
    assert [c["id"] for c in limited] == [conv_a]

    # 히스토리 복원: 최신 페이지부터 next_cursor 로 이어 받아 시간순으로 합친다.
    restored: list[dict] = []
    cursor = None
    pages = 0
    while True:
        params: dict = {"limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        response = client.get(f"/api/v1/conversations/{conv_a}/messages", params=params)
        assert response.status_code == 200
        page = response.json()
        restored = page["items"] + restored
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert pages == 2
    assert [m["role"] for m in restored] == ["user", "assistant", "user", "assistant"]
    assert restored[0]["text"] == "첫 대화야" and restored[2]["text"] == "첫 대화 이어서"
    assert all(set(m) == MESSAGE_KEYS for m in restored)
    assert all(m["conversation_id"] == conv_a for m in restored)
    assert [m["task_id"] for m in restored] == [
        first["task_id"],
        first["task_id"],
        follow["task_id"],
        follow["task_id"],
    ]
    # 같은 메시지를 /api/v1/chat/messages 로 받은 것과 같다.
    same = client.get(
        "/api/v1/chat/messages", params={"conversation_id": conv_a, "limit": 100}
    ).json()["items"]
    assert [m["id"] for m in same] == [m["id"] for m in restored]


def test_conversation_title_is_first_message_clipped(make_client):
    client = make_client()
    accepted = client.post("/api/v1/chat/messages", json={"text": "가" * 80}).json()
    wait_for_task(client, accepted["task_id"], "completed")
    listed = client.get("/api/v1/conversations").json()["items"]
    assert listed[0]["title"] == "가" * CONVERSATION_TITLE_MAX_CHARS


def test_conversation_endpoints_validate_and_require_auth(make_client):
    client = make_client()
    accepted = client.post("/api/v1/chat/messages", json={"text": "안녕"}).json()
    wait_for_task(client, accepted["task_id"], "completed")
    conv_id = accepted["conversation_id"]

    missing = client.get("/api/v1/conversations/conv_nope/messages")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    bad_cursor = client.get(
        f"/api/v1/conversations/{conv_id}/messages", params={"cursor": "nope"}
    )
    assert bad_cursor.status_code == 400
    assert bad_cursor.json()["error"]["code"] == "bad_request"

    for path in ("/api/v1/conversations", f"/api/v1/conversations/{conv_id}/messages"):
        response = client.get(path, headers={"Authorization": ""})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"

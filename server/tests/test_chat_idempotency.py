"""`client_message_id` 중복 전송 멱등성 (UJ-019, #37 서버).

같은 conversation_id 안에서 이미 접수한 client_message_id 는 새 메시지·태스크·모델 호출을
만들지 않고 처음 응답(같은 message_id·task_id·run_id)을 돌려준다. REST 와 WS 모두 같다.
"""
from __future__ import annotations

import asyncio

from app.main import _create_chat_run

from .conftest import TOKEN
from .test_agent import chat, deepseek, text_reply  # noqa: F401
from .test_runtime import receive_until, wait_for_task

WS_URL = f"/ws/chat?token={TOKEN}"
IDENTITY_KEYS = ("message_id", "conversation_id", "run_id", "task_id", "created_at")


def test_rest_duplicate_client_message_id_returns_first_response(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("첫 답")])
    body = {"text": "안녕", "conversation_id": "conv_idem", "client_message_id": "cm-1"}

    first = client.post("/api/v1/chat/messages", json=body)
    second = client.post("/api/v1/chat/messages", json=body)
    assert first.status_code == second.status_code == 202
    created, duplicate = first.json(), second.json()
    assert created["status"] == "queued"
    for key in IDENTITY_KEYS:
        assert duplicate[key] == created[key]

    wait_for_task(client, created["task_id"], "completed")
    third = client.post("/api/v1/chat/messages", json=body)
    assert third.status_code == 202
    finished = third.json()
    for key in IDENTITY_KEYS:
        assert finished[key] == created[key]
    # 중복 응답의 status 는 그 태스크의 현재 상태다.
    assert finished["status"] == "completed"

    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": "conv_idem"}
    ).json()["items"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["text"] == "안녕" and messages[0]["id"] == created["message_id"]
    assert len(sent) == 1
    assert [t["id"] for t in client.get("/api/v1/tasks").json()["items"]] == [created["task_id"]]


def test_same_client_message_id_with_other_text_keeps_the_first_message(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("첫 답")])
    body = {"text": "첫 질문", "conversation_id": "conv_idem_text", "client_message_id": "cm-a"}
    first = client.post("/api/v1/chat/messages", json=body).json()
    wait_for_task(client, first["task_id"], "completed")

    again = client.post("/api/v1/chat/messages", json={**body, "text": "다른 질문"}).json()
    assert again["task_id"] == first["task_id"] and again["message_id"] == first["message_id"]

    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": "conv_idem_text"}
    ).json()["items"]
    assert [m["text"] for m in messages if m["role"] == "user"] == ["첫 질문"]
    assert len(sent) == 1


def test_same_client_message_id_in_another_conversation_runs_again(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("답")])
    first = client.post(
        "/api/v1/chat/messages",
        json={"text": "안녕", "conversation_id": "conv_a", "client_message_id": "cm-1"},
    ).json()
    wait_for_task(client, first["task_id"], "completed")
    second = client.post(
        "/api/v1/chat/messages",
        json={"text": "안녕", "conversation_id": "conv_b", "client_message_id": "cm-1"},
    ).json()
    assert first["task_id"] != second["task_id"]
    wait_for_task(client, second["task_id"], "completed")
    assert len(sent) == 2


def test_concurrent_duplicate_requests_create_one_run(make_client):
    client = make_client()
    runtime = client.app.state.runtime

    async def double_tap():
        return await asyncio.gather(
            _create_chat_run(runtime, "동시에 눌렀어", "conv_race", "cm-race"),
            _create_chat_run(runtime, "동시에 눌렀어", "conv_race", "cm-race"),
        )

    first, second = client.portal.call(double_tap)
    assert first.task_id == second.task_id
    assert first.message_id == second.message_id
    assert first.run_id == second.run_id

    wait_for_task(client, first.task_id, "completed")
    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": "conv_race"}
    ).json()["items"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert len(client.get("/api/v1/tasks").json()["items"]) == 1


def test_ws_duplicate_client_message_id_is_ignored(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("답")])
    frame = {
        "type": "chat.message",
        "text": "안녕",
        "conversation_id": "conv_ws_idem",
        "client_message_id": "cm-ws-1",
    }
    with client.websocket_connect(WS_URL) as ws:
        assert ws.receive_json()["type"] == "session.ready"
        ws.send_json(frame)
        events = receive_until(ws, "chat.completed")
        accepted = next(e["data"] for e in events if e["type"] == "chat.accepted")
        wait_for_task(client, accepted["task_id"], "completed")

        ws.send_json(frame)
        duplicate = receive_until(ws, "chat.accepted")[-1]["data"]
    assert duplicate["message_id"] == accepted["message_id"]
    assert duplicate["task_id"] == accepted["task_id"]
    assert duplicate["conversation_id"] == accepted["conversation_id"]

    assert len(sent) == 1
    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": "conv_ws_idem"}
    ).json()["items"]
    assert [m["role"] for m in messages] == ["user", "assistant"]


def test_chat_without_client_message_id_is_never_deduplicated(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("답")])
    first = chat(client, "같은 말", "conv_plain")
    second = chat(client, "같은 말", "conv_plain")
    assert first["task_id"] != second["task_id"]
    assert first["message_id"] != second["message_id"]
    wait_for_task(client, first["task_id"], "completed")
    wait_for_task(client, second["task_id"], "completed")
    assert len(sent) == 2


def test_blank_client_message_id_is_treated_as_absent(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("답")])
    first = client.post(
        "/api/v1/chat/messages",
        json={"text": "하나", "conversation_id": "conv_blank", "client_message_id": "  "},
    ).json()
    wait_for_task(client, first["task_id"], "completed")
    second = client.post(
        "/api/v1/chat/messages",
        json={"text": "둘", "conversation_id": "conv_blank", "client_message_id": ""},
    ).json()
    assert first["task_id"] != second["task_id"]
    wait_for_task(client, second["task_id"], "completed")
    assert len(sent) == 2


def test_retrying_a_message_without_a_conversation_id_runs_once(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("답")])
    body = {"text": "안녕", "client_message_id": "cm-first"}
    first = client.post("/api/v1/chat/messages", json=body).json()
    again = client.post("/api/v1/chat/messages", json=body).json()
    for key in IDENTITY_KEYS:
        assert again[key] == first[key]
    wait_for_task(client, first["task_id"], "completed")

    other = client.post(
        "/api/v1/chat/messages", json={**body, "client_message_id": "cm-second"}
    ).json()
    assert other["conversation_id"] == first["conversation_id"], "대화는 하나로 이어진다"
    wait_for_task(client, other["task_id"], "completed")
    assert len(sent) == 2
    assert len(client.get("/api/v1/conversations").json()["items"]) == 1


def test_rest_message_announces_chat_accepted_once(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply("답")])
    body = {"text": "안녕", "client_message_id": "cm-announce"}
    with client.websocket_connect(WS_URL) as ws:
        assert ws.receive_json()["type"] == "session.ready"
        created = client.post("/api/v1/chat/messages", json=body).json()
        events = receive_until(ws, "chat.completed")
        assert [e["type"] for e in events].count("chat.accepted") == 1
        assert events[0]["type"] == "chat.accepted"
        assert events[0]["data"] == {
            key: created[key] for key in ("conversation_id", "task_id", "message_id")
        }
        wait_for_task(client, created["task_id"], "completed")

        client.post("/api/v1/chat/messages", json=body)
        ws.send_json({"type": "ping"})
        assert "chat.accepted" not in [e["type"] for e in receive_until(ws, "pong")]


def test_ws_message_announces_once_and_answers_duplicates_on_that_connection(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply("답")])
    frame = {"type": "chat.message", "text": "안녕", "client_message_id": "cm-ws-once"}
    with client.websocket_connect(WS_URL) as sender, client.websocket_connect(WS_URL) as other:
        for ws in (sender, other):
            assert ws.receive_json()["type"] == "session.ready"
        sender.send_json(frame)
        for ws in (sender, other):
            events = receive_until(ws, "chat.completed")
            assert [e["type"] for e in events].count("chat.accepted") == 1
        wait_for_task(client, events[0]["data"]["task_id"], "completed")

        sender.send_json(frame)
        assert receive_until(sender, "chat.accepted")[-1]["data"] == events[0]["data"]
        other.send_json({"type": "ping"})
        assert "chat.accepted" not in [e["type"] for e in receive_until(other, "pong")]


def test_ws_rejects_unusable_client_message_ids_and_stays_open(client):
    with client.websocket_connect(WS_URL) as ws:
        assert ws.receive_json()["type"] == "session.ready"
        for bad in ("a" * 129, "\ud800"):
            ws.send_json({"type": "chat.message", "text": "안녕", "client_message_id": bad})
            assert ws.receive_json()["data"]["code"] == "invalid_message"
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

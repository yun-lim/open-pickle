"""대화 목록·메시지·삭제·내보내기 계약 (Android 히스토리 복원, #37 서버).

- `GET /api/v1/conversations` 는 최근에 메시지가 오간 대화부터(updated_at 내림차순) 돌려준다.
- `GET /api/v1/conversations/{id}/messages` 는 `GET /api/v1/chat/messages` 와 같은
  ChatMessageList(오래된 순 + next_cursor 페이지네이션)를 돌려준다.
- `DELETE /api/v1/conversations/{id}` 는 대화와 메시지·첨부 파일을 지운다 (204, 없는 대화 404,
  진행 중 태스크·대기 승인이 걸리면 409).
- `GET /api/v1/conversations/{id}/export` 는 페이지 제한 없이 사용자와 비서의 글을 시간순으로,
  첨부는 메타데이터만 담아 JSON 첨부 파일로 돌려준다. 볼트 값과 연결 링크는 가린다.
"""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from app import schemas as s
from app.router import ToolSpec
from app.store import CONVERSATION_TITLE_MAX_CHARS, MAIN_CONVERSATION_ID, ConversationBusy
from app.tools.registry import Tool
from app.vault import REDACTED

from .conftest import build_client, needs_postgres
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_files import attach
from .test_runtime import decide, wait_for_task, wait_until_idle

MESSAGE_KEYS = {
    "id",
    "conversation_id",
    "role",
    "text",
    "task_id",
    "created_at",
    "attachments",
    "reply_to_message_id",
    "answered_by_task_id",
}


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
    assert [c["id"] for c in listed] == [conv_b, conv_a, MAIN_CONVERSATION_ID]
    listed.pop()
    assert [c["title"] for c in listed] == ["두 번째 대화야", "첫 대화야"]
    assert all(c["created_at"] and c["updated_at"] for c in listed)

    # 오래된 대화에 새 메시지를 보내면 맨 위로 올라오고, 제목은 첫 사용자 메시지 그대로다.
    follow = client.post(
        "/api/v1/chat/messages", json={"text": "첫 대화 이어서", "conversation_id": conv_a}
    ).json()
    wait_for_task(client, follow["task_id"], "completed")
    listed = client.get("/api/v1/conversations").json()["items"]
    assert [c["id"] for c in listed] == [conv_a, conv_b, MAIN_CONVERSATION_ID]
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


def test_deleting_conversation_removes_messages_files_and_keeps_task_record(make_client):
    client = make_client()
    first = client.post("/api/v1/chat/messages", json={"text": "지울 대화야"}).json()
    wait_for_task(client, first["task_id"], "completed")
    conv_id = first["conversation_id"]
    file_id = attach(client, "memo.txt", "지울 첨부 본문".encode())
    follow = client.post(
        "/api/v1/chat/messages",
        json={"text": "첨부도 붙여", "conversation_id": conv_id, "file_ids": [file_id]},
    ).json()
    wait_for_task(client, follow["task_id"], "completed")
    assert len(client.get(f"/api/v1/conversations/{conv_id}/messages").json()["items"]) == 4

    response = client.delete(f"/api/v1/conversations/{conv_id}")
    assert response.status_code == 204
    assert response.content == b""

    # 대화·메시지·첨부 파일과 태스크의 대화 연결이 사라졌다.
    for path in (
        f"/api/v1/conversations/{conv_id}/messages",
        f"/api/v1/conversations/{conv_id}/export",
        f"/api/v1/files/{file_id}",
    ):
        gone = client.get(path)
        assert gone.status_code == 404
        assert gone.json()["error"]["code"] == "not_found"
    assert client.delete(f"/api/v1/conversations/{conv_id}").status_code == 404
    assert client.get("/api/v1/conversations").json()["items"] == []
    assert (
        client.get("/api/v1/chat/messages", params={"conversation_id": conv_id}).json()["items"]
        == []
    )
    task = client.get(f"/api/v1/tasks/{first['task_id']}").json()
    assert (task["status"], task["conversation_id"]) == ("completed", None)
    assert client.get(f"/api/v1/tasks/{follow['task_id']}").json()["conversation_id"] is None

    # 감사 로그에는 개인정보 없이 대상 id 와 지운 건수만 남는다.
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    deleted = [entry for entry in audit if entry["action"] == "conversation.deleted"]
    assert len(deleted) == 1
    assert (deleted[0]["actor"], deleted[0]["target"]) == ("user", conv_id)
    assert deleted[0]["detail"] == {"messages": 4, "files": 1}
    assert "지울 대화야" not in str(audit) and "지울 첨부 본문" not in str(audit)


def test_a_message_accepted_just_before_deleting_is_kept(make_client, monkeypatch):
    client = make_client()
    store = client.app.state.runtime.store
    conv_id = client.portal.call(store.ensure_conversation, "conv_race")
    client.portal.call(store.add_message, conv_id, "user", "앞의 말")
    delete = store.delete_conversation

    async def delete_after_new_message(conversation_id, **options):
        await store.claim_chat_request(
            conversation_id, "req_race", message_id="msg_race", task_id="task_race",
            run_id="run_race", text="방금 보낸 말", title="방금 보낸 말",
        )
        return await delete(conversation_id, **options)

    monkeypatch.setattr(store, "delete_conversation", delete_after_new_message)
    assert client.delete(f"/api/v1/conversations/{conv_id}").status_code == 409
    kept = client.get(f"/api/v1/conversations/{conv_id}/messages").json()["items"]
    assert [m["text"] for m in kept] == ["앞의 말", "방금 보낸 말"]


@needs_postgres
def test_deleting_waits_for_a_message_being_saved(database_url):
    with build_client(store="postgres", database_url=database_url) as client:
        store = client.app.state.runtime.store

        async def race():
            conv_id = await store.ensure_conversation("conv_race")
            async with store.pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    "INSERT INTO tasks (id, kind, status, conversation_id, title)"
                    " VALUES ('task_race', 'chat', 'queued', $1, '보내는 중')",
                    conv_id,
                )
                deleting = asyncio.create_task(store.delete_conversation(conv_id, only_idle=True))
                await asyncio.sleep(0.3)
                assert not deleting.done()
            with pytest.raises(ConversationBusy):
                await deleting
            assert await store.get_conversation(conv_id) is not None

        client.portal.call(race)


@needs_postgres
def test_a_message_sent_while_deleting_starts_the_chat_anew(database_url):
    with build_client(store="postgres", database_url=database_url) as client:
        store = client.app.state.runtime.store

        async def race():
            conv_id = await store.ensure_conversation("conv_race")
            await store.add_message(conv_id, "user", "앞의 말")
            async with store.pool.acquire() as conn, conn.transaction():
                await conn.execute("DELETE FROM conversations WHERE id = $1", conv_id)
                sending = asyncio.create_task(
                    store.claim_chat_request(
                        conv_id, "req_race", message_id="msg_race", task_id="task_race",
                        run_id="run_race", text="방금 보낸 말", title="방금 보낸 말",
                    )
                )
                await asyncio.sleep(0.3)
                assert not sending.done()
            assert (await sending)[1]
            assert [m.text for m in await store.export_conversation(conv_id)] == ["방금 보낸 말"]

        client.portal.call(race)


def test_deleting_conversation_with_unfinished_work_conflicts(make_client):
    client = make_client()
    accepted = client.post("/api/v1/chat/messages", json={"text": "바쁜 대화"}).json()
    wait_for_task(client, accepted["task_id"], "completed")
    conv_id = accepted["conversation_id"]
    store = client.app.state.runtime.store

    async def start_task():
        return await store.create_task(kind="chat", conversation_id=conv_id)

    running = client.portal.call(start_task)
    blocked = client.delete(f"/api/v1/conversations/{conv_id}")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "conflict"
    assert client.get(f"/api/v1/conversations/{conv_id}/messages").status_code == 200

    # 태스크가 끝나도 대기 중인 승인이 있으면 409 다 (태스크는 완료로 내려 둔다).
    approval_id = "apr_delete_guard"

    async def ask_for_approval():
        await store.create_approval(
            approval_id=approval_id,
            task_id=running.id,
            conversation_id=conv_id,
            tool_name="send_mail",
            summary="메일 보내기",
            risk=s.RiskLevel.HIGH,
            arguments={},
            ttl_seconds=600,
        )
        await store.update_task(running.id, status=s.TaskStatus.COMPLETED)

    client.portal.call(ask_for_approval)
    still_blocked = client.delete(f"/api/v1/conversations/{conv_id}")
    assert still_blocked.status_code == 409
    assert client.get(f"/api/v1/conversations/{conv_id}/messages").status_code == 200

    # 승인이 만료되면 지울 수 있다.
    client.portal.call(store.expire_approval, approval_id)
    assert client.delete(f"/api/v1/conversations/{conv_id}").status_code == 204
    # 승인 기록은 대화를 가리키는 FK 가 없어 conversation_id 와 함께 남는다.
    approval = client.get(
        "/api/v1/approvals", params={"status": "expired"}
    ).json()["items"]
    assert [(a["id"], a["conversation_id"]) for a in approval] == [(approval_id, conv_id)]


def test_export_contains_every_message_in_order_without_file_bodies(make_client):
    client = make_client()
    accepted = client.post("/api/v1/chat/messages", json={"text": "내보낼 대화"}).json()
    wait_for_task(client, accepted["task_id"], "completed")
    conv_id = accepted["conversation_id"]
    body = "첨부 본문은 내보내기 파일에 없다".encode()
    file_id = attach(client, "memo.txt", body)
    follow = client.post(
        "/api/v1/chat/messages",
        json={"text": "파일도 참고해", "conversation_id": conv_id, "file_ids": [file_id]},
    ).json()
    wait_for_task(client, follow["task_id"], "completed")

    response = client.get(f"/api/v1/conversations/{conv_id}/export")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"] == (
        f'attachment; filename="conversation-{conv_id}.json"'
    )
    export = response.json()
    assert export["format_version"] == 1 and export["exported_at"]
    assert export["conversation"]["id"] == conv_id
    assert export["conversation"]["title"] == "내보낼 대화"
    assert export["message_count"] == 4 == len(export["messages"])
    assert [m["role"] for m in export["messages"]] == ["user", "assistant", "user", "assistant"]
    assert [m["text"] for m in export["messages"]][::2] == ["내보낼 대화", "파일도 참고해"]
    assert all(set(m) == MESSAGE_KEYS for m in export["messages"])
    attachment = export["messages"][2]["attachments"]
    assert [a["id"] for a in attachment] == [file_id]
    assert set(attachment[0]) == {
        "id", "name", "mime", "size", "kind", "created_at", "width", "height", "duration_ms", "scenes_ms"
    }
    assert (attachment[0]["name"], attachment[0]["size"]) == ("memo.txt", len(body))
    assert body.decode() not in response.text
    # 첨부 본문은 기존 파일 받기 API 로 받는다.
    assert client.get(f"/api/v1/files/{file_id}").content == body


def test_export_includes_messages_beyond_the_500_page_limit(make_client):
    client = make_client()
    store = client.app.state.runtime.store
    conv_id = client.portal.call(store.ensure_conversation, "conv_export_long")

    async def fill():
        for i in range(505):
            await store.add_message(conv_id, "user" if i % 2 == 0 else "assistant", f"m{i}")

    client.portal.call(fill)
    page = client.get(
        f"/api/v1/conversations/{conv_id}/messages", params={"limit": 500}
    ).json()
    assert len(page["items"]) == 500 and page["next_cursor"] is not None

    response = client.get(f"/api/v1/conversations/{conv_id}/export")
    assert response.status_code == 200
    export = response.json()
    assert export["message_count"] == 505 == len(export["messages"])
    assert [m["text"] for m in export["messages"]] == [f"m{i}" for i in range(505)]
    assert export["conversation"]["title"] == "m0"


def test_export_leaves_out_what_the_tools_read(make_client):
    client = make_client()
    store = client.app.state.runtime.store
    conv_id = client.portal.call(store.ensure_conversation, "conv_export_tools")

    async def fill():
        await store.add_message(conv_id, "user", "메일 읽어 줘")
        await store.add_message(conv_id, "tool", "read_mail: 화면에 없는 메일 본문")
        await store.add_message(conv_id, "assistant", "회의가 3시로 바뀌었습니다.")

    client.portal.call(fill)
    response = client.get(f"/api/v1/conversations/{conv_id}/export")
    assert "메일 본문" not in response.text
    export = response.json()
    assert export["message_count"] == 2
    assert [m["role"] for m in export["messages"]] == ["user", "assistant"]


def test_export_hides_vault_values_and_connect_links(make_client):
    client = make_client()
    runtime = client.app.state.runtime
    runtime.vault._injected["pa55-word"] = re.compile("pa55-word")
    conv_id = client.portal.call(runtime.store.ensure_conversation, "conv_export_secrets")
    link = "https://pickle.example.ts.net:8443/api/v1/connectors/google/start?state=one-time"

    async def fill():
        await runtime.store.add_message(conv_id, "user", "비밀번호는 pa55-word 야")
        await runtime.store.add_message(
            conv_id, "assistant", f"[연결하기]({link}) 를 누르세요. 안내는 https://example.com/help?a=1 에 있습니다."
        )

    client.portal.call(fill)
    response = client.get(f"/api/v1/conversations/{conv_id}/export")
    assert "pa55-word" not in response.text and "one-time" not in response.text
    assert "example.ts.net" not in response.text
    export = response.json()
    assert export["conversation"]["title"] == f"비밀번호는 {REDACTED} 야"
    assert [m["text"] for m in export["messages"]] == [
        f"비밀번호는 {REDACTED} 야",
        "[연결하기]([연결 링크 숨김]) 를 누르세요. 안내는 https://example.com/help?a=1 에 있습니다.",
    ]
    # 채팅에 보이는 글은 바꾸지 않는다.
    shown = client.get(f"/api/v1/conversations/{conv_id}/messages").json()["items"]
    assert link in shown[1]["text"]


def test_delete_and_export_validate_and_require_auth(make_client):
    client = make_client()
    accepted = client.post("/api/v1/chat/messages", json={"text": "인증 확인"}).json()
    wait_for_task(client, accepted["task_id"], "completed")
    conv_id = accepted["conversation_id"]

    for method, path in (
        ("GET", f"/api/v1/conversations/{conv_id}/export"),
        ("DELETE", f"/api/v1/conversations/{conv_id}"),
    ):
        response = client.request(method, path, headers={"Authorization": ""})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"
    assert client.get(f"/api/v1/conversations/{conv_id}/messages").status_code == 200

    for method, path in (
        ("GET", "/api/v1/conversations/conv_nope/export"),
        ("DELETE", "/api/v1/conversations/conv_nope"),
    ):
        response = client.request(method, path)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"



def test_deleting_a_conversation_removes_its_approval_notification(deepseek):  # noqa: F811
    async def sent(_arguments):
        return "보냈습니다"

    client, _ = deepseek([tool_reply("send_mail", "{}"), text_reply("끝냈습니다.")])
    client.app.state.runtime.tools.register(
        Tool(
            ToolSpec("send_mail", "메일을 보낸다"),
            s.RiskLevel.HIGH,
            sent,
            describe=lambda _arguments: "메일 보내기 · secret@example.com",
        )
    )
    client.post("/api/v1/devices/register", json={"device_id": "phone"})
    accepted = chat(client, "메일 보내 줘")
    waiting = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, waiting["approval_id"], "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    wait_until_idle(client)
    outbox = "/api/v1/devices/phone/notifications/outbox"
    assert "secret@example.com" in client.get(outbox).text
    assert client.delete(f"/api/v1/conversations/{accepted['conversation_id']}").status_code == 204
    assert client.get(outbox).json()["items"] == []


def test_a_deleted_conversation_leaves_no_words_behind(deepseek):  # noqa: F811
    schedule = {"title": "진료", "prompt": "비밀 약속", "schedule_type": "once"}
    arguments = json.dumps({**schedule, "run_at": "2099-01-01T15:00:00+09:00"}, ensure_ascii=False)
    client, _ = deepseek(
        [
            text_reply("비밀 답: 세 시입니다."),
            tool_reply("create_schedule", arguments),
            text_reply("비밀 약속을 넣었습니다."),
            text_reply("다른 대화의 답"),
        ]
    )
    client.post("/api/v1/devices/register", json={"device_id": "phone"})
    first = chat(client, "비밀 질문: 병원 몇 시였지?")
    wait_for_task(client, first["task_id"], "completed")
    second = chat(client, "그 시각에 알려 줘", first["conversation_id"])
    task = wait_for_task(client, second["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    wait_for_task(client, second["task_id"], "completed")
    kept = chat(client, "남길 질문", "conv_other")
    wait_for_task(client, kept["task_id"], "completed")

    outbox = "/api/v1/devices/phone/notifications/outbox"

    def left():
        paths = ("/api/v1/tasks", f"/api/v1/approvals/{task['approval_id']}", outbox)
        return "".join(client.get(path).text for path in paths)

    wait_until_idle(client)
    assert "비밀" in left()
    assert client.delete(f"/api/v1/conversations/{first['conversation_id']}").status_code == 204
    assert "비밀" not in left() and "진료" not in left()
    assert "남길 질문" in left() and "다른 대화의 답" in left()
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert (approval["tool_name"], approval["status"]) == ("create_schedule", "approved")

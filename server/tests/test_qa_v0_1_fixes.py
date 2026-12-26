"""v0.1 QA 결함 목록(results-2026-12-26-v0.1.md)의 P1-1·P1-2·작은 P2 수정에 대한 회귀 테스트.

- P1-1  WS chat.message 텍스트 8,000자 상한 (100KB 프레임 포함)
- P1-2  승인 결정 시점 expires_at 만료 검사 (만료 타이머가 기록하지 못한 경우)
- P2-1  비 JSON · 이진 · 스키마 위반 WS 프레임 → error 이벤트, 연결 유지
- P2-2  REST 공백만 있는 text → 422, 태스크 생성 없음
- P2-5  ModelRouter.resolve() stub 프로바이더 부재 시 keyerror 대신 ProviderNotConfigured
"""
from __future__ import annotations

import pytest

from app.config import Settings
from app.router import (
    Capability,
    ModelRequest,
    ModelRouter,
    ProviderNotConfigured,
    build_default_router,
)
from app.router.model_router import DeepSeekProvider

from .conftest import TOKEN
from .test_runtime import decide, receive_until, request_approval, wait_for_task

WS_URL = f"/ws/chat?token={TOKEN}"


def _disable_expiry_timer(monkeypatch, client) -> None:
    """`_finish_approval_demo` 의 TTL 타이머가 만료를 기록하지 못하는 상황을 만든다."""
    store = client.app.state.runtime.store

    async def never_expire(approval_id: str):
        return None

    monkeypatch.setattr(store, "expire_approval", never_expire)


# --- P1-1 · WS chat.message 길이 상한 ---


def test_ws_chat_message_enforces_8000_char_limit(make_client):
    client = make_client()
    with client.websocket_connect(WS_URL) as ws:
        assert ws.receive_json()["type"] == "session.ready"
        for bad in ("가" * 8001, "나" * 100_000):
            ws.send_json({"type": "chat.message", "text": bad})
            error = ws.receive_json()
            assert error["type"] == "error"
            assert error["data"]["code"] == "invalid_message"
            assert "8000" in error["data"]["message"]
        # 오류 뒤에도 연결은 살아 있다
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

        # 상한과 같은 8,000자는 REST 와 마찬가지로 접수된다
        ws.send_json({"type": "chat.message", "text": "가" * 8000})
        events = receive_until(ws, "chat.accepted")
        accepted = events[-1]["data"]
        wait_for_task(client, accepted["task_id"], "completed")

    tasks = client.get("/api/v1/tasks").json()["items"]
    assert [t["id"] for t in tasks] == [accepted["task_id"]]
    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).json()["items"]
    assert messages[0]["role"] == "user"
    assert len(messages[0]["text"]) == 8000


# --- P1-2 · 결정 시점 만료 검사 ---


def test_expired_approval_is_rejected_at_decision_time_without_timer(make_client, monkeypatch):
    client = make_client(approval_ttl_seconds=0)
    _disable_expiry_timer(monkeypatch, client)
    task_id, approval_id = request_approval(client)
    # 타이머가 기록하지 못했으므로 아직 pending 이지만 expires_at 은 이미 지났다
    assert client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "pending"

    late = decide(client, approval_id, "approve")
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "conflict"

    approval = client.get(f"/api/v1/approvals/{approval_id}").json()
    assert approval["status"] == "expired"
    assert approval["decision_note"] == "ttl_expired_default_reject"
    task = wait_for_task(client, task_id, "canceled")
    assert "만료" in task["error"]

    # 승인 실행 메시지가 생기지 않았다 (approve 가 실행되지 않음)
    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": approval["conversation_id"]}
    ).json()["items"]
    assert [m["role"] for m in messages] == ["user"]

    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    actions = [(e["actor"], e["action"]) for e in audit]
    assert ("system", "approval.expired") in actions
    assert ("system", "task.canceled") in actions
    assert ("user", "approval.approved") not in actions


def test_expired_approval_is_rejected_at_decision_time_for_reject_too(make_client, monkeypatch):
    client = make_client(approval_ttl_seconds=0)
    _disable_expiry_timer(monkeypatch, client)
    task_id, approval_id = request_approval(client)

    late = decide(client, approval_id, "reject")
    assert late.status_code == 409
    assert client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "expired"
    wait_for_task(client, task_id, "canceled")


def test_ws_decision_after_expiry_reports_expired(make_client, monkeypatch):
    client = make_client(approval_ttl_seconds=0)
    _disable_expiry_timer(monkeypatch, client)
    task_id, approval_id = request_approval(client)

    with client.websocket_connect(WS_URL) as ws:
        assert ws.receive_json()["type"] == "session.ready"
        ws.send_json(
            {"type": "approval.decision", "approval_id": approval_id, "decision": "approve"}
        )
        events = []
        while not any(e["type"] == "error" for e in events):
            events.append(ws.receive_json())
        error = next(e for e in events if e["type"] == "error")
        assert error["data"]["code"] == "approval_expired"
        ws.send_json({"type": "ping"})
        events += receive_until(ws, "pong")

    assert "approval.resolved" in [e["type"] for e in events]
    wait_for_task(client, task_id, "canceled")
    assert client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "expired"


# --- P2-1 · 비 JSON / 이진 / 스키마 위반 WS 프레임 ---


def test_ws_invalid_frames_return_error_and_keep_connection(client):
    with client.websocket_connect(WS_URL) as ws:
        assert ws.receive_json()["type"] == "session.ready"

        ws.send_text("not json")
        error = ws.receive_json()
        assert error["type"] == "error"
        assert error["data"]["code"] == "invalid_message"

        ws.send_bytes(b'{"type":"ping"}')
        error = ws.receive_json()
        assert error["type"] == "error"
        assert error["data"]["code"] == "invalid_message"

        ws.send_json(["chat.message"])
        error = ws.receive_json()
        assert error["type"] == "error"
        assert error["data"]["code"] == "invalid_message"

        ws.send_json({"type": "chat.message", "text": 123})
        error = ws.receive_json()
        assert error["type"] == "error"
        assert error["data"]["code"] == "invalid_message"

        # 모든 오류 프레임 뒤에도 연결 유지
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
    assert client.app.state.runtime.bus.subscriber_count() == 0


# --- P2-2 · REST 공백만 있는 text ---


@pytest.mark.parametrize("text", ["   ", "\n\t ", "\u3000"])
def test_rest_chat_rejects_whitespace_only_text(client, text):
    before = client.get("/api/v1/tasks").json()["items"]
    response = client.post("/api/v1/chat/messages", json={"text": text})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert client.get("/api/v1/tasks").json()["items"] == before


def test_rest_chat_still_accepts_text_with_around_spaces(client):
    response = client.post("/api/v1/chat/messages", json={"text": "  안녕  "})
    assert response.status_code == 202
    wait_for_task(client, response.json()["task_id"], "completed")


# --- P2-5 · ModelRouter.resolve() 방어 ---


def test_resolve_without_stub_provider_raises_provider_not_configured():
    settings = Settings(_env_file=None, force_stub_models=True)
    router = ModelRouter(settings, [DeepSeekProvider(settings)])
    with pytest.raises(ProviderNotConfigured) as excinfo:
        router.resolve(Capability.REASONING)
    assert not isinstance(excinfo.value, KeyError)
    assert "모델" in str(excinfo.value)

    empty = ModelRouter(settings, [])
    with pytest.raises(ProviderNotConfigured):
        empty.resolve(Capability.EMBEDDING)

    # stub 이 있으면 기존처럼 stub 으로 폴백한다
    default = build_default_router(settings)
    assert [p.name for p in default.resolve(Capability.REASONING)] == ["stub"]


async def test_stream_without_stub_provider_fails_with_provider_error():
    settings = Settings(_env_file=None, force_stub_models=True)
    router = ModelRouter(settings, [])
    request = ModelRequest(
        capability=Capability.REASONING, messages=[{"role": "user", "content": "안녕"}]
    )
    with pytest.raises(ProviderNotConfigured):
        async for _ in router.stream(request):
            pass

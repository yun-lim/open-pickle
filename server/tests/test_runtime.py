from __future__ import annotations

import asyncio
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from .conftest import TOKEN

WS_URL = f"/ws/chat?token={TOKEN}"


# 멈춘 것을 알아채는 한도다. 바쁜 기기에서는 Chromium 을 켜는 데만 5초가 넘기도 한다.
PATIENCE = 30


def wait_for_task(client, task_id, status):
    deadline = time.monotonic() + PATIENCE
    while time.monotonic() < deadline:
        task = client.get(f"/api/v1/tasks/{task_id}").json()
        if task["status"] == status:
            return task
        time.sleep(0.02)
    raise AssertionError(f"task {task_id} is {task['status']}, expected {status}: {task['error']}")


def wait_until_idle(client):
    """태스크는 끝난 것으로 보여도 기기 알림은 그 뒤에 쌓인다. 그것까지 끝나기를 기다린다."""
    deadline = time.monotonic() + PATIENCE
    while client.app.state.runtime.background_tasks:
        assert time.monotonic() < deadline, "background work did not finish"
        time.sleep(0.02)


def request_approval(client):
    response = client.post("/api/v1/chat/messages", json={"text": "!demo-approval 메일 발송"})
    assert response.status_code == 202
    task = wait_for_task(client, response.json()["task_id"], "waiting_approval")
    return task["id"], task["approval_id"]


def decide(client, approval_id, decision):
    return client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": decision})


def receive_until(ws, event_type):
    events = []
    while not events or events[-1]["type"] != event_type:
        events.append(ws.receive_json())
    return events


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    details = {d["name"]: d["detail"] for d in body["dependencies"]}
    assert details["model_router"] == "stub"


@pytest.mark.parametrize("header", ["", "Bearer wrong", "Basic test-token"])
def test_rest_rejects_bad_token(client, header):
    response = client.get("/api/v1/models", headers={"Authorization": header})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


def test_websocket_rejects_bad_token(client):
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(
        "/ws/chat?token=wrong", headers={"Authorization": ""}
    ) as ws:
        ws.receive_json()


def test_chat_streams_and_is_stored(client):
    with client.websocket_connect(WS_URL) as ws:
        assert ws.receive_json()["type"] == "session.ready"
        accepted = client.post("/api/v1/chat/messages", json={"text": "안녕"}).json()
        events = receive_until(ws, "chat.completed")
    deltas = [e["data"]["delta"] for e in events if e["type"] == "chat.delta"]
    assert "".join(deltas).strip() == events[-1]["data"]["text"]
    wait_for_task(client, accepted["task_id"], "completed")
    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).json()["items"]
    assert [m["role"] for m in messages] == ["user", "assistant"]


def test_approve_completes_task(client):
    task_id, approval_id = request_approval(client)
    assert decide(client, approval_id, "approve").json()["approval"]["status"] == "approved"
    wait_for_task(client, task_id, "completed")


def test_reject_cancels_task(client):
    task_id, approval_id = request_approval(client)
    assert decide(client, approval_id, "reject").json()["approval"]["status"] == "rejected"
    wait_for_task(client, task_id, "canceled")


def test_expired_approval_is_rejected_by_default(make_client):
    client = make_client(approval_ttl_seconds=1)
    task_id, approval_id = request_approval(client)
    wait_for_task(client, task_id, "canceled")
    assert client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "expired"
    assert decide(client, approval_id, "approve").status_code == 409


def test_opposite_decision_conflicts(client):
    _, approval_id = request_approval(client)
    decide(client, approval_id, "reject")
    assert decide(client, approval_id, "approve").status_code == 409


def test_device_notifications_are_deduplicated(client):
    item = {
        "notification_id": "n1",
        "package_name": "com.example",
        "text": "hello",
        "posted_at": "2026-12-26T00:00:00Z",
    }
    url = "/api/v1/devices/phone/notifications/sync"
    assert client.post(url, json={"items": [item]}).json()["accepted"] == 1
    assert client.post(url, json={"items": [item]}).json()["accepted"] == 0


def test_messages_are_paginated(client):
    conversation_id = "conv_page"
    for i in range(3):
        accepted = client.post(
            "/api/v1/chat/messages", json={"conversation_id": conversation_id, "text": f"m{i}"}
        ).json()
        wait_for_task(client, accepted["task_id"], "completed")
    params = {"conversation_id": conversation_id, "limit": 4}
    newest = client.get("/api/v1/chat/messages", params=params).json()
    oldest = client.get(
        "/api/v1/chat/messages", params={**params, "cursor": newest["next_cursor"]}
    ).json()
    items = oldest["items"] + newest["items"]
    assert [m["text"] for m in items if m["role"] == "user"] == ["m0", "m1", "m2"]
    assert len({m["id"] for m in items}) == 6
    assert oldest["next_cursor"] is None
    bad = client.get("/api/v1/chat/messages", params={**params, "cursor": "nope"})
    assert bad.status_code == 400


def test_approval_flow_is_audited(client):
    task_id, approval_id = request_approval(client)
    decide(client, approval_id, "approve")
    wait_for_task(client, task_id, "completed")
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    assert [(e["actor"], e["action"], e["target"]) for e in audit] == [
        ("system", "task.started", task_id),
        ("system", "approval.requested", approval_id),
        ("user", "approval.approved", approval_id),
        ("system", "task.started", task_id),
        ("system", "task.completed", task_id),
    ]


def test_decision_racing_expiry_still_completes(make_client, monkeypatch):
    client = make_client(approval_ttl_seconds=1)
    store = client.app.state.runtime.store
    get_task = store.get_task
    slow = []

    async def slow_get_task(task_id):
        if slow:
            await asyncio.sleep(1.2)
        return await get_task(task_id)

    monkeypatch.setattr(store, "get_task", slow_get_task)
    task_id, approval_id = request_approval(client)
    slow.append(True)
    assert decide(client, approval_id, "approve").status_code == 200
    slow.clear()
    wait_for_task(client, task_id, "completed")


def test_deciding_a_recorded_expiry_says_it_expired(make_client):
    client = make_client(approval_ttl_seconds=0)
    task_id, approval_id = request_approval_that_expires(client)
    for decision in ("approve", "reject"):
        response = decide(client, approval_id, decision)
        assert response.status_code == 409
        assert "만료" in response.json()["error"]["message"]


def request_approval_that_expires(client):
    response = client.post("/api/v1/chat/messages", json={"text": "!demo-approval 메일 발송"})
    task = wait_for_task(client, response.json()["task_id"], "canceled")
    return task["id"], task["approval_id"]

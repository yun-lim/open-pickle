from __future__ import annotations

import time

import pytest
from starlette.websockets import WebSocketDisconnect

from .conftest import TOKEN

WS_URL = f"/ws/chat?token={TOKEN}"


def wait_for_task(client, task_id, status):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        task = client.get(f"/api/v1/tasks/{task_id}").json()
        if task["status"] == status:
            return task
        time.sleep(0.02)
    raise AssertionError(f"task {task_id} is {task['status']}, expected {status}")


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

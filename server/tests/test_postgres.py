from __future__ import annotations

import asyncpg
import pytest

from .conftest import build_client, needs_postgres
from .test_answer_notifications import wait_for_outbox
from .test_runtime import decide, request_approval, wait_for_task

pytestmark = needs_postgres


@pytest.fixture
def runtime(database_url):
    def start(**overrides):
        return build_client(store="postgres", database_url=database_url, **overrides)

    return start


def test_state_survives_restart(runtime):
    notification = {
        "notification_id": "n1",
        "package_name": "com.example",
        "text": "hello",
        "posted_at": "2026-12-26T00:00:00Z",
    }
    sync_url = "/api/v1/devices/phone/notifications/sync"
    with runtime() as client:
        client.post("/api/v1/devices/register", json={"device_id": "phone"})
        client.post(sync_url, json={"items": [notification]})
        chat = client.post("/api/v1/chat/messages", json={"text": "안녕"}).json()
        wait_for_task(client, chat["task_id"], "completed")
        task_id, approval_id = request_approval(client)
        params = {"conversation_id": chat["conversation_id"]}
        messages = client.get("/api/v1/chat/messages", params=params).json()
        wait_for_outbox(client, 2)
        outbox = client.get("/api/v1/devices/phone/notifications/outbox").json()
        assert [i["kind"] for i in outbox["items"]] == ["chat_completed", "approval_requested"]
        assert outbox["items"][0]["device_id"] == "phone"

    with runtime() as client:
        assert client.get("/api/v1/chat/messages", params=params).json() == messages
        assert client.get("/api/v1/devices/phone/notifications/outbox").json() == outbox
        assert client.post(sync_url, json={"items": [notification]}).json()["dropped"] == 1
        pending = client.get("/api/v1/approvals").json()["items"]
        assert [a["id"] for a in pending] == [approval_id]
        assert decide(client, approval_id, "approve").status_code == 200
        wait_for_task(client, task_id, "completed")


def test_approval_that_expired_while_down_is_rejected(runtime):
    with runtime(approval_ttl_seconds=0) as client:
        client.app.state.runtime.store.expire_approval = _never_expire
        task_id, approval_id = request_approval(client)
    with runtime() as client:
        wait_for_task(client, task_id, "canceled")
        assert client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "expired"


async def _never_expire(approval_id):
    return None


def test_interrupted_task_fails_without_rerun(runtime):
    with runtime() as client:
        store = client.app.state.runtime.store

        async def interrupted():
            task = await store.create_task(kind="chat", title="중단")
            await store.update_task(task.id, status="running")
            return task.id

        task_id = client.portal.call(interrupted)
    with runtime() as client:
        assert "재시작" in client.get(f"/api/v1/tasks/{task_id}").json()["error"]
        assert client.get(f"/api/v1/tasks/{task_id}").json()["status"] == "failed"


def test_health_reports_database_state(runtime):
    with runtime() as client:
        assert client.get("/health").json()["status"] == "ok"
        client.portal.call(client.app.state.runtime.store.close)
        body = client.get("/health").json()
        assert body["status"] == "degraded"
        assert {d["name"]: d["ok"] for d in body["dependencies"]}["database"] is False


async def test_memories_are_ranked_by_cosine_distance(database_url):
    def vector(x, y):
        return str([x, y] + [0] * 1534)

    conn = await asyncpg.connect(database_url)
    try:
        await conn.executemany(
            "INSERT INTO memories (content, embedding) VALUES ($1, $2::text::vector)",
            [("far", vector(0, 1)), ("near", vector(1, 0.1))],
        )
        rows = await conn.fetch(
            "SELECT content FROM memories ORDER BY embedding <=> $1::text::vector LIMIT 5",
            vector(1, 0),
        )
    finally:
        await conn.close()
    assert [r["content"] for r in rows] == ["near", "far"]

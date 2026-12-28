"""앱을 닫아 둔 사용자에게 답이 끝났음을 알린다 (#47 P0-2)."""
from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from app.schemas import RiskLevel

from .test_agent import chat, deepseek, sse, text_reply, tool_reply  # noqa: F401
from .test_response_speed import register
from .test_runtime import PATIENCE, decide, wait_for_task, wait_until_idle
from .test_scheduler import SCHEDULES_URL

OUTBOX_URL = "/api/v1/devices/phone/notifications/outbox"


def wait_for_outbox(client, count):
    deadline = time.time() + PATIENCE
    while time.time() < deadline:
        items = client.get(OUTBOX_URL).json()["items"]
        if len(items) >= count:
            break
        time.sleep(0.05)
    return items


@pytest.mark.parametrize(
    ("reply", "kind", "title", "body"),
    [
        (text_reply("가" * 600), "chat_completed", "답변이 왔어요", "가" * 500),
        (httpx.Response(402), "task_updated", "답하지 못했어요", "모델 계정의 잔액이 부족합니다"),
    ],
    ids=["answered", "failed"],
)
def test_the_end_of_an_answer_is_left_for_every_device(deepseek, reply, kind, title, body):  # noqa: F811
    client, _ = deepseek([reply])
    for device in ("phone", "tablet"):
        client.post("/api/v1/devices/register", json={"device_id": device})
    accepted = chat(client)
    (item,) = wait_for_outbox(client, 1)
    assert (item["kind"], item["title"], item["body"]) == (kind, title, body)
    assert item["payload"] == {
        "task_id": accepted["task_id"],
        "conversation_id": accepted["conversation_id"],
    }
    tablet = client.get(OUTBOX_URL.replace("phone", "tablet")).json()["items"]
    assert [i["title"] for i in tablet] == [title]


def test_a_notification_is_left_for_every_device_or_none(deepseek, monkeypatch):  # noqa: F811
    client, _ = deepseek([text_reply("네")])
    for device in ("phone", "tablet"):
        client.post("/api/v1/devices/register", json={"device_id": device})
    store = client.app.state.runtime.store
    add, tried = store.add_outbox, []

    async def fails_at_the_second(device_id, **notice):
        tried.append(device_id)
        if len(tried) == 2:
            raise RuntimeError("저장하지 못함")
        return await add(device_id, **notice)

    monkeypatch.setattr(store, "add_outbox", fails_at_the_second)
    wait_for_task(client, chat(client)["task_id"], "completed")
    wait_until_idle(client)
    assert tried == ["phone", "tablet"]
    assert client.get(OUTBOX_URL).json()["items"] == []


def test_a_notification_that_takes_long_to_save_is_not_missed(client):
    """폰은 마지막으로 받은 번호의 뒤만 읽는다. 뒷번호를 먼저 보이면 앞 번호는 다시 보지 않는다."""
    store = client.app.state.runtime.store

    def add(body):
        return store.add_outbox("phone", kind="chat_completed", title="", body=body)

    async def save_two():
        added, go = asyncio.Event(), asyncio.Event()

        async def slow():
            async with store.atomic():
                await add("늦게 끝난 저장")
                added.set()
                await go.wait()

        first = asyncio.create_task(slow())
        await added.wait()
        second = asyncio.create_task(add("바로 끝난 저장"))
        await asyncio.wait({second}, timeout=0.3)
        seen, cursor = await store.list_outbox("phone")
        go.set()
        await asyncio.gather(first, second)
        rest, _ = await store.list_outbox("phone", cursor)
        return [notice.body for notice in seen + rest]

    assert client.portal.call(save_two) == ["늦게 끝난 저장", "바로 끝난 저장"]


def test_the_notification_leaves_out_what_was_said_before_using_a_tool(deepseek):  # noqa: F811
    first = {"index": 0, "id": "call_1", "function": {"name": "get_current_time", "arguments": "{}"}}
    looking = sse(
        {"choices": [{"delta": {"content": "회의는 10시입니다."}}]},
        {"choices": [{"delta": {"tool_calls": [first]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )
    client, _ = deepseek([looking, text_reply("3시입니다")])
    accepted = chat(client)
    (item,) = wait_for_outbox(client, 1)
    assert item["body"] == "3시입니다"
    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).json()["items"]
    assert messages[-1]["text"] == "회의는 10시입니다.\n\n3시입니다"


def test_a_rejected_request_leaves_only_the_approval_notification(deepseek):  # noqa: F811
    client, _ = deepseek([tool_reply("open_page")])
    register(client, RiskLevel.HIGH)
    accepted = chat(client)
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "reject")
    wait_for_task(client, accepted["task_id"], "canceled")
    time.sleep(0.2)
    assert [i["kind"] for i in wait_for_outbox(client, 1)] == ["approval_requested"]


def test_a_schedule_run_is_announced_once(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply("빨래 꺼내세요")])
    created = client.post(
        SCHEDULES_URL,
        json={
            "title": "빨래",
            "prompt": "빨래 알림",
            "schedule_type": "daily",
            "daily_time": "09:00",
        },
    ).json()
    run = client.post(f"{SCHEDULES_URL}/{created['id']}/run").json()
    wait_for_task(client, run["task_id"], "completed")
    wait_for_outbox(client, 1)
    time.sleep(0.2)
    (item,) = client.get(OUTBOX_URL).json()["items"]
    assert (item["title"], item["body"]) == ("스케줄 · 빨래", "빨래 꺼내세요")
    assert item["payload"]["schedule_id"] == created["id"]

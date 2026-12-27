"""조건이 맞을 때만 알리는 스케줄 (#47 P1)."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.router import ToolSpec
from app.schemas import RiskLevel
from app.store import MAIN_CONVERSATION_ID
from app.tools.registry import Tool

from .conftest import TOKEN
from .test_agent import deepseek, text_reply, tool_reply  # noqa: F401
from .test_memory import add_page_tool, remember
from .test_runtime import receive_until
from .test_scheduler import SCHEDULES_URL, call, create_schedule, outbox_items

CONDITION = "서울에 오늘 비 예보가 있다"


def checks(*statuses):
    """한 번 실행할 때마다 조건 확인 결과를 알리고 답하는 모델."""
    replies = []
    for status in statuses:
        if status is not None:
            replies.append(tool_reply("report_condition", json.dumps({"status": status})))
        replies.append(text_reply(f"확인 결과 {status}"))
    return replies


def run_due(client, schedule_id, times=1):
    """예약 시각이 된 것처럼 실행하고 실행마다 알렸는지 돌려준다."""
    runtime = client.app.state.runtime
    notified = []
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        for _ in range(times):
            due = datetime.now(UTC) - timedelta(seconds=1)
            call(client, runtime.store.update_schedule, schedule_id, next_run_at=due)
            call(client, runtime.scheduler.run_once)
            event = receive_until(ws, "schedule.updated")[-1]["data"]
            notified.append(event["notified"])
    return notified


def bodies(client):
    return [item["body"] for item in outbox_items(client)]


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, [False, True, True, False, True]),
        ({"silent_if_unchanged": True}, [False, True, False, False, True]),
    ],
    ids=["every time it is met", "once while it stays met"],
)
def test_only_a_met_condition_is_announced(deepseek, options, expected):  # noqa: F811
    client, sent = deepseek(checks("not_met", "met", "met", "not_met", "met"))
    schedule = create_schedule(client, condition=CONDITION, **options)
    assert run_due(client, schedule["id"], 5) == expected
    assert bodies(client) == ["확인 결과 met"] * expected.count(True)
    assert CONDITION in sent[0]["messages"][-1]["content"]
    assert client.get(f"{SCHEDULES_URL}/{schedule['id']}").json()["condition_met"] is True


def test_the_schedule_turns_off_after_the_condition_is_met_once(deepseek):  # noqa: F811
    client, _ = deepseek(checks("not_met", "met", "met"))
    schedule = create_schedule(client, condition=CONDITION, stop_when_met=True)
    assert run_due(client, schedule["id"], 2) == [False, True]
    url = f"{SCHEDULES_URL}/{schedule['id']}"
    stopped = client.get(url).json()
    assert (stopped["enabled"], stopped["next_run_at"]) == (False, None)
    turned_on = client.patch(url, json={"enabled": True}).json()
    assert turned_on["next_run_at"] is not None and turned_on["condition_met"] is None
    assert run_due(client, schedule["id"]) == [True]


def test_a_check_that_keeps_failing_is_announced_once(deepseek):  # noqa: F811
    replies = [*checks(None, "unknown"), httpx.Response(402), *checks("not_met", "unknown")]
    client, _ = deepseek(replies)
    schedule = create_schedule(client, condition=CONDITION)
    assert run_due(client, schedule["id"], 5) == [True, False, False, False, True]
    assert bodies(client) == [
        "실패: 조건을 확인하지 못했습니다. 확인 결과 None",
        "실패: 조건을 확인하지 못했습니다. 확인 결과 unknown",
    ]


@pytest.mark.parametrize(
    ("status", "notified", "announced"),
    [
        ("not_met", False, []),
        ("met", True, ["실패: 조건은 맞았지만 답을 끝내지 못했습니다. 모델 계정의 잔액이 부족합니다"]),
    ],
)
def test_the_verdict_counts_even_if_the_answer_fails(deepseek, status, notified, announced):  # noqa: F811
    client, _ = deepseek([checks(status)[0], httpx.Response(402)])
    schedule = create_schedule(client, condition=CONDITION, stop_when_met=True)
    assert run_due(client, schedule["id"]) == [notified]
    assert bodies(client) == announced
    assert client.get(f"{SCHEDULES_URL}/{schedule['id']}").json()["enabled"] is not notified


def shown(client):
    """사용자와의 대화에 보이는 글."""
    url = f"/api/v1/conversations/{MAIN_CONVERSATION_ID}/messages"
    items = client.get(url).json()["items"]
    assert {m["role"] for m in items} <= {"assistant", "tool"}
    return [m["text"] for m in items if m["role"] == "assistant"]


def test_silent_checks_do_not_fill_the_conversation_list(deepseek):  # noqa: F811
    client, _ = deepseek(checks("not_met", "met", "not_met"))
    schedule = create_schedule(client, prompt="비 예보 확인", condition=CONDITION)
    run_due(client, schedule["id"], 3)
    (listed,) = client.get("/api/v1/conversations").json()["items"]
    (notice,) = outbox_items(client)
    assert listed["id"] == notice["payload"]["conversation_id"] == MAIN_CONVERSATION_ID
    assert shown(client) == ["확인 결과 met"]
    tasks = client.get("/api/v1/tasks").json()["items"]
    assert sorted(t["result"] for t in tasks) == ["확인 결과 met", *["확인 결과 not_met"] * 2]


def test_a_manual_check_always_shows_its_result(deepseek):  # noqa: F811
    client, _ = deepseek(checks("not_met"))
    schedule = create_schedule(client, condition=CONDITION)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        run = client.post(f"{SCHEDULES_URL}/{schedule['id']}/run").json()
        assert receive_until(ws, "schedule.updated")[-1]["data"]["notified"] is False
    assert run["conversation_id"] == MAIN_CONVERSATION_ID
    assert shown(client) == ["확인 결과 not_met"]


async def _set(event):
    event.set()


@pytest.mark.parametrize(
    ("change", "enabled", "notified"),
    [
        ({"condition": "눈 예보가 있다"}, True, False),
        ({"enabled": False}, False, False),
        ({"stop_when_met": False}, True, True),
    ],
    ids=["condition changed", "turned off", "told to keep going"],
)
def test_a_change_during_the_check_wins(deepseek, change, enabled, notified):  # noqa: F811
    client, _ = deepseek(checks("met"))
    schedule = create_schedule(client, condition=CONDITION, stop_when_met=True)
    runtime = client.app.state.runtime
    checked, changed = asyncio.Event(), asyncio.Event()
    get_task = runtime.store.get_task

    async def wait_for_change(task_id):
        checked.set()
        await changed.wait()
        return await get_task(task_id)

    runtime.store.get_task = wait_for_change
    due = datetime.now(UTC) - timedelta(seconds=1)
    call(client, runtime.store.update_schedule, schedule["id"], next_run_at=due)
    call(client, runtime.scheduler.run_once)
    call(client, checked.wait)
    client.patch(f"{SCHEDULES_URL}/{schedule['id']}", json=change).raise_for_status()
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        call(client, _set, changed)
        finished = receive_until(ws, "schedule.updated")[-1]["data"]
    assert finished["notified"] is notified
    assert finished["schedule"]["enabled"] is enabled
    assert finished["schedule"]["condition_met"] is (True if notified else None)
    assert len(outbox_items(client)) == notified


def test_the_condition_can_be_changed_and_removed(client):
    schedule = create_schedule(client, condition=CONDITION)
    url = f"{SCHEDULES_URL}/{schedule['id']}"
    store = client.app.state.runtime.store
    call(client, store.update_schedule, schedule["id"], condition_met=True, check_failing=True)
    kept = client.patch(url, json={"title": "이름만"}).json()
    assert (kept["condition"], kept["condition_met"]) == (CONDITION, True)
    changed = client.patch(url, json={"condition": "눈 예보가 있다"}).json()
    assert (changed["condition_met"], changed["check_failing"]) == (None, False)
    assert client.patch(url, json={"condition": None}).json()["condition"] is None
    assert client.patch(url, json={"condition": "  "}).status_code == 422


@pytest.mark.parametrize("condition", [None, "비가 온다"])
def test_a_due_reminder_is_told_now_and_cannot_be_booked_again(deepseek, condition):  # noqa: F811
    replies = checks("met") if condition else [text_reply("약 먹을 시간이에요")]
    client, sent = deepseek(replies)
    body = {"title": "약", "prompt": "약 먹으라고 알려 줘", "schedule_type": "daily", "daily_time": "08:00"}
    created = client.post("/api/v1/schedules", json=body | {"condition": condition}).json()
    run_due(client, created["id"])
    offered = {tool["function"]["name"] for tool in sent[0]["tools"]}
    assert not offered & {"create_schedule", "update_schedule"}
    assert "list_schedules" in offered and ("report_condition" in offered) is bool(condition)
    asked = sent[0]["messages"][-1]["content"]
    assert "아래 부탁을 지금 한다" in asked and "약 먹으라고 알려 줘" in asked
    assert "create_schedule" in {tool.spec.name for tool in client.app.state.runtime.tools.tools}


def run_now(client, schedule_id):
    """사용자가 "지금 실행"을 누른 것."""
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        assert client.post(f"{SCHEDULES_URL}/{schedule_id}/run").status_code == 202
        receive_until(ws, "schedule.updated")


@pytest.mark.parametrize("condition", [None, CONDITION], ids=["always", "conditional"])
@pytest.mark.parametrize("run", [run_due, run_now])
def test_a_run_is_told_who_started_it_and_that_its_answer_is_the_notice(
    deepseek, run, condition  # noqa: F811
):
    replies = checks("met") if condition else [text_reply("약 먹을 시간이에요")]
    client, sent = deepseek(replies)
    schedule = create_schedule(client, prompt="약 먹으라고 알려 줘", condition=condition)
    run(client, schedule["id"])
    asked = sent[0]["messages"][-1]["content"]
    due = run is run_due
    assert ("예약해 둔 시각이 되어" in asked) is ("이 자리에 없" in asked) is due
    assert ("사용자가 예약해 둔 아래 부탁을 지금 해 보라고 직접 눌렀다" in asked) is not due
    assert "알림을 보냈다거나 보내겠다고 쓰지 말고 알릴 내용만 쓴다" in asked
    assert "하고 나서 결과를 쓰고, 못 했으면 못 했다고 쓴다" in asked
    assert "다시 예약하지 않는다" in asked and "약 먹으라고 알려 줘" in asked
    assert (CONDITION in asked) is bool(condition)


@pytest.mark.parametrize("run", [run_due, run_now])
@pytest.mark.parametrize(
    "asked",
    [{"prompt": "텐트 챙기라고 해 줘"}, {"prompt": "챙길 것", "condition": "텐트가 마른 날씨다"}],
    ids=["prompt", "condition"],
)
def test_a_run_recalls_what_the_user_wrote_about(deepseek, run, asked):  # noqa: F811
    client, sent = deepseek(checks("met") if "condition" in asked else [text_reply("챙기세요")])
    remember(client, "텐트는 창고 왼쪽 선반의 파란 가방 안에 있다")
    for sound in ("종", "새"):
        words = f"예약 알림은 바로 {sound} 소리로 내용을 지금 시각과 다시 읽는다"
        remember(client, words + "." * (230 - len(words)))
    # 남는 자리에 우연히 들어가지 않게, 더 짧고 최근인 기억으로 채운다.
    for size in [10] * 15 + [400] * 12:
        remember(client, "가" * size)
    run(client, create_schedule(client, **asked)["id"])
    assert "파란 가방" in sent[0]["messages"][0]["content"]


def test_an_address_in_the_condition_opens_without_approval(deepseek):  # noqa: F811
    url = "https://shop.example/tent"
    client, sent = deepseek(
        [tool_reply("read_page"), tool_reply("open_page", json.dumps({"url": url})), *checks("met")]
    )
    add_page_tool(client)
    opened = []

    async def open_page(arguments):
        opened.append(arguments["url"])
        return "재고 있음"

    spec = ToolSpec("open_page", "열기")
    client.app.state.runtime.tools.register(
        Tool(spec, RiskLevel.LOW, open_page, returns_untrusted=True, url_argument="url")
    )
    schedule = create_schedule(client, prompt="텐트 재고", condition=f"{url} 에 재고가 있다")
    assert run_due(client, schedule["id"]) == [True]
    assert opened == [url]

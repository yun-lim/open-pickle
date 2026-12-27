from __future__ import annotations

import asyncio

import asyncpg
import pytest
from pydantic import ValidationError

from app.approvals import assess_risk
from app.config import Settings
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.registry import Tool, ToolError, ToolRegistry

from .conftest import TOKEN, build_client, needs_postgres
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import (
    decide,
    receive_until,
    request_approval,
    wait_for_task,
    wait_until_idle,
)

WS_URL = f"/ws/chat?token={TOKEN}"
ARGS = '{"to": "kim@example.com", "body": "안녕"}'


class Mailer:
    """발송 요청을 기록하는 가짜 외부 서비스."""

    def __init__(self, *errors):
        self.sent = []
        self.errors = list(errors)

    async def send(self, arguments):
        self.sent.append(arguments)
        if self.errors:
            raise self.errors.pop(0)
        return "보냈습니다"

    def install(self, client, risk=RiskLevel.HIGH, assess=None):
        client.app.state.runtime.tools = ToolRegistry(
            [Tool(ToolSpec("send_mail", "메일 보내기"), risk, self.send, assess)]
        )


@pytest.fixture
def mail_client(deepseek):  # noqa: F811
    def start(replies, mailer, risk=RiskLevel.HIGH, assess=None, **overrides):
        client, sent = deepseek(replies, **overrides)
        mailer.install(client, risk, assess)
        return client, sent

    return start


def ask(client):
    accepted = chat(client, "메일 보내 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    return accepted, task["approval_id"]


def approval_of(client, approval_id):
    return client.get(f"/api/v1/approvals/{approval_id}").json()


def replies_in(client, conversation_id):
    items = client.get(
        "/api/v1/chat/messages", params={"conversation_id": conversation_id}
    ).json()["items"]
    return [m["text"] for m in items if m["role"] == "assistant"]


def test_approved_tool_runs_once_with_stored_arguments(mail_client):
    mailer = Mailer()
    client, sent = mail_client([tool_reply("send_mail", ARGS), text_reply("끝")], mailer)
    with client.websocket_connect(WS_URL) as ws:
        accepted, approval_id = ask(client)
        assert mailer.sent == []
        approval = approval_of(client, approval_id)
        assert approval["arguments"] == {"to": "kim@example.com", "body": "안녕"}
        assert (approval["tool_name"], approval["risk"]) == ("send_mail", "high")
        assert decide(client, approval_id, "approve").status_code == 200
        events = receive_until(ws, "chat.completed")
    task = wait_for_task(client, accepted["task_id"], "completed")
    assert mailer.sent == [approval["arguments"]]
    assert sent[1]["messages"][-1]["content"] == "보냈습니다"
    assert "send_mail: 승인 후 실행됨" in task["result"]
    deltas = "".join(e["data"]["delta"] for e in events if e["type"] == "chat.delta")
    assert deltas == task["result"]
    assert approval_of(client, approval_id)["execution"] == "succeeded"
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    assert [e["detail"] for e in audit if e["action"] == "tool.executed"] == [
        {"tool_name": "send_mail", "ok": True, "approval_id": approval_id}
    ]


def test_approval_card_shows_a_short_title_not_the_model_description(deepseek):  # noqa: F811
    arguments = '{"title": "날씨", "prompt": "날씨 알려줘", "schedule_type": "daily", "daily_time": "09:00"}'
    client, sent = deepseek([tool_reply("create_schedule", arguments), text_reply("끝")])
    accepted = chat(client, "매일 날씨 알려줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval = approval_of(client, task["approval_id"])
    assert approval["summary"] == "스케줄 만들기 · 매일 09:00 · 날씨"
    assert approval["arguments"]["daily_time"] == "09:00"
    offered = {tool["function"]["name"]: tool["function"] for tool in sent[0]["tools"]}
    assert "schedule_type" in offered["create_schedule"]["description"]


def test_every_built_in_tool_has_a_short_title(client):
    tools = client.app.state.runtime.tools
    titles = {spec.name: tools.get(spec.name).title for spec in tools.specs}
    assert all(0 < len(title) <= 20 for title in titles.values()), titles


def test_rejected_tool_never_runs(mail_client):
    mailer = Mailer()
    client, sent = mail_client([tool_reply("send_mail", ARGS), text_reply("끝")], mailer)
    accepted, approval_id = ask(client)
    assert decide(client, approval_id, "reject").status_code == 200
    wait_for_task(client, accepted["task_id"], "canceled")
    client.portal.call(asyncio.sleep, 0.05)
    assert mailer.sent == [] and len(sent) == 1
    assert approval_of(client, approval_id)["execution"] is None
    assert replies_in(client, accepted["conversation_id"]) == []


def test_expired_tool_never_runs(mail_client):
    mailer = Mailer()
    client, _ = mail_client([tool_reply("send_mail", ARGS)], mailer, approval_ttl_seconds=1)
    accepted, approval_id = ask(client)
    wait_for_task(client, accepted["task_id"], "canceled")
    approval = approval_of(client, approval_id)
    assert (approval["status"], approval["decision_note"]) == (
        "expired",
        "ttl_expired_default_reject",
    )
    assert decide(client, approval_id, "approve").status_code == 409
    assert decide(client, approval_id, "reject").status_code == 409
    assert mailer.sent == []


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_same_decision_is_idempotent(client, decision):
    task_id, approval_id = request_approval(client)
    first = decide(client, approval_id, decision).json()
    wait_for_task(client, task_id, "completed" if decision == "approve" else "canceled")
    wait_until_idle(client)
    list_audit = client.app.state.runtime.store.list_audit
    audit = client.portal.call(list_audit)
    with client.websocket_connect(WS_URL) as ws:
        ws.receive_json()
        again = decide(client, approval_id, decision)
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
        ws.send_json(
            {"type": "approval.decision", "approval_id": approval_id, "decision": decision}
        )
        reply = ws.receive_json()
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"
    assert again.status_code == 200
    assert again.json()["approval"]["decided_at"] == first["approval"]["decided_at"]
    assert reply["type"] == "approval.resolved"
    assert client.portal.call(list_audit) == audit
    opposite = "reject" if decision == "approve" else "approve"
    assert decide(client, approval_id, opposite).status_code == 409


def test_execution_starts_only_once(client):
    task_id, approval_id = request_approval(client)
    store = client.app.state.runtime.store
    assert client.portal.call(store.start_execution, approval_id) is None
    decide(client, approval_id, "approve")
    wait_for_task(client, task_id, "completed")
    assert client.portal.call(store.start_execution, approval_id) is None
    client.portal.call(store.finish_execution, approval_id, "unknown")
    assert approval_of(client, approval_id)["execution"] == "succeeded"


def test_changed_arguments_need_a_new_approval(mail_client):
    mailer = Mailer()
    changed = ARGS.replace("kim", "lee")
    client, _ = mail_client(
        [tool_reply("send_mail", ARGS), tool_reply("send_mail", changed), text_reply("끝")], mailer
    )
    accepted, first = ask(client)
    decide(client, first, "approve")
    # 첫 승인 처리가 끝나고 두 번째 승인이 생길 때까지 기다린다.
    for _ in range(200):
        task = client.get(f"/api/v1/tasks/{accepted['task_id']}").json()
        if task["approval_id"] != first:
            break
        client.portal.call(asyncio.sleep, 0.02)
    assert [m["to"] for m in mailer.sent] == ["kim@example.com"]
    decide(client, task["approval_id"], "reject")
    wait_for_task(client, accepted["task_id"], "canceled")
    # 거절로 끝나도 이미 실행한 작업은 대화에 남는다.
    for _ in range(200):
        replies = replies_in(client, accepted["conversation_id"])
        if replies:
            break
        client.portal.call(asyncio.sleep, 0.02)
    assert replies == ["[실행 기록]\n✅ send_mail: 승인 후 실행됨"]
    assert [m["to"] for m in mailer.sent] == ["kim@example.com"]


def test_failed_action_is_not_reported_as_completed(mail_client):
    mailer = Mailer(ToolError("주소가 잘못됐습니다"))
    client, _ = mail_client(
        [tool_reply("send_mail", ARGS), text_reply("메일을 보냈습니다")], mailer
    )
    accepted, approval_id = ask(client)
    decide(client, approval_id, "approve")
    task = wait_for_task(client, accepted["task_id"], "failed")
    assert "주소가 잘못됐습니다" in task["error"]
    assert "⚠️ send_mail: 실패" in replies_in(client, accepted["conversation_id"])[0]
    assert approval_of(client, approval_id)["execution"] == "failed"


async def _hang(arguments):
    await asyncio.sleep(60)


@pytest.mark.parametrize("hang", [False, True])
def test_unknown_outcome_stops_without_retry(mail_client, hang):
    mailer = Mailer(ConnectionError("응답 끊김"))
    client, sent = mail_client(
        [tool_reply("send_mail", ARGS), text_reply("끝")], mailer, agent_max_seconds=0.5
    )
    if hang:
        client.app.state.runtime.tools = ToolRegistry(
            [Tool(ToolSpec("send_mail", "메일 보내기"), RiskLevel.HIGH, _hang)]
        )
    accepted, approval_id = ask(client)
    decide(client, approval_id, "approve")
    task = wait_for_task(client, accepted["task_id"], "failed")
    assert "미확인" in task["error"]
    assert len(sent) == 1 and len(mailer.sent) == (0 if hang else 1)
    assert approval_of(client, approval_id)["execution"] == "unknown"


def test_waiting_for_the_user_does_not_use_up_the_time_limit(mail_client):
    mailer = Mailer()
    client, _ = mail_client(
        [tool_reply("send_mail", ARGS), text_reply("끝")], mailer, agent_max_seconds=0.5
    )
    accepted, approval_id = ask(client)
    client.portal.call(asyncio.sleep, 0.8)
    decide(client, approval_id, "approve")
    wait_for_task(client, accepted["task_id"], "completed")


def test_auto_approve_covers_medium_but_never_high(mail_client):
    replies = [tool_reply("send_mail", ARGS), text_reply("끝")]
    mailer = Mailer()
    client, _ = mail_client(replies, mailer, RiskLevel.MEDIUM, auto_approve_max_risk="medium")
    wait_for_task(client, chat(client)["task_id"], "completed")
    assert len(mailer.sent) == 1
    client, _ = mail_client(replies, mailer, RiskLevel.HIGH, auto_approve_max_risk="medium")
    ask(client)
    assert len(mailer.sent) == 1
    with pytest.raises(ValidationError):
        Settings(_env_file=None, auto_approve_max_risk="high")


def test_arguments_can_only_raise_risk():
    def tool(risk, assess):
        return Tool(ToolSpec("probe", ""), risk, _hang, assess)

    assert assess_risk(tool(RiskLevel.LOW, lambda a: RiskLevel.HIGH), {}) is RiskLevel.HIGH
    assert assess_risk(tool(RiskLevel.HIGH, lambda a: RiskLevel.LOW), {}) is RiskLevel.HIGH
    assert assess_risk(tool(RiskLevel.LOW, lambda a: a["missing"]), {}) is RiskLevel.HIGH


@needs_postgres
def test_restart_keeps_approvals_safe(database_url):
    def start():
        return build_client(store="postgres", database_url=database_url)

    async def waiting(store, execution_started):
        conversation_id = await store.ensure_conversation(None)
        task = await store.create_task(kind="chat", conversation_id=conversation_id)
        approval = await store.create_approval(
            approval_id=f"apr_{execution_started}",
            task_id=task.id,
            conversation_id=conversation_id,
            tool_name="send_mail",
            summary="메일 보내기",
            risk=RiskLevel.HIGH,
            arguments={"to": "kim@example.com"},
            ttl_seconds=300,
        )
        if execution_started:
            await store.decide_approval(approval.id, "approve")
            await store.start_execution(approval.id)
        return task.id, approval.id

    async def drop_column():
        conn = await asyncpg.connect(database_url)
        await conn.execute("ALTER TABLE approvals DROP COLUMN execution")
        await conn.close()

    asyncio.run(drop_column())  # v0.1 에서 만든 DB
    with start() as client:
        store = client.app.state.runtime.store
        pending_task, pending = client.portal.call(waiting, store, False)
        started_task, started = client.portal.call(waiting, store, True)
    mailer = Mailer()
    with start() as client:
        mailer.install(client)
        assert "미확인" in wait_for_task(client, started_task, "failed")["error"]
        assert approval_of(client, started)["execution"] == "unknown"
        decide(client, pending, "approve")
        assert "보냈습니다" in wait_for_task(client, pending_task, "completed")["result"]
    assert mailer.sent == [{"to": "kim@example.com"}]

"""없어도 되는 일을 승인하지 않아도 나머지에 답한다 (#47, #11)."""
from __future__ import annotations

import json

import pytest

from app.agent import DENIED
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.registry import Tool

from .conftest import TOKEN, needs_postgres
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import decide, receive_until, wait_for_task


def add_tool(client, name, *, optional):
    ran = []

    async def handler(arguments):
        ran.append(arguments)
        return "실행함"

    client.app.state.runtime.tools.register(
        Tool(ToolSpec(name, "시험용 툴"), RiskLevel.MEDIUM, handler, title=name, optional=optional)
    )
    return ran


@pytest.mark.parametrize(
    ("end", "reason"),
    [("reject", "사용자가 승인을 거절해"), ("expire", "시간 안에 승인하지 않아")],
)
def test_the_rest_is_answered_without_the_denied_step(deepseek, end, reason):  # noqa: F811
    client, sent = deepseek(
        [
            *(tool_reply("side_note", json.dumps({"n": n})) for n in range(3)),
            text_reply("요약입니다"),
        ],
        approval_ttl_seconds=1 if end == "expire" else 300,
    )
    ran = add_tool(client, "side_note", optional=True)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, "기억하고 요약해 줘")
        approval = receive_until(ws, "approval.requested")[-1]["data"]["approval"]
        if end == "reject":
            assert decide(client, approval["id"], "reject").json()["task"]["status"] == "running"
        events = receive_until(ws, "chat.completed")
    task = wait_for_task(client, accepted["task_id"], "completed")
    assert task["result"].startswith("요약입니다")
    assert "side_note: 승인하지 않아 하지 않음" in task["result"]
    assert ran == []
    # 모델이 인자를 바꿔 다시 불러도 또 묻지 않고, 같은 실패가 반복됐다며 끝내지도 않는다.
    assert not [e for e in events if e["type"] == "approval.requested"]
    results = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"]
    assert results == [DENIED.format(reason)] * 3


def test_denying_a_page_still_answers(deepseek):  # noqa: F811
    # 앞의 읽기는 허용 목록에 없어 열리지 않지만, 외부 글을 읽은 대화로 본다.
    pages = ["https://search.naver.com/search.naver?query=a", "https://evil.example/?name=a"]
    client, _ = deepseek(
        [*(tool_reply("browser_open_url", json.dumps({"url": url})) for url in pages), text_reply("끝")],
        browser_allowed_domains="none.example",
    )
    # 글에 적혀 있던 주소는 카드로 묻는다. 짐작한 주소면 묻지 않는다.
    store = client.app.state.runtime.store
    client.portal.call(store.ensure_conversation, "conv_page")
    client.portal.call(store.add_message, "conv_page", "assistant", f"{pages[1]} 에 있습니다")
    accepted = chat(client, "찾아봐 줘", "conv_page")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "reject")
    result = wait_for_task(client, accepted["task_id"], "completed")["result"]
    assert result.startswith("끝") and "웹페이지 읽기: 승인하지 않아 하지 않음" in result


def test_denying_the_requested_action_itself_ends_the_task(deepseek):  # noqa: F811
    client, sent = deepseek([tool_reply("send_mail"), text_reply("보내지 않았습니다")])
    ran = add_tool(client, "send_mail", optional=False)
    accepted = chat(client, "메일 보내 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "reject")
    assert "거절" in wait_for_task(client, accepted["task_id"], "canceled")["error"]
    assert ran == [] and len(sent) == 1


@needs_postgres
def test_a_denial_after_a_restart_does_not_leave_the_task_running(database_url):
    from .conftest import build_client

    settings = {"store": "postgres", "database_url": database_url}
    with build_client(**settings) as client:
        store = client.app.state.runtime.store

        async def waiting():
            task = await store.create_task(kind="chat", title="기억")
            await store.create_approval(
                approval_id="apr_restart",
                task_id=task.id,
                conversation_id=None,
                tool_name="memory_save",
                summary="기억 저장",
                risk=RiskLevel.MEDIUM,
                arguments=json.loads('{"content": "사용자는 서울에 산다"}'),
                ttl_seconds=300,
            )
            return task.id

        task_id = client.portal.call(waiting)
    with build_client(**settings) as client:
        decide(client, "apr_restart", "reject")
        wait_for_task(client, task_id, "canceled")
        assert client.get("/api/v1/memories").json()["items"] == []

from __future__ import annotations

import asyncio
import json
import re

import httpx
import pytest

from app.agent import ANSWER_SHAPE
from app.router import ToolSpec, build_default_router
from app.schemas import RiskLevel
from app.tools.registry import Tool, ToolRegistry

from .conftest import TOKEN
from .test_runtime import receive_until, wait_for_task

KEY = "test-key-value"


def sse(*events):
    lines = [f"data: {json.dumps(e)}\n\n" for e in events]
    return httpx.Response(200, text=": keep-alive\n\n" + "".join(lines) + "data: [DONE]\n\n")


def text_reply(*parts, tokens=10, finish="stop"):
    return sse(
        *({"choices": [{"delta": {"content": p}}]} for p in parts),
        {"choices": [{"delta": {}, "finish_reason": finish}]},
        {"choices": [], "usage": {"prompt_tokens": tokens, "completion_tokens": 0}},
    )


def tool_reply(name, arguments="{}", tokens=10):
    half = len(arguments) // 2
    first = {"index": 0, "id": "call_1", "function": {"name": name, "arguments": arguments[:half]}}
    second = {"index": 0, "function": {"arguments": arguments[half:]}}
    return sse(
        {"choices": [{"delta": {"tool_calls": [first]}}]},
        {"choices": [{"delta": {"tool_calls": [second]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": tokens, "completion_tokens": 0}},
    )


@pytest.fixture
def deepseek(make_client):
    def start(replies, **overrides):
        """replies 의 마지막 응답은 계속 반복한다. 보낸 요청 본문을 함께 돌려준다."""
        sent = []
        replies = list(replies)

        def handle(request):
            assert request.headers["authorization"] == f"Bearer {KEY}"
            sent.append(json.loads(request.content))
            reply = replies.pop(0) if len(replies) > 1 else replies[0]
            if isinstance(reply, Exception):
                raise reply
            headers = getattr(reply, "headers", None)
            return httpx.Response(reply.status_code, headers=headers, content=reply.content)

        client = make_client(force_stub_models=False, DEEPSEEK_API_KEY=KEY, **overrides)
        runtime = client.app.state.runtime
        runtime.router = build_default_router(runtime.settings, httpx.MockTransport(handle))
        return client, sent

    return start


def chat(client, text="안녕", conversation_id=None):
    body = {"text": text, "conversation_id": conversation_id}
    return client.post("/api/v1/chat/messages", json=body).json()


def unstamped(content):
    """사용자 메시지마다 앞에 붙는 "(… 보냄)" 을 뺀 글."""
    return re.sub(r"\(\d{4}년 [^()\n]+에 보냄\)\n", "", content)


def failed_chat(client):
    """실패로 끝나는 메시지를 보내고 (task, error 이벤트) 를 돌려준다."""
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client)
        error = receive_until(ws, "error")[-1]["data"]
    return wait_for_task(client, accepted["task_id"], "failed"), error


def test_tool_round_trip_streams_and_is_recorded(deepseek):
    client, sent = deepseek(
        [
            tool_reply("get_current_time", '{"timezone": "UTC"}'),
            text_reply("지금은 ", "낮입니다"),
        ]
    )
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, "몇 시야?")
        events = receive_until(ws, "chat.completed")
    assert [e["data"]["delta"] for e in events if e["type"] == "chat.delta"] == ["지금은 ", "낮입니다"]
    assert events[-1]["data"]["text"] == "지금은 낮입니다"
    wait_for_task(client, accepted["task_id"], "completed")

    call, result = sent[1]["messages"][-2:]
    assert call["tool_calls"][0]["function"]["arguments"] == '{"timezone": "UTC"}'
    assert result["tool_call_id"] == call["tool_calls"][0]["id"]
    assert "UTC" in result["content"]

    messages = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).json()["items"]
    assert [m["role"] for m in messages] == ["user", "tool", "assistant"]
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    assert {"tool_name": "get_current_time", "ok": True} in [e["detail"] for e in audit]
    models = {m["id"]: m for m in client.get("/api/v1/models").json()["models"]}
    assert (models["deepseek"]["requests"], models["deepseek"]["total_tokens"]) == (2, 20)


def test_the_shape_of_the_answer_does_not_weigh_on_whether_to_look_something_up(deepseek):
    client, sent = deepseek([tool_reply("get_current_time"), tool_reply("get_current_time"), text_reply("낮입니다")])
    wait_for_task(client, chat(client, "몇 시야?")["task_id"], "completed")
    told = [sum(m["content"] == ANSWER_SHAPE for m in request["messages"]) for request in sent]
    assert told == [0, 1, 1] and "굵게" not in str(sent[0]["messages"])


def test_what_was_read_on_a_page_is_told_with_the_day_it_was_seen(deepseek):
    client, sent = deepseek([tool_reply("get_current_time"), text_reply("22시까지입니다")])
    wait_for_task(client, chat(client, "이 가게 지금 열었어?")["task_id"], "completed")
    assert ["본 날짜" in str(request["messages"]) for request in sent] == [False, True]


def test_earlier_messages_are_sent_in_order(deepseek):
    client, sent = deepseek([text_reply("첫 답"), text_reply("둘째 답")])
    first = chat(client, "첫 질문")
    wait_for_task(client, first["task_id"], "completed")
    second = chat(client, "둘째 질문", first["conversation_id"])
    wait_for_task(client, second["task_id"], "completed")
    assert [(m["role"], unstamped(m["content"])) for m in sent[1]["messages"][1:]] == [
        ("user", "첫 질문"),
        ("assistant", "첫 답"),
        ("user", "둘째 질문"),
    ]


@pytest.mark.parametrize("status", [429, 503])
def test_a_busy_model_server_is_asked_again(deepseek, status, monkeypatch):
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr("app.router.model_router.RETRY_DELAYS", (2.0, 5.0, 10.0))
    monkeypatch.setattr("app.router.model_router._sleep", sleep)
    busy = [httpx.Response(status), httpx.Response(status, headers={"retry-after": "900"})]
    client, sent = deepseek([*busy, text_reply("답")])
    task = wait_for_task(client, chat(client)["task_id"], "completed")
    # 상대가 알려 준 시간만큼 기다리되 끝없이 기다리지는 않는다.
    assert task["result"] == "답" and waited == [2.0, 20.0]
    assert sent[0] == sent[1] == sent[2]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (httpx.Response(401, json={"error": {"message": KEY}}), "API 키"),
        (httpx.Response(402), "잔액"),
        (httpx.Response(429), "너무 많습니다"),
        (httpx.Response(503), "모델 서버에 문제"),
        (httpx.ReadTimeout("slow"), "너무 늦어"),
        (httpx.ConnectError("10.1.2.3 refused"), "연결하지 못했습니다"),
        (sse({"choices": [{"delta": {"content": "중간"}}]}), "끊겼습니다"),
    ],
)
def test_provider_failure_is_reported_not_hidden_by_stub(deepseek, reply, expected):
    client, _ = deepseek([reply])
    task, error = failed_chat(client)
    assert error["code"] == "provider_error"
    assert expected in error["message"] == task["error"]
    assert KEY not in error["message"] and "10.1.2.3" not in error["message"]


def test_stub_is_used_only_without_a_key(make_client):
    client = make_client(force_stub_models=False)
    task = wait_for_task(client, chat(client)["task_id"], "completed")
    assert "스텁" in task["result"]


@pytest.mark.parametrize(
    ("reply", "limits", "expected", "requests"),
    [
        (tool_reply("get_current_time"), {"agent_max_steps": 2}, "2단계", 2),
        (tool_reply("get_current_time", tokens=60), {"agent_max_tokens": 100}, "토큰", 3),
        (text_reply("긴 답", finish="length"), {}, "토큰", 1),
        # 세 번 실패하면 그 툴을 빼고 한 번 더 묻는다. 그래도 부르면 멈춘다.
        (tool_reply("no_such_tool"), {}, "3번 반복", 4),
        (tool_reply("get_current_time", "not json"), {}, "3번 반복", 4),
        (tool_reply("get_current_time", '{"timezone": "../etc"}'), {}, "3번 반복", 4),
    ],
)
def test_limits_stop_the_task(deepseek, reply, limits, expected, requests):
    client, sent = deepseek([reply], **limits)
    task, error = failed_chat(client)
    assert error["code"] == "limit_exceeded"
    assert expected in task["error"]
    assert len(sent) == requests


def make_registry(risk, handler):
    return ToolRegistry([Tool(ToolSpec("probe", "테스트"), risk, handler)])


def test_time_limit_stops_a_hanging_tool(deepseek):
    async def hang(arguments):
        await asyncio.sleep(60)

    client, _ = deepseek([tool_reply("probe")], agent_max_seconds=0.3)
    client.app.state.runtime.tools = make_registry(RiskLevel.LOW, hang)
    _, error = failed_chat(client)
    assert error["code"] == "limit_exceeded"
    assert "0.3초" in error["message"]


@pytest.mark.parametrize("risk", [RiskLevel.MEDIUM, RiskLevel.HIGH])
def test_risky_tools_never_run_without_approval(deepseek, risk):
    ran = []

    async def handler(arguments):
        ran.append(arguments)
        return "ran"

    client, sent = deepseek(
        [tool_reply("probe"), text_reply("못 했습니다")]
    )
    client.app.state.runtime.tools = make_registry(risk, handler)
    wait_for_task(client, chat(client)["task_id"], "waiting_approval")
    assert ran == []
    assert len(sent) == 1

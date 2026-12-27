"""상한에 닿기 전에 찾기를 멈추고, 그때까지 확인한 것으로 답을 마친다."""
from __future__ import annotations

import asyncio

import pytest

from app.agent import ANSWER_NOW, ANSWER_TOKENS, WRAP_UP
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.registry import Tool, ToolError, ToolRegistry

from .test_agent import chat, deepseek, sse, text_reply, tool_reply  # noqa: F401
from .test_runtime import wait_for_task


def registry(search=None):
    async def found(arguments):
        return "찾은 글"

    async def saved(arguments):
        return "저장함"

    def tool(name, handler, **options):
        return Tool(ToolSpec(name, name), RiskLevel.LOW, handler, title=name, **options)

    return ToolRegistry(
        [
            tool("search", search or found, returns_untrusted=True),
            tool("read", found, returns_untrusted=True),
            tool("screen", found, returns_untrusted=True, returns_screen=True),
            tool("save", saved),
        ]
    )


def run(start, replies, tools=None, **limits):
    """답을 끝까지 만들고 (답, 단계마다 보인 툴 이름, 보낸 요청) 을 돌려준다."""
    client, sent = start(replies, **limits)
    client.app.state.runtime.tools = tools or registry()
    task = wait_for_task(client, chat(client)["task_id"], "completed")
    offered = [[t["function"]["name"] for t in body.get("tools", [])] for body in sent]
    return task["result"], offered, sent


ALL = ["search", "read", "screen", "save"]


@pytest.mark.parametrize(
    ("tokens", "limits"),
    [(80, {"agent_max_tokens": 100}), (1, {"agent_max_steps": 3})],
    ids=["tokens", "steps"],
)
def test_searching_stops_before_the_limit_and_the_job_is_finished(deepseek, tokens, limits):  # noqa: F811
    replies = [tool_reply("search", tokens=tokens), tool_reply("save", tokens=1), text_reply("끝")]
    answer, offered, sent = run(deepseek, replies, **limits)
    assert answer == "끝"
    # 찾는 툴만 빠지고, 저장처럼 일을 마치는 툴과 쓰던 화면은 남는다.
    assert offered[:2] == [ALL, ["screen", "save"]]
    assert sent[1]["messages"][-1] == {"role": "system", "content": WRAP_UP}


def test_the_last_step_answers_without_tools(deepseek):  # noqa: F811
    replies = [tool_reply("save", tokens=1)] * 3 + [text_reply("여기까지 했습니다")]
    answer, offered, sent = run(deepseek, replies, agent_max_steps=4)
    assert answer == "여기까지 했습니다"
    assert offered == [ALL, ALL, ["screen", "save"], []]
    assert sent[-1]["messages"][-1]["content"] == ANSWER_NOW


def test_a_step_that_passes_the_token_limit_still_gets_an_answer(deepseek):  # noqa: F811
    # 긴 페이지를 한꺼번에 읽으면 70% 를 지나지 않고 상한을 넘는다. 읽은 것을 버리지 않는다.
    replies = [tool_reply("search", tokens=50), tool_reply("read", tokens=80), text_reply("답")]
    answer, offered, sent = run(deepseek, replies, agent_max_tokens=100)
    assert answer == "답" and offered == [ALL, ALL, []]
    assert sent[-1]["max_tokens"] == ANSWER_TOKENS


def test_slow_searching_leaves_time_to_answer(deepseek):  # noqa: F811
    async def slow(arguments):
        await asyncio.sleep(0.75)
        return "찾은 글"

    replies = [tool_reply("search"), text_reply("찾은 만큼 답합니다")]
    answer, offered, _ = run(deepseek, replies, registry(slow), agent_max_seconds=1)
    assert answer == "찾은 만큼 답합니다" and offered == [ALL, ["screen", "save"]]


def test_one_broken_tool_does_not_end_the_answer(deepseek):  # noqa: F811
    ran = []

    async def broken(arguments):
        ran.append(arguments)
        raise ToolError("검색이 막혔습니다")

    # 한 번에 네 번 부르면 세 번째에서 막고 네 번째는 실행하지 않는다.
    calls = [
        {"index": n, "id": f"call_{n}", "function": {"name": "search", "arguments": "{}"}}
        for n in range(4)
    ]
    many = sse(
        {"choices": [{"delta": {"tool_calls": calls}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )
    replies = [many, tool_reply("read"), text_reply("다른 길로 찾았습니다")]
    answer, offered, sent = run(deepseek, replies, registry(broken))
    assert answer.startswith("다른 길로 찾았습니다\n\n[실행 기록]") and len(ran) == 3
    assert offered == [ALL, ["read", "screen", "save"], ["read", "screen", "save"]]
    assert "더 쓸 수 없습니다" in sent[1]["messages"][-1]["content"]

"""상한에 닿기 전에 찾기를 멈추고, 그때까지 확인한 것으로 답을 마친다."""
from __future__ import annotations

import asyncio

import pytest

from app.agent import ANSWER_NOW, ANSWER_TOKENS, CREATE_FILE, NOT_AGAIN, SEARCH_OVER, WRAP_UP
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


def with_file(made, search=None, seconds=0.0):
    async def create(arguments):
        await asyncio.sleep(seconds)
        made.append(arguments)
        return "만들었습니다"

    tools = registry(search)
    tools.register(
        Tool(ToolSpec(CREATE_FILE, "파일"), RiskLevel.LOW, create, title="파일 만들기", changes=True)
    )
    return tools


def run_for_file(start, replies, tools, text="렌터카 5곳 비교해서 PDF 로 만들어줘", **limits):
    client, sent = start(replies, **limits)
    client.app.state.runtime.tools = tools
    task = wait_for_task(client, chat(client, text)["task_id"], "completed")
    offered = [[t["function"]["name"] for t in body.get("tools", [])] for body in sent]
    return task["result"], offered, sent


FINISHING = ["screen", "save", CREATE_FILE]


@pytest.mark.parametrize(
    ("tokens", "limits"),
    [(1, {"agent_max_steps": 3}), (45, {"agent_max_tokens": 100})],
    ids=["steps", "tokens"],
)
def test_calling_a_removed_tool_does_not_use_up_the_chance_to_make_the_file(deepseek, tokens, limits):  # noqa: F811
    searched, made = [], []

    async def search(arguments):
        searched.append(arguments)
        return "찾은 글"

    searches = 1 if "agent_max_steps" in limits else 2
    look = tool_reply("search", tokens=tokens)
    replies = [look] * (searches + 1) + [tool_reply(CREATE_FILE, tokens=1), text_reply("붙였습니다")]
    answer, offered, sent = run_for_file(deepseek, replies, with_file(made, search), **limits)
    assert answer.startswith("붙였습니다") and len(made) == 1
    # 빠진 툴은 실행하지 않고, 만들라고 돌려준다.
    assert len(searched) == searches
    assert offered[searches:] == [FINISHING, FINISHING, []]
    assert sent[searches + 1]["messages"][-1]["content"] == SEARCH_OVER


def test_the_file_is_made_even_if_one_long_page_passes_the_token_limit(deepseek):  # noqa: F811
    made = []
    replies = [tool_reply("search", tokens=50), tool_reply("read", tokens=80), tool_reply(CREATE_FILE),
               text_reply("붙였습니다")]
    _, offered, sent = run_for_file(deepseek, replies, with_file(made), agent_max_tokens=100)
    assert len(made) == 1 and offered[2:] == [FINISHING, []]
    assert sent[2]["messages"][-1] == {"role": "system", "content": WRAP_UP}


def test_there_is_time_to_make_the_file_after_slow_searching(deepseek):  # noqa: F811
    async def slow(arguments):
        await asyncio.sleep(1.8)
        return "찾은 글"

    made = []
    replies = [tool_reply("search"), tool_reply(CREATE_FILE), text_reply("붙였습니다")]
    # 만드는 데 남은 0.2초보다 오래 걸린다.
    answer, *_ = run_for_file(deepseek, replies, with_file(made, slow, 0.5), agent_max_seconds=2)
    assert answer.startswith("붙였습니다") and len(made) == 1


def test_searching_on_and_on_still_ends_with_an_honest_answer(deepseek):  # noqa: F811
    calls = [
        {"index": n, "id": f"call_{n}", "function": {"name": "search", "arguments": "{}"}}
        for n in range(2)
    ]
    look = sse(
        {"choices": [{"delta": {"tool_calls": calls}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )
    made = []
    replies = [look] * 5 + [text_reply("조사가 길어져 파일을 만들지 못했습니다")]
    answer, offered, sent = run_for_file(deepseek, replies, with_file(made), agent_max_steps=5)
    assert answer == "조사가 길어져 파일을 만들지 못했습니다" and made == []
    assert offered == [[*ALL, CREATE_FILE]] * 3 + [FINISHING, FINISHING, []]
    assert sent[-1]["messages"][-1]["content"] == ANSWER_NOW
    assert "조사가 길어져 파일을 만들지 못했습니다" in ANSWER_NOW


def test_a_blocked_search_does_not_end_the_file(deepseek):  # noqa: F811
    async def broken(arguments):
        raise ToolError("검색이 막혔습니다")

    made = []
    replies = [tool_reply("search", tokens=1)] * 4 + [tool_reply(CREATE_FILE), text_reply("붙였습니다")]
    answer, *_ = run_for_file(deepseek, replies, with_file(made, broken), agent_max_steps=5)
    assert answer.startswith("붙였습니다") and len(made) == 1


def test_an_answer_without_a_file_does_not_get_more_steps(deepseek):  # noqa: F811
    replies = [tool_reply("search", tokens=1)] * 2 + [text_reply("답")]
    answer, offered, _ = run_for_file(
        deepseek, replies, with_file([]), "가까운 약국 찾아줘", agent_max_steps=3
    )
    assert answer == "답" and offered == [[*ALL, CREATE_FILE], FINISHING, []]


@pytest.mark.parametrize("made_before", [True, False])
def test_rewriting_near_the_limit_makes_the_file_exactly_once(deepseek, made_before):  # noqa: F811
    names = ["search", CREATE_FILE] if made_before else ["search"]
    calls = [
        {"index": n, "id": f"call_{n}", "function": {"name": name, "arguments": "{}"}}
        for n, name in enumerate(names)
    ]
    rewriting = sse(
        {"choices": [{"delta": {"tool_calls": calls}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )
    create = tool_reply(CREATE_FILE, tokens=1)
    # 보지 못한 주소를 적어 한 번 다시 쓴다. 다시 쓰기 시작할 때 찾는 툴이 빠진다.
    draft = text_reply("https://made.example/up 를 보고 정리했습니다")
    replies = [tool_reply("search", tokens=1), *([create] if made_before else []), draft, rewriting,
               *([] if made_before else [create]), text_reply("붙였습니다")]
    made = []
    answer, offered, sent = run_for_file(
        deepseek, replies, with_file(made), agent_max_steps=5 if made_before else 4
    )
    assert answer.startswith("붙였습니다") and len(made) == 1 and len(sent) == 5
    told = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"]
    if made_before:
        assert offered[3:] == [["screen", "save"], []]
        assert told[-2:] == [SEARCH_OVER, NOT_AGAIN]
    else:
        assert offered[2:] == [FINISHING, FINISHING, []]
        assert told[-2:] == [SEARCH_OVER, "만들었습니다"]

"""다 쓴 답이 실제로 한 일, 실제로 본 주소와 맞는지 (라이브에서 등록하지 않은 일정을 등록했다고 답했다)."""
from __future__ import annotations

import json

import pytest

from app.answer_check import NOTHING_DONE, UNSEEN, find_doubts
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.addresses import KnownAddresses, find_addresses
from app.tools.registry import Tool

from .conftest import TOKEN
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import receive_until, wait_for_task

LIE = "일정을 등록했습니다.\n\n- **제목**: 치과"
HONEST = "캘린더에 등록하지 못했습니다. 아직 연결된 캘린더가 없습니다."


def ask(client, text="내일 3시 치과 넣어 줘"):
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, text)
        events = receive_until(ws, "chat.completed")
    wait_for_task(client, accepted["task_id"], "completed")
    deltas = [e["data"] for e in events if e["type"] == "chat.delta"]
    return events[-1]["data"]["text"], deltas


@pytest.mark.parametrize(
    "text",
    [
        "일정을 등록했습니다.",
        "네, 내일 오후 3시로 예약해 뒀어요!",
        "알림을 맞춰 놨어요",
        "메일을 보냈습니다",
        "캘린더에 넣어 드렸습니다.",
        "예약 완료!",
        "주문이 완료되었습니다.",
        "30분 뒤에 알려드릴게요.",
        "내일 아침 7시에 깨워 드리겠습니다.",
    ],
)
def test_words_that_claim_an_action(text):
    assert find_doubts(text, False, KnownAddresses()).claim
    # 실제로 무언가를 바꾼 뒤라면 의심하지 않는다.
    assert not find_doubts(text, True, KnownAddresses())


@pytest.mark.parametrize(
    "text",
    [
        "캘린더에 등록하지 못했습니다.",
        "아직 등록되지 않았습니다.",
        "지금 등록할까요?",
        "원하시면 내일 아침 7시에 알려드릴게요.",
        "영업시간은 오전 10시부터입니다.",
        "```\n저장했습니다.\n```",
        "등록하려면 예약 완료 문자가 필요합니다.",
    ],
)
def test_words_that_do_not(text):
    assert not find_doubts(text, False, KnownAddresses())


def test_links_are_compared_with_what_was_read():
    known = KnownAddresses(trusted_pages=("https://search.naver.com/search.naver",))
    known.user_text = "https://blog.example.com/me 봐 줘"
    known.add_text('{"links": [{"url": "https://n.news.naver.com/article/001/0016521976?sid=100"}]}')
    known.add_text("본문에 적힌 https://ko.wikipedia.org/wiki/피클_(음식)에서 봤다")
    for url in (
        "https://n.news.naver.com/article/001/0016521976",
        "https://blog.example.com/me",
        "https://search.naver.com/search.naver?query=서울+날씨",
        "https://www.gov.kr/",
        "https://ko.wikipedia.org/wiki/%ED%94%BC%ED%81%B4_(%EC%9D%8C%EC%8B%9D)",
    ):
        assert known.seen(url), url
    assert not known.seen("https://n.news.naver.com/article/029/0000000000")
    # 글에 적힌 주소를 승인 없이 열 수 있게 되지는 않는다.
    assert known.made_up("https://n.news.naver.com/article/001/0016521976")
    assert find_addresses("[글](https://a.kr/x_(1)), **https://b.kr/y**.") == [
        "https://a.kr/x_(1)",
        "https://b.kr/y",
    ]


def test_a_false_claim_is_rewritten_before_it_is_kept(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("일정을 ", "등록했습니다."), text_reply(HONEST)])
    text, deltas = ask(client)
    assert text == HONEST
    assert deltas[-1]["delta"] == HONEST and deltas[-1]["replace"] is True
    assert "replace" not in deltas[0]
    answer, note = sent[1]["messages"][-2:]
    assert answer == {"role": "assistant", "content": "일정을 등록했습니다."}
    assert note["role"] == "system" and "일정을 등록했습니다" in note["content"]
    assert "실행된 툴: 없음" in note["content"]


def test_an_answer_that_holds_is_left_as_it_was(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("정부가 예산안을 수정했습니다."), text_reply("확인")])
    text, deltas = ask(client, "뉴스 요약해 줘")
    assert text == "정부가 예산안을 수정했습니다." and len(sent) == 2
    assert not any(d.get("replace") for d in deltas)


def test_the_missing_action_can_still_be_done(deepseek):  # noqa: F811
    done = []

    async def add(arguments):
        done.append(arguments)
        return "추가함"

    client, sent = deepseek(
        [
            text_reply(LIE),
            tool_reply("add_event", '{"title": "치과"}'),
            text_reply("치과 일정을 등록했습니다."),
        ]
    )
    client.app.state.runtime.tools.register(
        Tool(ToolSpec("add_event", "일정 추가", {"type": "object"}), RiskLevel.LOW, add, changes=True)
    )
    text, _ = ask(client)
    assert text == "치과 일정을 등록했습니다." and done == [{"title": "치과"}]
    assert len(sent) == 3


@pytest.mark.parametrize("second", [text_reply(LIE), text_reply("")])
def test_facts_are_stated_when_the_model_does_not_correct_itself(deepseek, second):  # noqa: F811
    client, sent = deepseek([text_reply(LIE), second])
    text, _ = ask(client)
    assert text == f"{LIE}\n\n{NOTHING_DONE}" and len(sent) == 2


def test_links_that_were_never_seen_are_marked(deepseek):  # noqa: F811
    fake = "https://n.news.naver.com/mnews/article/029/0000000000"
    client, sent = deepseek([text_reply(f"1. [첫 대결]({fake})\n2. {fake}/a, {fake}.")])
    text, _ = ask(client, "뉴스 알려 줘")
    assert text == (
        f"1. [첫 대결]({fake}) {UNSEEN}\n2. {fake}/a {UNSEEN}, {fake} {UNSEEN}."
    )
    assert fake in sent[1]["messages"][-1]["content"]


def test_checking_with_a_tool_and_finding_nothing_wrong_keeps_the_answer(deepseek):  # noqa: F811
    client, sent = deepseek(
        [text_reply("일정을 등록했습니다."), tool_reply("list_schedules"), text_reply("확인")]
    )
    text, _ = ask(client)
    assert text == f"일정을 등록했습니다.\n\n{NOTHING_DONE}" and len(sent) == 3


def test_a_failed_second_look_keeps_the_answer(deepseek):  # noqa: F811
    import httpx

    client, _ = deepseek([text_reply(LIE), httpx.Response(401, json={})])
    text, _ = ask(client)
    assert text == f"{LIE}\n\n{NOTHING_DONE}"


def test_reading_does_not_count_as_doing(deepseek):  # noqa: F811
    client, sent = deepseek(
        [tool_reply("get_current_time"), text_reply(LIE), text_reply(HONEST)]
    )
    text, _ = ask(client)
    assert text == HONEST
    assert "실행된 툴: 현재 시각 확인" in sent[2]["messages"][-1]["content"]
    assert json.dumps(sent[2]["messages"], ensure_ascii=False).count(LIE.split("\n")[0]) >= 1

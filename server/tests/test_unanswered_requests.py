"""거절·만료·실패로 답 없이 끝난 요청을 다음 질문에서 다시 시도하지 않는지 확인한다 (#47)."""
from __future__ import annotations

import json
import time

import httpx
import pytest

from app.main import DONE_ONCE
from app.schemas import RiskLevel
from app.tools.registry import ToolUnsure

from .test_agent import chat, deepseek, sse, text_reply, tool_reply, unstamped  # noqa: F401
from .test_background_jobs import add_tool
from .test_runtime import decide, wait_for_task

LAUNDRY = "30분 뒤에 빨래 꺼내라고 알려줘"
DENTIST = "내 캘린더에 내일 오후 3시 치과 넣어줘"
SCHEDULE = json.dumps(
    {"title": "빨래", "prompt": "빨래", "schedule_type": "daily", "daily_time": "09:00"}
)


def history_of(request):
    """시스템 프롬프트와 보낸 때를 뺀 (역할, 내용)."""
    return [(m["role"], unstamped(m["content"])) for m in request["messages"][1:]]


@pytest.mark.parametrize(
    ("end", "expected"),
    [("reject", "거절했습니다"), ("expire", "만료되어"), ("wait", "따로 처리하고 있습니다")],
)
def test_the_next_request_sees_how_the_last_one_ended(deepseek, end, expected):  # noqa: F811
    client, sent = deepseek(
        [tool_reply("create_schedule", SCHEDULE), text_reply("캘린더 연결이 없습니다")],
        approval_ttl_seconds=1 if end == "expire" else 300,
    )
    first = chat(client, LAUNDRY)
    task = wait_for_task(client, first["task_id"], "waiting_approval")
    if end == "reject":
        decide(client, task["approval_id"], "reject")
    if end != "wait":
        wait_for_task(client, first["task_id"], "canceled")

    second = chat(client, DENTIST, first["conversation_id"])
    wait_for_task(client, second["task_id"], "completed")
    # 어시스턴트의 답처럼 적으면 모델이 그 문구를 다음 답으로 따라 한다.
    ((role, content),) = history_of(sent[1])
    assert role == "user" and content.endswith(f"\n\n{DENTIST}")
    (ended,) = [line for line in content.splitlines() if LAUNDRY in line]
    assert expected in ended
    assert "다시 부탁하기 전에는" in content


def test_requests_ended_in_a_row_are_listed_with_what_was_read(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("get_current_time", '{"timezone": "UTC"}'),
            tool_reply("create_schedule", SCHEDULE),
            tool_reply("create_schedule", SCHEDULE),
            text_reply("캘린더 연결이 없습니다"),
            text_reply("천만에요"),
        ]
    )
    conversation_id = None
    for text in ("지금 몇 시인지 보고 알림 만들어 줘", LAUNDRY):
        accepted = chat(client, text, conversation_id)
        conversation_id = accepted["conversation_id"]
        task = wait_for_task(client, accepted["task_id"], "waiting_approval")
        decide(client, task["approval_id"], "reject")
        wait_for_task(client, accepted["task_id"], "canceled")
    for text in (DENTIST, "고마워"):
        accepted = chat(client, text, conversation_id)
        wait_for_task(client, accepted["task_id"], "completed")

    ((_, asked),) = history_of(sent[3])
    lines = [line for line in asked.splitlines() if line.endswith("거절했습니다")]
    assert ["몇 시인지" in lines[0], LAUNDRY in lines[1]] == [True, True] and len(lines) == 2
    assert "- get_current_time: " in asked and asked.endswith(f"\n\n{DENTIST}")
    assert history_of(sent[4]) == [
        ("user", asked),
        ("assistant", "캘린더 연결이 없습니다"),
        ("user", "고마워"),
    ]


def test_failed_requests_are_closed_too_and_stored_messages_stay_as_they_are(deepseek):  # noqa: F811
    client, sent = deepseek([httpx.Response(402), text_reply("답"), text_reply("둘째 답")])
    first = chat(client, "첫 질문")
    wait_for_task(client, first["task_id"], "failed")
    for text in ("둘째 질문", "셋째 질문"):
        accepted = chat(client, text, first["conversation_id"])
        wait_for_task(client, accepted["task_id"], "completed")

    (_, second), *rest = history_of(sent[2])
    assert "첫 질문" in second and "잔액이 부족합니다" in second and second.endswith("둘째 질문")
    assert rest == [("assistant", "답"), ("user", "셋째 질문")]
    stored = client.get(
        "/api/v1/chat/messages", params={"conversation_id": first["conversation_id"]}
    ).json()["items"]
    assert [m["role"] for m in stored] == ["user", "user", "assistant", "user", "assistant"]


def use(name, what, *, first=""):
    """툴을 부르는 답. first 를 먼저 말한다."""
    call = {"index": 0, "id": "call_1", "function": {"name": name, "arguments": json.dumps({"what": what})}}
    said = [{"choices": [{"delta": {"content": first}}]}] if first else []
    return sse(
        *said, {"choices": [{"delta": {"tool_calls": [call]}}]}, {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}
    )


@pytest.mark.parametrize("first", ["", "먼저 보낼게요"], ids=["silent", "says something first"])
@pytest.mark.parametrize("end", ["failed", "canceled"])
def test_what_was_done_before_the_end_is_told_however_much_was_found_later(deepseek, first, end):  # noqa: F811
    """'이어서 해 줘' 라고 할 때 메일을 또 보내지 않게, 한 일은 그 뒤에 찾은 글이 많아도 빠지지 않는다."""
    last = [httpx.Response(429)] * 4 if end == "failed" else [use("mail", "박 과장에게")]
    client, sent = deepseek(
        [
            use("mail", "김 대리에게", first=first),
            use("calendar", "금요일 회의"),
            use("press", "결제하기"),
            use("press", "다음 쪽"),
            use("memo", "우유 사기"),
            use("book", "토요일 식당"),
            *[use("web_search", f"수영장 {n}") for n in range(10)],
            *last,
            text_reply("두 곳입니다"),
        ],
        agent_max_steps=30,
    )

    async def book(arguments):
        raise ToolUnsure("응답이 없습니다")

    async def search(arguments):
        return "가" * 1_000

    def tool(name, title, handler=None, risk=RiskLevel.LOW, **options):
        add_tool(client, name, handler, risk, describe=lambda a: f"{title}: {a['what']}", **options)

    tool("mail", "메일 보내기", risk=RiskLevel.HIGH)
    tool("calendar", "일정 추가", risk=RiskLevel.MEDIUM)
    # 누르는 것에 따라 위험도가 달라져, 이름으로는 한 일인지 알 수 없다.
    tool("press", "누르기", assess=lambda a: RiskLevel.HIGH if "결제" in a["what"] else RiskLevel.LOW)
    tool("memo", "메모", changes=True)
    tool("book", "예약", book, changes=True)
    tool("web_search", "검색", search, returns_untrusted=True)
    task_id = chat(client, "메일 보내고 수영장 찾아 줘")["task_id"]
    answered = set()
    for decision in ["approve"] * 3 + ["reject"] * (end == "canceled"):
        while (card := wait_for_task(client, task_id, "waiting_approval")["approval_id"]) in answered:
            time.sleep(0.02)
        answered.add(card)
        decide(client, card, decision)
    wait_for_task(client, task_id, end)

    wait_for_task(client, chat(client, "이어서 해 줘")["task_id"], "completed")
    told = "\n".join(content for _, content in history_of(sent[-1]))
    (done,) = [line for line in told.splitlines() if line.endswith(DONE_ONCE)]
    # 읽기만 한 '다음 쪽' 은 한 일로 세지 않는다.
    assert "한 일: mail, calendar, press, memo." in done and "확인하지 못한 일: book." in done
    for what in ("김 대리에게", "금요일 회의", "결제하기"):
        assert what in told

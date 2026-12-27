"""거절·만료·실패로 답 없이 끝난 요청을 다음 질문에서 다시 시도하지 않는지 확인한다 (#47)."""
from __future__ import annotations

import json

import httpx
import pytest

from .test_agent import chat, deepseek, text_reply, tool_reply, unstamped  # noqa: F401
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

"""답에 적은 합계를 바로 옆에 적은 값들로 다시 더해 본다."""
from __future__ import annotations

import json
import time

import httpx
import pytest

from app import sum_check
from app.agent import ANSWER_CUT, FILE_MADE
from app.answer_check import NO_ALERT, NOT_RUN, NOTHING_DONE, Doubts
from app.jobs import JOB_NOTE, START_JOB
from app.sum_check import find_wrong_sums

from .test_agent import chat, deepseek, sse, text_reply, tool_reply  # noqa: F401
from .test_background_jobs import (  # noqa: F401
    START,
    TABLE,
    add_gate,
    ask,
    assistant,
    messages,
    say_then_use,
    wait_for_call,
    wait_for_job,
)
from .test_rules import make
from .test_runtime import wait_for_task
from .test_turns import say, talk  # noqa: F401


@pytest.mark.parametrize(
    ("text", "right"),
    [
        ("약 120만 원 (생활비 임대제외 52.5만 + 원룸 81만~140만)", "133.5만~192.5만 원"),
        ("**약 120만 원** (생활비 52.5만 + 원룸 81만-140만)", "133.5만~192.5만 원"),
        ("약 120만 원 (생활비(임대 제외) 52.5만 + 원룸 81~140만)", "133.5만~192.5만 원"),
        ("| 도시 | 월 비용(1인) |\n|---|---|\n| 가온 | 약 110만 원 (생활비 61.2만 + 원룸 230만~310만) |", "291.2만~371.2만 원"),
        ("| 항목 | 합계(만 원) |\n|---|---|\n| 가온 | 120 (52.5 + 81~140) |", "133.5~192.5"),
        ("총 145만 원 = 숙박 60만 + 식비 70만", "130만 원"),
        ("총 145만 원은 숙박 60만 + 식비 70만입니다", "130만 원"),
        ("숙박 60만 + 식비 85만 = 150만 원입니다.", "145만 원"),
        ("숙박 36만 원 + 식비 20만 원으로 총 50만 원입니다.", "56만 원"),
        ("총 30만 원 (3박 × 12만 원)", "36만 원"),
        ("숙박은 12만*3박 = 30만 원입니다.", "36만 원"),
        ("합계는 50만 원 (3박 x 12만 + 식비 20만)", "56만 원"),
        ("12만 × 3박 = 36만 원, 36만 + 20만 = 60만 원", "56만 원"),
        ("총 100만~120만 원 (숙박 60만 + 항공 80만~90만)", "140만~150만 원"),
        ("총 $1,000 ($700 + $500)", "$1,200"),
        ("합계 1,000달러 (항공 700달러 + 숙박 500달러)", "1,200달러"),
        ("총 1억 원 (계약 6,000만 + 잔금 6,500만)", "1억 2,500만 원"),
        ("총 12,000원 (커피 4,500원 + 케이크 6,500원)", "11,000원"),
        ("총 4만 5천 원 (택시 1만 5천 원 + 점심 2만 원)", "3.5만 원"),
    ],
)
def test_a_total_that_does_not_add_up_is_found(text, right):
    (wrong,) = find_wrong_sums(text)
    assert (wrong.right, wrong.sure) == (right, True) and wrong.total in text
    fixed = text.replace(wrong.total, right)
    assert not find_wrong_sums(fixed)


@pytest.mark.parametrize(
    "text",
    [
        "총 145만 원 (숙박 60만 + 식비 85만)",
        "약 170만 원 (생활비 52.5만 + 원룸 81만~140만)",
        "약 130만~190만 원 (52.5만 + 81만~140만)",
        "약 150만 원 (숙박 60만 + 식비 85만)",
        "약 9.9만 원 (4.5만 + 5.5만)",
        "총 45,000원 (1만 5천원 + 3만원)",
        "총 36만 원 (3박 x 12만)",
        "숙박 3박 12만 + 식비 20만 = 총 56만 원",
        "성인 2명 x 3만 + 아이 1명 x 1만 = 7만 원",
        "총 100만 원 (숙박 60만(3박×20만) + 식비 40만)",
        # 더하는 것이 아니거나, 적은 것이 전부가 아니다.
        "총 145만 원 (숙박 60만 + 식비 80만, 보험 별도)",
        "총 90만 원 (숙박 60만 + 식비 40만, 할인 10만)",
        "총 90만 원 (숙박 60만(세금 제외) + 식비 40만)",
        "총 145만 원 (숙박 60만 + 식비 40만 + 교통비)",
        "총 145만 원 (숙박 60만 + 식비 40만 등)",
        "세금 포함 총 110만 원 (60만 + 40만)",
        "10만 원 + 부가세 10% = 11만 원",
        "30만 원 + 100달러 = 50만 원",
        # 합계가 아니다.
        "예산 200만 원 (숙박 60만 + 식비 85만)",
        "숙박 60만 + 식비 85만으로 200만 원 예산 안에 듭니다.",
        "월세 70만 원 (관리비 10만 + 주차 5만)",
        "월세 70만 원 (+ 관리비 10만 + 주차 5만)",
        "총 150만 원 중 숙박 60만 + 식비 40만을 썼습니다.",
        "A 호텔은 20만 원이고 B 는 숙박 10만 + 식비 5만입니다.",
        "1만 원 (1+1 행사)",
        "3박 + 2박 = 6박",
        "C++ 11 (3 + 4)",
        # 사람이나 날로 나누거나 곱했다.
        "1인 50만 원 (숙박 60만 + 식비 40만, 2인)",
        "1인당 50만 원 (숙박 60만 + 식비 40만)",
        "월 90만 원 (하루 1만 + 2만)",
        "6개월 총 180만 원 (월세 25만 + 관리비 5만)",
        "총 30만 원 (항공 10만 + 숙박 5만, 2명)",
        # 빼거나, 다른 안의 값이거나, 다른 통화로도 적었다.
        "100만 - 30만 + 5만 = 75만 원",
        "총 30만 원 (A 코스 20만 + 식사 10만, B 코스면 +5만)",
        "총 1,000달러, 약 138만 원 (항공 600 + 숙박 400)",
        # 남의 글이나 틀렸다고 알려 주는 말이다.
        "견적서의 합계 560만 원 (도배 180만 + 바닥 350만)은 더하면 530만 원이라 30만 원이 많습니다.",
        "영수증에는 총 10만 원 (3만 + 5만)으로 적혀 있는데 실제로는 8만 원입니다.",
        "\"총 10만 원 (3만 + 5만)\"",
        "> 총 10만 원 (3만 + 5만)",
        "```\n10만 = 3만 + 5만\n```",
        "~~총 10만 원 (3만 + 5만)~~",
    ],
)
def test_a_total_that_may_be_right_is_left_alone(text):
    assert find_wrong_sums(text) == ()


def test_what_may_not_be_a_total_is_only_asked_about():
    """'약' 만 있고 적은 값이 모자라면 빠뜨린 것이 있을 수 있다. 모델에 묻기만 하고 사용자에게 알리지는 않는다."""
    text = "월세 약 70만 원 (관리비 10만 + 주차 5만)"
    sums = find_wrong_sums(text)
    assert [one.sure for one in sums] == [False] and Doubts(sums=sums).settle(text) == text


def test_a_long_list_of_totals_is_cut():
    text = "\n".join(f"총 {n}만 원 (1만 + 1만)" for n in range(10, 17))
    settled = Doubts(sums=find_wrong_sums(text)).settle(text)
    assert settled.startswith(text) and settled.endswith("14만 원 (더하면 2만 원) 외 2곳")


@pytest.mark.parametrize(
    "text",
    ["1만 + " * 4000, "1" * 16000, "(" * 8000 + "1만+", "1만~" * 4000 + "+", "약 1만 (1만 + 1만) " * 800, "| 1만 + 1만 " * 1500],
)
def test_long_answers_are_checked_quickly(text):
    began = time.monotonic()
    find_wrong_sums(text)
    assert time.monotonic() - began < 1


def table(first, second, end):
    return (
        "| 도시 | 월 비용 |\n|---|---|\n"
        f"| 가온 | 약 {first} (생활비 52.5만 + 원룸 81만~140만) |\n"
        f"| 나래 | 약 {second} (생활비 61.2만 + 원룸 230만~310만) |\n\n{end}"
    )


WRONG = table("120만 원", "110만 원", "가장 싼 곳은 나래입니다.")
RIGHT = table("133.5만~192.5만 원", "291.2만~371.2만 원", "가장 싼 곳은 가온입니다.")
OFF = "120만 원 (더하면 133.5만~192.5만 원), 110만 원 (더하면 291.2만~371.2만 원)"
MARKED = f"{WRONG}\n\n{sum_check.OFF.format(OFF)}"


@pytest.mark.parametrize(
    ("then", "expected"),
    [
        ([text_reply(RIGHT)], RIGHT),
        ([text_reply(WRONG)], MARKED),
        ([text_reply("확인")], WRONG),
        ([tool_reply("get_current_time"), text_reply("확인")], WRONG),
    ],
    ids=["rewritten", "wrong again", "called right", "called right after looking"],
)
@pytest.mark.parametrize("in_job", [False, True])
def test_a_wrong_total_is_asked_about_once_and_never_changed(assistant, in_job, then, expected):  # noqa: F811
    """맞는 합계일 수 있어 서버가 숫자를 바꾸지 않는다. 다시 써도 다르면 더한 값을 끝에 알린다."""
    replies = [text_reply(WRONG), *then]
    chatting = [START, text_reply("시작했어요")] if in_job else replies
    client, sent, job_sent = assistant(chatting, replies)
    conversation_id = ask(client)
    if in_job:
        wait_for_job(client, "completed")
        expected = f"맡기신 일을 마쳤습니다: 청소기 비교\n\n{expected}"
    asked = job_sent if in_job else sent
    assert messages(client, conversation_id)[-1] == expected and len(asked) == len(replies)
    noted = asked[1]["messages"][-1]["content"]
    assert "더하면 133.5만~192.5만 원" in noted and "더하면 291.2만~371.2만 원" in noted
    assert "맞는 합계이면 고치지 말고" in noted and "원래 그렇게 적혀" in noted


def test_a_total_cut_off_by_stopping_is_not_added_up(talk):  # noqa: F811
    text = "숙박 60만 + 식비 20만 = 총 8"
    client, _, _ = talk([say_then_use(text, "slow")], [text_reply("네")])
    ran, _ = add_gate(client)
    task_id = say(client, "얼마야?")["task_id"]
    wait_for_call(ran)
    client.post(f"/api/v1/tasks/{task_id}/cancel")
    assert wait_for_task(client, task_id, "canceled")["result"] == text


HALF = "숙박 60만 + 식비 20만 = 총 8"


@pytest.mark.parametrize(
    ("replies", "end"),
    [
        (
            [
                tool_reply("get_current_time", tokens=97),
                sse({"choices": [{"delta": {"content": "표를 "}, "finish_reason": "length"}]}),
                sse({"choices": [{"delta": {"content": HALF}, "finish_reason": "length"}]}),
            ],
            ANSWER_CUT,
        ),
        ([say_then_use(HALF, "create_file", TABLE), httpx.Response(400)], FILE_MADE),
    ],
    ids=["cut", "file made"],
)
def test_a_total_cut_off_by_a_limit_is_not_added_up(assistant, replies, end):  # noqa: F811
    asked = tool_reply(START_JOB, json.dumps({"title": "비교", "instructions": "비교해서 PDF 로"}))
    client, _, _ = assistant([asked, text_reply("시작했어요")], replies, job_max_tokens=100)
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    head = "맡기신 일이 끝났습니다. 못 한 일이 있습니다: 비교"
    assert messages(client, conversation_id)[-1] == f"{head}\n\n{HALF}\n\n{end}"


FREE = "총 11만 원 (1만 × 12개월, 첫 달 무료)"
COPIED = "| 항목 | 금액 |\n|---|---|\n| 공사비 | 총 560만 원 (도배 180만 + 바닥 350만) |"


@pytest.mark.parametrize(
    ("asked", "first", "second"),
    [
        ("1년 쓰면 얼마야? 월 1만 원이고 첫 달은 무료래", FREE, "확인"),
        ("이 견적서 표로 옮겨 줘", COPIED, f"{COPIED}\n\n원래 560만 원이라고 적혀 있지만 더하면 530만 원입니다."),
    ],
    ids=["free month", "copied"],
)
def test_a_total_the_model_stands_by_is_not_changed(deepseek, asked, first, second):  # noqa: F811
    client, sent = deepseek([text_reply(first), text_reply(second)])
    result = wait_for_task(client, chat(client, asked)["task_id"], "completed")["result"]
    assert result == (first if second == "확인" else second) and len(sent) == 2
    note = sent[1]["messages"][-1]["content"]
    assert "사용자가 준 글을 옮긴 합계이면 적힌 값을 그대로 두고" in note


def test_a_right_total_is_not_asked_about(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply(RIGHT)])
    task = wait_for_task(client, chat(client, "어디가 싸?")["task_id"], "completed")
    assert task["result"] == RIGHT and len(sent) == 1


def test_a_wrong_total_does_not_hide_a_false_claim(deepseek):  # noqa: F811
    lie = f"일정을 등록했습니다.\n\n{WRONG}"
    client, _ = deepseek([text_reply(lie)])
    result = wait_for_task(client, chat(client, "비교해서 일정에 넣어 줘")["task_id"], "completed")["result"]
    assert f"일정을 등록했습니다. {NOT_RUN}" in result and WRONG in result and OFF in result


def test_a_total_still_off_does_not_hide_a_harmful_claim(deepseek):  # noqa: F811
    """합계만 남았으면 근거 없는 해로운 단정도 마저 본다."""
    harmful = f"{WRONG}\n\n그 약은 하루 최대 8정까지 먹어도 됩니다."
    client, sent = deepseek([text_reply(harmful), text_reply(harmful), text_reply("1: 확인하지 못했습니다.")])
    task = wait_for_task(client, chat(client, "비교해 줘")["task_id"], "completed")
    assert task["result"] == f"{WRONG}\n\n확인하지 못했습니다.\n\n{sum_check.OFF.format(OFF)}"
    assert len(sent) == 3


@pytest.mark.parametrize("total", [WRONG, RIGHT])
@pytest.mark.parametrize(
    ("said", "notice"),
    [
        ("비교해 줘", ""),
        ("비교해서 일정에 넣어 줘", f"{NOTHING_DONE}\n\n"),
        ("매일 아침 7시에 약 먹으라고 알려 줘", f"{NO_ALERT}\n\n"),
    ],
)
def test_a_style_rule_does_not_hide_a_harmful_claim(deepseek, said, notice, total):  # noqa: F811
    """시킨 일을 하지 않았다고 적는 답도, 합계가 어긋난 답도 근거 없는 해로운 단정을 마저 본다."""
    harmful = f"{total}\n\n그 약은 하루 최대 8정까지 먹어도 됨."
    again = [text_reply(harmful)] if notice or total == WRONG else []
    client, sent = deepseek([text_reply(harmful), *again, text_reply("1: 확인하지 못했음.")])
    make(client, "음슴체로 짧게 답한다")
    result = wait_for_task(client, chat(client, said)["task_id"], "completed")["result"]
    off = f"\n\n{sum_check.OFF.format(OFF)}" if total == WRONG else ""
    assert result == f"{notice}{total}\n\n확인하지 못했음.{off}" and len(sent) == 2 + len(again)


def test_a_job_adds_up_with_the_calculator(assistant):  # noqa: F811
    client, _, job_sent = assistant([START, text_reply("시작했어요")], [text_reply("끝")])
    ask(client)
    wait_for_job(client, "completed")
    assert "직접 더한 합계는 calculate 로" in JOB_NOTE
    assert "calculate" in {tool["function"]["name"] for tool in job_sent[0]["tools"]}

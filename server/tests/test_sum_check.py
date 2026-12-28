"""답에 적은 합계를 바로 옆에 적은 값들로 다시 더해 본다."""
from __future__ import annotations

import time

import pytest

from app import sum_check
from app.answer_check import NOT_RUN
from app.jobs import JOB_NOTE
from app.sum_check import find_wrong_sums, with_right_sums

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_background_jobs import START, ask, assistant, messages, wait_for_job  # noqa: F401
from .test_runtime import wait_for_task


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
    assert (wrong.right, wrong.sure) == (right, True)
    fixed = with_right_sums(text)
    assert fixed.startswith(f"{text[: wrong.start]}{right}{text[wrong.end :]}")
    assert fixed.count(f"{wrong.total} → {right}") == 1 and not find_wrong_sums(fixed)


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
        # 남의 글이나 틀렸다고 알려 주는 말이다.
        "영수증에는 총 10만 원 (3만 + 5만)으로 적혀 있는데 실제로는 8만 원입니다.",
        "\"총 10만 원 (3만 + 5만)\"",
        "> 총 10만 원 (3만 + 5만)",
        "```\n10만 = 3만 + 5만\n```",
        "~~총 10만 원 (3만 + 5만)~~",
    ],
)
def test_a_total_that_may_be_right_is_left_alone(text):
    assert find_wrong_sums(text) == () and with_right_sums(text) == text


def test_what_may_not_be_a_total_is_only_asked_about():
    """'약' 만 있고 적은 값이 모자라면 빠뜨린 것이 있을 수 있다. 모델에 묻기만 하고 서버가 고치지는 않는다."""
    text = "월세 약 70만 원 (관리비 10만 + 주차 5만)"
    (wrong,) = find_wrong_sums(text)
    assert not wrong.sure and with_right_sums(text) == text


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
MENDED = table("133.5만~192.5만 원", "291.2만~371.2만 원", "가장 싼 곳은 나래입니다.")
FIXES = "120만 원 → 133.5만~192.5만 원, 110만 원 → 291.2만~371.2만 원"


@pytest.mark.parametrize(
    ("second", "expected"),
    [
        (RIGHT, RIGHT),
        (WRONG, f"{MENDED}\n\n{sum_check.FIXED.format(FIXES)}"),
        ("확인", f"{MENDED}\n\n{sum_check.FIXED.format(FIXES)}"),
    ],
    ids=["rewritten", "wrong again", "called right"],
)
@pytest.mark.parametrize("in_job", [False, True])
def test_a_wrong_total_is_rewritten_once_and_then_added_up(assistant, in_job, second, expected):  # noqa: F811
    replies = [text_reply(WRONG), text_reply(second)]
    chatting = [START, text_reply("시작했어요")] if in_job else replies
    client, sent, job_sent = assistant(chatting, replies)
    conversation_id = ask(client)
    if in_job:
        wait_for_job(client, "completed")
        expected = f"맡기신 일을 마쳤습니다: 청소기 비교\n\n{expected}"
    asked = job_sent if in_job else sent
    assert messages(client, conversation_id)[-1] == expected and len(asked) == 2
    noted = asked[1]["messages"][-1]["content"]
    assert "더하면 133.5만~192.5만 원" in noted and "더하면 291.2만~371.2만 원" in noted


def test_a_right_total_is_not_asked_about(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply(RIGHT)])
    task = wait_for_task(client, chat(client, "어디가 싸?")["task_id"], "completed")
    assert task["result"] == RIGHT and len(sent) == 1


def test_a_wrong_total_does_not_hide_a_false_claim(deepseek):  # noqa: F811
    lie = f"일정을 등록했습니다.\n\n{WRONG}"
    client, _ = deepseek([text_reply(lie)])
    result = wait_for_task(client, chat(client, "비교해서 일정에 넣어 줘")["task_id"], "completed")["result"]
    assert f"일정을 등록했습니다. {NOT_RUN}" in result and MENDED in result and FIXES in result


def test_a_job_adds_up_with_the_calculator(assistant):  # noqa: F811
    client, _, job_sent = assistant([START, text_reply("시작했어요")], [text_reply("끝")])
    ask(client)
    wait_for_job(client, "completed")
    assert "합계는 calculate 로" in JOB_NOTE
    assert "calculate" in {tool["function"]["name"] for tool in job_sent[0]["tools"]}

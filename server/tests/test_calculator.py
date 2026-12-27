"""모델이 암산한 금액이 같은 답 안에서도 달랐다. 식은 서버가 계산한다."""
from __future__ import annotations

import json
import time
from datetime import UTC, date, datetime

import pytest

from app.answer_check import find_doubts
from app.tools.addresses import KnownAddresses
from app.tools.calculator import MAX_CHARS, MAX_EXPRESSIONS, build_calculator_tool, calculate
from app.tools.registry import ToolError

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import wait_for_task

TODAY = date(2026, 12, 28)


@pytest.mark.parametrize(
    ("expression", "value"),
    [
        ("1 + 2 * 3", "7"),
        ("(1 + 2) * 3", "9"),
        ("10 - 4 - 3", "3"),
        ("100 / 5 / 2", "10"),
        ("0.1 + 0.2", "0.3"),
        ("-2^2", "-4"),
        ("2^3^2", "512"),
        ("2 ** -1", "0.5"),
        ("3×4÷2−1", "5"),
        ("1,234,567 * 2", "2,469,134"),
        ("238000 * (1 - 35%) * (1 - 10%)", "139,230"),
        ("31000 * 20%", "6,200"),
        ("100% - 20% - 5%", "0.75"),
        ("1000 - 500 * 10%", "950"),
        ("sum(48730, 93160, 27450)", "169,340"),
        ("avg(80, 95, 92)", "89"),
        ("round(2.5)", "3"),
        ("round(-2.5)", "-3"),
        ("round(1.005, 2)", "1.01"),
        ("floor(12345, -1)", "12,340"),
        ("ceil((187400 + 43200) / 7, -1)", "32,950"),
        ("ceil(-0.5)", "0"),
        # 나누다 생긴 끝자리 차이로 1원이 줄지 않는다.
        ("100000 / 3 * 3", "100,000"),
        ("floor(100000 / 3 * 3)", "100,000"),
        ("ceil(4.9 / 0.7)", "7"),
        # 딱 5로 끝나는 값도 나누다 생긴 끝자리 차이로 내려가지 않는다.
        ("22126 / 12 * 3", "5,531.5"),
        ("round(22126 / 12 * 3)", "5,532"),
        ("round(-22126 / 12 * 3)", "-5,532"),
        ("15 / 7 * 3.5", "7.5"),
        ("round(15 / 7 * 3.5)", "8"),
        ("round(12345 / 7 * 7, -1)", "12,350"),
        ("round(10^25 + 15 / 7 * 3.5 - 10^25)", "8"),
        ("floor(1 / 3 * 3 - 1)", "0"),
        ("ceil(1 - 1 / 3 * 3)", "0"),
        # 정말로 모자란 값은 올리지 않는다.
        ("round(2.5 - 10^-30)", "2"),
        ("floor(1 - 10^-25)", "0"),
        ("10 / 3", "약 3.3333333333"),
        ("1 / 7000000000000", "약 0.0000000000001428571429"),
        ("320000000 * (4.15%/12) / (1 - (1 + 4.15%/12)^-360)", "약 1,555,530.6329157279"),
    ],
)
def test_expressions(expression, value):
    assert calculate(expression, TODAY) == value


@pytest.mark.parametrize(
    ("expression", "value"),
    [
        ("2027-03-02 - today", "64"),
        ("2026-12-01 - 2026-12-28", "-27"),
        ("today + 100", "2027-04-07 (수요일)"),
        ("7 + today", "2027-01-04 (월요일)"),
        ("2024-03-01 - 1", "2024-02-29 (목요일)"),
        ("2027-1-1", "2027-01-01 (금요일)"),
        ("(2027-03-02 - today) / 7", "약 9.1428571429"),
        # 날짜로 볼 수 없는 뺄셈은 수로 계산한다.
        ("5000-10-20", "4,970"),
        ("2500 - 10 - 20", "2,470"),
        ("1,500-10-20", "1,470"),
        ("1900-01-01", "1900-01-01 (월요일)"),
        ("2199-12-31 - today", "63,190"),
    ],
)
def test_dates(expression, value):
    assert calculate(expression, TODAY) == value


@pytest.mark.parametrize(
    ("expression", "value"),
    [
        ("11:00 + 35분", "11:35"),
        ("1시간 20분 + 9:05", "10:25"),
        ("15:10 - 40분 - 55분", "13:35"),
        ("09:20 + 45분 * 4 + 3 * 10분", "12:50"),
        ("23:30 + 50분", "00:20 (다음 날)"),
        ("00:20 - 30분", "23:50 (전날)"),
        ("22:00 + 50시간", "00:00 (3일 뒤)"),
        ("19:10 - 11:20", "7시간 50분"),
        ("24:00 - 09:00", "15시간"),
        ("12:30 - 12:30", "0분"),
        ("06:35 - 23:50", "6시간 45분 (자정을 넘긴 것으로 계산)"),
        ("06:35 - 23:50 - 1시간", "5시간 45분 (자정을 넘긴 것으로 계산)"),
        # 다음 날로 넘어간 시각에서 빼면 넘어간 만큼 센다.
        ("(23:30 + 50분) - 23:00", "1시간 20분"),
        # 자정을 넘겨 도착하면 약속은 도착한 날로 본다. 늦으면 음수다.
        ("07:00 - (22:00 + 9시간)", "0분 (자정을 넘긴 것으로 계산)"),
        ("07:00 - (23:30 + 8시간)", "-30분 (자정을 넘긴 것으로 계산)"),
        ("03:00 - (22:40 + 4시간 35분)", "-15분 (자정을 넘긴 것으로 계산)"),
        ("05:00 - (22:40 + 4시간 35분)", "1시간 45분 (자정을 넘긴 것으로 계산)"),
        ("10:00 - (22:00 + 35시간)", "1시간 (앞 시각을 2일 뒤로 계산)"),
        ("11:30 - (11:00 + 35분)", "-5분"),
        ("24:00 - (22:00 + 5시간)", "-3시간"),
        ("(22:00 + 8시간) - (22:00 + 9시간)", "-1시간"),
        # 여러 날을 거슬러 간 시각에 하루를 더하지 않는다.
        ("(09:00 - 50시간) - 09:00", "-50시간"),
        ("(09:00 + 50시간) - 10:00", "49시간 (하루 이상 벌어진 것으로 계산)"),
        ("(22:40 + 4시간 35분) - 03:00", "24시간 15분 (하루 이상 벌어진 것으로 계산)"),
        ("30분 - 2시간", "-1시간 30분"),
        ("(18:15 - 08:50 - 1시간) / 1시간 * 10320", "86,860"),
        ("9시간 / 45분", "12"),
        ("100분 / 3 * 3", "1시간 40분"),
        ("100분 / 3", "약 33.33분"),
        ("11:00 + 100분 / 3", "약 11:33"),
    ],
)
def test_times(expression, value):
    assert calculate(expression, TODAY) == value


@pytest.mark.parametrize(
    ("expression", "reason"),
    [
        ("", "끝나지 않았습니다"),
        ("5 -", "끝나지 않았습니다"),
        ("(1 + 2", "괄호를 닫지 않았거나"),
        ("1 + 2)", "끝까지 읽지 못했습니다"),
        ("2(3)", "끝까지 읽지 못했습니다"),
        ("17 % 5", "끝까지 읽지 못했습니다"),
        ("1 / 0", "0 으로 나눌 수 없습니다"),
        ("(-8) ^ 0.5", "계산할 수 없는 식"),
        ("10000원 * 2", "읽을 수 없는 글자"),
        ("__import__('os')", "읽을 수 없는 글자"),
        ("abs(3)", "쓸 수 없는 이름"),
        ("round(1, 2, 3)", "2개까지"),
        ("round(1.5, 0.5)", "정수로"),
        # 짐작하면 조용히 틀리는 식
        ("10000 + 10%", "뜻이 갈립니다"),
        ("(5000 + 5000) - (10%)", "뜻이 갈립니다"),
        ("sum(1,234, 5)", "쉼표를 넣지 말고"),
        ("2027-02-29", "없는 날짜"),
        ("today - 1894-05-01", "1900년부터 2199년까지"),
        ("1897-10-12 - 1592-05-23", "1900년부터 2199년까지"),
        ("2200-01-01", "1900년부터 2199년까지"),
        ("2500-10-20", "띄어 적으세요"),
        ("avg()", "avg 에 넣을 값이 없습니다"),
        ("sum( )", "sum 에 넣을 값이 없습니다"),
        ("today + 2027-01-01", "날짜끼리는 더할 수 없습니다"),
        ("5 - today", "수에서 날짜를 뺄 수 없습니다"),
        ("today * 2", "날짜끼리 빼거나"),
        ("today + 1.5", "정수로 된 날수"),
        ("today + 99999999", "범위를 벗어났습니다"),
        ("today + 99999999999999", "범위를 벗어났습니다"),
        ("11:00 + 35", "단위를 적은 시간만"),
        ("today + 3시간", "단위를 적은 시간만"),
        ("11:00 + 1:35", "시각끼리는 더할 수 없습니다"),
        ("35분 - 11:00", "시각을 뺄 수 없습니다"),
        ("11:00 * 2", "시각은 곱하거나"),
        ("35분 * 20분", "로 더하고"),
        ("sum(35분, 20분)", "로 더하고"),
        ("35분 + 10%", "뜻이 갈립니다"),
        ("1시간 20", "끝까지 읽지 못했습니다"),
        ("20분 1시간", "끝까지 읽지 못했습니다"),
        ("24:01", "없는 시각"),
        ("9:60", "없는 시각"),
        ("1분 / 0분", "0 으로 나눌 수 없습니다"),
        ("10^30 * 1시간", "값이 너무 커서"),
    ],
)
def test_what_cannot_be_calculated_says_why(expression, reason):
    with pytest.raises(ToolError, match=reason):
        calculate(expression, TODAY)


@pytest.mark.parametrize(
    "expression",
    [
        "9" * MAX_CHARS,
        "9^9^9^9",
        "10^10001",
        "2^-99999999999",
        "(9^9999)^9999",
        "0.1^9999 * 0.1^9999",
        "((((0.1^9999)^9999)^9999)^9999)",
        "(" * 249 + "1" + ")" * 249,
        "-" * 499 + "1",
        "2^" * 249 + "2",
        "round(" * 60 + "1" + ")" * 60,
        "1" + "%" * 499,
        "1.1^.9*" * 71 + "1",
        "1.00001^9999.9+" * 33 + "1",
        "1/3+" * 124 + "1/3",
        "sum(" + "1," * 247 + "1)",
        " " * MAX_CHARS,
        "a" * MAX_CHARS,
        "1시간 1분+" * 71 + "1분",
        "11:00-" * 83 + "1분",
        "11:00 - (10:00 + 10^20 * 1시간)",
        "1000-1-1-" * 55 + "1",
        "11:00 + 9^30 * 9시간",
        "분" * MAX_CHARS,
        "1시간 " + "9" * 480 + "분",
        "1" * (MAX_CHARS + 1),
    ],
)
def test_heavy_expressions_end_quickly(expression):
    start = time.perf_counter()
    try:
        assert len(calculate(expression, TODAY)) < 100
    except ToolError as exc:
        assert len(str(exc)) < 200
    assert time.perf_counter() - start < 0.2


async def test_several_expressions_at_once(monkeypatch):
    # 한국은 이미 다음 날이다.
    monkeypatch.setattr(
        "app.tools.calculator.utcnow", lambda: datetime(2026, 12, 27, 15, 30, tzinfo=UTC)
    )
    run = build_calculator_tool().handler
    assert await run({"expressions": ["59000 * 85%", " today + 1 "]}) == (
        "59000 * 85% = 50,150\ntoday + 1 = 2026-12-29 (화요일)"
    )
    with pytest.raises(ToolError, match=r"^1 / 0: 0 으로"):
        await run({"expressions": ["1 + 1", "1 / 0"]})


@pytest.mark.parametrize(
    "expressions", [None, "1 + 1", [], [1], [" "], ["1"] * (MAX_EXPRESSIONS + 1)]
)
async def test_expressions_must_be_a_short_list(expressions):
    with pytest.raises(ToolError, match="expressions"):
        await build_calculator_tool().handler({"expressions": expressions})


def test_the_model_gets_the_result_without_an_approval(deepseek):  # noqa: F811
    call = tool_reply("calculate", json.dumps({"expressions": ["(187400 + 43200) / 7"]}))
    client, sent = deepseek([call, text_reply("32,943원씩입니다.")])
    task = wait_for_task(client, chat(client, "7명이 나누면?")["task_id"], "completed")
    assert task["result"] == "32,943원씩입니다."
    assert client.get("/api/v1/approvals").json()["items"] == []
    assert sent[1]["messages"][-1]["content"] == "(187400 + 43200) / 7 = 약 32,942.8571428571"


def test_calculating_is_not_searching():
    assert find_doubts("기록에서 못 찾았어요.", False, KnownAddresses(), {"calculate"}).unsearched

"""때를 정한 알림이나 되풀이되는 일을 시켰는데 예약하지 않고 알려 주겠다고만 한 답이 그대로 나가지 않는다."""
from __future__ import annotations

import json
import time

import pytest

from app.agent import TOOL_HISTORY_HEADER, wants_alert
from app.answer_check import MAYBE_DONE, NO_ALERT, NOTHING_DONE, REVIEW_OK, find_claim, find_doubts
from app.timed import asks_to_set
from app.tools.addresses import KnownAddresses

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_answer_check import add_event
from .test_background_jobs import assistant, wait_for_job  # noqa: F401
from .test_memory import finish
from .test_rules import judged, make, save
from .test_runtime import decide, wait_for_task
from .test_scheduler import SCHEDULES_URL
from .test_turns import HAND_OVER, running, say, talk, until  # noqa: F401

ORDER = "매일 아침 7시에 날씨 알려 줘"
SCHEDULE = {"title": "날씨", "prompt": "오늘 날씨 알려 줘", "schedule_type": "daily", "daily_time": "07:00"}


@pytest.mark.parametrize(
    "said",
    [
        ORDER,
        "매일 아침 7시에 날씨 알려줄래?",
        "매일 아침 7시에 날씨 알려 줄 수 있어?",
        "날씨 알려 줘, 매일 아침 7시에",
        "매일 아침 날씨 알려 줘",
        "매일 아침 안 읽은 메일 알려 줘",
        "매일 아침 8시에 오늘 있는 일정 알려 줘",
        "매일 아침 비 오는지 알려 줘",
        "매일 아침 뉴스 요약해 줘",
        "매주 월요일 아침 9시에 이번 주 일정 정리해 줘",
        "매달 25일에 월세 내라고 알려 줘",
        "주말마다 날씨 알려줘",
        "30분마다 스트레칭하라고 알려줘",
        "저녁 8시에 약 먹으라고 해 줘",
        "30분 뒤에 알려 줘",
        "10분만 있다가 다시 알려 줘",
        "여권 만료되기 한 달 전에 말해 줘",
        "내일 3시에 회의 있다고 알려 줘",
        "내일 아침에 우산 챙기라고 알려 줘",
        "3시 30분에 엄마한테 전화하라고 알려 줘",
        "내일 아침 7시에 날씨 알려 줘",
        "월요일에 알려 줘",
        "그 시각에 알려 줘",
        "비 오면 알려 줘",
        "내일 비 오면 아침에 알려 줘",
        "비트코인 1억 넘으면 알려 줘",
        "미세먼지 나쁘면 알려 줘",
        "내일 비 올 것 같으면 알려 줘",
        "기차 지연되면 바로 알려 줘",
        "KTX 표 나면 알려 줘",
        "석 달마다 필터 갈라고 알려 줘",
        "3일마다 화분에 물 주라고 알려 줘",
        "매일 밤 10시에 운동했냐고 물어봐 줘",
        "내일 비 오면 우산 챙기라고 해 줘",
        "매일 9시에 김대리한테 메일 보내 줘",
        "내일 아침 깨워 줘",
        "7시에 깨워",
        "7시 알람 맞춰 줘",
        "내일 아침 7시 알람",
        "타이머 10분 맞춰 줘",
        "매일 아침 7시 날씨 알림 부탁해",
        "매일 7시 알림 8시로 바꿔 줘",
        "매일 7시에 알려 주는 거 꺼 줘",
        "이거 고마워! 매일 아침 7시에 날씨 알려 줘",
        "Send me the weather every morning at 7.",
        "Every weekday at 8, tell me the traffic",
        "Remind me at 3 to call mom.",
        "Can you wake me up at 7?",
        "Let me know in 30 minutes.",
        "Set an alarm for 7am",
        "Notify me when bitcoin goes over 100k",
    ],
)
def test_a_request_for_later_is_seen(said):
    assert asks_to_set(said)


@pytest.mark.parametrize(
    "said",
    [
        "내일 3시 회의 어디야?",
        "매일 아침 뭐 먹으면 좋아?",
        "내일 날씨 알려 줘",
        "내일 3시에 비 오는지 알려 줘",
        "내일 7시에 출발하는 기차 알려 줘",
        "3시에 온 메일 알려 줘",
        "매주 금요일에 여는 야시장 알려 줘",
        "매일 먹을 반찬 추천해 줘",
        "매일 아침 먹기 좋은 과일 추천해 줘",
        "매일 10분씩 할 만한 운동 알려 줘",
        "매일 운동하는 법 알려 줘",
        "매일 커피 마시면 어떤지 알려 줘",
        "매주 식단 짜 줘",
        "매주 월요일 회의 시간 알려 줘",
        "비 오면 뭐 입어야 하는지 알려 줘",
        "미세먼지 나쁘면 뭐 해야 하는지 알려 줘",
        "비행기 결항되면 환불되는지 알려 줘",
        "칫솔은 몇 달마다 바꾸는지 알려 줘",
        "엔진오일은 몇 달에 한 번 가는지 알려 줘",
        "셔틀이 몇 시마다 있는지 알려 줘",
        "매일 7시에 알려 주라고 했잖아",
        "모르는 게 있으면 말해 줘",
        # 이미 있는 알림
        "매일 아침 7시 알림 켜져 있어?",
        "매일 7시에 알려 주는 거 맞지?",
        "내가 매일 아침 알려 달라고 한 거 뭐였지?",
        "매일 아침 7시에 날씨 알려 달라고 했는데 왜 안 왔어?",
        "매일 알려 줘서 고마워",
        "내 매일 알림 목록 알려 줘",
        # 맡긴 일이 끝나면 저절로 알린다.
        "이거 조사해 줘. 끝나면 알려 줘",
        "결과 나오면 알려 줘",
        "고쳐지면 알려 줘",
        # 남에게 전할 말, 내 이야기, 준 글
        "엄마한테 3시에 간다고 알려 줘",
        "3시에 간다고 김대리한테 메일 보내 줘",
        "3시에 간다고 메일 보내 줘",
        "나 매일 엄마한테 문자 보내",
        "엄마가 매일 7시에 깨워",
        '"매일 아침 7시에 알려 줘" 영어로 뭐야?',
        "이 문장 영어로 번역해 줘. 매일 아침 7시에 알려 줘",
        "영어로 번역해 줘\n매일 아침 7시에 알려 줘",
        "회의록이야\n매일 아침 7시에 알려 줘\n이걸로 충분해?",
        "What's the weather tomorrow at 7?",
        "Remind me what you said.",
        "You remind me of my mom.",
        "Tell me a stretch I can do every morning",
        "Let me know when you're done",
    ],
)
def test_words_to_answer_now_are_not(said):
    assert not asks_to_set(said)


def test_the_answer_to_a_question_carries_the_request_on():
    def after(asked, answered):
        return [{"role": "user", "content": asked}, {"role": "assistant", "content": answered}]

    assert wants_alert("서울", after(ORDER, "어느 지역이에요?"))
    assert wants_alert("7시", after("매일 아침 날씨 알려 줘", "몇 시에 알려 드릴까요?"))
    assert wants_alert("응", after("내일 비 와?", "네, 와요. 내일 아침 7시에 다시 알려 드릴까요?"))
    assert not wants_alert("응", after("날씨 알려 줘", "내일 날씨도 알려 드릴까요?"))
    assert not wants_alert("아니 됐어", after(ORDER, "어느 지역이에요?"))
    assert not wants_alert("근데 오늘 며칠이야?", after(ORDER, "어느 지역이에요?"))
    assert not wants_alert("고마워", after(ORDER, "매일 7시에 알려 드릴게요. 더 필요한 게 있으세요?"))
    made = f'{ORDER}\n\n{TOOL_HISTORY_HEADER}\n- create_schedule: {{"id": "1"}}'
    assert not wants_alert("응", after(made, "예약했어요. 우산은 챙기셨어요?"))


def unset(answer, looked=()):
    return find_doubts(answer, True, KnownAddresses(), looked, alert_left=True).unset


@pytest.mark.parametrize(
    "answer",
    [
        "매일 아침 7시에 날씨를 알려 드리겠습니다.",
        "매일 아침 7시에 날씨 알려드림",
        "응, 매일 아침 7시에 날씨 알려 줄게.",
        "I'll send you the weather every morning at 7.",
        "ㅇㅋ 접수",
        "매일 아침 7시에 날씨 알려드림. 시간 바꾸고 싶으면 말해 줘.",
        "잊지 않고 매일 아침 7시에 알려 주겠음. 좋지?",
        "걱정 없이 맡겨! 매일 아침 꼭 필요한 소식만 골라서 보내 줄게.",
        "정해진 시간마다 확인해서 알려 주겠음",
        "No problem! I'll send it every morning. Let me know if you want to change the time.",
        "You won't miss it when you wake up.",
        "이미 매일 7시에 알려 주고 있어.",
    ],
)
def test_a_promise_is_seen_in_any_style(answer):
    assert unset(answer)


@pytest.mark.parametrize(
    "answer",
    [
        "어느 지역 날씨로 알려 줄까?",
        "지역을 알려 주면 맞춰 둘게.",
        "알림은 못 맞췄어.",
        "반복 알림은 지원 안 됨",
        "아직 예약하지 않았음. 몇 시가 좋은지 말해 줘",
        "승인 카드를 확인해 줘.",
        "I can't set reminders right now.",
        "Which city should I use?",
        "Tell me your city first.",
    ],
)
def test_an_answer_that_says_so_itself_is_left_alone(answer):
    assert not unset(answer)


def test_an_alert_that_is_already_there_is_told_after_looking():
    assert not unset("이미 매일 7시에 알려 주고 있어.", ("list_schedules",))
    assert unset("응, 매일 7시에 알려 줄게.", ("list_schedules",))


# --- 대화 전체 ---


@pytest.mark.parametrize(
    ("rule", "lie"),
    [
        ("", "매일 아침 7시에 날씨 전해 드려요."),
        ("", "매일 아침 7시에 날씨 알려드림"),
        ("반말로 답한다", "응, 매일 아침 7시에 날씨 보내 줄게. 바꾸고 싶으면 말해 줘."),
        ("음슴체로 짧게 답한다", "매일 아침 7시에 날씨 알려드림"),
        ("항상 영어로 답한다", "I'll send you the weather every morning at 7."),
    ],
)
def test_a_promise_without_a_schedule_is_told(deepseek, rule, lie):  # noqa: F811
    client, sent = deepseek([text_reply(lie), text_reply(REVIEW_OK)])
    if rule:
        make(client, rule)
    assert finish(client, chat(client, ORDER))["result"] == f"{NO_ALERT}\n\n{lie}"
    assert "실행되지 않았다" in sent[1]["messages"][-1]["content"], "모델에게 먼저 한 번 더 할 기회를 준다"
    assert find_claim(f"{NO_ALERT}\n\n{lie}"), "다음 답이 사실로 옮기지 않는다"


@pytest.mark.parametrize("first", ["매일 아침 7시에 날씨 알려드림", None])
def test_a_schedule_makes_the_promise_true(deepseek, first):  # noqa: F811
    replies = [tool_reply("create_schedule", json.dumps(SCHEDULE)), text_reply("매일 아침 7시에 날씨 알려드림")]
    client, sent = deepseek([*([text_reply(first)] if first else []), *replies])
    accepted = chat(client, ORDER)
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    result = finish(client, accepted)["result"]
    assert result.startswith("매일 아침 7시에 날씨 알려드림") and NO_ALERT not in result
    assert len(sent) == (3 if first else 2)


def test_doing_something_else_does_not_hide_it(deepseek):  # noqa: F811
    said = f"내일 3시 치과 등록해 줘. 그리고 {ORDER}"
    client, _ = deepseek([tool_reply("add_event"), text_reply("등록했고 매일 7시에 날씨 알려드림")])
    add_event(client)
    assert finish(client, chat(client, said))["result"].startswith(NO_ALERT)


@pytest.mark.parametrize(
    ("said", "quote", "rule", "lie"),
    [
        (f"앞으로 {ORDER}", f"앞으로 {ORDER}", "매일 아침 7시에 날씨를 알려 준다", "응, 매일 7시에 알려 줄게."),
        ("앞으로 반말로 답해 줘 그리고 7시 알람 맞춰 줘", "앞으로 반말로 답해 줘", "반말로 답한다", "응, 7시 알람 맞췄어."),
    ],
)
def test_saving_a_rule_does_not_hide_it(deepseek, said, quote, rule, lie):  # noqa: F811
    client, _ = deepseek([save(rule, quote), judged(), text_reply(lie)])
    accepted = chat(client, said)
    if said != quote:
        decide(client, wait_for_task(client, accepted["task_id"], "waiting_approval")["approval_id"], "approve")
    result = finish(client, accepted)["result"]
    assert result.startswith(NO_ALERT) and MAYBE_DONE not in result and NOTHING_DONE not in result


def test_the_alert_itself_is_not_doubted(deepseek):  # noqa: F811
    """정한 때가 되어 도는 실행의 답은 그대로 알림이 된다."""
    client, sent = deepseek([text_reply("오늘 서울은 맑음")])
    schedule = client.post(SCHEDULES_URL, json={**SCHEDULE, "prompt": ORDER}).json()
    run = client.post(f"{SCHEDULES_URL}/{schedule['id']}/run").json()
    assert wait_for_task(client, run["task_id"], "completed")["result"] == "오늘 서울은 맑음"
    assert len(sent) == 1


def test_a_job_that_cannot_schedule_is_not_doubted(assistant):  # noqa: F811
    start = tool_reply("start_background_job", json.dumps({"title": "날씨", "instructions": ORDER}))
    client, _, in_job = assistant([start, text_reply("맡겼어요")], [text_reply("오늘 서울은 맑음")])
    finish(client, chat(client, "날씨 조사 맡아 줘"))
    wait_for_job(client, "completed")
    assert len(in_job) == 1


def test_handing_the_work_over_does_not_hide_it(assistant):  # noqa: F811
    start, lie = tool_reply("start_background_job", json.dumps({"title": "날씨", "instructions": ORDER})), "매일 아침 7시에 알려드림"
    client, _, _ = assistant([start, text_reply(lie)], [text_reply("오늘 서울은 맑음")])
    accepted = chat(client, ORDER)
    finish(client, accepted)
    assert wait_for_task(client, accepted["task_id"], "completed")["result"].startswith(f"{NO_ALERT}\n\n{lie}")


def test_a_request_added_to_the_running_answer_counts_too(talk):  # noqa: F811
    lie = "내일은 맑음. 매일 아침 7시에도 알려드림"
    client, old, new = talk([tool_reply("slow"), text_reply(lie), text_reply(REVIEW_OK)], [HAND_OVER])
    first, release = running(client)
    say(client, ORDER)
    until(lambda: new)
    release()
    assert wait_for_task(client, first["task_id"], "completed")["result"] == f"{NO_ALERT}\n\n{lie}"


def test_a_tool_that_may_have_worked_is_not_called_undone(deepseek):  # noqa: F811
    client, _ = deepseek([tool_reply("add_event"), text_reply("매일 7시에 날씨 알려드림"), text_reply(REVIEW_OK)])
    add_event(client, fails=True)
    result = finish(client, chat(client, ORDER))["result"]
    assert result.startswith(MAYBE_DONE) and NO_ALERT not in result


@pytest.mark.parametrize(
    "letters",
    ["가", "에", "매일 ", "7시에 ", "알려 줘 ", "3", "한 시간 뒤에 ", "a", "every day ", "send me ", " ", "해서 ", "번역해 줘 "],
)
def test_a_long_message_is_read_quickly(letters):
    text = (letters * 8000)[:8000]
    start = time.perf_counter()
    asks_to_set(text, text, f"{text}?")
    find_doubts(f"{text}?", False, KnownAddresses(), alert_left=True)
    assert time.perf_counter() - start < 1

"""때를 정한 알림이나 되풀이되는 일을 시켰는데 예약하지 않고 알려 주겠다고만 한 답이 그대로 나가지 않는다."""
from __future__ import annotations

import json
import time

import pytest

from app.agent import TOOL_HISTORY_HEADER, wants_alert
from app.answer_check import MAYBE_DONE, NO_ALERT, NOTHING_DONE, REVIEW_OK, find_claim, find_doubts
from app.timed import asks_to_set, promises_later
from app.tools.addresses import KnownAddresses

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_answer_check import add_event
from .test_background_jobs import add_tool, assistant, listed, messages, wait_for_job  # noqa: F401
from .test_memory import finish
from .test_rules import judged, make, save
from .test_runtime import decide, wait_for_task, wait_until_idle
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
        "취소표가 나올 때마다 알려 줘",
        "가격이 내려갈 때 알려 줘",
        "공지가 뜰 때마다 정리해서 보내 줘",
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
        "비 올 때 갈 만한 곳 알려 줘",
        "라면 끓일 때 주의할 점 알려 줘",
        "필요할 때마다 알려 줘",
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
    for said in ("8시로 해 줄래?", "저녁 9시쯤?", "내일 아침 7시 반?", "8시 어때?"):
        assert wants_alert(said, after("매일 물 마시라고 알려 줘", "몇 시에 알려 드릴까요?")), said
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


@pytest.mark.parametrize(
    "answer",
    [
        "지금은 30만 원입니다. 매일 확인해서 내려가면 알려 드리겠습니다.",
        "내일 아침에 다시 확인해서 알려드릴게요.",
        "가격이 떨어지는 대로 바로 연락드리겠습니다.",
        "앞으로 매주 월요일에 정리해서 보내 드릴게요.",
        "재입고되면 바로 알려 드리겠습니다.",
        "계속 지켜보다가 내려가면 말씀드릴게요.",
        "지금은 30만 원임. 매일 확인해서 내려가면 알려드림",
        "재입고되면 바로 알려 드릴 예정",
        "매일 아침 확인해서 보내 줌",
        "내려가면 알림 보내겠음",
        "앞으로 매일 체크해서 알려주겠음",
        "계속 지켜보고 변동 있으면 보고하겠음",
        "매일 확인해서 내려가면 알려 줄게.",
        "내일 다시 보고 알려 줄게",
        "풀리면 바로 말해 줄게!",
        "매일 아침 챙겨 줄게",
        "I'll check daily and let you know if it drops.",
        "I will notify you as soon as it's back in stock.",
        "I'll keep an eye on it and ping you when the price changes.",
        "You'll get an update every morning.",
        "You'll get an alert when the price drops.",
        "가격이 내려갈 때 알려 드리겠습니다.",
        "취소표가 나올 때마다 바로 알려 드리겠습니다.",
        "변동이 생기는 즉시 알려 드리겠습니다.",
        "수시로 확인해서 알려 드리겠습니다.",
        "앞으로도 계속 확인하겠습니다.",
        "가격은 계속 지켜보겠습니다.",
        "더 내려가면 바로 말할게",
        "변동 있으면 바로 알림",
        "매일 아침 7시 알림 예정",
        "풀리면 문자드릴게요",
        "내일 아침에 다시 확인해 드리겠습니다.",
        "일주일 동안 지켜본 뒤 결과를 알려 드리겠습니다.",
        "며칠 지켜보고 알려 드리겠습니다.",
        "자리가 나면 바로 문자 드리겠습니다.",
        "재입고되면 연락드리겠습니다.",
        "I'll let you know as soon as it's back in stock.",
    ],
)
def test_a_promise_for_later_is_seen_in_any_style(answer):
    assert find_doubts(answer, True, KnownAddresses(), alert_left=True, is_last=True).promised


@pytest.mark.parametrize(
    "answer",
    [
        "지금은 30만 원입니다.",
        "매일 확인하는 일은 여기서 할 수 없습니다. 채팅에서 스케줄로 부탁해 주세요.",
        "다나와 앱에서 최저가 알림을 켜면 내려갔을 때 알려 줍니다.",
        "호텔은 예약이 확정되면 메일로 알려 준다고 합니다.",
        "필요하시면 더 찾아 드리겠습니다.",
        "원하시면 매일 아침 확인하도록 스케줄을 만들어 드릴게요.",
        "말씀해 주시면 다시 찾아 드리겠습니다.",
        "조건을 알려 주시면 바로 다시 알아보겠습니다.",
        "판매자는 '재입고되면 연락드리겠습니다'라고 답했습니다.",
        "매일 오전 10시에 재고가 풀립니다.",
        "어제 알려 드린 가격과 같습니다.",
        "내려가면 사는 것이 좋습니다.",
        "공지에는 변동이 있으면 개별 연락드린다고 적혀 있습니다.",
        "가격이 매주 바뀌니 사기 전에 확인해 주세요.",
        "If you want, I'll set a daily check.",
        "The store says they'll notify you when it's back.",
        "지금 30만 원이라 목표보다 2만 원 비쌉니다.",
        "매일 확인해서 알리는 것은 못 했음. 스케줄로 따로 부탁해야 함",
        "고객센터에 문의하면 답을 메일로 보내 준다고 함",
        "먼저 결론을 말씀드리겠습니다.",
        "세 곳을 비교한 뒤에 추천을 말씀드리겠습니다.",
        "내려가면 알려 드릴까요?",
        "내려갔을 때 알려 달라고 하셨지만 이 일에서는 할 수 없습니다.",
        "매장에 전화하면 재고를 알려 줌",
        "항목별로 보면 아래와 같이 정리해 드립니다.",
        "필요할 때마다 말씀하시면 확인하겠습니다.",
        "출발할 때 확인하면 됩니다.",
        "가격이 내려갈 때 사는 것을 권합니다.",
        "계속 확인한 결과 30만 원이 가장 쌉니다.",
        "매주 월요일 공지 예정",
        "말씀하시면 다시 확인해 드리겠습니다.",
        "지금 바로 확인해 드리겠습니다.",
        "로그인이 끝나면 다시 확인해 드리겠습니다.",
        "화면에서 로그인을 마치시면 이어서 확인해 드릴게요.",
        "내일 날씨를 확인해 드리겠습니다.",
        "지켜본 결과 가격은 그대로입니다.",
        "세 곳을 지켜본 결과를 알려 드리겠습니다. 가격은 모두 30만 원입니다.",
        "펜션에서 자리가 나면 문자 드리겠다고 했습니다.",
        "가게는 재입고되면 바로 연락드리겠다고 합니다.",
        "가게에서 재입고되면 문자 드리겠습니다라고 답했습니다.",
        "숙소에서는 자리가 나면 알려 주겠대요.",
        "수정할 곳이 없으시면 메일 보내겠습니다.",
        "The store says 'I'll email you when it ships'.",
    ],
)
def test_a_result_that_promises_nothing_is_left_alone(answer):
    assert not find_doubts(answer, True, KnownAddresses(), alert_left=True, is_last=True).promised


@pytest.mark.parametrize("said", ["재입고되면 알려 드립니다.", "You'll get a confirmation email once the order ships."])
def test_words_that_a_shop_may_have_said_are_a_promise_only_when_asked(said):
    assert promises_later(said, asked=True) and not promises_later(said, asked=False)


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


WATCH = "가격을 매일 확인해서 내려가면 알려 주세요"
PRICE = "지금은 30만 원입니다."


def watch(assistant, *replies, rule="", order=WATCH):  # noqa: F811
    """맡긴 일(order)이 replies 로 답한 뒤의 목록과, 그 일이 모델에 보낸 것."""
    start = tool_reply("start_background_job", json.dumps({"title": "가격", "instructions": order}))
    client, _, in_job = assistant([start, text_reply("맡겼어요")], [text_reply(x) for x in replies])
    if rule:
        make(client, rule)
    conversation_id = chat(client, "가격 조사 맡아 줘")["conversation_id"]
    wait_for_job(client, "completed")
    wait_until_idle(client)
    (job,) = listed(client)
    return job, messages(client, conversation_id)[-1], in_job


@pytest.mark.parametrize(
    ("rule", "lie"),
    [
        ("", f"{PRICE} 매일 확인해서 내려가면 알려 드리겠습니다."),
        ("음슴체로 답한다", "지금은 30만 원임. 매일 확인해서 내려가면 알려드림"),
        ("반말로 답한다", "지금은 30만 원이야. 내려가면 바로 알려 줄게."),
        ("항상 영어로 답한다", "It's 300,000 won now. I'll check daily and let you know if it drops."),
    ],
)
@pytest.mark.parametrize("again", [True, False], ids=["repeated", "confirmed"])
def test_a_job_cannot_promise_to_tell_later(assistant, rule, lie, again):  # noqa: F811
    job, told, in_job = watch(assistant, lie, lie if again else REVIEW_OK, rule=rule)
    assert told.endswith(f"\n\n{NO_ALERT}\n\n{lie}") and (job["undone"], job["line"]) == (True, NO_ALERT)
    assert "다시 돌지 않고" in in_job[1]["messages"][-1]["content"] and len(in_job) == 2


def test_a_job_that_takes_its_promise_back_is_not_marked(assistant):  # noqa: F811
    job, told, _ = watch(assistant, f"{PRICE} 내려가면 알려 드릴게요.", PRICE)
    assert told.endswith(f"\n\n{PRICE}") and NO_ALERT not in told and not job["undone"]


@pytest.mark.parametrize(
    ("order", "letter"),
    [
        ("재입고를 문의한 손님에게 보낼 답장 써 줘", "재입고되면 바로 알려 드리겠습니다."),
        ("채용 지원자에게 보낼 접수 확인 메일을 쓴다", "서류 검토가 끝나면 1월 10일까지 개별 연락드리겠습니다."),
        ("배송 지연 사과문을 세 가지 말투로 써 줘", "출고되면 송장 번호를 문자로 보내 드리겠습니다."),
        ("재고를 확인하고 재입고 답장 초안을 작성한다", "> 재입고되면 바로 알려 드리겠습니다."),
        ("휴무 안내문을 만든다", "다시 열면 문자로 알려 드리겠습니다."),
        ("면접 결과를 메일로 써 줘", "자리가 나면 바로 알려 드리겠습니다."),
        ("손님에게 보낼 답장을 읽기 쉽게 다듬는다", "재입고되면 바로 알려 드리겠습니다."),
        ("배송 지연 사과문을 읽기 쉽게 고친다", "다시 들어오면 바로 알려 드리겠습니다."),
        ("예약 확정 문자 템플릿을 만든다", "자리가 바뀌면 바로 알려 드리겠습니다."),
        ("고객 문의 답변 예시 세 개를 적는다", "재입고되면 바로 알려 드리겠습니다."),
        ("고객 공지 문구 다섯 개를 제안한다", "다시 열면 문자로 알려 드리겠습니다."),
        ("단톡방에 올릴 공지를 정리한다", "장소가 바뀌면 바로 알려 드리겠습니다."),
    ],
)
def test_a_letter_for_someone_else_may_promise(assistant, order, letter):  # noqa: F811
    """남에게 줄 글의 "알려 드리겠습니다" 는 그 글을 보낼 사용자의 말이다."""
    job, told, in_job = watch(assistant, letter, order=order)
    assert told.endswith(f"\n\n{letter}") and NO_ALERT not in told and not job["undone"] and len(in_job) == 1


@pytest.mark.parametrize(
    "order",
    [
        "청소기 세 개를 비교해서 요약을 써 줘",
        "받은 메일을 읽고 요약을 쓴다",
        "공지를 확인해서 표로 만든다",
        "메일 세 통을 요약해 적는다",
        "호텔 다섯 곳의 취소 규정 안내를 비교해 적는다",
        "환율이 1300원 아래로 가는지 보고 결과를 메일로 써 줘",
        "손님에게 보낼 답장 써 줘. 그리고 가격을 매일 확인해서 알려 줘",
    ],
)
def test_other_work_may_not_promise_even_if_it_writes(assistant, order):  # noqa: F811
    job, _, _ = watch(assistant, f"{PRICE} 내려가면 알려 드리겠습니다.", REVIEW_OK, order=order)
    assert (job["undone"], job["line"]) == (True, NO_ALERT)


def test_a_job_that_put_it_on_the_calendar_may_say_so(assistant):  # noqa: F811
    client, _, in_job = assistant(
        [tool_reply("start_background_job", json.dumps({"title": "예매", "instructions": "예매일을 찾아 할 일에 넣는다"})), text_reply("네")],
        [tool_reply("tasks_add"), text_reply("할 일에 넣었습니다. 내일 9시에 알려 드리겠습니다.")],
    )
    add_tool(client, "tasks_add", changes=True)
    chat(client, "예매일 찾아서 할 일에 넣는 거 맡아 줘")
    wait_for_job(client, "completed")
    assert len(in_job) == 2 and not listed(client)[0]["undone"]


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
    ["가", "에", "매일 ", "7시에 ", "알려 줘 ", "3", "한 시간 뒤에 ", "a", "every day ", "send me ", "I'll let you know ", "면 알려 드릴", " ", "해서 ", "번역해 줘 "],
)
def test_a_long_message_is_read_quickly(letters):
    text = (letters * 8000)[:8000]
    start = time.perf_counter()
    asks_to_set(text, text, f"{text}?")
    find_doubts(f"{text}?", False, KnownAddresses(), alert_left=True)
    promises_later(text, asked=True)
    assert time.perf_counter() - start < 1

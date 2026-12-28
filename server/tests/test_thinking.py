"""답하기 전에 생각하는 단계: 언제 켜고 끄는지, 생각한 글이 다음 요청에만 가고 어디에도 남지 않는지."""
from __future__ import annotations

import json
import logging
import time

import httpx
import pytest

from app.config import Settings
from app.main import NO_ANSWER
from app.quick import is_quick
from app.schemas import RiskLevel
from app.store import MAIN_CONVERSATION_ID

from .conftest import TOKEN
from .test_agent import chat, deepseek, failed_chat, sse, text_reply, tool_reply  # noqa: F401
from .test_answer_notifications import wait_for_outbox
from .test_background_jobs import START, add_gate, add_tool, wait_for_job
from .test_background_jobs import assistant as with_jobs  # noqa: F401
from .test_files import attach, jpeg, send
from .test_notes import facts, tidy
from .test_resume import assistant, cut_off  # noqa: F401
from .test_runtime import decide, receive_until, wait_for_task, wait_until_idle
from .test_scheduler import SCHEDULES_URL, create_schedule, wait_for_schedule
from .test_turns import HAND_OVER, running, say, talk, until  # noqa: F401

THOUGHT = "속으로만 한 생각"
ON, OFF = "enabled", "disabled"

QUICK = [
    "안녕",
    "안녕하세요!",
    "안녕! 좋은 아침이야",
    "고마워!",
    "정말 고마워 ㅎㅎ",
    "감사합니다 😊",
    "잘 자",
    "나 커피는 디카페인만 마셔. 기억해 줘",
    "우리 딸 생일은 5월 3일이야 기억해 줘",
    "내 차는 회색 아이오닉이야. 기억해 둬",
    "제 여권 번호는 M1234예요. 기억해 주세요",
    "2분 뒤에 물 마시라고 알려 줘",
    "1시간 뒤에 회의 준비하라고 알려주세요",
    "이따 3시 반에 약 먹으라고 알려 줘",
    "내일 아침 7시 반에 깨워 줘",
    "오늘 무슨 요일이야?",
    "내일은 며칠이지?",
    "지금 몇 시야?",
    "내일 첫 일정 뭐야?",
    "오늘 일정 알려 줘",
]
THINKS = [
    # 앞의 대화를 알아야 하는 말
    "응",
    "응 그렇게 해 줘",
    "알겠어",
    "오케이",
    "그거 7시로 바꿔 줘",
    "그럼 내일은?",
    "그때 깨워 줘",
    "그거 기억해 줘",
    "방금 말한 거 기억해 줘",
    "아까 그 식당 좋았어. 기억해 줘",
    "두 번째 식당이 제일 좋았어. 기억해 줘",
    "나 두 번째가 좋아. 기억해 줘",
    "나 이제 고기 안 먹어. 기억해 줘",
    "맞아. 기억해 줘",
    "내 말 맞아. 기억해 줘",
    "저 사람은 채식이야. 기억해 줘",
    "나 앞에 말한 거 좋아해. 기억해 줘",
    "내 번호는 그대로야. 기억해 줘",
    "내 선택은 세 번째야. 기억해 줘",
    "내 생각은 같은 거야. 기억해 줘",
    "3시에 그거 하라고 알려 줘",
    "3시에 거기 가라고 알려 줘",
    "3시에 똑같이 하라고 알려 줘",
    "3시에 마저 하라고 알려 줘",
    "3시에 하라고 알려 줘",
    "몇 시야?",
    "내일 몇 시야?",
    "그날 무슨 요일이야?",
    "어제 하던 거 이어서 하자",
    # 되풀이
    "30분 뒤에 30분 간격으로 물 마시라고 알려 줘",
    "7시에 매일 약 먹으라고 알려 줘",
    "7시에 월수금 깨워 줘",
    "7시에 월수금 운동하라고 알려 줘",
    "7시에 월요일 운동하라고 알려 줘",
    "7시에 평일 운동하라고 알려 줘",
    "7시에 주말 운동하라고 알려 줘",
    "7시에 주중 운동하라고 알려 줘",
    "7시에 격일 운동하라고 알려 줘",
    "내일부터 7시에 깨워 줘",
    "1시간 뒤에 계속 걸으라고 알려 줘",
    "평일 아침 7시 반마다 출근길 날씨 알려 줘",
    "매일 7시에 깨워 줘",
    # 조건
    "비 오면 7시에 깨워 줘",
    "7시에 비 오면, 우산 챙기라고 알려 줘",
    "7시에 추우면 깨워 줘",
    "7시에 비 올 때 우산 챙기라고 알려 줘",
    "달러가 1300원 아래로 내려가면 알려 줘",
    # 남에게 전하기
    "7시에 엄마한테 저녁 먹으라고 말해 줘",
    "3시에 단톡방에 출발하라고 말해 줘",
    "3시에 단톡방에 출발하라고 알려 줘",
    "5시에 팀원들 모이라고 알려 줘",
    # 두 문장이거나, 다른 부탁이 붙은 말
    "3시에 약 먹으라고 알려 줘. 4시에 운동하라고 알려 줘",
    "틀렸어. 생일은 3월 5일이야. 기억해 줘",
    "고마워. 7시에 깨워 줘",
    "안녕, 내일 비 와?",
    "고마워. 그럼 예약해 줘",
    "좋은 아침! 오늘 할 일 정리해 줘",
    "7시에 깨워 줘\n그리고 날씨도",
    "나 커피는 디카페인만 마셔. 기억해 줘. 그리고 근처 카페 찾아 줘",
    # 찾거나 따져야 하는 말
    "7시에 여는 빵집 알려 줘",
    "10분 뒤에 뉴스 알려 줘",
    "엄마 번호 기억해 줘",
    "어제 뭐라고 했는지 기억해 줘",
    "내가 뭐 좋아하는지 기억해?",
    "내일 일정 겹치는 거 있어?",
    "이번 주 일정 정리하고 빠듯한 데 알려 줘",
    "3만 2천원에서 15% 할인하면 얼마야?",
    "자차 짧게 넣는건 가능?",
    "캐롯 손해보험 쓰는중인데",
    "오늘 좀 피곤하다",
    "볼트",
    "볼트 열어",
    "우리 딸 생일은 5월 3일이고 와이프 생일은 9월 12일이고 결혼기념일은 10월 9일이야. 기억해 줘",
]


def thinking(reply, *parts):
    """reply 앞에 생각한 글을 조각으로 붙인다. 이 업체는 같은 글을 두 이름으로 보낸다."""
    events = [json.loads(x[6:]) for x in reply.text.splitlines() if x.startswith("data: {")]
    before = [
        {"choices": [{"delta": {"reasoning_content": p, "reasoning": p}}]}
        for p in parts or (THOUGHT[:4], THOUGHT[4:])
    ]
    return sse(*before, *events)


def modes(sent):
    return [body["thinking"]["type"] for body in sent]


@pytest.mark.parametrize("text", QUICK)
def test_a_short_word_starts_without_thinking(text):
    assert is_quick(text)


@pytest.mark.parametrize("text", THINKS)
def test_anything_else_is_thought_about(text):
    assert not is_quick(text)


@pytest.mark.parametrize("rest", ["!" * 7990 + "x", "\n" + "-" * 7990 + "\n표", " 안녕" * 2600 + "x"])
def test_a_long_message_does_not_hold_the_server(rest):
    started = time.perf_counter()
    assert not is_quick("안녕" + rest)
    assert time.perf_counter() - started < 0.1


def test_every_answer_is_thought_about_unless_it_is_a_short_word(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("안녕하세요")])
    for text in ("안녕", "세탁기 냄새 없애는 법 알려 줘", "고마워!"):
        wait_for_task(client, chat(client, text)["task_id"], "completed")
    assert modes(sent) == [OFF, ON, OFF]


def test_it_can_be_turned_off(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")], model_thinking=False)
    wait_for_task(client, chat(client, "세탁기 냄새 없애는 법 알려 줘")["task_id"], "completed")
    assert modes(sent) == [OFF]


SAVE = tool_reply("memory_save", json.dumps({"content": "커피는 디카페인만 마신다"}))


@pytest.mark.parametrize(
    "replies, expected",
    [
        ([SAVE], [OFF, OFF]),
        ([tool_reply("look")], [OFF, ON]),
        ([SAVE, tool_reply("look"), SAVE], [OFF, OFF, ON, ON]),
        # 저장하지 못했다.
        ([tool_reply("memory_save")], [OFF, ON]),
        # 저장하지 않고 했다고 한 답을 고쳐 쓴다.
        ([text_reply("캘린더에 등록했습니다.")], [OFF, ON]),
    ],
    ids=["saves", "looks", "saves then looks", "fails", "lies"],
)
def test_it_starts_thinking_when_a_short_word_turns_out_to_need_it(
    deepseek, replies, expected  # noqa: F811
):
    client, sent = deepseek([*replies, text_reply("네, 알겠어요")])
    add_tool(client, "look")
    accepted = chat(client, "나 커피는 디카페인만 마셔. 기억해 줘")
    wait_for_task(client, accepted["task_id"], "completed")
    assert modes(sent) == expected


def test_thoughts_start_in_the_middle_of_an_answer(deepseek):  # noqa: F811
    """끈 채 부른 툴에는 돌려줄 생각이 없고, 켠 뒤의 것만 돌려준다."""
    client, sent = deepseek([tool_reply("look"), thinking(tool_reply("look")), text_reply("네")])
    add_tool(client, "look")
    wait_for_task(client, chat(client, "내일 첫 일정 뭐야?")["task_id"], "completed")
    called = [m for m in sent[2]["messages"] if "tool_calls" in m]
    assert [m.get("reasoning_content") for m in called] == [None, THOUGHT]


def test_a_reply_or_a_file_is_thought_about(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("안녕하세요")])
    first = chat(client, "안녕")
    wait_for_task(client, first["task_id"], "completed")
    reply = say(client, "고마워!", reply_to_message_id=first["message_id"])
    wait_for_task(client, reply["task_id"], "completed")
    photo = send(client, "안녕", attach(client, "a.jpg", jpeg())).json()
    wait_for_task(client, photo["task_id"], "completed")
    assert modes(sent) == [OFF, ON, ON]


def test_a_word_after_a_request_that_failed_is_thought_about(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply(finish="length"), text_reply("네")])
    failed_chat(client)
    wait_for_task(client, chat(client, "고마워!")["task_id"], "completed")
    assert modes(sent) == [OFF, ON]


def test_a_word_said_while_a_job_waits_for_approval_is_thought_about(with_jobs):  # noqa: F811
    client, sent, job_sent = with_jobs(
        [START, text_reply("시작했어요")], [tool_reply("mail"), text_reply("A 가 낫습니다")]
    )
    add_tool(client, "mail", risk=RiskLevel.HIGH)
    wait_for_task(client, chat(client, "청소기 세 개 비교해 줘")["task_id"], "completed")
    wait_for_job(client, "waiting_approval")
    wait_for_task(client, chat(client, "고마워!")["task_id"], "completed")
    (card,) = client.get("/api/v1/approvals").json()["items"]
    decide(client, card["id"], "approve")
    wait_for_job(client, "completed")
    wait_for_task(client, chat(client, "고마워!")["task_id"], "completed")
    assert modes(sent) == [ON, ON, ON, OFF] and modes(job_sent) == [ON, ON]


def test_a_word_said_while_the_user_holds_a_screen_is_thought_about(
    deepseek, monkeypatch  # noqa: F811
):
    client, sent = deepseek([text_reply("천만에요")])
    monkeypatch.setattr(client.app.state.runtime.handovers, "waiting", lambda: ["화면"])
    wait_for_task(client, chat(client, "고마워!")["task_id"], "completed")
    assert modes(sent) == [ON]


def test_words_that_meet_in_one_answer_are_thought_about(talk):  # noqa: F811
    look = tool_reply("calendar_list_events")
    client, old, new = talk([look, text_reply("모레 첫 일정은 없어요")], [HAND_OVER])
    first, release = running(client, "내일 첫 일정 뭐야?", "calendar_list_events")
    second = say(client, "안녕")
    until(lambda: new)
    release()
    wait_for_task(client, first["task_id"], "completed")
    wait_for_task(client, second["task_id"], "completed")
    assert (modes(old), modes(new)) == ([OFF, ON], [ON])


def test_an_answer_finished_after_a_restart_is_thought_about(assistant):  # noqa: F811
    client, sent = assistant(tool_reply("calendar_list_events"), text_reply("10시 회의예요"))
    ran, _ = add_gate(client, "calendar_list_events")
    task_id = cut_off(client, ran, "내일 첫 일정 뭐야?")
    wait_for_task(client, task_id, "completed")
    assert modes(sent) == [OFF, ON]


def test_a_schedule_is_always_thought_about(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("10시 회의가 있어요")])
    schedule = create_schedule(client, title="일정", prompt="오늘 일정 알려 줘")
    client.post(f"{SCHEDULES_URL}/{schedule['id']}/run")
    wait_for_schedule(client, schedule["id"], "completed")
    assert modes(sent) == [ON]


def test_a_thought_goes_back_to_the_model_and_nowhere_else(deepseek, caplog):  # noqa: F811
    client, sent = deepseek(
        [
            thinking(tool_reply("get_current_time", '{"timezone": "UTC"}')),
            thinking(text_reply("지금은 ", "낮입니다"), THOUGHT, " 둘째"),
        ],
    )
    client.post("/api/v1/devices/register", json={"device_id": "phone"})
    with caplog.at_level(logging.DEBUG), client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, "뉴욕은 몇 시야?")
        events = receive_until(ws, "chat.completed")
        task = wait_for_task(client, accepted["task_id"], "completed")
        outbox = wait_for_outbox(client, 1)
    assert modes(sent) == [ON, ON]
    assert sent[1]["messages"][-2]["reasoning_content"] == THOUGHT
    assert events[-1]["data"]["text"] == "지금은 낮입니다"

    store = client.app.state.runtime.store
    seen = [
        events,
        task,
        outbox,
        client.get("/api/v1/chat/messages").json(),
        client.get("/api/v1/memories").json(),
        client.portal.call(store.list_audit),
        client.portal.call(store.get_notes, MAIN_CONVERSATION_ID),
        caplog.text,
    ]
    assert "낮입니다" in str(seen) and "속으로" not in json.dumps(seen, ensure_ascii=False, default=str)

    wait_for_task(client, chat(client, "고마워")["task_id"], "completed")
    assert "속으로" not in json.dumps(sent[2]["messages"], ensure_ascii=False)


def test_picking_memories_does_not_think(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네"), facts()], tidy_enabled=False)
    wait_for_task(client, chat(client, "나 매운 거 못 먹어")["task_id"], "completed")
    wait_until_idle(client)
    tidy(client)
    # 고른 것이 없으면 건강에 관한 말을 한 번 더 본다.
    assert modes(sent) == [ON, OFF, OFF]


def test_it_stops_thinking_when_the_limit_is_near(deepseek):  # noqa: F811
    client, sent = deepseek(
        [thinking(tool_reply("get_current_time")), tool_reply("get_current_time"), text_reply("정리한 답")],
        agent_max_steps=3,
    )
    task = wait_for_task(client, chat(client, "뉴욕은 몇 시야?")["task_id"], "completed")
    # 두 단계만 남으면 마무리한다.
    assert task["result"] == "정리한 답" and modes(sent) == [ON, OFF, OFF]
    assert not sent[-1].get("tools")


NOTHING = thinking(text_reply())
REFUSED = httpx.Response(400, json={"error": {"message": "reasoning_content must be passed back"}})


@pytest.mark.parametrize("reply", [NOTHING, REFUSED], ids=["only a thought", "refused"])
def test_it_asks_again_without_thinking_when_no_answer_comes(deepseek, reply):  # noqa: F811
    client, sent = deepseek([thinking(tool_reply("look")), reply, text_reply("찾은 답")])
    add_tool(client, "look")
    task = wait_for_task(client, chat(client, "세탁기 냄새 없애는 법 알려 줘")["task_id"], "completed")
    assert task["result"] == "찾은 답" and modes(sent) == [ON, ON, OFF]
    thought = [m["reasoning_content"] for m in sent[1]["messages"] if "reasoning_content" in m]
    assert thought == [THOUGHT] and "reasoning_content" not in str(sent[2]["messages"])


@pytest.mark.parametrize(
    "text, expected", [("세탁기 냄새 없애는 법 알려 줘", [ON, OFF]), ("안녕", [OFF])], ids=["on", "off"]
)
def test_it_asks_again_only_once(deepseek, text, expected):  # noqa: F811
    client, sent = deepseek([REFUSED])
    task = wait_for_task(client, chat(client, text)["task_id"], "failed")
    assert "HTTP 400" in task["error"] and modes(sent) == expected


@pytest.mark.parametrize("looks", [[], [tool_reply("look")]], ids=["at once", "after a tool"])
def test_an_empty_answer_says_so(deepseek, looks):  # noqa: F811
    client, sent = deepseek([*looks, NOTHING])
    add_tool(client, "look")
    task = wait_for_task(client, chat(client, "세탁기 냄새 없애는 법 알려 줘")["task_id"], "completed")
    assert task["result"] == NO_ANSWER and modes(sent)[-2:] == [ON, OFF]


def test_a_forced_tool_is_called_without_thinking(deepseek):  # noqa: F811
    """둘을 함께 받지 않는 모델 서버가 있다."""
    lie = text_reply("캘린더에 등록했습니다.")
    client, sent = deepseek([lie, lie, tool_reply("add"), text_reply("등록했습니다.")])
    add_tool(client, "add", changes=True)
    wait_for_task(client, chat(client, "내일 3시 치과 넣어 줘")["task_id"], "completed")
    assert modes(sent) == [ON, ON, OFF, ON]
    assert [body.get("tool_choice") for body in sent] == [None, None, "required", None]


BROKEN = sse({"choices": [{"delta": {"reasoning_content": THOUGHT}}]}, {"error": {"message": "broken"}})


@pytest.mark.parametrize(
    "reply", [thinking(text_reply(finish="length")), BROKEN], ids=["token limit", "broken"]
)
def test_an_error_does_not_show_what_was_thought(deepseek, caplog, reply):  # noqa: F811
    client, _ = deepseek([reply])
    with caplog.at_level(logging.DEBUG):
        task, error = failed_chat(client)
    seen = [task, error, client.get("/api/v1/chat/messages").json(), caplog.text]
    assert task["error"] and "속으로" not in json.dumps(seen, ensure_ascii=False, default=str)


def test_a_false_claim_made_after_thinking_is_still_rewritten(deepseek):  # noqa: F811
    client, sent = deepseek(
        [thinking(text_reply("캘린더에 등록했습니다.")), thinking(text_reply("아직 등록하지 않았습니다."))]
    )
    task = wait_for_task(client, chat(client, "내일 3시 치과 넣어 줘")["task_id"], "completed")
    assert task["result"] == "아직 등록하지 않았습니다."
    assert sent[1]["messages"][-2]["reasoning_content"] == THOUGHT


@pytest.mark.parametrize("value, on", [("true", True), ("false", False)])
def test_the_setting_is_read_from_the_environment(monkeypatch, value, on):
    monkeypatch.setenv("OPEN_PICKLE_MODEL_THINKING", value)
    assert Settings(_env_file=None).model_thinking is on

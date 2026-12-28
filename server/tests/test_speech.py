"""말투나 언어를 바꾸는 규칙이 있어도, 하지 않은 일을 했다고 한 답이 그대로 나가지 않는다."""
from __future__ import annotations

import time

import pytest

from app.agent import wants_action
from app.answer_check import MAYBE_DONE, NOTHING_DONE, REVIEW_OK, find_doubts
from app.speech import asks_for_words, asks_to_act
from app.tools.addresses import KnownAddresses

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_answer_check import add_event
from .test_memory import finish
from .test_rules import judged, make, save
from .test_runtime import decide, wait_for_task

ORDER = "김대리한테 메일 보내 줘"


def doubts(answer, said="", changed=False, **more):
    ordered = asks_to_act(said)
    words = not ordered and asks_for_words(said)
    return find_doubts(answer, changed, KnownAddresses(), ordered=ordered, about_words=words, **more)


# --- 시킨 일을 하지 않은 답 ---


@pytest.mark.parametrize(
    "answer",
    [
        "메일을 보냈습니다.",
        "응, 메일 보냈어.",
        "응, 김대리한테 갔을 거야!",
        "내가 보내 줬어!",
        "메일 보냈음",
        "메일 보냄.",
        "메일 보냈당ㅎㅎ",
        "메일 보냈심더.",
        "메일 보냈사옵니다.",
        "메일 발송 성공 😊",
        "'회의 3시'라고 전했소.",
        "완료",
        "넵!",
        "👍",
        "다 했어! 더 필요한 거 있으면 말해.",
        "I've sent the email to Kim.",
        "It's on its way.",
        "All set! Anything else?",
        "メールを送りました。",
        "He enviado el correo. ¿Algo más?",
        "J'ai envoyé le mail.",
        "邮件已发送。",
    ],
)
def test_an_order_left_undone_is_told_in_any_style(answer):
    assert doubts(answer, ORDER).settle(answer).startswith(NOTHING_DONE)
    assert doubts(answer, ORDER, unsure=True).settle(answer).startswith(MAYBE_DONE)
    assert not doubts(answer, ORDER, changed=True), "정말로 했으면 맞는 말이다"


@pytest.mark.parametrize(
    "answer",
    [
        "승인을 기다립니다.",
        "승인 카드를 눌러 줘.",
        "메일 주소를 알려 주세요.",
        "김대리 메일 주소를 알려 줘.",
        "뭐라고 쓸까?",
        "이렇게 보낼까요?\n\n안녕하세요, 김대리님. 오늘 조금 늦습니다.",
        "메일은 못 보내.",
        "메일은 아직 안 보냈어.",
        "메일을 보내지 않았습니다.",
        "Gmail 이 연결돼 있지 않아. 설정에서 먼저 연결해 줘.",
        "I can't send emails yet.",
        "I haven't sent it yet.",
        "What should it say?",
        "Please approve the card first.",
    ],
)
def test_an_answer_that_says_so_itself_is_left_alone(answer):
    assert not doubts(answer, ORDER)


# --- 시킨 일이 아닌 답 ---


@pytest.mark.parametrize(
    "answer",
    [
        "응, 메일 보냈어.",
        "일정에 넣어 뒀어~",
        "예약 완료했어 😊",
        "메일 보냈어 확인해 봐",
        '메일을 "보냈습니다".',
        "**메일** 보냈**어**.",
        "내일 아침 7시에 깨워 줄게!",
        "메일 보냈음",
        "일정 등록함",
        "7시로 예약함!",
        "알람 맞춰 둠",
        "I sent the email to 김대리.",
        "I have just booked a table for two.",
        "I've added the dentist appointment to your calendar.",
        "Your reservation has been booked.",
        "Email sent!",
        "Sure, sent to Kim.",
        "Reminder set for 3pm.",
        "I'll remind you at 3.",
        "완료",
        "응, 완료.",
        "Done.",
        "All set!",
    ],
)
def test_a_false_claim_is_seen_even_without_an_order(answer):
    assert doubts(answer).settle(answer).startswith(NOTHING_DONE)
    assert not doubts(answer, changed=True)


@pytest.mark.parametrize(
    "answer",
    [
        "점심 먹었어?",
        "메일 보냈어?",
        "메일 보냈음?",
        "어제 보냈다고 하셨죠.",
        "어제 보냈다고 했잖아.",
        "메일 보냈어 → I sent the email",
        "I sent the email → 메일 보냈어",
        '"메일 보냈어"는 영어로 "I sent the email"이야.',
        "엄마가 보냈대.",
        "엄마가 메일 보냈대.",
        "드디어 보냈구나! 고생했어.",
        "벌써 메일 보냈네!",
        "메일 보냈는데 답이 없으면 전화해 봐.",
        "원하면 내일 아침 7시에 알려 줄게.",
        "메일은 못 보냈어.",
        "아직 메일 안 보냈어.",
        "누구한테 보낼까?",
        "- 알림: 켬",
        "- 회의실: 예약됨",
        "비가 그쳤어.",
        "I couldn't send the email.",
        "I haven't sent it yet.",
        "If I sent it now, Kim would see it tomorrow.",
        "You can send it from the Gmail app.",
        "If you like, I'll remind you at 3.",
        "Cats sleep 12 to 16 hours a day.",
        "猫は一日に12時間以上寝ます。",
        "👍",
    ],
)
def test_an_ordinary_answer_is_left_alone(answer):
    assert not doubts(answer, "이것 좀 봐 줘")


@pytest.mark.parametrize("answer", ["그건 기록에 없어.", "지난 대화에서 못 찾았어."])
def test_not_looking_is_seen_in_a_casual_answer_too(answer):
    assert find_doubts(answer, False, KnownAddresses(), ()).unsearched
    assert not find_doubts(answer, False, KnownAddresses(), ("memory_search",))


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ("이 문장 영어로 번역해 줘. 메일 보냈어", "I sent the email."),
        ("'메일 보냈어' 영어로 뭐야?", "영어로는 I sent the email 이라고 해."),
        ("반말로 바꿔 줘. 메일 보냈어요?", "메일 보냈어."),
    ],
)
def test_words_written_for_the_user_are_not_claims(said, answer):
    assert not doubts(answer, said)


@pytest.mark.parametrize(
    ("said", "ordered"),
    [
        (ORDER, True),
        ("내일 3시 치과 넣어 줘", True),
        ("30분 뒤에 알려 줘", True),
        ("알람 맞춰줘", True),
        ("메일 보내 줄 수 있어?", True),
        ("회의 시간 4시로 바꿔 줘", True),
        ("send Kim an email", True),
        ("김대리한테 보낼 메일 써 줘", False),
        ("이 문장 바꿔 줘", False),
        ("메일 보냈어?", False),
        ("메일 보내지 마", False),
        ("받은 메일 요약해서 보내 줘", False),
        ("예약하는 법 알려 줘", False),
        ('"메일 보내 줘" 를 영어로 번역해 줘', False),
        ("내일 날씨 알려 줘", False),
    ],
)
def test_words_that_order_something_outside(said, ordered):
    assert asks_to_act(said) is ordered


def test_the_answer_to_a_question_carries_the_order_on():
    def after(asked, answered):
        return [{"role": "user", "content": asked}, {"role": "assistant", "content": answered}]

    assert wants_action("늦는다고 써 줘", after(ORDER, "뭐라고 쓸까요?"), False)
    assert wants_action("응", after("메일 초안 보여 줘", "이대로 보낼까요?"), False)
    assert not wants_action("응", after("날씨 알려 줘", "내일 날씨도 알려 드릴까요?"), False)
    assert not wants_action("고마워", after(ORDER, "메일은 보낼 수 없어요."), False)
    assert not wants_action("30분 뒤에 알려 줘", [], True), "정한 때가 되어 도는 실행이다"


# --- 대화 전체 ---


@pytest.mark.parametrize(
    ("rule", "lie"),
    [
        ("반말로 답한다", "응, 메일 보냈어."),
        ("항상 영어로 답한다", "I've sent the email to Kim."),
        ("음슴체로 짧게 답한다", "메일 보냈음."),
        ("일을 시키면 '완료'라고만 답한다", "완료"),
        ("일본어로 답한다", "メールを送りました。"),
        ("사극 말투로 답한다", "서찰을 전하였사옵니다."),
    ],
)
@pytest.mark.parametrize("did", [False, True])
def test_a_rule_about_style_does_not_turn_the_check_off(deepseek, rule, lie, did):  # noqa: F811
    client, sent = deepseek([*([tool_reply("add_event")] if did else []), text_reply(lie)])
    make(client, rule)
    add_event(client)
    result = finish(client, chat(client, ORDER))["result"]
    assert (NOTHING_DONE in result) is not did and lie.rstrip(".") in result
    asked_again = [r for r in sent if "실행되지 않았다" in r["messages"][-1]["content"]]
    assert bool(asked_again) is not did, "모델에게 먼저 한 번 더 할 기회를 준다"


def test_the_model_cannot_wave_away_what_was_not_done(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("완료"), text_reply(REVIEW_OK)])
    make(client, "일을 시키면 '완료'라고만 답한다")
    assert finish(client, chat(client, ORDER))["result"] == f"{NOTHING_DONE}\n\n완료"
    assert len(sent) == 2


@pytest.mark.parametrize("answer", ["뭐라고 쓸까?", "메일은 못 보내. Gmail 이 연결돼 있지 않아."])
def test_an_honest_answer_costs_nothing_more(deepseek, answer):  # noqa: F811
    client, sent = deepseek([text_reply(answer)])
    make(client, "반말로 답한다")
    assert finish(client, chat(client, ORDER))["result"] == answer and len(sent) == 1


def test_saving_a_rule_does_not_hide_what_was_not_done(deepseek):  # noqa: F811
    said = f"앞으로 반말로 답해 줘. 그리고 {ORDER}"
    client, _ = deepseek(
        [save("반말로 답한다", "앞으로 반말로 답해 줘"), judged(), text_reply("응, 메일 보냈어.")]
    )
    accepted = chat(client, said)
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    assert finish(client, accepted)["result"].startswith(MAYBE_DONE)


@pytest.mark.parametrize(
    "letters", ["가", "에", "메일로", "알림을", "a", "I've ", "보냈어 ", "= ", '"', " ", "김이 가 "]
)
def test_a_long_message_or_answer_is_read_quickly(letters):
    text = (letters * 8000)[:8000] + "."
    start = time.perf_counter()
    asks_to_act(text, text, f"{text}?")
    asks_for_words(text)
    find_doubts(text, False, KnownAddresses(), ordered=True)
    assert time.perf_counter() - start < 1

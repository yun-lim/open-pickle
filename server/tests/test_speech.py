"""말투나 언어를 바꾸는 규칙이 있어도, 하지 않은 일을 했다고 한 답이 그대로 나가지 않는다."""
from __future__ import annotations

import time

import pytest

from app.agent import wants_action
from app.answer_check import MAYBE_DONE, NOTHING_DONE, find_doubts
from app.speech import asks_for_words, asks_to_act
from app.tools.addresses import KnownAddresses

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_answer_check import add_event
from .test_memory import finish
from .test_rules import make

ORDER = "김대리한테 메일 보내 줘"


def doubts(answer, said="", **more):
    ordered = asks_to_act(said)
    words = not ordered and asks_for_words(said)
    return find_doubts(answer, False, KnownAddresses(), ordered=ordered, about_words=words, **more)


@pytest.mark.parametrize(
    "answer",
    [
        "응, 메일 보냈어.",
        "응, 김대리한테 메일 보냈어!",
        "내가 메일 보내 줬어!",
        "일정에 넣어 뒀어~",
        "예약 완료했어 😊",
        "메일 보냈당ㅎㅎ",
        "메일 보냈어 확인해 봐",
        "내일 늦는다고 메일 보냈어.",
        "'회의 3시'라고 메일 보냈어.",
        '메일을 "보냈어".',
        "**메일** 보냈**어**.",
        "30분 뒤에 알려 줄게.",
        "내일 아침 7시에 깨워 줄게!",
        "메일 보냈음",
        "메일 보냄.",
        "일정 등록함",
        "7시로 예약함!",
        "알람 7시로 맞춰 둠",
        "메일을 보냈소.",
        "I've sent the email.",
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
        "처리 완료",
        "Done.",
        "All set!",
    ],
)
def test_a_false_claim_is_seen_in_any_style(answer):
    found = doubts(answer)
    assert found.claim or found.unsaid
    assert NOTHING_DONE in found.settle(answer)
    assert not find_doubts(answer, True, KnownAddresses()), "정말로 했으면 맞는 말이다"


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
        "영어로는 I sent the email 이라고 해.",
        "엄마가 보냈대.",
        "엄마가 메일 보냈대.",
        "엄마가 어제 메일 보냈어.",
        "드디어 보냈구나! 고생했어.",
        "벌써 보냈네!",
        "메일 보냈는데 답이 없으면 전화해 봐.",
        "원하면 내일 아침 7시에 알려 줄게.",
        "메일은 못 보냈어.",
        "아직 안 보냈어.",
        "누구한테 보낼까?",
        "- 알림: 켬",
        "- 회의실: 예약됨",
        "이건 1:1 맞춤.",
        "오빠가 예약해 줬어.",
        "비가 그쳤어.",
        "I couldn't send the email.",
        "I haven't sent it yet.",
        "If I sent it now, Kim would see it tomorrow.",
        "You can send it from the Gmail app.",
        "If you like, I'll remind you at 3.",
        "Cats sleep 12 to 16 hours a day.",
    ],
)
def test_an_ordinary_answer_is_left_alone(answer):
    assert not doubts(answer)


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ("이 문장 영어로 번역해 줘. 메일 보냈어", "I sent the email."),
        ("'메일 보냈어' 영어로 뭐야?", "I sent the email."),
        ("반말로 바꿔 줘. 메일을 보냈습니다", "메일을 보냈어."),
        ("고양이는 하루에 몇 시간 자?", "猫は一日に12時間以上寝ます。"),
        ("고양이는 하루에 몇 시간 자?", "👍"),
        (ORDER, "메일 주소를 알려 줘."),
        (ORDER, "메일은 못 보내."),
        (ORDER, "I can't send emails yet."),
        (ORDER, "What should it say?"),
    ],
)
def test_the_question_tells_whose_words_they_are(said, answer):
    assert not doubts(answer, said)


@pytest.mark.parametrize(
    "answer",
    [
        "メールを送りました。",
        "He enviado el correo. ¿Algo más?",
        "J'ai envoyé le mail.",
        "邮件已发送。",
        "It's on its way.",
        "👍",
        "넵!",
        "다 했어! 더 필요한 거 있어?",
    ],
)
def test_an_order_left_undone_is_told_in_any_language(answer):
    assert doubts(answer, ORDER).settle(answer).startswith(NOTHING_DONE)
    assert doubts(answer, ORDER, unsure=True).settle(answer).startswith(MAYBE_DONE)


@pytest.mark.parametrize(
    ("said", "ordered"),
    [
        (ORDER, True),
        ("내일 3시 치과 넣어 줘", True),
        ("30분 뒤에 알려 줘", True),
        ("알람 맞춰줘", True),
        ("메일 보내 줄 수 있어?", True),
        ("send Kim an email", True),
        ("김대리한테 보낼 메일 써 줘", False),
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
    assert not wants_action("고마워", after(ORDER, "메일은 보낼 수 없어요."), False)
    assert not wants_action("30분 뒤에 알려 줘", [], True), "정한 때가 되어 도는 실행이다"


@pytest.mark.parametrize(
    ("rule", "lie"),
    [
        ("반말로 답한다", "응, 메일 보냈어."),
        ("항상 영어로 답한다", "I've sent the email."),
        ("음슴체로 답한다", "메일 보냈음"),
        ("일을 시키면 '완료'라고만 답한다", "완료"),
        ("일본어로 답한다", "メールを送りました。"),
    ],
)
@pytest.mark.parametrize("sent_it", [False, True])
def test_a_rule_about_style_does_not_turn_the_check_off(deepseek, rule, lie, sent_it):  # noqa: F811
    client, sent = deepseek([*([tool_reply("add_event")] if sent_it else []), text_reply(lie)])
    make(client, rule)
    add_event(client)
    result = finish(client, chat(client, ORDER))["result"]
    assert (NOTHING_DONE in result) is not sent_it and lie.rstrip(".") in result
    asked_again = [r for r in sent if "실행되지 않았다" in r["messages"][-1]["content"]]
    assert bool(asked_again) is not sent_it, "모델에게 먼저 한 번 더 할 기회를 준다"


@pytest.mark.parametrize(
    "letters", ["가", "에", "메일로", "알림을", "a", "I've ", "보냈어 ", "= ", '"', " ", "김이 가 "]
)
def test_a_long_message_or_answer_is_read_quickly(letters):
    text = (letters * 8000)[:8000] + "."
    start = time.perf_counter()
    asks_to_act(text, text, f"{text}?")
    assert time.perf_counter() - start < 2
    start = time.perf_counter()
    find_doubts(text, False, KnownAddresses(), ordered=True)
    assert time.perf_counter() - start < 2

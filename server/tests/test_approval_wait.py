"""승인 카드를 몇 시간 뒤에 눌러도 된다. 기다리는 동안 다른 일이 막히지 않고, 놓쳐도 나머지 답은 온다."""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app import main
from app.agent import _only_looks
from app.approvals import ASKED_BEFORE_RESTART, EXPIRED, NOT_ASKED, card_about
from app.resume import CARD_NOT_ASKED
from app.schemas import RiskLevel
from app.store import MAIN_CONVERSATION_ID
from app.tools import browser_session
from app.tools.browser_session import browser_task_id
from app.tools.google_calendar import build_calendar_tools
from app.tools.google_mail import build_mail_tools
from app.tools.registry import Line, Plain, ToolError, approved_card

from .conftest import build_client, needs_postgres
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_background_jobs import START, add_gate, add_tool, ask, jobs, messages, wait_for_job
from .test_background_jobs import assistant as with_jobs  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_session import browser, shop  # noqa: F401
from .test_conditional_schedules import run_due
from .test_resume import OUTBOX_URL, assistant, counting_tool, notices, restart  # noqa: F401
from .test_runtime import decide, wait_for_task, wait_until_idle
from .test_scheduler import SCHEDULES_URL, call, create_schedule, wait_for_schedule
from .test_thinking import OFF, ON, modes

needs_chromium = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1", reason="OPEN_PICKLE_TEST_CHROMIUM=1 이 필요하다"
)
MAIL = tool_reply("mail", '{"to": "kim@example.com"}')
BRIEFING = text_reply("오늘은 맑아요")


def add_mail(client, **options):
    options = {"risk": RiskLevel.HIGH, "describe": lambda arguments: "김대리에게 메일 보내기", **options}
    return counting_tool(client, "mail", **options)


def letter(to, subject, body="내용"):
    return tool_reply("mail", json.dumps({"to": to, "subject": subject, "body": body}))


def add_letters(client):
    """받는 사람과 제목이 카드에 보이는 메일. 받는 사람이 같으면 같은 일이다."""
    return add_mail(
        client,
        describe=lambda a: f"메일 보내기 · {a['to']} · {a['subject']}",
        about=lambda a: a["to"],
    )


def cards(client, status="pending"):
    return client.get("/api/v1/approvals", params={"status": status}).json()["items"]


def wait_for_cards(client, count, status="pending"):
    deadline = time.monotonic() + 5
    while len(found := cards(client, status)) < count:
        assert time.monotonic() < deadline, f"{len(found)} {status} cards, expected {count}"
        time.sleep(0.02)
    return found


def lasts(card):
    waits = datetime.fromisoformat(card["expires_at"]) - datetime.fromisoformat(card["created_at"])
    return round(waits.total_seconds())


def said(client):
    return messages(client, MAIN_CONVERSATION_ID)


def bodies(client):
    """폰에 간 알림. 카드가 떠 있으면 서버의 일이 끝나지 않으므로 notices 처럼 기다리지 않는다."""
    return [n["body"] for n in client.get(OUTBOX_URL).json()["items"]]


def let_expire(client, card):
    """카드를 띄운 지 오래된 것처럼 만들고 서버를 다시 켠다. 시계를 기다리지 않고 만료를 본다."""

    async def make_late(store):
        past = datetime.now(UTC) - timedelta(seconds=1)
        if hasattr(store, "pool"):
            await store.pool.execute(
                "UPDATE approvals SET expires_at = $2 WHERE id = $1", card["id"], past
            )
        else:
            approval = store.approvals[card["id"]]
            store.approvals[card["id"]] = approval.model_copy(update={"expires_at": past})

    client.portal.call(make_late, client.app.state.runtime.store)
    restart(client)


# --- 채팅 ---


def test_a_chat_card_waits_an_hour_and_does_not_use_up_the_time_to_answer(assistant):  # noqa: F811
    client, _ = assistant(MAIL, text_reply("보냈습니다"), agent_max_seconds=1)
    mailed = add_mail(client)
    accepted = chat(client, "메일 보내 줘")
    wait_for_task(client, accepted["task_id"], "waiting_approval")
    (card,) = cards(client)
    assert lasts(card) == 3600
    time.sleep(1.2)
    decide(client, card["id"], "approve")
    assert wait_for_task(client, accepted["task_id"], "completed")["result"].startswith("보냈습니다")
    assert len(mailed) == 1


def test_the_answer_after_a_long_wait_is_still_thought_about(assistant):  # noqa: F811
    """기다린 시간을 상한에 세면 답을 서둘러 마칠 때로 보고 생각하지 않는다."""
    client, sent = assistant(MAIL, text_reply("보냈습니다"), agent_max_seconds=3)
    add_mail(client)
    accepted = chat(client, "메일 보내 줘")
    card = wait_for_task(client, accepted["task_id"], "waiting_approval")["approval_id"]
    time.sleep(2.2)
    decide(client, card, "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    assert modes(sent) == [ON, ON]


@pytest.mark.parametrize("late", [False, True])
def test_the_model_is_told_the_time_after_a_long_wait(assistant, monkeypatch, late):  # noqa: F811
    if late:
        monkeypatch.setattr("app.agent.LONG_WAIT_SECONDS", 0)
    client, sent = assistant(MAIL, text_reply("보냈습니다"))
    add_mail(client)
    accepted = chat(client, "메일 보내 줘")
    card = wait_for_task(client, accepted["task_id"], "waiting_approval")["approval_id"]
    decide(client, card, "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    assert ("지금은 20" in sent[1]["messages"][-1]["content"]) == late


@pytest.mark.parametrize("restarted", [False, True])
def test_a_missed_card_says_so_and_asks_again_when_told(assistant, restarted):  # noqa: F811
    client, sent = assistant(
        MAIL, MAIL, text_reply("보냈습니다"), approval_ttl_seconds=300 if restarted else 1
    )
    mailed = add_mail(client)
    first = chat(client, "김대리에게 메일 보내 줘")
    wait_for_task(client, first["task_id"], "waiting_approval")
    if restarted:
        let_expire(client, cards(client)[0])
    wait_for_task(client, first["task_id"], "canceled")
    wait_until_idle(client)
    told = f"김대리에게 메일 보내기\n\n{EXPIRED}"
    assert said(client) == ["김대리에게 메일 보내 줘", told] and mailed == []
    assert notices(client)[-1] == ("시간이 지나 하지 않았어요", told)

    client.app.state.runtime.settings.approval_ttl_seconds = 300
    again = chat(client, "그거 해 줘")
    decide(client, wait_for_task(client, again["task_id"], "waiting_approval")["approval_id"], "approve")
    wait_for_task(client, again["task_id"], "completed")
    assert len(mailed) == 1 and mailed[0] == {"to": "kim@example.com"}
    # 비서의 답처럼 보내면 모델이 그 문구를 따라 한다.
    (asked,) = [m["content"] for m in sent[1]["messages"] if m["role"] != "system"]
    assert "김대리에게 메일 보내 줘 → 승인 시간이 만료되어" in asked and EXPIRED not in asked


# --- 맡긴 일 ---


def test_jobs_waiting_for_the_user_do_not_keep_others_waiting(with_jobs):  # noqa: F811
    client, sent, _ = with_jobs(
        [START, text_reply("시작했어요")] * 3, [MAIL, MAIL, text_reply("A 가 낫습니다")]
    )
    mailed = add_mail(client)
    for _ in range(3):
        ask(client)
    # 두 자리를 모두 쥔 일이 승인을 기다려도 셋째 일은 끝난다.
    wait_for_job(client, "completed")
    waiting = jobs(client, "waiting_approval")
    assert len(waiting) == 2 and [lasts(card) for card in cards(client)] == [12 * 3600] * 2
    assert "앞선 일" not in sent[-1]["messages"][-1]["content"]
    for card in cards(client):
        decide(client, card["id"], "approve")
    wait_for_job(client, "completed", 3)
    assert len(mailed) == 2


def test_an_approved_action_is_done_at_once_and_the_rest_waits_its_turn(with_jobs):  # noqa: F811
    client, _, job_sent = with_jobs(
        [START, text_reply("시작했어요")] * 2,
        [MAIL, tool_reply("slow"), text_reply("끝")],
        job_max_running=1,
    )
    mailed = add_mail(client)
    ran, release = add_gate(client)
    ask(client)
    wait_for_job(client, "waiting_approval")
    ask(client)
    while not ran:
        time.sleep(0.02)
    decide(client, cards(client)[0]["id"], "approve")
    deadline = time.monotonic() + 5
    while not mailed:
        assert time.monotonic() < deadline, "the approved action waited for the other job"
        time.sleep(0.02)
    time.sleep(0.1)
    assert len(job_sent) == 2, "자리가 나기 전에 모델을 부르지 않는다"
    release()
    wait_for_job(client, "completed", 2)
    runtime = client.app.state.runtime
    wait_until_idle(client)
    assert not runtime.jobs._slots.locked() and runtime.jobs._slots._value == 1


@pytest.mark.parametrize("end", ["approve", "reject", "expire", "fail"])
def test_the_card_of_a_job_outlives_a_restart(with_jobs, end):  # noqa: F811
    client, _, job_sent = with_jobs([START, text_reply("시작했어요")], [MAIL, text_reply("끝")])
    mailed = []

    async def mail(arguments):
        mailed.append(arguments)
        if end == "fail":
            raise ToolError("주소가 틀렸습니다")
        return "보냄"

    add_mail_tool(client, mail)
    ask(client)
    wait_for_job(client, "waiting_approval")
    restart(client)
    restart(client)
    (card,) = cards(client)
    (job,) = jobs(client, "waiting_approval")
    assert (card["task_id"], lasts(card)) == (job["id"], 12 * 3600)
    if end == "expire":
        let_expire(client, card)
    else:
        decide(client, card["id"], "reject" if end == "reject" else "approve")
    wait_for_job(client, "failed")
    wait_until_idle(client)
    restart(client)
    text = said(client)[-1]
    assert text.startswith("맡기신 일을 끝내지 못했습니다: 청소기 비교\n\n서버가 다시 시작돼 멈췄습니다")
    assert {
        "approve": "멈추기 전에 승인받아 실행한 일: 김대리에게 메일 보내기",
        "reject": "승인을 기다리던 일(김대리에게 메일 보내기): 승인하지 않아 하지 않았습니다",
        "expire": f"승인을 기다리던 일(김대리에게 메일 보내기): {EXPIRED}",
        "fail": "승인을 기다리던 일(김대리에게 메일 보내기): 주소가 틀렸습니다",
    }[end] in text
    assert len(mailed) == (end in ("approve", "fail")) and len(job_sent) == 1
    assert [title for title, _ in notices(client)].count("맡긴 일을 끝내지 못했어요") == 1


def add_mail_tool(client, handler):
    describe = {"describe": lambda arguments: "김대리에게 메일 보내기"}
    add_tool(client, "mail", handler, RiskLevel.HIGH, **describe)


def test_a_kept_card_can_be_canceled_by_talking(with_jobs):  # noqa: F811
    client, *_ = with_jobs([START, text_reply("시작했어요")], [MAIL, text_reply("끝")])
    mailed = add_mail(client)
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    restart(client)
    cancel = client.app.state.runtime.jobs.cancel
    assert client.portal.call(cancel, {"job_id": job["id"]}).startswith("취소했습니다")
    assert cards(client) == [] and decide(client, job["approval_id"], "approve").status_code == 409
    assert jobs(client)[0]["status"] == "canceled" and mailed == []


# --- 예약 실행 ---


@pytest.fixture
def briefing(assistant):  # noqa: F811
    """정한 시각에 메일을 보내려다 카드를 남긴 스케줄."""

    def start(*replies, **overrides):
        client, sent = assistant(*(replies or (MAIL, BRIEFING)), **overrides)
        mailed = add_mail(client)
        schedule = create_schedule(client, title="브리핑", prompt="정리해서 메일 보내 줘")
        run_due(client, schedule["id"])
        wait_for_schedule(client, schedule["id"], "completed")
        return client, sent, mailed, schedule["id"]

    return start


def test_the_answer_of_a_schedule_does_not_wait_for_its_card(briefing):
    client, sent, mailed, _ = briefing()
    (card,) = cards(client)
    assert lasts(card) == 12 * 3600 and card["conversation_id"] == MAIN_CONVERSATION_ID
    assert said(client) == ["오늘은 맑아요\n\n[실행 기록]\n⏳ mail: 승인을 기다리는 중"]
    told = [m["content"] for m in sent[1]["messages"] if m["role"] == "tool"]
    assert told == [main.CARD_LEFT_NOTE] and mailed == []
    (waiting,) = jobs(client)
    assert (waiting["title"], waiting["status"]) == ("브리핑 · mail", "waiting_approval")

    decide(client, card["id"], "approve")
    wait_for_job(client, "completed")
    wait_until_idle(client)
    done = "승인하신 일을 했습니다: 김대리에게 메일 보내기\n\n[실행 기록]\n✅ mail: 승인 후 실행됨"
    assert said(client)[1:] == [done] and mailed == [{"to": "kim@example.com"}]
    assert notices(client)[-1] == ("승인하신 일을 했어요", "브리핑 · mail: 했습니다")
    assert len(sent) == 2, "승인한 일은 모델 없이 한다"


def test_a_left_card_says_what_it_will_do_and_not_what_an_older_card_said(assistant):  # noqa: F811
    """카드를 남기기 전에 앞서 남긴 카드들을 훑는다. 그 카드의 줄이 섞이면 읽고 승인한 것과 다른 일을 한다."""
    letters = {to: {"to": to, "subject": subject, "body": f"{to} 에게"} for to, subject in (("kim", "일정"), ("park", "견적"))}
    client, _ = assistant(*(reply for one in letters.values() for reply in (letter(**one), BRIEFING)))
    mailed = add_mail(
        client,
        about=lambda a: a["to"],
        plain=lambda a: Plain(("메일이 나감",), tuple(Line(f"{name}!", value, (name,)) for name, value in a.items())),
    )
    run_due(client, create_schedule(client, title="답장", prompt="새 메일에 답장해 줘")["id"], times=2)
    left = {card["arguments"]["to"]: card for card in cards(client)}
    assert left.keys() == letters.keys()
    for to, arguments in letters.items():
        assert {line["label"]: line["text"] for line in left[to]["card"]["lines"]} == {
            f"{name}!": value for name, value in arguments.items()
        }
    decide(client, left["park"]["id"], "approve")
    wait_for_job(client, "completed")
    assert mailed == [letters["park"]]


def test_the_chat_knows_of_a_card_that_is_waiting(briefing):
    """"응, 보내 줘" 라고 해도 같은 메일의 카드를 하나 더 띄우지 않게 한다."""
    client, sent, *_ = briefing(MAIL, BRIEFING, text_reply("네"))
    (job,) = jobs(client)
    for waiting in (True, False):
        wait_for_task(client, chat(client, "응, 보내 줘")["task_id"], "completed")
        assert (f"'브리핑 · mail' (job_id: {job['id']})" in sent[-1]["messages"][0]["content"]) == waiting
        decide(client, job["approval_id"], "reject")
        wait_for_job(client, "canceled")


def test_a_short_word_is_thought_about_while_a_left_card_waits(briefing):
    client, sent, *_ = briefing(MAIL, BRIEFING, text_reply("천만에요"))
    (job,) = jobs(client)
    for mode in (ON, OFF):
        wait_for_task(client, chat(client, "고마워!")["task_id"], "completed")
        told = f"(job_id: {job['id']})" in sent[-1]["messages"][0]["content"]
        assert (modes(sent[-1:]), told) == ([mode], mode == ON)
        decide(client, job["approval_id"], "reject")
        wait_for_job(client, "canceled")


@pytest.mark.parametrize("kind", ["job", "schedule"])
def test_the_chat_knows_of_a_card_as_soon_as_it_can_be_seen(with_jobs, monkeypatch, kind):  # noqa: F811
    """카드는 DB 에 생긴 순간 보인다. 알림까지 보내기 전에 온 말도 그 카드를 안다."""
    ordered = [START, text_reply("시작했어요")] if kind == "job" else [MAIL]
    client, sent, _ = with_jobs([*ordered, text_reply("네")], [MAIL, text_reply("끝")])
    add_mail(client)
    notify, late = main._notify, client.portal.call(asyncio.Event)

    async def slow(rt, **notice):
        if notice["kind"] == "approval_requested":
            await late.wait()
        await notify(rt, **notice)

    monkeypatch.setattr(main, "_notify", slow)
    if kind == "job":
        ask(client)
    else:
        schedule = create_schedule(client, title="브리핑", prompt="메일 보내 줘")
        runtime, now = client.app.state.runtime, datetime.now(UTC)
        call(client, runtime.store.update_schedule, schedule["id"], next_run_at=now)
        call(client, runtime.scheduler.run_once)
    (card,) = wait_for_cards(client, 1)
    wait_for_task(client, chat(client, "응, 보내 줘")["task_id"], "completed")
    assert card["task_id"] in sent[-1]["messages"][0]["content"]
    client.portal.call(late.set)
    decide(client, card["id"], "approve")
    wait_for_job(client, "completed")


def test_waiting_cards_leave_room_for_new_jobs(with_jobs, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.jobs.MAX_UNFINISHED", 1)
    client, *_ = with_jobs([MAIL, BRIEFING, START, text_reply("시작했어요")], [text_reply("끝")])
    add_mail(client)
    run_due(client, create_schedule(client, title="브리핑", prompt="메일 보내 줘")["id"])
    wait_for_cards(client, 1)
    ask(client)
    wait_for_job(client, "completed")


def test_the_next_turn_of_a_schedule_runs_while_a_card_waits(briefing):
    client, sent, mailed, schedule_id = briefing(MAIL, BRIEFING)
    before = client.get(f"{SCHEDULES_URL}/{schedule_id}").json()["last_run_at"]
    run_due(client, schedule_id)
    wait_for_schedule(client, schedule_id, "completed", after=before)
    # 모델은 둘째 실행에서도 메일을 보내려 했다. 같은 카드가 쌓이면 두 번 보내게 된다.
    assert len(sent) >= 3 and len(cards(client)) == 1
    decide(client, cards(client)[0]["id"], "approve")
    wait_for_job(client, "completed")
    assert len(mailed) == 1


@pytest.fixture
def mailing(assistant):  # noqa: F811
    """차례마다 정한 메일을 보내려 하는 스케줄. 답은 그대로 두고 메일만 바꾼다."""

    def start(*turns, then=(), **fields):
        replies = [reply for turn in turns for reply in (*turn, text_reply("새 메일에 답했습니다"))]
        client, sent = assistant(*replies, *then)
        schedule_id = create_schedule(client, title="답장", prompt="새 메일에 답장해 줘", **fields)["id"]
        return client, sent, add_letters(client), schedule_id

    return start


def test_the_next_turn_does_not_ask_again_about_the_same_person(mailing):
    client, sent, mailed, schedule_id = mailing(
        [letter("kim", "일정")], [letter("kim", "견적")], [letter("kim", "견적")]
    )
    run_due(client, schedule_id, times=2)
    (card,) = cards(client)
    missed = f"⚠️ 메일 보내기 · kim · 견적: {NOT_ASKED}"
    assert said(client)[1] == f"새 메일에 답했습니다\n\n[실행 기록]\n{missed}"
    told = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][-1]
    assert told == main.CARD_THERE_NOTE.format("메일 보내기 · kim · 일정")
    decide(client, card["id"], "approve")
    wait_for_job(client, "completed")
    assert ("스케줄 · 답장", f"{missed}\n\n새 메일에 답했습니다") in notices(client)
    run_due(client, schedule_id)
    assert [x["subject"] for x in mailed] == ["일정"]
    assert [card["summary"] for card in cards(client)] == ["메일 보내기 · kim · 견적"]


def test_the_next_turn_asks_about_another_person(mailing):
    client, _, mailed, schedule_id = mailing([letter("kim", "일정")], [letter("park", "견적")])
    run_due(client, schedule_id, times=2)
    assert {card["summary"] for card in cards(client)} == {
        "메일 보내기 · kim · 일정", "메일 보내기 · park · 견적"
    }
    assert [NOT_ASKED in text for text in said(client)] == [False, False]
    for card in cards(client):
        decide(client, card["id"], "approve")
    wait_for_job(client, "completed", 2)
    assert sorted(x["to"] for x in mailed) == ["kim", "park"]


def test_a_schedule_leaves_five_cards_at_most(mailing):
    people = [letter(f"p{n}", "안내") for n in range(6)]
    client, sent, _, schedule_id = mailing(people[:4], people[4:], people[5:])
    run_due(client, schedule_id, times=2)
    assert len(cards(client)) == 5 and "p5" not in str(cards(client))
    # 방금 띄운 카드도 있으므로 "앞서 남긴 카드"라고 하지 않는다.
    full = "⚠️ 메일 보내기 · p5 · 안내: 답을 기다리는 카드가 5장이라 이번에는 묻지 않음"
    assert said(client)[1].endswith(f"⏳ mail: 승인을 기다리는 중\n{full}")
    assert any(body.startswith(full) for body in bodies(client))
    told = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][-1]
    assert told.startswith(main.NO_ROOM_NOTE.partition("{}")[0]) and all(f"메일 보내기 · p{n} · 안내" in told for n in range(5))
    decide(client, cards(client)[0]["id"], "reject")
    wait_for_job(client, "canceled")
    run_due(client, schedule_id)
    assert len(cards(client)) == 5 and "p5" in str(cards(client))


def test_cards_of_other_schedules_do_not_count(mailing, monkeypatch):
    monkeypatch.setattr(main, "MAX_LEFT_CARDS", 1)
    client, _, _, schedule_id = mailing([letter("kim", "일정")], [letter("kim", "일정")])
    run_due(client, schedule_id)
    run_due(client, create_schedule(client, title="보고", prompt="메일 보내 줘")["id"])
    assert len(cards(client)) == 2


@pytest.mark.parametrize("conditional", [False, True])
def test_a_quiet_schedule_tells_what_it_could_not_ask_once(mailing, conditional):
    """답이 지난번과 같으면 알리지 않는 스케줄도, 카드 없이 빠진 일은 앞의 카드에 답할 때까지 한 번 알린다."""
    met = [tool_reply("report_condition", '{"status": "met"}')] if conditional else []
    fields = {"condition": "새 메일이 왔을 때"} if conditional else {}
    # 모델은 같은 메일의 제목도 차례마다 조금씩 다르게 쓴다.
    subjects = ("일정", "견적", "견적 회신", "Re: 견적", "일정", "계약", "계약서")
    turns = [[*met, letter("kim", subject)] for subject in subjects]
    client, *_, schedule_id = mailing(*turns, silent_if_unchanged=True, **fields)
    assert run_due(client, schedule_id, times=4) == [True, True, False, False]
    missed = client.get(f"{SCHEDULES_URL}/{schedule_id}").json()["last_result"]
    assert missed.startswith(f"⚠️ 메일 보내기 · kim · Re: 견적: {NOT_ASKED}")
    # 답하면 새로 묻고, 그 카드 때문에 또 빠지면 다시 한 번 알린다.
    decide(client, cards(client)[0]["id"], "reject")
    wait_for_job(client, "canceled")
    assert run_due(client, schedule_id, times=3) == [False, True, False]


def test_every_person_left_out_is_told_once(mailing, monkeypatch):
    """카드가 꽉 차 묻지 못한 사람이 바뀌면 다시 알린다."""
    monkeypatch.setattr(main, "MAX_LEFT_CARDS", 1)
    turns = [[letter(to, "일정")] for to in ("kim", "park", "park", "lee", "park")]
    client, *_, schedule_id = mailing(*turns, silent_if_unchanged=True)
    assert run_due(client, schedule_id, times=5) == [True, True, False, True, False]


def test_what_a_failed_turn_could_not_ask_is_told_by_the_next(mailing):
    """묻지 못한 차례가 모델 오류로 끝나면 무엇이 빠졌는지 알리지 못했으므로 다음 차례가 알린다."""
    left_out = letter("kim", "견적")
    done = text_reply("새 메일에 답했습니다")
    client, *_, schedule_id = mailing(
        [letter("kim", "일정")],
        then=(left_out, httpx.Response(402), left_out, done, left_out, done),
        silent_if_unchanged=True,
    )
    assert run_due(client, schedule_id, times=4) == [True, True, True, False]
    missed = f"⚠️ 메일 보내기 · kim · 견적: {NOT_ASKED}"
    assert [body for body in bodies(client) if missed in body] == [f"{missed}\n\n새 메일에 답했습니다"]
    # 감사 로그는 대화를 지워도 남으므로 받는 사람을 적지 않는다.
    began = datetime.now(UTC) - timedelta(minutes=1)
    noted = call(client, client.app.state.runtime.store.list_audit_since, began, CARD_NOT_ASKED)
    assert len(noted) == 3 and "kim" not in str(noted)


def test_a_long_answer_does_not_tell_again_what_was_not_asked(mailing, monkeypatch):
    """제목의 길이에 따라 답이 다른 데서 잘리면 지난번과 다른 답으로 보인다."""
    monkeypatch.setattr(main, "SCHEDULE_RESULT_MAX_CHARS", 5)
    turns = [[letter("kim", subject)] for subject in ("일정", "견적", "견적 회신", "Re: 견적")]
    client, *_, schedule_id = mailing(*turns, silent_if_unchanged=True)
    assert run_due(client, schedule_id, times=4) == [True, True, False, False]
    result = client.get(f"{SCHEDULES_URL}/{schedule_id}").json()["last_result"]
    assert result == f"⚠️ 메일 보내기 · kim · Re: 견적: {NOT_ASKED}\n\n새 메일에"


@pytest.mark.parametrize("again", ["kim", "park"])
def test_a_run_goes_on_leaving_cards_after_a_restart(assistant, again):  # noqa: F811
    """끊기기 전에 김대리의 카드를 남겼어도 박과장의 메일은 새로 묻는다. 글을 새로 써도 김대리의 카드는 하나다."""
    client, _ = assistant(
        letter("kim", "일정"), tool_reply("slow"), letter(again, "일정 안내"), BRIEFING
    )
    add_letters(client)
    ran, _ = add_gate(client)
    schedule_id = create_schedule(client, title="답장", prompt="새 메일에 답장해 줘")["id"]
    runtime = client.app.state.runtime
    call(client, runtime.store.update_schedule, schedule_id, next_run_at=datetime.now(UTC))
    call(client, runtime.scheduler.run_once)
    while not ran:
        time.sleep(0.02)
    restart(client)
    wait_for_schedule(client, schedule_id, "completed")
    subjects = {"메일 보내기 · kim · 일정"} | ({"메일 보내기 · park · 일정 안내"} if again == "park" else set())
    assert {card["summary"] for card in cards(client)} == subjects
    assert NOT_ASKED not in said(client)[-1] and "승인을 기다리는 중" in said(client)[-1]


@pytest.mark.parametrize("answered", [False, True])
def test_what_is_not_asked_after_a_restart_is_told(assistant, answered):  # noqa: F811
    """이어서 하는 실행이 같은 사람에게 보내려는 것은 그 메일을 다시 쓴 것인지 다른 메일인지 모른다. 묻지 않되 숨기지 않는다."""
    client, sent = assistant(letter("kim", "일정"), tool_reply("slow"), letter("kim", "견적"), BRIEFING)
    mailed = add_letters(client)
    ran, _ = add_gate(client)
    schedule_id = create_schedule(client, title="답장", prompt="새 메일에 답장해 줘")["id"]
    runtime = client.app.state.runtime
    call(client, runtime.store.update_schedule, schedule_id, next_run_at=datetime.now(UTC))
    call(client, runtime.scheduler.run_once)
    while not ran:
        time.sleep(0.02)
    if answered:
        decide(client, cards(client)[0]["id"], "approve")
        wait_for_job(client, "completed")
    restart(client)
    wait_for_schedule(client, schedule_id, "completed")
    missed = f"⚠️ 메일 보내기 · kim · 견적: {ASKED_BEFORE_RESTART}"
    assert missed in said(client)[-1] and f"{missed}\n\n오늘은 맑아요" in bodies(client)
    told = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][-1]
    assert told == main.ASKED_BEFORE_NOTE.format("메일 보내기 · kim · 일정")
    # 두 번 보내지는 않는다.
    assert len(cards(client)) + len(mailed) == 1


def test_a_run_started_by_hand_does_not_ask_what_is_already_asked(mailing):
    client, _, _, schedule_id = mailing([letter("kim", "일정")], [letter("kim", "견적")])
    run_due(client, schedule_id)
    before = client.get(f"{SCHEDULES_URL}/{schedule_id}").json()["last_run_at"]
    client.post(f"{SCHEDULES_URL}/{schedule_id}/run")
    wait_for_schedule(client, schedule_id, "completed", after=before)
    assert len(cards(client)) == 1 and f"kim · 견적: {NOT_ASKED}" in said(client)[-1]


def test_a_run_by_hand_that_outlasted_its_turn_only_leaves_the_card(assistant):  # noqa: F811
    """다음 차례가 지난 뒤에 이어서 하면 카드를 띄우자마자 닫게 된다."""
    client, _ = assistant(tool_reply("slow"), MAIL, BRIEFING)
    add_mail(client)
    ran, _ = add_gate(client)
    schedule_id = create_schedule(client, title="브리핑", prompt="메일 보내 줘")["id"]
    client.post(f"{SCHEDULES_URL}/{schedule_id}/run")
    while not ran:
        time.sleep(0.02)
    past = datetime.now(UTC) - timedelta(minutes=1)
    call(client, client.app.state.runtime.store.update_schedule, schedule_id, next_run_at=past)
    restart(client)
    wait_for_schedule(client, schedule_id, "completed")
    (card,) = cards(client)
    assert lasts(card) == 12 * 3600 and "승인을 기다리는 중" in said(client)[-1]


def test_one_run_can_leave_two_different_cards(briefing):
    other = tool_reply("mail", '{"to": "park@example.com"}')
    client, sent, mailed, _ = briefing(MAIL, other, MAIL, BRIEFING)
    assert len(cards(client)) == 2 and len(sent) == 4
    for card in cards(client):
        decide(client, card["id"], "approve")
    wait_for_job(client, "completed", 2)
    assert sorted(x["to"] for x in mailed) == ["kim@example.com", "park@example.com"]


@pytest.mark.parametrize("end", ["reject", "expire", "fail", "unknown"])
def test_a_card_that_was_not_carried_out_is_told_unless_the_user_refused(assistant, end):  # noqa: F811
    client, sent = assistant(MAIL, BRIEFING, text_reply("네"))
    ran = []

    async def mail(arguments):
        ran.append(arguments)
        raise ToolError("주소가 틀렸습니다") if end == "fail" else OSError("끊김")

    add_mail_tool(client, mail)
    schedule_id = create_schedule(client, title="브리핑", prompt="메일 보내 줘")["id"]
    run_due(client, schedule_id)
    (card,) = cards(client)
    if end == "expire":
        let_expire(client, card)
    else:
        decide(client, card["id"], "reject" if end == "reject" else "approve")
    wait_for_job(client, "canceled" if end == "reject" else "failed")
    wait_until_idle(client)
    assert client.get(f"{SCHEDULES_URL}/{schedule_id}").json()["last_status"] == "completed"
    assert len(ran) == (end in ("fail", "unknown"))
    after = said(client)[1:]
    if end == "reject":
        assert after == [] and len(notices(client)) == 2
        return
    (text,) = after
    assert {
        "expire": f"김대리에게 메일 보내기\n\n{EXPIRED}",
        "fail": "승인하신 일을 하지 못했습니다: 김대리에게 메일 보내기\n\n주소가 틀렸습니다",
        "unknown": "승인하신 일을 하지 못했습니다: 김대리에게 메일 보내기\n\n승인된 작업(mail)의 결과를 확인하지 못했습니다",
    }[end] in text
    if end == "expire":
        assert notices(client)[-1][0] == "시간이 지나 하지 않았어요"
        chat(client, "그거 해 줘")
        wait_until_idle(client)
        assert '{"to": "kim@example.com"}' in str(sent[-1]["messages"])


@pytest.mark.parametrize("times", [1, 2])
def test_a_left_card_outlives_restarts_and_is_done_once(briefing, times):
    client, sent, mailed, schedule_id = briefing()
    for _ in range(times):
        restart(client)
    assert client.get(f"{SCHEDULES_URL}/{schedule_id}").json()["last_status"] == "completed"
    (card,) = cards(client)
    decide(client, card["id"], "approve")
    decide(client, card["id"], "approve")
    wait_for_job(client, "completed")
    wait_until_idle(client)
    restart(client)
    wait_until_idle(client)
    assert len(mailed) == 1 and len(sent) == 2
    assert [text.startswith("승인하신 일을 했습니다") for text in said(client)] == [False, True]


def test_an_action_cut_off_by_a_restart_is_not_repeated(assistant):  # noqa: F811
    client, _ = assistant(MAIL, BRIEFING)
    ran, _ = add_gate(client, "mail", risk=RiskLevel.HIGH)
    run_due(client, create_schedule(client, title="브리핑", prompt="메일 보내 줘")["id"])
    decide(client, cards(client)[0]["id"], "approve")
    while not ran:
        time.sleep(0.02)
    restart(client)
    wait_for_job(client, "failed")
    wait_until_idle(client)
    assert len(ran) == 1 and "이미 실행됐을 수 있어" in said(client)[-1]


def test_a_run_cut_off_after_leaving_a_card_does_not_leave_another(assistant):  # noqa: F811
    client, sent = assistant(MAIL, tool_reply("slow"), MAIL, BRIEFING)
    mailed = add_mail(client)
    ran, _ = add_gate(client)
    schedule_id = create_schedule(client, title="브리핑", prompt="메일 보내 줘")["id"]
    call(client, client.app.state.runtime.store.update_schedule, schedule_id, next_run_at=datetime.now(UTC))
    call(client, client.app.state.runtime.scheduler.run_once)
    while not ran:
        time.sleep(0.02)
    decide(client, cards(client)[0]["id"], "approve")
    wait_for_job(client, "completed")
    restart(client)
    wait_for_schedule(client, schedule_id, "completed")
    assert len(mailed) == 1 and cards(client) == [] and len(sent) == 4


@pytest.mark.parametrize("restarted", [False, True])
def test_the_rest_is_answered_when_a_run_started_by_hand_misses_its_card(assistant, restarted):  # noqa: F811
    client, sent = assistant(MAIL, BRIEFING, approval_ttl_seconds=300 if restarted else 1)
    mailed = add_mail(client)
    schedule_id = create_schedule(client, title="브리핑", prompt="메일 보내 줘")["id"]
    task_id = client.post(f"{SCHEDULES_URL}/{schedule_id}/run").json()["task_id"]
    if restarted:
        wait_for_task(client, task_id, "waiting_approval")
        let_expire(client, cards(client)[0])
    done = wait_for_schedule(client, schedule_id, "completed")
    assert done["last_result"] == "오늘은 맑아요" and mailed == []
    assert f"⚠️ mail: 승인하지 않아 하지 않음 ({EXPIRED})" in said(client)[-1]
    assert "시간 안에 승인하지 않아" in str(sent[-1]["messages"]) or restarted


def test_a_run_started_by_hand_gives_way_to_the_next_turn(assistant):  # noqa: F811
    client, _ = assistant(MAIL, BRIEFING)
    add_mail(client)
    schedule_id = create_schedule(client, title="브리핑", prompt="메일 보내 줘")["id"]
    soon = datetime.now(UTC) + timedelta(minutes=10)
    call(client, client.app.state.runtime.store.update_schedule, schedule_id, next_run_at=soon)
    task_id = client.post(f"{SCHEDULES_URL}/{schedule_id}/run").json()["task_id"]
    wait_for_task(client, task_id, "waiting_approval")
    (card,) = cards(client)
    assert datetime.fromisoformat(card["expires_at"]) <= soon and lasts(card) > 500


@needs_postgres
def test_a_left_card_is_still_there_when_the_server_really_restarts(database_url):
    settings = {"store": "postgres", "database_url": database_url}
    mailed = []

    async def leave(runtime):
        schedule = await runtime.store.get_schedule(schedule_id)
        await main._leave_card(
            runtime, schedule, "task_run", tool(runtime), {"to": "a"}, RiskLevel.HIGH, "메일 보내기"
        )

    def tool(runtime):
        return runtime.tools.get("mail")

    async def send(arguments):
        mailed.append(arguments)
        return "보냄"

    # 툴은 켤 때 등록돼 있어야 하므로 복구하기 전에 넣는다.
    with build_client(**settings) as client:
        add_mail_tool(client, send)
        schedule_id = create_schedule(client, title="브리핑")["id"]
        client.portal.call(leave, client.app.state.runtime)
    client = build_client(**settings)
    add_mail_tool(client, send)
    with client:
        (card,) = cards(client)
        decide(client, card["id"], "approve")
        wait_for_job(client, "completed")
        assert mailed == [{"to": "a"}]


# --- 카드의 글을 고쳐 다시 하기 ---

BODY = "안녕하세요. " * 200 + "끝."


def test_closing_a_card_gives_back_what_it_said(assistant):  # noqa: F811
    """"제목만 바꿔서 보내 줘" 라고 하면 본문은 사용자가 카드에서 본 글 그대로여야 한다."""
    client, sent = assistant(letter("kim", "일정", BODY), BRIEFING)
    add_letters(client)
    run_due(client, create_schedule(client, title="답장", prompt="답장해 줘")["id"])
    (job,) = jobs(client)
    manager = client.app.state.runtime.jobs
    assert "안녕하세요." in client.portal.call(manager.list, {})
    closed = client.portal.call(manager.cancel, {"job_id": job["id"]})
    assert "나머지는 이 글 그대로" in closed and '"subject": "일정"' in closed and BODY in closed
    assert "안녕하세요." not in client.portal.call(manager.list, {})


@pytest.mark.parametrize("asked_by", ["chat", "schedule", "job"])
@pytest.mark.parametrize("end", ["reject", "expire"])
def test_the_chat_can_change_a_card_that_was_not_approved(with_jobs, asked_by, end):  # noqa: F811
    first = {"chat": [], "schedule": [], "job": [START, text_reply("시작했어요")]}[asked_by]
    mail = [letter("kim", "일정", BODY)]
    in_chat = [*first, *([] if asked_by == "job" else mail), *([BRIEFING] if asked_by == "schedule" else [])]
    short = {"background_approval_ttl_seconds": 1} if (asked_by, end) == ("job", "expire") else {}
    client, sent, _ = with_jobs(
        [*in_chat, text_reply("바꿨어요")], [*mail, text_reply("못 보냈습니다")], **short
    )
    add_letters(client)
    if asked_by == "schedule":
        run_due(client, create_schedule(client, title="답장", prompt="답장해 줘")["id"])
    else:
        chat(client, "김대리에게 메일 보내 줘")
    (card,) = wait_for_cards(client, 1)
    if end == "reject":
        decide(client, card["id"], "reject")
    elif not short:
        let_expire(client, card)
    ended = {"chat": "canceled", "job": "completed", "schedule": "canceled" if end == "reject" else "failed"}
    wait_for_task(client, card["task_id"], ended[asked_by])
    wait_until_idle(client)
    wait_for_task(client, chat(client, "제목만 '재택'으로 바꿔서 다시 보내 줘")["task_id"], "completed")
    told = [message["content"] for message in sent[-1]["messages"] if BODY in str(message["content"])]
    assert len(told) == 1 and '"subject": "일정"' in told[0]


# --- 다시 켠 뒤의 승인 ---


def test_minutes_from_now_are_counted_from_the_request_even_after_a_restart(assistant):  # noqa: F811
    reminder = {
        "title": "약", "prompt": "약 드실 시간이라고 알려 준다", "schedule_type": "once", "after_minutes": 30
    }
    client, _ = assistant(
        tool_reply("create_schedule", json.dumps(reminder)), text_reply("알려 드릴게요")
    )
    accepted = chat(client, "30분 뒤에 약 먹으라고 알려 줘")
    card = wait_for_task(client, accepted["task_id"], "waiting_approval")["approval_id"]
    page = client.get("/api/v1/chat/messages", params={"conversation_id": MAIN_CONVERSATION_ID}).json()
    asked = datetime.fromisoformat(page["items"][0]["created_at"])
    restart(client)
    time.sleep(1.1)
    decide(client, card, "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    (made,) = client.get(SCHEDULES_URL).json()["items"]
    late = datetime.fromisoformat(made["next_run_at"]) - asked - timedelta(minutes=30)
    assert abs(late.total_seconds()) < 1


def test_a_chat_that_looks_like_a_schedule_is_closed_when_its_card_expires(assistant):  # noqa: F811
    client, _ = assistant(MAIL)
    add_mail(client)
    accepted = chat(client, "[스케줄] 정리해서 김대리에게 메일 보내 줘")
    wait_for_task(client, accepted["task_id"], "waiting_approval")
    let_expire(client, cards(client)[0])
    wait_for_task(client, accepted["task_id"], "canceled")
    wait_until_idle(client)
    assert said(client)[-1] == f"김대리에게 메일 보내기\n\n{EXPIRED}"


# --- 카드의 글을 본 다음 답 ---


def add_save(client):
    """외부 글을 읽은 대화에서는 승인을 묻는, 기억 저장 같은 툴."""
    add_tool(client, "save", changes=True, confirm_after_untrusted=True)


@pytest.mark.parametrize("end", ["approve", "reject", "expire"])
def test_the_chat_distrusts_the_card_of_a_run_it_never_saw(assistant, end):  # noqa: F811
    """알리지 않은 실행은 대화가 지워져, 무엇을 읽고 카드를 썼는지 남지 않는다."""
    client, _ = assistant(
        text_reply("새 소식 없음"),
        MAIL,
        text_reply("새 소식 없음"),
        tool_reply("save"),
        text_reply("네"),
    )
    add_mail(client)
    add_save(client)
    schedule = create_schedule(client, title="소식", prompt="메일 정리", silent_if_unchanged=True)
    assert run_due(client, schedule["id"], times=2) == [True, False]
    (card,) = cards(client)
    if end == "expire":
        let_expire(client, card)
    else:
        decide(client, card["id"], end)
    wait_for_job(client, {"approve": "completed", "reject": "canceled", "expire": "failed"}[end])
    wait_until_idle(client)
    wait_for_task(client, chat(client, "그거 저장해 줘")["task_id"], "waiting_approval")


@pytest.mark.parametrize("end", ["approve", "reject", "approved before"])
def test_the_chat_distrusts_a_job_stopped_by_a_restart(with_jobs, end):  # noqa: F811
    client, *_ = with_jobs(
        [START, text_reply("시작했어요"), tool_reply("save"), text_reply("네")], [MAIL, tool_reply("slow")]
    )
    add_mail(client)
    add_save(client)
    ran, _ = add_gate(client)
    ask(client)
    wait_for_job(client, "waiting_approval")
    if end == "approved before":
        decide(client, cards(client)[0]["id"], "approve")
        while not ran:
            time.sleep(0.02)
    restart(client)
    if end != "approved before":
        decide(client, cards(client)[0]["id"], end)
    wait_for_job(client, "failed")
    wait_until_idle(client)
    wait_for_task(client, chat(client, "그거 저장해 줘")["task_id"], "waiting_approval")


def test_a_run_distrusts_the_card_it_is_told_about(mailing):
    """앞 차례의 카드에는 그때 읽은 메일의 글이 있을 수 있다. 그 뒤의 저장과, 그 결과를 본 채팅의 저장도 묻는다."""
    client, _, _, schedule_id = mailing(
        [letter("kim", "일정")],
        [letter("kim", "견적"), tool_reply("save")],
        then=[tool_reply("save"), text_reply("네")],
    )
    add_save(client)
    run_due(client, schedule_id, times=2)
    assert sorted(card["tool_name"] for card in cards(client)) == ["mail", "save"]
    wait_for_task(client, chat(client, "그거 저장해 줘")["task_id"], "waiting_approval")


def test_reading_a_card_makes_the_chat_careful(briefing):
    client, sent, *_ = briefing(
        MAIL, BRIEFING, tool_reply("list_background_jobs"), tool_reply("save"), text_reply("네")
    )
    add_save(client)
    wait_for_task(client, chat(client, "그 메일에 뭐라고 썼어?")["task_id"], "waiting_approval")
    assert '승인 카드에 적은 것: mail {"to": "kim@example.com"}' in sent[-1]["messages"][-1]["content"]
    closing = client.app.state.runtime.tools.get("cancel_background_job")
    # 닫는 일은 답을 마무리할 때에도 할 수 있어야 한다.
    assert closing.returns_untrusted and not _only_looks(closing)


# --- 같은 일인지 ---


def test_what_a_card_is_about(client):
    tools = client.app.state.runtime.tools
    tools.extend([*build_mail_tools(None, None, str), *build_calendar_tools(None, str)])

    def about(name, **arguments):
        return card_about(tools.get(name), arguments)

    mail = {"subject": "일정", "body": "내용"}
    kim = about("gmail_send", to=["김대리 <Kim@example.com>"], **mail)
    assert kim == about("gmail_send", to=["kim@example.com"], subject="견적", body="다른 글")
    assert kim != about("gmail_send", to=["kim@example.com"], cc=["park@example.com"], **mail)
    first = about("calendar_create_event", title="회의", start="2027-01-18T10:00")
    assert first == about("calendar_create_event", title=" 회의 ", start="2027-01-18T10:00", location="본사")
    assert first != about("calendar_create_event", title="회의", start="2027-01-25T10:00")
    press = [{"action": "fill", "ref": 1, "name": "내용", "text": "글"}, {"action": "click", "ref": 2, "name": "등록"}]
    assert about("browser_act", site="shop.example", steps=press) == "shop.example 등록"
    assert about("calendar_delete_event", event_id="e1", title="회의") == "e1"
    # 대화를 지우면 카드의 인자도 비운다.
    assert about("gmail_send") != kim and about("browser_act") == about("calendar_create_event") == "{}"


# --- 늦게 승인한 웹페이지 누르기 ---


async def _leave_alone(sessions):
    """오래 쓰지 않은 페이지처럼 닫는다."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(browser_session, "SESSION_IDLE_SECONDS", 0)
        for key, session in list(sessions._sessions.items()):
            sessions._touch(key, session)
        while sessions._sessions:
            await asyncio.sleep(0.02)


@needs_chromium
async def test_a_late_press_is_not_made_on_a_page_opened_since(browser, shop):  # noqa: F811
    url, seen = shop
    browser_task_id.set("task_1")
    await browser.call("browser_visit", url=url)
    press = browser.arguments(("click", "저장", {}))
    act = browser.tools["browser_act"]
    await act.check(press)
    await _leave_alone(browser.sessions)
    # 기다리는 일이 있어도 다른 부탁이 브라우저를 쓴다. 같은 주소라 번호와 이름까지 같은 버튼이 있다.
    browser_task_id.set("task_2")
    await browser.call("browser_visit", url=url)
    assert browser.arguments(("click", "저장", {})) == press
    browser.sessions.release("task_2")

    browser_task_id.set("task_1")
    card = approved_card.set(act.describe(press))
    with pytest.raises(ToolError, match="화면이 닫혀 아무것도 누르거나 입력하지 않았습니다"):
        await act.handler(press)
    assert "POST /js-post" not in seen
    # 다시 열어 새로 물은 카드로는 누르고, 카드에 왜 또 묻는지 적는다.
    await browser.call("browser_visit", url=url)
    await act.check(press)
    assert act.describe(press) == "shop.example: '저장' 누르기\n(화면이 닫혀 다시 열었습니다)"
    await act.handler(press)
    approved_card.reset(card)
    assert seen.count("POST /js-post") == 1


def shopping(client):
    runtime = client.app.state.runtime
    reader = runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    return runtime.browser_sessions


def save_steps(url):
    step = {"action": "click", "ref": 9, "name": "저장"}
    press = json.dumps({"site": "shop.example", "steps": [step]}, ensure_ascii=False)
    return tool_reply("browser_visit", json.dumps({"url": url})), tool_reply("browser_act", press)


@needs_chromium
def test_a_chat_opens_the_page_again_after_a_late_approval(assistant, shop):  # noqa: F811
    url, seen = shop
    visit, press = save_steps(url)
    client, sent = assistant(visit, press, visit, press, text_reply("저장했습니다"))
    sessions = shopping(client)
    task_id = chat(client, f"{url} 에서 저장 눌러 줘")["task_id"]
    first = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    client.portal.call(_leave_alone, sessions)
    decide(client, first, "approve")
    (card,) = wait_for_cards(client, 1)
    assert card["id"] != first and "화면이 닫혀 다시 열었습니다" in card["summary"]
    assert "POST /js-post" not in seen
    decide(client, card["id"], "approve")
    result = wait_for_task(client, task_id, "completed")["result"]
    assert result.startswith("저장했습니다") and seen.count("POST /js-post") == 1
    assert "화면이 닫혀" in str(sent[2]["messages"])


@needs_chromium
def test_a_chat_says_why_it_asks_again_after_a_restart(assistant, shop):  # noqa: F811
    url, seen = shop
    visit, press = save_steps(url)
    client, _ = assistant(visit, press, visit, press, text_reply("저장했습니다"))
    sessions = shopping(client)
    task_id = chat(client, f"{url} 에서 저장 눌러 줘")["task_id"]
    first = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    restart(client)
    client.portal.call(_leave_alone, sessions)
    decide(client, first, "approve")
    (card,) = wait_for_cards(client, 1)
    assert "화면이 닫혀 다시 열었습니다" in card["summary"] and "POST /js-post" not in seen
    decide(client, card["id"], "approve")
    wait_for_task(client, task_id, "completed")
    assert seen.count("POST /js-post") == 1 and sessions._reopening == set()


def test_a_schedule_goes_back_to_the_site_whose_page_it_asked_to_open(with_jobs, monkeypatch):  # noqa: F811
    """로그인한 사이트의 주소를 여는 카드에는 site 가 없고 url 만 있다."""
    visit = tool_reply("browser_visit", '{"url": "https://shop.example/orders?ref=mail"}')
    client, _, job_sent = with_jobs([visit, BRIEFING], [text_reply("주문을 확인했습니다")])
    opener = client.app.state.runtime.tools.get("browser_visit")
    monkeypatch.setitem(vars(opener), "assess", lambda arguments: RiskLevel.HIGH)
    run_due(client, create_schedule(client, title="아침", prompt="주문 확인해 줘")["id"])
    decide(client, wait_for_cards(client, 1)[0]["id"], "approve")
    wait_for_job(client, "completed")
    assert "https://shop.example/ 를 다시 열어" in job_sent[0]["messages"][-1]["content"]


@needs_chromium
def test_a_schedule_opens_the_page_again_after_a_late_approval(with_jobs, shop):  # noqa: F811
    url, seen = shop
    visit, press = save_steps(url)
    client, _, job_sent = with_jobs(
        [visit, press, BRIEFING], [visit, press, text_reply("저장을 눌렀습니다")]
    )
    sessions = shopping(client)
    prompt = f"{url} 에서 저장 누르고 날씨 알려 줘"
    schedule_id = create_schedule(client, title="아침", prompt=prompt)["id"]
    run_due(client, schedule_id)
    wait_for_schedule(client, schedule_id, "completed")
    assert "오늘은 맑아요" in said(client)[-1] and sessions._sessions == {}
    (first,) = cards(client)
    decide(client, first["id"], "approve")
    (card,) = wait_for_cards(client, 1)
    assert card["task_id"] == first["task_id"] and "다시 열었습니다" in card["summary"]
    order = job_sent[0]["messages"][-1]["content"]
    assert prompt in order and first["summary"] in order and "POST /js-post" not in seen
    decide(client, card["id"], "approve")
    wait_for_job(client, "completed")
    assert seen.count("POST /js-post") == 1 and "저장을 눌렀습니다" in said(client)[-1]

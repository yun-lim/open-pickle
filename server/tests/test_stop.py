"""앱에서 답이나 맡긴 일을 멈춘다. 그때까지의 글과 실제로 한 일은 대화에 남는다."""
from __future__ import annotations

import asyncio
import logging
import time

import pytest

from app import main
from app.answer_check import NOT_RUN
from app.resume import STOP_ASKED
from app.schemas import RiskLevel
from app.store import MAIN_CONVERSATION_ID
from app.tools.registry import ToolError, ToolUnsure, stop_saved, stop_wanted
from app.turns import ADD_TO_ANSWER, says_stop

from .conftest import TOKEN
from .test_agent import sse, text_reply, tool_reply
from .test_answer_notifications import OUTBOX_URL
from .test_background_jobs import (  # noqa: F401
    START,
    _set,
    add_gate,
    add_tool,
    ask,
    assistant,
    at_saving,
    jobs,
    say_then_use,
    wait_for_job,
)
from .test_background_jobs import messages as texts
from .test_conditional_schedules import run_due
from .test_resume import restart
from .test_runtime import decide, receive_until, wait_for_task, wait_until_idle
from .test_scheduler import SCHEDULES_URL, create_schedule
from .test_thinking import THOUGHT, thinking
from .test_turns import HAND_OVER, messages, offered, running, said_to, say, talk, until  # noqa: F401


def cancel(client, task_id):
    return client.post(f"/api/v1/tasks/{task_id}/cancel")


def stop(client, task_id):
    response = cancel(client, task_id)
    assert response.status_code == 200, response.text
    return response.json()


def stop_later(client, task_id):
    """하던 일이 끝난 뒤에 멈추게 한다. 저장이 늦으면 멈추라고 한 것이 적히기 전에 응답이 먼저 온다."""
    assert stop(client, task_id)["status"] == "running"
    until(lambda: client.app.state.runtime.turns.get(task_id).stopping)


def last_said(client):
    return messages(client)[-1]["text"]


def test_a_stopped_answer_keeps_what_was_written(talk):  # noqa: F811
    client, old, _ = talk([say_then_use("서울은 맑습니다. ", "slow"), text_reply("끝")], [text_reply("끝")])
    client.post("/api/v1/devices/register", json={"device_id": "phone"})
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        first, release = running(client)
        task = stop(client, first["task_id"])
        events = receive_until(ws, "chat.completed") + receive_until(ws, "task.updated")
    assert (task["status"], task["result"]) == ("canceled", "서울은 맑습니다.")
    assert task["error"] == "사용자가 답을 멈췄습니다."
    written = {e["data"]["message_id"] for e in events if e["type"] == "chat.delta"}
    done = next(e["data"] for e in events if e["type"] == "chat.completed")
    # 쓰던 말풍선이 그대로 이 글이 된다.
    assert written == {done["message_id"]} and done["text"] == "서울은 맑습니다.\n\n멈췄습니다."
    assert events[-1]["data"]["task"]["status"] == "canceled"
    release()
    wait_until_idle(client)
    # 다시 눌러도 그대로이고, 하던 일을 이어서 하거나 폰에 알리지 않는다.
    assert stop(client, first["task_id"]) == task
    assert [m["text"] for m in messages(client)] == ["내일 서울 날씨 알려줘", done["text"]]
    assert len(old) == 1 and client.get(OUTBOX_URL).json()["items"] == []


def test_the_next_answer_knows_it_was_stopped(talk):  # noqa: F811
    client, old, _ = talk([say_then_use("서울은 맑습니다. ", "slow"), text_reply("네")], [text_reply("네")])
    first, _ = running(client)
    stop(client, first["task_id"])
    second = say(client, "계속해 줘")
    wait_for_task(client, second["task_id"], "completed")
    (asked,) = said_to(old[-1])
    assert "내일 서울 날씨 알려줘 → 사용자가 답을 멈췄습니다. 그때까지 쓴 글: 서울은 맑습니다." in asked
    assert [m["role"] for m in old[-1]["messages"]].count("assistant") == 0


def test_stopping_closes_the_card(talk):  # noqa: F811
    client, _, _ = talk([tool_reply("mail"), text_reply("보냈습니다")], [text_reply("끝")])
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    first = say(client, "메일 보내 줘")
    card = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    assert stop(client, first["task_id"])["status"] == "canceled"
    assert client.get("/api/v1/approvals").json()["items"] == []
    assert decide(client, card, "approve").status_code == 409
    wait_until_idle(client)
    assert sent == [] and last_said(client) == "멈췄습니다."


def test_an_action_approved_just_before_the_stop_is_told_as_not_done(talk):  # noqa: F811
    client, _, _ = talk([tool_reply("mail"), text_reply("보냈습니다")], [text_reply("끝")])
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    first = say(client, "메일 보내 줘")
    card = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    # 결정은 저장됐지만 기다리던 답은 아직 깨지 않았다.
    client.portal.call(client.app.state.runtime.store.decide_approval, card, "approve")
    stop(client, first["task_id"])
    assert (sent, last_said(client)) == ([], "멈췄습니다. 하지 못한 일: mail.")


def counting(client, name, **options):
    ran = []

    async def run(arguments):
        ran.append(arguments)
        return "했음"

    add_tool(client, name, run, **options)
    return ran


@pytest.mark.parametrize(
    "end, told",
    [
        (None, "멈추기 전에 한 일: mail."),
        (ToolUnsure("답이 오지 않음"), "됐는지 확인하지 못한 일: mail."),
        (OSError("끊김"), "됐는지 확인하지 못한 일: mail."),
    ],
)
def test_an_approved_action_ends_before_the_answer_stops(talk, monkeypatch, end, told):  # noqa: F811
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    client, _, _ = talk([tool_reply("mail"), Thinking()], [text_reply("끝")])
    began, gate = [], client.portal.call(asyncio.Event)

    async def send(arguments):
        began.append(arguments)
        await gate.wait()
        if end is not None:
            raise end
        return "보냄"

    add_tool(client, "mail", send, RiskLevel.HIGH)
    first = say(client, "메일 보내 줘")
    card = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    decide(client, card, "approve")
    until(lambda: began)
    # 보내는 중에는 끊지 않는다. 두 번 눌러도 한 번만 멈춘다.
    for _ in range(2):
        stop_later(client, first["task_id"])
    client.portal.call(_release, gate)
    wait_for_task(client, first["task_id"], "canceled")
    wait_until_idle(client)
    assert [m["text"] for m in messages(client)] == ["메일 보내 줘", f"멈췄습니다. {told}"]
    assert len(began) == 1


async def _release(gate):
    gate.set()


@pytest.mark.parametrize(
    "end, told", [(None, "멈추기 전에 한 일: mail."), (ToolError("주소가 틀림"), "하지 못한 일: mail.")]
)
def test_an_action_that_just_ended_is_told_before_it_is_recorded(talk, monkeypatch, end, told):  # noqa: F811
    client, _, _ = talk([tool_reply("mail"), text_reply("끝")], [text_reply("끝")])
    ended = []

    async def send(arguments):
        if end is not None:
            raise end
        return "보냄"

    async def record(*args, **options):
        ended.append(True)
        await asyncio.Event().wait()

    add_tool(client, "mail", send, risk=RiskLevel.HIGH)
    monkeypatch.setattr(main, "_record_tool", record)
    first = say(client, "메일 보내 줘")
    decide(client, wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"], "approve")
    until(lambda: ended)
    stop(client, first["task_id"])
    assert last_said(client) == f"멈췄습니다. {told}"


def test_an_action_cut_in_the_middle_is_not_told_as_done(talk):  # noqa: F811
    client, _, _ = talk([tool_reply("add"), tool_reply("save")], [text_reply("끝")])
    counting(client, "add", changes=True)
    ran, _ = add_gate(client, "save", changes=True)
    first = say(client, "저장해 줘")
    until(lambda: ran)
    stop(client, first["task_id"])
    assert last_said(client) == "멈췄습니다. 멈추기 전에 한 일: add. 됐는지 확인하지 못한 일: save."


def test_a_claim_in_a_stopped_answer_is_marked(talk):  # noqa: F811
    """다 쓴 답만 확인하므로, 멈춘 답에 남은 하지 않은 일은 여기서 표시한다."""
    client, _, _ = talk([say_then_use("알림을 등록했습니다. ", "slow")], [text_reply("끝")])
    first, _ = running(client)
    stop(client, first["task_id"])
    assert f"알림을 등록했습니다. {NOT_RUN}" in last_said(client)


def test_words_joined_to_a_stopped_answer_are_not_answered_later(talk):  # noqa: F811
    client, old, new = talk(
        [tool_reply("slow"), tool_reply("other"), text_reply("네")], [HAND_OVER]
    )
    first, release = running(client)
    other, _ = add_gate(client, "other")
    second = say(client, "아니 부산으로")
    until(lambda: new)
    release()
    until(lambda: other)
    stop(client, first["task_id"])
    wait_for_task(client, second["task_id"], "completed")
    assert last_said(client) == "멈췄습니다."
    third = say(client, "고마워")
    wait_for_task(client, third["task_id"], "completed")
    (asked,) = said_to(old[-1])
    assert asked.count("→ 사용자가 답을 멈췄습니다.") == 2


def test_a_stopped_word_does_not_reach_the_running_answer(talk):  # noqa: F811
    client, old, new = talk([tool_reply("slow"), text_reply("맑습니다")], [HAND_OVER])
    first, release = running(client)
    second = say(client, "아니 부산으로")
    turns = client.app.state.runtime.turns
    until(lambda: (word := turns.get(second["task_id"])) and word.handed_to)
    assert stop(client, second["task_id"])["status"] == "canceled"
    release()
    wait_for_task(client, first["task_id"], "completed")
    assert "부산" not in str(old[-1]["messages"])


def test_an_answer_waiting_since_before_a_restart_can_be_stopped(talk):  # noqa: F811
    client, old, _ = talk([tool_reply("mail"), text_reply("보냈습니다")], [text_reply("끝")])
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    first = say(client, "메일 보내 줘")
    wait_for_task(client, first["task_id"], "waiting_approval")
    restart(client)
    assert stop(client, first["task_id"])["status"] == "canceled"
    wait_until_idle(client)
    assert (sent, len(old), last_said(client)) == ([], 1, "멈췄습니다.")


class Thinking:
    """앞부분을 보낸 뒤 끊을 때까지 끝나지 않는 모델의 답. 끊겼으면 cut 이 참이다."""

    status_code = 200

    def __init__(self, first=""):
        self.first, self.cut = first, False
        self.asked = False

    @property
    async def content(self):
        self.asked = True
        yield thinking(text_reply(self.first)).content.replace(b"data: [DONE]\n\n", b"")
        try:
            await asyncio.Event().wait()
        finally:
            self.cut = True


@pytest.mark.parametrize("how", ["button", "그만", "그만해"])
def test_stopping_cuts_the_request_the_model_is_thinking_on(talk, how):  # noqa: F811
    thinking = Thinking()
    client, old, new = talk([thinking], [text_reply("네")])
    first = say(client, "세 곳을 비교해 줘")
    until(lambda: thinking.asked)
    if how == "button":
        stop(client, first["task_id"])
    else:
        second = say(client, how)
        wait_for_task(client, second["task_id"], "completed")
        # 그 말에는 멈춘 답이 함께 답한다. 모델에 묻지 않는다.
        assert messages(client)[1]["answered_by_task_id"] == first["task_id"]
    until(lambda: thinking.cut)
    assert wait_for_task(client, first["task_id"], "canceled")
    wait_until_idle(client)
    assert last_said(client) == "멈췄습니다." and len(old) == 1 and new == []


@pytest.mark.parametrize("how", ["button", "그만", "그만해"])
def test_a_word_said_right_after_stopping_a_thought_is_answered(talk, caplog, how):  # noqa: F811
    thought = Thinking()
    # 멈추는 일이 끝나기 전에 온 말은 하던 답이 있는 말로 묻는다. 어느 쪽이든 답이 와야 한다.
    client, old, new = talk([thought, text_reply("맑습니다")], [text_reply("맑습니다")])
    with caplog.at_level(logging.DEBUG), client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        first = say(client, "세 곳을 비교해 줘")
        until(lambda: thought.asked)
        if how == "button":
            assert stop(client, first["task_id"])["result"] is None
        else:
            say(client, how)
        # 모델에 한 번에 하나만 묻는다. 앞의 요청이 자리를 놓지 않으면 답이 오지 않는다.
        second = say(client, "내일 날씨 알려 줘")
        assert wait_for_task(client, second["task_id"], "completed")["result"] == "맑습니다"
        events = [receive_until(ws, "chat.completed") for _ in range(2)]
    wait_until_idle(client)
    asked = old + new
    assert thought.cut and [body["thinking"]["type"] for body in asked] == ["enabled"] * 2
    assert "멈췄습니다." in texts(client, MAIN_CONVERSATION_ID)
    kept = [client.get(url).text for url in ("/api/v1/tasks", f"/api/v1/conversations/{MAIN_CONVERSATION_ID}/export")]
    assert THOUGHT[:4] not in f"{events}{kept}{asked[1]}{caplog.text}"


def test_stopping_the_word_stop_still_ends_what_it_stopped(talk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    client, _, _ = talk([tool_reply("mail"), Thinking()], [text_reply("끝")])
    ran, release = add_gate(client, "mail", risk=RiskLevel.HIGH)
    first = say(client, "메일 보내 줘")
    card = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    decide(client, card, "approve")
    until(lambda: ran)
    second = say(client, "그만해")
    until(lambda: len(client.app.state.runtime.answers) == 2)
    stop(client, second["task_id"])
    wait_for_task(client, second["task_id"], "canceled")
    until(lambda: client.app.state.runtime.turns.get(first["task_id"]).stopping)
    release()
    wait_for_task(client, first["task_id"], "canceled")
    assert last_said(client) == "멈췄습니다. 멈추기 전에 한 일: mail."


def test_stop_said_after_the_answer_is_an_ordinary_word(talk):  # noqa: F811
    client, old, _ = talk([text_reply("맑습니다"), text_reply("네, 그만할게요")], [text_reply("끝")])
    first = say(client, "날씨 알려 줘")
    wait_for_task(client, first["task_id"], "completed")
    second = say(client, "그만해")
    assert wait_for_task(client, second["task_id"], "completed")["result"] == "네, 그만할게요"


def sending(client, monkeypatch):
    """승인받은 메일이 나가는 중인 답. (태스크 id, 메일이 다 나가게 하는 함수) 를 돌려준다."""
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    ran, release = add_gate(client, "mail", risk=RiskLevel.HIGH)
    task_id = say(client, "메일 보내 줘")["task_id"]
    decide(client, wait_for_task(client, task_id, "waiting_approval")["approval_id"], "approve")
    until(lambda: ran)
    return task_id, release


SENT = "멈췄습니다. 멈추기 전에 한 일: mail."


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_word_said_while_stopping_is_answered_on_its_own(talk, monkeypatch, when):  # noqa: F811
    client, _, new = talk([tool_reply("mail"), Thinking()], [HAND_OVER, text_reply("부산은 맑습니다")])
    first, release = sending(client, monkeypatch)
    if when == "before":
        # 하던 답에 넘겼지만 그 답이 아직 듣지 않았다.
        second = say(client, "부산 날씨도 알려 줘")
        until(lambda: (word := client.app.state.runtime.turns.get(second["task_id"])) and word.handed_to)
    stop_later(client, first)
    if when == "after":
        second = say(client, "부산 날씨도 알려 줘")
        until(lambda: new)
        assert ADD_TO_ANSWER not in offered(new[0])
        assert "사용자가 멈추라고 해서" in str(new[0]["messages"])
    release()
    assert wait_for_task(client, second["task_id"], "completed")["result"] == "부산은 맑습니다"
    wait_for_task(client, first, "canceled")
    wait_until_idle(client)
    said = messages(client)
    assert sorted(m["text"] for m in said if m["role"] == "assistant") == sorted([SENT, "부산은 맑습니다"])
    assert [m["answered_by_task_id"] for m in said if m["role"] == "user"] == [None, None]


def test_a_word_being_heard_when_the_stop_comes_is_answered_on_its_own(talk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    client, _, new = talk([tool_reply("slow"), Thinking()], [HAND_OVER, text_reply("부산은 맑습니다")])
    first, release = running(client)
    spoken, heard, go = main._spoken, [], client.portal.call(asyncio.Event)

    async def slowly(rt, message_id, *args):
        if len(new) == 1:
            heard.append(message_id)
            await go.wait()
        return await spoken(rt, message_id, *args)

    second = say(client, "부산 날씨도 알려 줘")
    until(lambda: (word := client.app.state.runtime.turns.get(second["task_id"])) and word.handed_to)
    monkeypatch.setattr(main, "_spoken", slowly)
    busy = client.app.state.runtime.busy(first["task_id"])
    client.portal.call(busy.acquire)
    release()
    until(lambda: heard)
    assert stop(client, first["task_id"])["status"] == "running"
    client.portal.call(_release, go)
    until(lambda: first["task_id"] not in client.app.state.runtime.answers)
    client.portal.call(_unlock, busy)
    assert wait_for_task(client, second["task_id"], "completed")["result"] == "부산은 맑습니다"
    assert wait_for_task(client, first["task_id"], "canceled")
    assert "사용자가 답을 멈췄습니다." in str(new[-1]["messages"])


async def _unlock(lock):
    lock.release()


def calling(*names):
    """툴 여럿을 한꺼번에 부르는 모델의 답."""
    calls = [
        {"index": n, "id": f"call_{n}", "function": {"name": name, "arguments": "{}"}}
        for n, name in enumerate(names)
    ]
    return sse(
        {"choices": [{"delta": {"tool_calls": calls}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )


def test_nothing_new_is_started_while_stopping(talk, monkeypatch):  # noqa: F811
    client, _, _ = talk([calling("mail", "add"), Thinking()], [text_reply("끝")])
    added = counting(client, "add", changes=True)
    first, release = sending(client, monkeypatch)
    stop(client, first)
    release()
    wait_for_task(client, first, "canceled")
    assert (added, last_said(client)) == ([], SENT)


@pytest.mark.parametrize("found", [True, False])
def test_the_model_does_not_go_on_while_the_answer_is_being_stopped(talk, monkeypatch, found):  # noqa: F811
    """승인받은 일이 끝난 뒤 멈추는 쪽이 태스크를 늦게 읽어도 모델이 말을 잇지 않는다. 읽지 못해 멈추지 못하면 잇는다."""
    client, old, _ = talk([tool_reply("mail"), text_reply("끝")], [text_reply("끝")])
    first, release = sending(client, monkeypatch)
    stop_later(client, first)
    store, reading, gate = client.app.state.runtime.store, [], client.portal.call(asyncio.Event)
    read = store.get_task

    async def read_late(task_id):
        if not reading:
            reading.append(task_id)
            await gate.wait()
            if not found:
                raise RuntimeError("저장소가 답하지 않는다")
        return await read(task_id)

    monkeypatch.setattr(store, "get_task", read_late)
    release()
    until(lambda: reading)
    time.sleep(0.5)
    assert len(old) == 1
    client.portal.call(_release, gate)
    wait_for_task(client, first, "canceled" if found else "completed")
    assert last_said(client) == (SENT if found else "끝\n\n[실행 기록]\n✅ mail: 승인 후 실행됨")
    assert len(old) == (1 if found else 2)


def saving_slowly(client, monkeypatch, saved):
    """멈추라고 한 것의 저장을 붙든다. 저장하기 시작한 횟수와, 놓아주면 저장하거나 실패하게 하는 것을 돌려준다."""
    store, saving, gate = client.app.state.runtime.store, [], client.portal.call(asyncio.Event)
    add_audit = store.add_audit

    async def slowly(actor, action, *args, **more):
        if action == STOP_ASKED:
            saving.append(action)
            await gate.wait()
            if not saved:
                raise RuntimeError("저장소가 답하지 않는다")
        return await add_audit(actor, action, *args, **more)

    monkeypatch.setattr(store, "add_audit", slowly)
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    return saving, gate


@pytest.mark.parametrize("saved", [True, False])
def test_nothing_new_is_started_while_the_stop_is_being_saved(talk, monkeypatch, saved):  # noqa: F811
    """멈추라고 한 것이 저장되기 전에 하던 일이 끝나도 다음 일은 하지 않는다. 저장하지 못했으면 이어서 한다."""
    client, _, _ = talk([calling("slow", "add"), text_reply("끝")], [text_reply("끝")])
    added = counting(client, "add", changes=True)
    first, release = running(client)
    saving, gate = saving_slowly(client, monkeypatch, saved)
    stop(client, first["task_id"])
    until(lambda: saving)
    release()
    time.sleep(0.5)
    assert added == []
    client.portal.call(_release, gate)
    wait_for_task(client, first["task_id"], "canceled" if saved else "completed")
    assert len(added) == (0 if saved else 1)


def add_press(client):
    """누르기 바로 전까지 갔다가, 놓아주면 진짜 툴처럼 멈추라고 했는지 보고 누르는 툴."""
    began, pressed, ready = [], [], client.portal.call(asyncio.Event)

    async def press(arguments):
        began.append(arguments)
        await ready.wait()
        saved = await stop_saved.get()()
        if stop_wanted.get()():
            raise ToolError("멈추라고 해서 누르지 않았습니다")
        if not saved:
            raise ToolError("저장하지 못해 누르지 않았습니다")
        pressed.append(arguments)
        return "눌렀습니다"

    add_tool(client, "press", press, RiskLevel.HIGH)
    return began, pressed, lambda: client.portal.call(_release, ready)


def approve_press(client, task_id):
    card = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    assert decide(client, card, "approve").status_code == 200
    return card


def execution(client, card):
    return client.get(f"/api/v1/approvals/{card}").json()["execution"]


@pytest.mark.parametrize("saved", [True, False])
def test_an_approved_press_waits_while_the_stop_is_being_saved(talk, monkeypatch, saved):  # noqa: F811
    """승인받은 일이 결제 버튼을 누르기 바로 전일 때 멈추라고 했다. 저장하지 못했어도 누르지 않는다."""
    client, _, _ = talk([tool_reply("press"), text_reply("끝")], [text_reply("끝")])
    began, pressed, press = add_press(client)
    first = say(client, "주문해 줘")
    card = approve_press(client, first["task_id"])
    until(lambda: began)
    saving, gate = saving_slowly(client, monkeypatch, saved)
    stop(client, first["task_id"])
    until(lambda: saving)
    press()
    time.sleep(0.3)
    assert (pressed, execution(client, card)) == ([], "started")
    client.portal.call(_release, gate)
    task = wait_for_task(client, first["task_id"], "canceled" if saved else "failed")
    assert (pressed, execution(client, card)) == ([], "failed")
    if saved:
        assert last_said(client) == "멈췄습니다. 하지 못한 일: press."
    else:
        assert "저장하지 못해 누르지 않았습니다" in task["error"]
        assert last_said(client) == "끝\n\n[실행 기록]\n⚠️ press: 실패 - 저장하지 못해 누르지 않았습니다"


@pytest.mark.parametrize("again", [False, True])
def test_a_stop_that_could_not_be_saved_before_the_press_is_not_forgotten(talk, monkeypatch, again):  # noqa: F811
    """누를 차례가 되기 전에 저장이 이미 실패했다. 그사이 또 멈추라고 해서 그것을 저장하는 중일 수도 있다."""
    client, _, _ = talk([tool_reply("press"), text_reply("끝")], [text_reply("끝")])
    began, pressed, press = add_press(client)
    first = say(client, "주문해 줘")
    approve_press(client, first["task_id"])
    until(lambda: began)
    saving, gate = saving_slowly(client, monkeypatch, saved=False)
    client.portal.call(_release, gate)
    with pytest.raises(RuntimeError):
        cancel(client, first["task_id"])
    if again:
        client.portal.call(gate.clear)
        stop(client, first["task_id"])
        until(lambda: len(saving) == 2)
    press()
    client.portal.call(_release, gate)
    wait_for_task(client, first["task_id"], "failed")
    assert pressed == []


def test_a_press_approved_after_a_failed_stop_is_pressed(talk, monkeypatch):  # noqa: F811
    """멈추지 못한 것을 알고 카드를 다시 승인했으면 누른다."""
    client, _, _ = talk([tool_reply("press"), tool_reply("press"), text_reply("끝")], [text_reply("끝")])
    began, pressed, press = add_press(client)
    first = say(client, "주문해 줘")
    approve_press(client, first["task_id"])
    until(lambda: began)
    _, gate = saving_slowly(client, monkeypatch, saved=False)
    client.portal.call(_release, gate)
    with pytest.raises(RuntimeError):
        cancel(client, first["task_id"])
    press()
    approve_press(client, first["task_id"])
    wait_for_task(client, first["task_id"], "completed")
    assert (len(began), len(pressed)) == (2, 1)


@pytest.mark.parametrize("first", ["stop", "approval"])
def test_a_press_approved_while_the_stop_is_being_saved_is_not_made(talk, monkeypatch, first):  # noqa: F811
    """멈추라고 한 것과 승인한 것을 함께 저장하다가, 어느 쪽을 먼저 눌렀든 멈추라고 한 것은 저장하지 못했다."""
    client, _, _ = talk([tool_reply("press"), text_reply("끝")], [text_reply("끝")])
    _, pressed, press = add_press(client)
    press()
    task_id = say(client, "주문해 줘")["task_id"]
    card = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    saving, gate = saving_slowly(client, monkeypatch, saved=False)
    if first == "stop":
        stop(client, task_id)
        until(lambda: saving)
        assert decide(client, card, "approve").status_code == 200
        client.portal.call(_release, gate)
    else:
        store = client.app.state.runtime.store
        decide_approval = store.decide_approval

        async def stopped_first(*args):
            gate.set()
            with pytest.raises(RuntimeError):
                await main._stop_answer(client.app.state.runtime, task_id)
            return await decide_approval(*args)

        monkeypatch.setattr(store, "decide_approval", stopped_first)
        assert decide(client, card, "approve").status_code == 200
    wait_for_task(client, task_id, "failed")
    assert (pressed, execution(client, card)) == ([], "failed")


@pytest.mark.parametrize("limit", ["save", "action"])
def test_a_press_does_not_wait_long_for_the_stop_to_be_saved(talk, monkeypatch, limit):  # noqa: F811
    """저장이 오래 걸리면 기다리기를 그만둔다. 일의 제한 시간이 먼저 지나 '미확인' 이 되면 안 된다."""
    seconds = 180 if limit == "save" else 3
    client, _, _ = talk([tool_reply("press"), text_reply("끝")], [text_reply("끝")], agent_max_seconds=seconds)
    if limit == "save":
        monkeypatch.setattr(main, "STOP_SAVE_SECONDS", 0.1)
    began, pressed, press = add_press(client)
    first = say(client, "주문해 줘")
    card = approve_press(client, first["task_id"])
    until(lambda: began)
    saving, gate = saving_slowly(client, monkeypatch, saved=False)
    stop(client, first["task_id"])
    until(lambda: saving)
    press()
    until(lambda: execution(client, card) != "started")
    assert (pressed, execution(client, card)) == ([], "failed")
    client.portal.call(_release, gate)
    wait_for_task(client, first["task_id"], "failed")


def test_a_press_that_was_not_made_is_not_unsure_when_that_is_not_recorded_either(talk, monkeypatch):  # noqa: F811
    """멈추라는 것을 저장하지 못한 저장소는 누르지 않았다는 것도 적지 못한다. 그래도 이미 됐을 수 있다고 알리지 않는다."""
    client, _, _ = talk([tool_reply("press"), text_reply("끝")], [text_reply("끝")])
    began, pressed, press = add_press(client)
    first = say(client, "주문해 줘")
    approve_press(client, first["task_id"])
    until(lambda: began)
    _, gate = saving_slowly(client, monkeypatch, saved=False)
    client.portal.call(_release, gate)
    with pytest.raises(RuntimeError):
        cancel(client, first["task_id"])

    async def down(*args):
        raise RuntimeError("저장소가 답하지 않는다")

    monkeypatch.setattr(client.app.state.runtime.store, "finish_execution", down)
    press()
    task = wait_for_task(client, first["task_id"], "failed")
    assert pressed == [] and "저장하지 못해 누르지 않았습니다" in task["error"]
    assert last_said(client) == "끝\n\n[실행 기록]\n⚠️ press: 실패 - 저장하지 못해 누르지 않았습니다"


def test_an_approved_action_that_did_not_begin_before_the_stop_is_not_done(talk, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    client, _, _ = talk([tool_reply("mail"), text_reply("보냈습니다")], [text_reply("끝")])
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    first = say(client, "메일 보내 줘")
    card = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    busy = client.app.state.runtime.busy(first["task_id"])
    client.portal.call(busy.acquire)
    decide(client, card, "approve")
    until(lambda: busy._waiters)
    stop_later(client, first["task_id"])
    client.portal.call(_unlock, busy)
    wait_for_task(client, first["task_id"], "canceled")
    assert (sent, last_said(client)) == ([], "멈췄습니다. 하지 못한 일: mail.")


def failing_once(client, monkeypatch, busy):
    """멈추려고 상태를 읽을 때 저장소가 한 번 답하지 않는다."""
    store, failed = client.app.state.runtime.store, []
    read = store.get_task

    async def get_task(task_id, **options):
        if busy.locked() and not failed:
            failed.append(task_id)
            raise RuntimeError("저장소가 답하지 않는다")
        return await read(task_id, **options)

    monkeypatch.setattr(store, "get_task", get_task)
    return failed


def test_an_answer_that_could_not_be_stopped_goes_on(talk, monkeypatch):  # noqa: F811
    client, _, _ = talk([tool_reply("slow"), tool_reply("add"), text_reply("끝")], [text_reply("끝")])
    added = counting(client, "add", changes=True)
    first, release = running(client)
    failed = failing_once(client, monkeypatch, client.app.state.runtime.busy(first["task_id"]))
    with pytest.raises(RuntimeError):
        cancel(client, first["task_id"])
    release()
    assert wait_for_task(client, first["task_id"], "completed")["result"] == "끝"
    assert len(added) == len(failed) == 1


def test_a_job_that_could_not_be_stopped_goes_on(assistant, monkeypatch):  # noqa: F811
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("slow"), tool_reply("add"), text_reply("끝")]
    )
    added = counting(client, "add", changes=True)
    ran, release = add_gate(client)
    ask(client)
    until(lambda: ran)
    (job,) = jobs(client)
    failed = failing_once(client, monkeypatch, client.app.state.runtime.jobs.get(job["id"]).busy)
    with pytest.raises(RuntimeError):
        cancel(client, job["id"])
    release()
    wait_for_job(client, "completed")
    assert len(added) == len(failed) == 1


def test_an_answer_being_stopped_does_not_go_on_after_a_restart(talk, monkeypatch):  # noqa: F811
    client, old, _ = talk([tool_reply("mail"), tool_reply("add"), text_reply("끝")], [text_reply("끝")])
    added = counting(client, "add", changes=True)
    first, _ = sending(client, monkeypatch)
    stop_later(client, first)
    restart(client)
    task = wait_for_task(client, first, "canceled")
    wait_until_idle(client)
    # 메일은 보내는 도중에 꺼져 갔는지 모른다.
    assert last_said(client) == "멈췄습니다. 됐는지 확인하지 못한 일: mail."
    assert task["error"] == "사용자가 답을 멈췄습니다. 됐는지 확인하지 못한 일: mail."
    assert (added, len(old)) == ([], 1)


def test_a_card_left_by_a_stop_cut_off_by_a_restart_is_closed(talk):  # noqa: F811
    client, old, _ = talk([tool_reply("mail"), text_reply("보냈습니다")], [text_reply("끝")])
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    first = say(client, "메일 보내 줘")
    card = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    client.portal.call(client.app.state.runtime.store.add_audit, "user", STOP_ASKED, first["task_id"], {})
    restart(client)
    wait_for_task(client, first["task_id"], "canceled")
    assert decide(client, card, "approve").status_code == 409
    wait_until_idle(client)
    assert (sent, len(old), last_said(client)) == ([], 1, "멈췄습니다.")


def test_stop_as_a_reply_stops_only_what_it_replies_to(talk):  # noqa: F811
    """다른 글에 답장으로 보낸 "그만" 은 그 글에 하는 말이라 모델이 뜻을 정한다."""
    client, old, new = talk(
        [text_reply("맑습니다"), tool_reply("slow"), text_reply("다 봤습니다")],
        [tool_reply("other"), text_reply("네, 그 이야기는 그만할게요"), text_reply("끝")],
    )
    wait_for_task(client, say(client, "날씨 알려 줘")["task_id"], "completed")
    question, answer = messages(client)
    first, release = running(client, "청소기 비교해 줘")
    other, _ = add_gate(client, "other")
    second = say(client, "숙소도 찾아 줘")
    until(lambda: other)
    for to in (question, answer):
        said = say(client, "그만", reply_to_message_id=to["id"])
        wait_for_task(client, said["task_id"], "completed")
    assert len(new) == 3 and {first["task_id"], second["task_id"]} <= set(client.app.state.runtime.answers)

    asked = next(m for m in messages(client) if m["task_id"] == second["task_id"])
    said = say(client, "그만", reply_to_message_id=asked["id"])
    wait_for_task(client, second["task_id"], "canceled")
    wait_for_task(client, said["task_id"], "completed")
    release()
    assert wait_for_task(client, first["task_id"], "completed")["result"] == "다 봤습니다"
    assert len(new) == 3


@pytest.mark.parametrize(
    "text", ["그만", "그만해", "그만 해 줘", "그만해주세요!", "이제 그만", "됐어, 그만해", "멈춰", "멈춰 줘", "중지", "중단해", "Stop."]
)
def test_words_that_only_mean_stop(text):
    assert says_stop(text)


@pytest.mark.parametrize(
    "text", ["알림 그만 보내 줘", "그만큼", "그만둔 회사가 어디야?", "멈춰 있는 알림 켜 줘", "취소해 줘", "그만해도 돼?", "stopwatch"]
)
def test_words_that_mean_something_else(text):
    assert not says_stop(text)


def test_a_job_is_stopped_and_the_other_goes_on(assistant):  # noqa: F811
    client, _, _ = assistant(
        [START, text_reply("시작했어요")] * 2,
        [tool_reply("mail"), tool_reply("slow"), tool_reply("slow"), text_reply("끝")],
    )
    counting(client, "mail", risk=RiskLevel.HIGH)
    ran, release = add_gate(client)
    ask(client)
    (first,) = wait_for_job(client, "waiting_approval")
    decide(client, first["approval_id"], "approve")
    until(lambda: ran)
    ask(client)
    until(lambda: len(ran) == 2)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        assert stop(client, first["id"])["status"] == "canceled"
        said = receive_until(ws, "chat.completed")[-1]["data"]
    assert (said["task_id"], said["conversation_id"]) == (first["id"], MAIN_CONVERSATION_ID)
    assert said["text"] == "맡기신 일을 멈췄습니다: 청소기 비교\n\n멈추기 전에 한 일: mail."
    assert texts(client, MAIN_CONVERSATION_ID)[-1] == said["text"]
    assert [t["status"] for t in jobs(client)] == ["running", "canceled"]
    release()
    wait_for_job(client, "completed")


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize("asked_by", ["job", "schedule"])
def test_stopping_closes_the_card_of_a_job_or_a_schedule(assistant, asked_by, restarted):  # noqa: F811
    """몇 시간 떠 있을 카드이다. 닫지 않으면 멈춘 뒤에 눌러 메일이 나간다."""
    client, _, _ = assistant(
        [START, text_reply("시작했어요")] if asked_by == "job" else [tool_reply("mail"), text_reply("맑아요")],
        [tool_reply("mail"), text_reply("끝")],
    )
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    if asked_by == "job":
        ask(client)
    else:
        run_due(client, create_schedule(client, title="브리핑", prompt="정리해서 메일 보내 줘")["id"])
    (job,) = wait_for_job(client, "waiting_approval")
    until(lambda: not client.app.state.runtime.answers)
    if restarted:
        restart(client)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        assert stop(client, job["id"])["status"] == "canceled"
        closed = receive_until(ws, "approval.resolved")[-1]["data"]["approval"]
    assert (closed["id"], closed["status"]) == (job["approval_id"], "rejected")
    assert client.get("/api/v1/approvals", params={"status": "pending"}).json()["items"] == []
    assert decide(client, job["approval_id"], "approve").status_code == 409
    if restarted:
        restart(client)
    assert last_said(client) == f"맡기신 일을 멈췄습니다: {job['title']}"
    assert sent == [] and jobs(client)[0]["status"] == "canceled"


def test_a_card_put_up_while_a_job_is_being_stopped_is_closed(assistant, monkeypatch):  # noqa: F811
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("slow"), tool_reply("mail"), text_reply("끝")]
    )
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    ran, release = add_gate(client)
    ask(client)
    until(lambda: ran)
    (job,) = jobs(client)
    store, busy = client.app.state.runtime.store, client.app.state.runtime.jobs.get(job["id"]).busy
    read, request, asked, seen = store.get_task, store.create_approval, asyncio.Event(), []

    async def read_just_before_the_card(task_id):
        task = await read(task_id)
        if busy.locked() and not seen:
            seen.append(task.status)
            await asyncio.wait_for(asked.wait(), 10)
        return task

    async def put_up(**fields):
        approval = await request(**fields)
        asked.set()
        return approval

    monkeypatch.setattr(store, "get_task", read_just_before_the_card)
    monkeypatch.setattr(store, "create_approval", put_up)
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    stop(client, job["id"])
    release()
    wait_for_job(client, "canceled")
    (card,) = client.get("/api/v1/approvals", params={"status": "rejected"}).json()["items"]
    assert (seen, card["task_id"]) == (["running"], job["id"])
    assert decide(client, card["id"], "approve").status_code == 409 and sent == []


def test_a_job_whose_card_was_just_approved_goes_on(assistant):  # noqa: F811
    client, _, _ = assistant([START, text_reply("시작했어요")], [tool_reply("mail"), text_reply("보냈습니다")])
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    runtime = client.app.state.runtime
    # 결정은 저장됐지만 기다리던 일은 아직 깨지 않았다.
    client.portal.call(runtime.store.decide_approval, job["approval_id"], "approve")
    assert cancel(client, job["id"]).status_code == 409
    client.portal.call(runtime.approval_waiters[job["approval_id"]].set_result, None)
    wait_for_job(client, "completed")
    assert len(sent) == 1


def test_a_job_approved_while_the_stop_closes_its_card_goes_on(assistant, monkeypatch):  # noqa: F811
    """승인받은 일을 막 시작하려는 때이다. 멈추기는 물러나므로 일이 스스로 끝나면 '하는 중' 으로 남는다."""
    client, _, _ = assistant([START, text_reply("시작했어요")], [tool_reply("mail"), text_reply("보냈습니다")])
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    ask(client)
    (task,) = wait_for_job(client, "waiting_approval")
    runtime = client.app.state.runtime
    job, withdraw = runtime.jobs.get(task["id"]), runtime.jobs._withdraw

    async def approved_first(held, approval_id):
        await main._apply_approval_decision(runtime, approval_id, "approve", None)
        async with asyncio.timeout(10):
            while not (job.busy._waiters or job.run.done()):
                await asyncio.sleep(0)
        await withdraw(held, approval_id)

    monkeypatch.setattr(runtime.jobs, "_withdraw", approved_first)
    assert cancel(client, task["id"]).status_code == 409
    wait_for_job(client, "completed")
    assert len(sent) == 1


def add_waiting(client, name):
    """멈추라고 할 때까지 답을 기다리는 툴."""
    began = []

    async def wait(arguments):
        began.append(arguments)
        while not stop_wanted.get()():
            await asyncio.sleep(0.01)
        raise ToolUnsure("답이 오지 않음")

    add_tool(client, name, wait, RiskLevel.HIGH)
    return began


def test_an_action_waiting_for_an_answer_hears_the_stop(talk):  # noqa: F811
    client, _, _ = talk([tool_reply("press"), Thinking()], [text_reply("끝")])
    began = add_waiting(client, "press")
    first = say(client, "주문해 줘")
    decide(client, wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"], "approve")
    until(lambda: began)
    assert stop(client, first["task_id"])["status"] == "canceled"
    assert last_said(client) == "멈췄습니다. 됐는지 확인하지 못한 일: press."


def test_an_action_of_a_job_hears_the_stop(assistant):  # noqa: F811
    client, _, _ = assistant([START, text_reply("시작했어요")], [tool_reply("press"), text_reply("끝")])
    began = add_waiting(client, "press")
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    until(lambda: began)
    assert stop(client, job["id"])["status"] == "canceled"
    assert last_said(client).endswith("됐는지 확인하지 못한 일: press.")


def test_a_job_starts_nothing_new_while_stopping(assistant, monkeypatch):  # noqa: F811
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [calling("mail", "add"), text_reply("끝")]
    )
    added = counting(client, "add", changes=True)
    ran, release = add_gate(client, "mail", risk=RiskLevel.HIGH)
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    until(lambda: ran)
    assert stop(client, job["id"])["status"] == "running"
    release()
    wait_for_job(client, "canceled")
    wait_until_idle(client)
    assert (added, last_said(client)) == (
        [], f"맡기신 일을 멈췄습니다: {job['title']}\n\n멈추기 전에 한 일: mail."
    )


def test_a_job_starts_nothing_new_while_the_stop_looks_it_up(assistant, monkeypatch):  # noqa: F811
    """승인이 필요 없는 일이 막 끝난 때이다. 닫을 카드가 없으면 태스크를 읽기 전부터 막는다."""
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [calling("look", "add"), text_reply("끝")]
    )
    looking, gate = [], asyncio.Event()

    async def look(arguments):
        looking.append(arguments)
        await gate.wait()
        return "찾음"

    add_tool(client, "look", look)
    added = counting(client, "add", changes=True)
    ask(client)
    (job,) = wait_for_job(client, "running")
    until(lambda: looking)
    runtime = client.app.state.runtime
    run, read = runtime.jobs.get(job["id"]).run, runtime.store.get_task

    async def read_late(task_id):
        monkeypatch.setattr(runtime.store, "get_task", read)
        gate.set()
        async with asyncio.timeout(10):
            while not (added or run.done()):
                await asyncio.sleep(0)
        return await read(task_id)

    monkeypatch.setattr(runtime.store, "get_task", read_late)
    client.portal.call(main._stop_task, runtime, job["id"])
    wait_until_idle(client)
    assert (added, jobs(client)[0]["status"]) == ([], "canceled")


def test_a_job_that_is_telling_its_end_is_not_stopped(assistant, monkeypatch):  # noqa: F811
    """다시 켠 뒤 승인한 일의 결과를 적는 중에 멈춰도, 끝난 것과 멈춘 것을 함께 남기지 않는다."""
    client, _, _ = assistant([START, text_reply("시작했어요")], [tool_reply("mail"), text_reply("끝")])
    sent = counting(client, "mail", risk=RiskLevel.HIGH)
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    restart(client)
    saving, gate = [], asyncio.Event()

    async def hold():
        saving.append(True)
        await gate.wait()

    at_saving(monkeypatch, client.app.state.runtime.store, "add_message", hold)
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    decide(client, job["approval_id"], "approve")
    until(lambda: saving)
    stop(client, job["id"])
    client.portal.call(_set, gate)
    wait_for_job(client, "failed")
    wait_until_idle(client)
    (said,) = [text for text in texts(client, MAIN_CONVERSATION_ID) if text.startswith("맡기신 일")]
    assert "멈추기 전에 승인받아 실행한 일: mail" in said and len(sent) == 1


def test_a_stopped_job_tells_what_it_still_costs(client):
    runtime = client.app.state.runtime

    async def begin():
        origin = main.JobOrigin(await runtime.store.ensure_conversation(None), "", main.KnownAddresses())
        main.job_origin.set(origin)
        job = await runtime.jobs.begin(
            "'바다' 영상", lambda job: asyncio.Event().wait(), doing="만드는 중", still_costs="영상의 값"
        )
        return job.id, origin.conversation_id

    job_id, conversation_id = client.portal.call(begin)
    stop(client, job_id)
    assert texts(client, conversation_id) == ["맡기신 일을 멈췄습니다: '바다' 영상\n\n영상의 값은 취소해도 듭니다."]


def test_what_is_being_done_is_listed(assistant):  # noqa: F811
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("add"), tool_reply("slow"), text_reply("끝")]
    )
    counting(client, "add")
    ran, release = add_gate(client)
    ask(client)
    until(lambda: ran)
    (job,) = client.get("/api/v1/tasks", params={"unfinished": True}).json()["items"]
    assert (job["kind"], job["title"], job["steps"]) == ("background", "청소기 비교", ["add", "slow"])
    release()
    wait_for_job(client, "completed")
    assert client.get("/api/v1/tasks", params={"unfinished": True}).json()["items"] == []
    assert client.get(f"/api/v1/tasks/{job['id']}").json()["steps"] == []


def test_what_cannot_be_stopped(client):
    assert cancel(client, "task_none").status_code == 404
    done = say(client, "안녕")
    task = wait_for_task(client, done["task_id"], "completed")
    assert stop(client, done["task_id"]) == task


def test_a_scheduled_run_is_not_stopped_here(talk):  # noqa: F811
    client, _, _ = talk([tool_reply("slow"), text_reply("끝")], [text_reply("끝")])
    ran, release = add_gate(client)
    schedule = create_schedule(client)
    run = client.post(f"{SCHEDULES_URL}/{schedule['id']}/run").json()
    until(lambda: ran)
    assert cancel(client, run["task_id"]).status_code == 409
    release()
    wait_for_task(client, run["task_id"], "completed")

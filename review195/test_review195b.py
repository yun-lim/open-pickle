"""#195 의 새 head 검토. 기대하는 동작을 적었으므로 실패하면 틈이 있는 것이다."""
from __future__ import annotations

import asyncio
import os

import pytest

from app import main
from app.schemas import RiskLevel
from app.store import MAIN_CONVERSATION_ID
from app.tools.registry import ToolError

from .test_agent import text_reply, tool_reply
from .test_background_jobs import START, add_gate, add_tool, ask, assistant, jobs, wait_for_job  # noqa: F401
from .test_background_jobs import messages as texts
from .test_conditional_schedules import run_due
from .test_resume import _restart, restart
from .test_runtime import decide, wait_for_task, wait_until_idle
from .test_scheduler import create_schedule
from .test_stop import Thinking, _release, calling, cancel, counting, last_said, stop
from .test_turns import HAND_OVER, messages, running, say, talk, until  # noqa: F401

N = int(os.environ.get("REPEAT", "3"))
many = pytest.mark.parametrize("n", range(N))
SENT = "멈췄습니다. 멈추기 전에 한 일: mail."


def mail_gate(client, end=None):
    began, gate = [], client.portal.call(asyncio.Event)

    async def send(arguments):
        began.append(arguments)
        await gate.wait()
        if end is not None:
            raise end
        return "보냄"

    add_tool(client, "mail", send, RiskLevel.HIGH)
    return began, gate


def sending(client, monkeypatch, text="메일 보내 줘", end=None):
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    began, gate = mail_gate(client, end)
    first = say(client, text)
    decide(client, wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"], "approve")
    until(lambda: began)
    return first["task_id"], gate


async def _restart_while_sending(runtime, gate):
    runtime.settings.shutdown_wait_seconds = 20
    asyncio.get_running_loop().call_later(0.2, gate.set)
    await _restart(runtime)


def answers(client):
    return [m["text"] for m in messages(client) if m["role"] == "assistant"]


@many
@pytest.mark.parametrize("how", ["graceful", "crash"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_restart_while_stopping_with_a_new_word(talk, monkeypatch, how, when, n):  # noqa: F811
    client, old, new = talk(
        # 꺼졌다 켜지면 하던 답이 없어, 넘기던 말의 답도 이 모델이 한다.
        [tool_reply("mail"), text_reply("부산은 맑습니다") if (how, when) == ("crash", "before") else tool_reply("add")],
        [HAND_OVER, text_reply("부산은 맑습니다")],
    )
    added = counting(client, "add", changes=True)
    first, gate = sending(client, monkeypatch, "메일 보내고 일정 넣어 줘")
    turns = client.app.state.runtime.turns
    if when == "before":
        second = say(client, "부산 날씨도 알려 줘")
        until(lambda: (word := turns.get(second["task_id"])) and word.handed_to)
    assert stop(client, first)["status"] == "running"
    if when == "after":
        second = say(client, "부산 날씨도 알려 줘")
        until(lambda: new)
    if how == "graceful":
        client.portal.call(_restart_while_sending, client.app.state.runtime, gate)
    else:
        restart(client)
    wait_for_task(client, first, "canceled")
    wait_until_idle(client)
    task = client.get(f"/api/v1/tasks/{second['task_id']}").json()
    said = [(m["role"], m["text"], m.get("answered_by_task_id")) for m in messages(client)]
    print("SEEN", how, when, task["status"], repr(task["result"]), len(added), said)
    assert added == [] and task["status"] == "completed"
    done = SENT if how == "graceful" else "멈췄습니다. 됐는지 확인하지 못한 일: mail."
    assert sorted(answers(client)) == sorted([done, "부산은 맑습니다"])


@many
@pytest.mark.parametrize("end", [None, ToolError("주소가 틀림")])
def test_nothing_after_the_action(talk, monkeypatch, end, n):  # noqa: F811
    client, _, _ = talk([calling("mail", "add"), tool_reply("add"), Thinking()], [text_reply("끝")])
    added = counting(client, "add", changes=True)
    first, gate = sending(client, monkeypatch, end=end)
    stop(client, first)
    client.portal.call(_release, gate)
    wait_for_task(client, first, "canceled")
    wait_until_idle(client)
    print("SEEN", repr(last_said(client)), len(added))
    assert (added, answers(client)) == ([], [SENT if end is None else "멈췄습니다. 하지 못한 일: mail."])


@many
def test_stopping_after_a_restart(talk, monkeypatch, n):  # noqa: F811
    """켜지기 전에 뜬 카드를 승인해 나가는 중에 멈춘다."""
    client, old, _ = talk([tool_reply("mail"), tool_reply("add"), text_reply("다 했습니다")], [text_reply("끝")])
    added = counting(client, "add", changes=True)
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    began, gate = mail_gate(client)
    first = say(client, "메일 보내고 일정 넣어 줘")["task_id"]
    card = wait_for_task(client, first, "waiting_approval")["approval_id"]
    restart(client)
    decide(client, card, "approve")
    until(lambda: began)
    assert stop(client, first)["status"] == "running"
    client.portal.call(_release, gate)
    wait_for_task(client, first, "canceled")
    wait_until_idle(client)
    print("SEEN", answers(client), len(added), len(old))
    assert (added, answers(client)) == ([], [SENT])


@many
@pytest.mark.parametrize("end", [None, ToolError("주소가 틀림")])
@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize("asked_by", ["job", "schedule"])
def test_stopping_a_card_being_done(assistant, monkeypatch, asked_by, restarted, end, n):  # noqa: F811
    """맡긴 일이나 예약 실행이 남긴 카드를 승인해 나가는 중에 멈춘다."""
    client, _, _ = assistant(
        [START, text_reply("시작했어요")] if asked_by == "job" else [tool_reply("mail"), text_reply("맑아요")],
        [calling("mail", "add"), tool_reply("add"), text_reply("끝")],
    )
    added = counting(client, "add", changes=True)
    began, gate = mail_gate(client, end)
    if asked_by == "job":
        ask(client)
    else:
        run_due(client, create_schedule(client, title="브리핑", prompt="정리해서 메일 보내 줘")["id"])
    (job,) = wait_for_job(client, "waiting_approval")
    until(lambda: not client.app.state.runtime.answers)
    if restarted:
        restart(client)
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    before = len(texts(client, MAIN_CONVERSATION_ID))
    decide(client, job["approval_id"], "approve")
    until(lambda: began)
    assert stop(client, job["id"])["status"] == "running"
    client.portal.call(_release, gate)
    wait_for_job(client, "canceled")
    wait_until_idle(client)
    said = [m["text"] for m in messages(client)][-1:]
    did = "멈추기 전에 한 일: mail." if end is None else "하지 못한 일: mail."
    print("SEEN", asked_by, restarted, end, texts(client, MAIN_CONVERSATION_ID)[before:], len(added))
    assert (added, said) == ([], [f"맡기신 일을 멈췄습니다: {job['title']}\n\n{did}"])
    assert len(jobs(client)) == 1 and len(began) == 1


@many
def test_approving_and_stopping_a_job_at_once(assistant, n):  # noqa: F811
    client, _, _ = assistant([START, text_reply("시작했어요")], [calling("mail", "add"), text_reply("다 했습니다")])
    sent, added = counting(client, "mail", risk=RiskLevel.HIGH), counting(client, "add", changes=True)
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    runtime = client.app.state.runtime

    async def both():
        first = asyncio.create_task(main._apply_approval_decision(runtime, job["approval_id"], "approve", None))
        for _ in range(n % 7):
            await asyncio.sleep(0)
        second = asyncio.create_task(main._stop_task(runtime, job["id"]))
        return await asyncio.gather(first, second, return_exceptions=True)

    found = client.portal.call(both)
    until(lambda: jobs(client)[0]["status"] in ("completed", "canceled", "failed"))
    wait_until_idle(client)
    status = jobs(client)[0]["status"]
    said = last_said(client)
    print("SEEN", status, len(sent), len(added), [type(x).__name__ for x in found], repr(said))
    assert (status, len(sent)) in (("completed", 1), ("canceled", 0), ("canceled", 1))
    if status == "canceled":
        assert said.startswith("맡기신 일을 멈췄습니다")
        assert ("전에 한 일: mail" in said, "mail, add." in said) == (bool(sent), bool(added))


@many
def test_approving_and_stopping_an_answer_at_once(talk, n):  # noqa: F811
    client, _, _ = talk([calling("mail", "add"), text_reply("다 했습니다")], [text_reply("끝")])
    sent, added = counting(client, "mail", risk=RiskLevel.HIGH), counting(client, "add", changes=True)
    first = say(client, "메일 보내 줘")["task_id"]
    card = wait_for_task(client, first, "waiting_approval")["approval_id"]
    runtime = client.app.state.runtime

    async def both():
        one = asyncio.create_task(main._apply_approval_decision(runtime, card, "approve", None))
        for _ in range(n % 7):
            await asyncio.sleep(0)
        two = asyncio.create_task(main._stop_task(runtime, first))
        return await asyncio.gather(one, two, return_exceptions=True)

    found = client.portal.call(both)
    task = wait_for_task(client, first, "canceled")
    wait_until_idle(client)
    said = last_said(client)
    print("SEEN", task["status"], len(sent), len(added), [type(x).__name__ for x in found], repr(said))
    assert len(answers(client)) == 1
    assert ("전에 한 일: mail" in said, "mail, add." in said) == (bool(sent), bool(added))


@pytest.mark.parametrize("what", ["answer", "job"])
def test_the_store_is_lost_while_stopping(talk, assistant, monkeypatch, what):  # noqa: F811
    """멈추라는 요청이 DB 오류로 실패했다. 다시 누르기 전에 답이 어떻게 되는지 본다."""
    if what == "answer":
        client, _, _ = talk([tool_reply("slow"), tool_reply("add"), text_reply("다 했습니다")], [text_reply("끝")])
        added = counting(client, "add", changes=True)
        first, release = running(client)
        task_id = first["task_id"]
    else:
        client, _, _ = assistant(
            [START, text_reply("시작했어요")], [tool_reply("slow"), tool_reply("add"), text_reply("다 했습니다")]
        )
        added = counting(client, "add", changes=True)
        ran, release = add_gate(client)
        ask(client)
        until(lambda: ran)
        task_id = jobs(client)[0]["id"]
    runtime = client.app.state.runtime
    read, lost = runtime.store.get_task, []

    async def get_task(asked):
        if asked == task_id and runtime_busy().locked() and not lost:
            lost.append(asked)
            raise ConnectionError("끊김")
        return await read(asked)

    def runtime_busy():
        job = runtime.jobs.get(task_id)
        return job.busy if job is not None else runtime.busy(task_id)

    monkeypatch.setattr(runtime.store, "get_task", get_task)
    with pytest.raises(Exception):  # noqa: B017
        client.portal.call(main._stop_task, runtime, task_id)
    assert lost
    release()
    client.portal.call(asyncio.sleep, 1)
    task = client.get(f"/api/v1/tasks/{task_id}").json()
    print("SEEN LOST", what, task["status"], len(added), task_id in runtime.answers, runtime.jobs.get(task_id) is not None)
    again = cancel(client, task_id)
    wait_until_idle(client)
    task = client.get(f"/api/v1/tasks/{task_id}").json()
    print("SEEN AGAIN", what, again.status_code, task["status"], len(added), repr(last_said(client)))
    assert task["status"] in ("completed", "canceled")

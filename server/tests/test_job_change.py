"""뒤에서 하는 맡긴 일에 바뀐 조건을 전한다. 찾아 둔 것은 살리고 조건만 더해 이어 간다."""
from __future__ import annotations

import asyncio
import json
import re
import time

import httpx
import pytest

from app import jobs as jobs_module
from app import main
from app.agent import MAX_RECOUNTS
from app.answer_check import NO_ALERT
from app.jobs import CHANGE_JOB, CHANGE_MISSED, JOB_CHANGED, JOB_NOTE, JOBS_RULE
from app.router import build_default_router
from app.schemas import RiskLevel

from .test_agent import KEY, sse, text_reply, tool_reply
from .test_background_jobs import (
    START,
    add_gate,
    add_tool,
    ask,
    jobs,
    last_notice,
    messages,
    offered,
    wait_for_call,
    wait_for_job,
)
from .test_runtime import decide, wait_until_idle

CHANGED = "비용을 가장 중요하게 보고 고른다"
STARTED = text_reply("맡겼어요. 비용과 날씨 중 무엇이 더 중요하세요?")
TOLD = text_reply("비용을 먼저 보도록 이어서 할게요")
RESULT = "비용을 먼저 봤습니다. 가온이 낫습니다"
HEAD = "맡기신 일을 마쳤습니다: 청소기 비교"


def change(text=CHANGED, **more):
    return tool_reply(CHANGE_JOB, json.dumps({"job_id": "JOB_ID", "change": text, **more}))


def mail(time_, tool="mail"):
    return tool_reply(tool, json.dumps({"time": time_}))


@pytest.fixture
def assistant(make_client):
    """대화와 맡긴 일에 답을 차례로 준다. JOB_ID 는 대화의 모델이 본 첫 맡긴 일의 id 로 바꾼다."""

    def start(chat_replies, job_replies, **overrides):
        queues = {False: list(chat_replies), True: list(job_replies)}
        sent = {False: [], True: []}

        def handle(request):
            body = json.loads(request.content)
            in_job = any(JOB_NOTE in str(m["content"]) for m in body["messages"])
            sent[in_job].append(body)
            queue = queues[in_job]
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
            known = re.search(r"job_id: (task_\w+)", str(body["messages"][0]["content"]))
            content = reply.content.replace(b"JOB_ID", known[1].encode() if known else b"JOB_ID")
            return httpx.Response(reply.status_code, content=content)

        client = make_client(force_stub_models=False, DEEPSEEK_API_KEY=KEY, **overrides)
        runtime = client.app.state.runtime
        runtime.router = build_default_router(runtime.settings, httpx.MockTransport(handle))
        client.post("/api/v1/devices/register", json={"device_id": "phone"})
        return client, sent[False], sent[True]

    return start


def told(body):
    """바뀐 조건과 그것을 어떻게 다루라는 말."""
    said = [m for m in body["messages"] if "[바뀐 조건]" in str(m["content"])]
    assert len(said) == sum(m["content"].startswith(JOB_CHANGED) for m in body["messages"] if m["role"] == "system")
    return [m["content"] for m in said]


def listed(client):
    """앱의 맡긴 일 목록에서 마지막 일에 못 한 일이 남았다고 보이는지와, 그 줄."""
    job = client.get("/api/v1/jobs").json()["items"][0]
    return job["undone"], job["line"]


def add_search(client):
    ran = []

    async def search(arguments):
        ran.append(arguments)
        return "가온 90만 원, 나래 120만 원"

    add_tool(client, "search", search)
    return ran


def add_mail(client):
    mailed = []

    async def send(arguments):
        mailed.append(arguments["time"])
        return "보냄"

    add_tool(client, "mail", send, RiskLevel.HIGH, describe=lambda a: f"{a['time']}시로 예약 메일 보내기")
    return mailed


def test_a_new_condition_joins_the_work_already_done(assistant):
    """조사를 맡긴 뒤 무엇이 중요한지 답하면, 취소하고 처음부터 다시 하지 않는다."""
    client, sent, job_sent = assistant(
        [START, STARTED, change(), TOLD], [tool_reply("search"), tool_reply("slow"), text_reply(RESULT)]
    )
    searched, (ran, release) = add_search(client), add_gate(client)
    conversation_id = ask(client)
    wait_for_call(ran)
    (job,) = jobs(client)
    ask(client, "비용이 제일 중요해", conversation_id)
    assert "전했습니다" in sent[-1]["messages"][-1]["content"]
    release()
    wait_for_job(client, "completed")
    wait_until_idle(client)

    assert [t["id"] for t in jobs(client)] == [job["id"]] and len(searched) == 1
    last = job_sent[-1]
    assert len(job_sent) == 3 and "가온 90만 원" in str(last["messages"])
    (said,) = told(last)
    assert said.endswith(CHANGED) and not told(job_sent[1])
    assert messages(client, conversation_id)[-1] == f"{HEAD}\n\n{RESULT}"
    # 맡긴 일이 있을 때만, 대화에만 준다.
    assert [CHANGE_JOB in offered(body) for body in sent] == [False, False, True, True]
    assert CHANGE_JOB not in offered(job_sent[0])
    assert JOBS_RULE.format(f"'청소기 비교' (job_id: {job['id']})") in sent[2]["messages"][0]["content"]


def test_the_list_shows_what_was_asked_and_what_changed(assistant):
    client, sent, _ = assistant(
        [START, STARTED, change(title="가격이 싼 청소기"), TOLD, tool_reply("list_background_jobs"), text_reply("네")],
        [tool_reply("slow"), text_reply(RESULT)],
    )
    ran, release = add_gate(client)
    conversation_id = ask(client)
    wait_for_call(ran)
    ask(client, "비용이 제일 중요해", conversation_id)
    ask(client, "뭐 하고 있어?", conversation_id)
    listed = sent[-1]["messages"][-1]["content"]
    assert f"가격이 싼 청소기 → 하는 중, slow. 지시: 세 곳을 비교해. 바뀐 조건: {CHANGED}" in listed
    release()
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert messages(client, conversation_id)[-1].startswith("맡기신 일을 마쳤습니다: 가격이 싼 청소기")
    assert last_notice(client)["body"].startswith("가격이 싼 청소기: ")


def test_a_waiting_job_starts_with_the_new_condition(assistant):
    client, _, job_sent = assistant(
        [START, STARTED, START, STARTED, tool_reply("pick"), TOLD],
        [tool_reply("slow"), text_reply("끝"), text_reply(RESULT)],
        job_max_running=1,
    )
    ran, release = add_gate(client)
    ask(client)
    wait_for_call(ran)
    ask(client)
    (waiting,) = jobs(client, "queued")

    async def pick(arguments):
        return await client.app.state.runtime.jobs.change({"job_id": waiting["id"], "change": CHANGED})

    add_tool(client, "pick", pick)
    ask(client, "두 번째 것은 비용이 중요해")
    release()
    wait_for_job(client, "completed", 2)
    assert len(told(job_sent[-1])) == 1 and not told(job_sent[1]) and len(job_sent) == 3


def test_a_changed_card_is_closed_and_asked_again(assistant):
    client, sent, job_sent = assistant(
        [START, STARTED, change("6시가 아니라 7시로 한다"), TOLD],
        [tool_reply("search"), mail(6), mail(7), text_reply("7시로 보냈습니다")],
    )
    searched, mailed = add_search(client), add_mail(client)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    ask(client, "6시 말고 7시로 해 줘", conversation_id)
    assert "승인 카드는 닫았습니다" in sent[-1]["messages"][-1]["content"]
    assert decide(client, job["approval_id"], "approve").status_code == 409
    (again,) = wait_for_job(client, "waiting_approval")
    (card,) = client.get("/api/v1/approvals").json()["items"]
    assert mailed == [] and card["id"] == again["approval_id"] != job["approval_id"]
    assert card["summary"].startswith("7시로")
    decide(client, card["id"], "approve")
    wait_for_job(client, "completed")
    # 닫은 옛 카드는 하지 못한 일이 아니다.
    assert listed(client) == (False, "7시로 보냈습니다")
    assert mailed == [7] and len(searched) == 1 and len(told(job_sent[2])) == 1


def test_changing_what_was_already_approved_asks_again(assistant):
    client, sent, job_sent = assistant(
        [START, STARTED, change("6시가 아니라 7시로 한다"), TOLD],
        [mail(6, "book"), mail(7, "fix"), text_reply("7시로 바꿨습니다")],
    )
    ran, release = add_gate(client, "book", risk=RiskLevel.HIGH)
    fixed = []

    async def fix(arguments):
        fixed.append(arguments["time"])
        return "바꿈"

    add_tool(client, "fix", fix, RiskLevel.HIGH)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    wait_for_call(ran)
    ask(client, "6시 말고 7시로 해 줘", conversation_id)
    assert "이미 승인한 일을 하는 중" in sent[-1]["messages"][-1]["content"]
    release()
    (again,) = wait_for_job(client, "waiting_approval")
    assert ran == ["book"] and fixed == [] and len(told(job_sent[1])) == 1
    decide(client, again["approval_id"], "approve")
    wait_for_job(client, "completed")
    assert fixed == [7] and ran == ["book"]


def test_what_was_done_before_a_change_is_told(assistant):
    client, sent, _ = assistant(
        [START, STARTED, change("6시가 아니라 7시로 한다"), TOLD], [mail(6), tool_reply("slow"), text_reply("끝")]
    )
    mailed, (ran, release) = add_mail(client), add_gate(client)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    wait_for_call(ran)
    ask(client, "6시 말고 7시로 해 줘", conversation_id)
    said = sent[-1]["messages"][-1]["content"]
    assert mailed == [6] and "바꾸기 전에 승인받아 실행한 일: 6시로 예약 메일 보내기" in said
    release()
    wait_for_job(client, "completed")


def test_a_change_near_the_limit_still_gets_its_steps(assistant):
    client, _, job_sent = assistant(
        [START, STARTED, change(), TOLD],
        [tool_reply("slow"), tool_reply("search"), text_reply(RESULT)],
        job_max_steps=2,
    )
    searched, (ran, release) = add_search(client), add_gate(client)
    conversation_id = ask(client)
    wait_for_call(ran)
    ask(client, "비용이 제일 중요해", conversation_id)
    release()
    wait_for_job(client, "completed")
    assert messages(client, conversation_id)[-1] == f"{HEAD}\n\n{RESULT}"
    assert len(searched) == 1 and offered(job_sent[1])


def test_a_change_near_the_time_limit_still_gets_its_time(assistant):
    client, _, _ = assistant(
        [START, STARTED, change(), TOLD],
        [tool_reply("slow"), tool_reply("look"), text_reply(RESULT)],
        job_max_seconds=3,
    )
    ran, release = add_gate(client)

    async def look(arguments):
        await asyncio.sleep(1.6)
        return "가온 90만 원"

    add_tool(client, "look", look)
    conversation_id = ask(client)
    wait_for_call(ran)
    began = time.monotonic()
    ask(client, "비용이 제일 중요해", conversation_id)
    time.sleep(max(0.0, 1.8 - (time.monotonic() - began)))
    release()
    wait_for_job(client, "completed")
    assert messages(client, conversation_id)[-1] == f"{HEAD}\n\n{RESULT}"


def test_a_changed_job_waits_for_its_turn_again(assistant):
    """카드를 기다리며 자리를 내놓은 사이에 다른 일이 그 자리에서 돌고 있다."""
    client, _, job_sent = assistant(
        [START, STARTED, START, STARTED, change("6시가 아니라 7시로 한다"), TOLD],
        [mail(6), tool_reply("slow"), text_reply("끝"), mail(7), text_reply("7시로 보냈습니다")],
        job_max_running=1,
    )
    mailed, (ran, release) = add_mail(client), add_gate(client)
    conversation_id = ask(client)
    wait_for_job(client, "waiting_approval")
    ask(client)
    wait_for_call(ran)
    ask(client, "6시 말고 7시로 해 줘", conversation_id)
    time.sleep(0.3)
    assert len(job_sent) == 2
    release()
    (again,) = wait_for_job(client, "waiting_approval")
    decide(client, again["approval_id"], "approve")
    wait_for_job(client, "completed", 2)
    assert mailed == [7]


@pytest.mark.parametrize("at_the_limit", [False, True])
def test_a_change_after_the_answer_was_written_is_still_in_the_result(assistant, monkeypatch, at_the_limit):
    """답을 다 쓴 뒤에 온 조건이면 그 답은 보이지 않고 새로 쓴 답만 간다."""
    client, _, job_sent = assistant(
        [START, STARTED],
        [tool_reply("search"), text_reply("나래가 낫습니다"), text_reply(RESULT)],
        **({"job_max_steps": 2} if at_the_limit else {}),
    )
    add_search(client)
    runtime, listen = client.app.state.runtime, main.Answer.listen

    async def late(self, finishing):
        if finishing and self.task_id in {job.id for job in runtime.jobs.unfinished()} and not self.heard:
            job = runtime.jobs.get(self.task_id)
            self.give(main.Said(job.origin.message_id, CHANGED, main.utcnow()))
        return await listen(self, finishing)

    monkeypatch.setattr(main.Answer, "listen", late)
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert messages(client, conversation_id)[-1] == f"{HEAD}\n\n{RESULT}"
    assert len(job_sent) == 3 and "나래가 낫습니다" in str(job_sent[2]["messages"])


def test_a_job_changed_over_and_over_still_ends(assistant, monkeypatch):
    """답을 다 쓸 때마다 조건이 또 바뀐다. 상한은 정한 횟수까지만 다시 센다."""
    client, _, job_sent = assistant([START, STARTED], [text_reply(RESULT)], job_max_steps=2)
    runtime, listen = client.app.state.runtime, main.Answer.listen

    async def again(self, finishing):
        if finishing and (job := runtime.jobs.get(self.task_id)):
            self.give(main.Said(job.origin.message_id, CHANGED, main.utcnow()))
        return await listen(self, finishing)

    monkeypatch.setattr(main.Answer, "listen", again)
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert len(job_sent) == 1 + MAX_RECOUNTS and len(told(job_sent[-1])) == MAX_RECOUNTS
    assert messages(client, conversation_id)[-1] == f"{HEAD}\n\n{RESULT}"


@pytest.mark.parametrize("ends", [True, False])
def test_a_job_that_is_already_ending_gives_its_result_instead(assistant, monkeypatch, ends):
    client, sent, _ = assistant([START, STARTED, change(), text_reply("네")], [text_reply("나래가 낫습니다")])
    held, gate, finish = [], asyncio.Event(), main._finish_job

    async def slow(*args, **kwargs):
        held.append(1)
        await gate.wait()
        await finish(*args, **kwargs)

    monkeypatch.setattr(main, "_finish_job", slow)
    monkeypatch.setattr(jobs_module, "ENDING_SECONDS", 5.0 if ends else 0.05)

    async def release():
        gate.set()

    background = client.app.state.runtime.jobs
    ended_first = background._ended_first

    async def waiting(job):
        if ends:
            asyncio.get_running_loop().call_later(0.1, gate.set)
        return await ended_first(job)

    monkeypatch.setattr(background, "_ended_first", waiting)
    conversation_id = ask(client)
    wait_for_call(held)
    ask(client, "비용이 제일 중요해", conversation_id)
    said = sent[-1]["messages"][-1]["content"]
    assert ("끝난 결과: " in said and "나래가 낫습니다" in said) == ends
    assert ("다시 말해 달라고" in said) != ends
    client.portal.call(release)
    wait_for_job(client, "completed")


@pytest.mark.parametrize(
    ("ends", "said"),
    [
        ("completed", f"끝난 결과: {HEAD}\n\n나래가 낫습니다"),
        ("failed", "끝난 결과: 1초"),
        ("canceled", "그런 id 가 없습니다"),
    ],
)
def test_a_job_that_ended_just_before_gives_its_result_too(assistant, monkeypatch, ends, said):
    """대화의 모델이 조건을 바꾸기로 고르는 사이에 일이 끝날 수 있다."""
    client, sent, _ = assistant(
        [START, STARTED, tool_reply("late"), text_reply("네")],
        [text_reply("나래가 낫습니다") if ends == "completed" else tool_reply("slow")],
        job_max_seconds=1 if ends == "failed" else 60,
    )
    background, (began, _) = client.app.state.runtime.jobs, add_gate(client)
    gate, finish = asyncio.Event(), main._finish_job

    async def slowly(*args, **kwargs):
        began.append("finish")
        await gate.wait()
        await finish(*args, **kwargs)

    async def late(arguments):
        (job,) = background.unfinished()
        if ends == "canceled":
            await background.cancel({"job_id": job.id})
        gate.set()
        while background.unfinished():
            await asyncio.sleep(0.01)
        return await background.change({"job_id": job.id, "change": CHANGED})

    monkeypatch.setattr(main, "_finish_job", slowly)
    add_tool(client, "late", late)
    conversation_id = ask(client)
    wait_for_call(began)
    ask(client, "비용이 제일 중요해", conversation_id)
    assert said in sent[-1]["messages"][-1]["content"]


def test_a_change_that_could_not_be_done_is_told(assistant):
    client, _, _ = assistant([START, STARTED, change(), TOLD], [tool_reply("slow")], job_max_seconds=1)
    ran, _ = add_gate(client)
    conversation_id = ask(client)
    wait_for_call(ran)
    ask(client, "비용이 제일 중요해", conversation_id)
    wait_for_job(client, "failed")
    wait_until_idle(client)
    assert f"{CHANGE_MISSED}: {CHANGED}" in messages(client, conversation_id)[-1]


def test_a_change_that_came_in_the_last_step_is_told_and_listed(assistant, monkeypatch):
    """상한을 더 셀 수 없는 마지막 단계에 온 조건은 듣지 못한다. 결과와 목록에 그렇게 적는다."""
    client, _, _ = assistant([START, STARTED], [mail(6), text_reply("나래가 낫습니다")], job_max_steps=2)
    mailed, listen, runtime = add_mail(client), main.Answer.listen, client.app.state.runtime
    monkeypatch.setattr("app.agent.MAX_RECOUNTS", 0)

    async def late(self, finishing):
        said = await listen(self, finishing)
        if mailed and not finishing and (job := runtime.jobs.get(self.task_id)):
            self.give(main.Said(job.origin.message_id, CHANGED, main.utcnow()))
        return said

    monkeypatch.setattr(main.Answer, "listen", late)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    wait_for_job(client, "completed")
    wait_until_idle(client)
    missed = f"{CHANGE_MISSED}: {CHANGED}"
    told, head = messages(client, conversation_id)[-1], "맡기신 일이 끝났습니다. 못 한 일이 있습니다: 청소기 비교"
    assert told.startswith(f"{head}\n\n나래가 낫습니다\n\n{missed}\n\n[실행 기록]\n✅ ") and mailed == [6]
    assert listed(client) == (True, missed)


def test_a_job_does_not_ask_about_what_the_user_just_said(assistant):
    """한 단계에서 찾기와 묻기를 함께 불렀는데, 찾는 사이에 사용자가 이미 답했다."""
    calls = [
        {"index": 0, "id": "call_1", "function": {"name": "slow", "arguments": "{}"}},
        {"index": 1, "id": "call_2", "function": {"name": "ask_user", "arguments": '{"question": "비용이 중요한가요?"}'}},
    ]
    both = sse(
        {"choices": [{"delta": {"tool_calls": calls}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )
    client, _, job_sent = assistant([START, STARTED, change(), TOLD], [both, text_reply(RESULT)])
    ran, release = add_gate(client)
    conversation_id = ask(client)
    wait_for_call(ran)
    ask(client, "비용이 제일 중요해", conversation_id)
    release()
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert messages(client, conversation_id)[-1] == f"{HEAD}\n\n{RESULT}"
    assert "묻지 않았습니다" in str(job_sent[1]["messages"]) and "slow" in offered(job_sent[1])


def test_a_job_that_only_waits_cannot_be_changed(assistant):
    client, sent, _ = assistant([tool_reply("draw"), STARTED, change(), text_reply("네")], [text_reply("끝")])
    gate = asyncio.Event()

    async def wait(job):
        await gate.wait()
        await client.app.state.runtime.store.update_task(job.id, status=main.s.TaskStatus.COMPLETED)

    async def draw(arguments):
        job = await client.app.state.runtime.jobs.begin("그림", wait, doing="그리는 중")
        return f"시작 {job.id}"

    add_tool(client, "draw", draw)
    conversation_id = ask(client)
    ask(client, "고양이로 바꿔 줘", conversation_id)
    assert "도중에 바꿀 수 없습니다" in sent[-1]["messages"][-1]["content"]

    async def _set():
        gate.set()

    client.portal.call(_set)
    wait_until_idle(client)


def test_two_jobs_are_both_named_so_that_it_can_ask_which(assistant):
    client, sent, _ = assistant([START, STARTED, START, STARTED, text_reply("어느 일인가요?")], [tool_reply("slow")])
    ran, release = add_gate(client)
    ask(client)
    ask(client)
    ask(client, "7시로 바꿔 줘")
    rule = sent[-1]["messages"][0]["content"]
    assert all(f"(job_id: {job['id']})" in rule for job in jobs(client))
    assert "어느 일인지 묻는다" in rule
    release()
    time.sleep(0.05)


def test_a_change_that_names_a_time_does_not_set_an_alert(assistant):
    """일에 전하기만 하면 때가 되어도 알림이 오지 않는다. 예약하는 툴이 없는 맡긴 일에는 다시 시키지 않는다."""
    timed, lie = "매일 아침 7시에 알려 줘", "ㅇㅇ 매일 아침 7시에 알려 줄게"
    client, sent, job_sent = assistant([START, STARTED, change(timed), text_reply(lie)], [tool_reply("slow"), text_reply(RESULT)])
    ran, release = add_gate(client)
    conversation_id = ask(client)
    wait_for_call(ran)
    ask(client, timed, conversation_id)
    assert messages(client, conversation_id)[-1] == f"{NO_ALERT}\n\n{lie}"
    release()
    wait_for_job(client, "completed")
    wait_until_idle(client)

    assert len(sent) == 5 and len(job_sent) == 2 and told(job_sent[1])
    assert messages(client, conversation_id)[-1] == f"{HEAD}\n\n{RESULT}"
    assert not listed(client)[0]

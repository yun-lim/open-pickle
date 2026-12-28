"""서버가 꺼지며 끊긴 답을 다시 켤 때 한 번만, 이미 한 일을 되풀이하지 않고 이어서 한다."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import timedelta
from functools import partial

import pytest

from app import main
from app.agent import PAGE_PHOTO
from app.answer_check import NOT_RUN
from app.files import FileRecord
from app.jobs import CHANGE_JOB
from app.schemas import RiskLevel
from app.store import MAIN_CONVERSATION_ID
from app.tools.files import made_files
from app.tools.registry import ToolError

from .conftest import TOKEN, build_client, needs_postgres
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_background_jobs import (
    START,
    add_gate,
    add_tool,
    jobs,
    messages,
    offered,
    say_then_use,
    wait_for_job,
)
from .test_background_jobs import assistant as with_jobs  # noqa: F401
from .test_runtime import decide, receive_until, wait_for_task, wait_until_idle
from .test_scheduler import SCHEDULES_URL, create_schedule, wait_for_schedule

OUTBOX_URL = "/api/v1/devices/phone/notifications/outbox"
NOTE = "[이어서 답하기]"


async def _restart(runtime):
    """서버를 정상 종료했다가 다시 켤 때 하는 일."""
    await runtime.finish_answers()
    await runtime.stop_background_tasks()
    await runtime.store.merge_conversations(MAIN_CONVERSATION_ID)
    await main._recover_tasks(runtime)


def restart(client):
    client.portal.call(_restart, client.app.state.runtime)


def cut_off(client, ran, text="해 줘"):
    """붙잡아 두는 툴(ran)을 부를 때까지 답하게 한 뒤 다시 켠다."""
    accepted = chat(client, text)
    wait_until_running(ran)
    restart(client)
    return accepted["task_id"]


def wait_until_running(ran, times=1):
    deadline = time.monotonic() + 5
    while len(ran) < times:
        assert time.monotonic() < deadline, "the tool was not called"
        time.sleep(0.02)


def counting_tool(client, name, reply="했음", **options):
    ran = []

    async def run(arguments):
        ran.append(arguments)
        return reply

    add_tool(client, name, run, **options)
    return ran


def notices(client):
    wait_until_idle(client)
    return [(n["title"], n["body"]) for n in client.get(OUTBOX_URL).json()["items"]]


def note_of(body):
    """모델에 보낸 요청에서 서버가 알린 사실."""
    return next(m["content"] for m in body["messages"] if str(m["content"]).startswith(NOTE))


@pytest.fixture
def assistant(deepseek):  # noqa: F811
    def start(*replies, **overrides):
        client, sent = deepseek(replies, **overrides)
        client.post("/api/v1/devices/register", json={"device_id": "phone"})
        return client, sent

    return start


def test_an_answer_cut_off_by_a_restart_is_finished_in_the_same_task(assistant):
    client, sent = assistant(say_then_use("찾아보겠습니다. ", "slow"), text_reply("3시", "예요"))
    ran, _ = add_gate(client)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        task_id = cut_off(client, ran, "몇 시야?")
        assert wait_for_task(client, task_id, "completed")["result"] == "3시예요"
        wait_until_idle(client)
        ws.send_json({"type": "ping"})
        events = receive_until(ws, "pong")
    statuses = [e["data"]["task"]["status"] for e in events if e["type"] == "task.updated"]
    assert statuses == ["running", "running", "completed"]
    written = [e["data"] for e in events if e["type"] in ("chat.delta", "chat.completed")]
    assert len({d["message_id"] for d in written}) == 1, "쓰다 만 글을 이어서 한 답이 대신한다"
    resumed = next(d for d in written if d.get("delta") == "3시")
    assert resumed["replace"] is True
    assert messages(client, MAIN_CONVERSATION_ID) == ["몇 시야?", "3시예요"]
    assert [m["content"].count("몇 시야?") for m in sent[-1]["messages"][1:]] == [0, 1]
    assert note_of(sent[-1])
    assert notices(client) == [("답변이 왔어요", "3시예요")]
    assert len(sent) == 2


def test_what_was_already_done_is_not_done_again(assistant):
    client, sent = assistant(
        tool_reply("add"), tool_reply("slow"), tool_reply("add"), text_reply("할 일에 추가했습니다")
    )
    added = counting_tool(client, "add", "우유 사기를 추가함", changes=True)
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran, "할 일에 우유 사기 추가해 줘")
    assert wait_for_task(client, task_id, "completed")["result"] == "할 일에 추가했습니다"
    assert len(added) == 1
    assert "add" in offered(sent[0]) and "add" not in offered(sent[2])
    assert "이미 한 일: add." in note_of(sent[2])
    assert "우유 사기를 추가함" in sent[2]["messages"][-1]["content"]
    assert "이미 쓴 툴" in sent[3]["messages"][-1]["content"]


def test_what_failed_before_the_restart_is_not_hidden_by_what_worked(assistant):
    client, sent = assistant(
        tool_reply("add"), tool_reply("add"), tool_reply("slow"), text_reply("둘 중 하나만 추가했습니다")
    )
    tried = []

    async def add(arguments):
        tried.append(arguments)
        if len(tried) == 2:
            raise ToolError("목록이 가득 찼습니다")
        return "우유를 추가함"

    add_tool(client, "add", add, changes=True)
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran, "우유와 빵 추가해 줘")
    result = wait_for_task(client, task_id, "completed")["result"]
    assert "⚠️ add: 일부는 하지 못함" in result and len(tried) == 2
    assert "해 봤지만 하지 못한 일: add." in note_of(sent[3])
    assert "add (하지 못함): 목록이 가득 찼습니다" in sent[3]["messages"][-1]["content"]


def test_what_only_failed_before_the_restart_can_be_tried_again(assistant):
    client, sent = assistant(
        tool_reply("add"), tool_reply("slow"), tool_reply("add"), text_reply("추가했습니다")
    )
    tried = []

    async def add(arguments):
        tried.append(arguments)
        if len(tried) == 1:
            raise ToolError("지금은 안 됩니다")
        return "우유를 추가함"

    add_tool(client, "add", add, changes=True)
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran)
    assert wait_for_task(client, task_id, "completed")["result"] == "추가했습니다"
    assert len(tried) == 2


def test_a_change_cut_off_in_the_middle_is_not_tried_again(assistant):
    client, sent = assistant(
        tool_reply("add"), tool_reply("add"), text_reply("추가됐는지 확인하지 못했습니다")
    )
    ran, _ = add_gate(client, "add", changes=True)
    task_id = cut_off(client, ran)
    result = wait_for_task(client, task_id, "completed")["result"]
    assert result.startswith("추가됐는지 확인하지 못했습니다")
    assert "⚠️ add: 됐는지 확인하지 못함" in result
    assert len(ran) == 1
    assert "됐는지 모르는 일: add." in note_of(sent[1])
    assert "이미 한 일" not in note_of(sent[1])


def test_an_approved_action_is_not_asked_or_done_again(assistant):
    client, sent = assistant(
        tool_reply("mail"), tool_reply("slow"), tool_reply("mail"), text_reply("메일을 보냈습니다")
    )
    mailed = counting_tool(
        client, "mail", risk=RiskLevel.HIGH, describe=lambda arguments: "김대리에게 메일 보내기"
    )
    ran, _ = add_gate(client)
    accepted = chat(client, "메일 보내 줘")
    waiting = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, waiting["approval_id"], "approve")
    wait_until_running(ran)
    restart(client)
    result = wait_for_task(client, accepted["task_id"], "completed")["result"]
    assert result == "메일을 보냈습니다\n\n[실행 기록]\n✅ mail: 승인 후 실행됨"
    assert len(mailed) == 1
    assert client.get("/api/v1/approvals").json()["items"] == []
    assert "김대리에게 메일 보내기" in sent[2]["messages"][-1]["content"]


def test_an_action_done_but_not_yet_recorded_is_not_done_again(assistant, monkeypatch):
    """승인받은 일을 하고 나서 대화에 적기 전에 꺼진 경우."""
    client, sent = assistant(tool_reply("mail"), tool_reply("mail"), text_reply("보냈습니다"))
    mailed = counting_tool(client, "mail", risk=RiskLevel.HIGH)
    held, record = [], main._record_tool

    async def hold(*args, **kwargs):
        held.append(True)
        await asyncio.Event().wait()

    monkeypatch.setattr(main, "_record_tool", hold)
    accepted = chat(client, "메일 보내 줘")
    waiting = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, waiting["approval_id"], "approve")
    wait_until_running(held)
    monkeypatch.setattr(main, "_record_tool", record)
    restart(client)
    result = wait_for_task(client, accepted["task_id"], "completed")["result"]
    assert "✅ mail: 승인 후 실행됨" in result and len(mailed) == 1
    assert "이미 한 일: mail." in note_of(sent[1])


def test_an_approved_action_with_an_unknown_result_is_told_and_not_resumed(assistant):
    client, sent = assistant(tool_reply("mail"), text_reply("보냈습니다"))
    ran, _ = add_gate(client, "mail", risk=RiskLevel.HIGH)
    accepted = chat(client, "메일 보내 줘")
    waiting = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, waiting["approval_id"], "approve")
    wait_until_running(ran)
    restart(client)
    error = wait_for_task(client, accepted["task_id"], "failed")["error"]
    assert "미확인" in error and len(ran) == 1 and len(sent) == 1
    assert ("답하지 못했어요", error) in notices(client)


def test_a_denied_action_is_not_asked_again(assistant):
    client, _ = assistant(
        tool_reply("page"), tool_reply("slow"), tool_reply("page"), text_reply("없이 답합니다")
    )
    opened = counting_tool(client, "page", risk=RiskLevel.MEDIUM, optional=True)
    ran, _ = add_gate(client)
    accepted = chat(client, "알려 줘")
    waiting = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, waiting["approval_id"], "reject")
    wait_until_running(ran)
    restart(client)
    result = wait_for_task(client, accepted["task_id"], "completed")["result"]
    assert "page: 승인하지 않아 하지 않음" in result and opened == []


def test_a_page_read_before_the_restart_still_makes_saving_ask(assistant):
    """끊기기 전에 한 일에는 그때 읽은 외부 글이 섞여 있을 수 있다."""
    client, _ = assistant(
        tool_reply("page"), tool_reply("slow"), tool_reply("save"), text_reply("저장했습니다")
    )
    add_tool(client, "page", returns_untrusted=True)
    saved = counting_tool(client, "save", changes=True, confirm_after_untrusted=True)
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran)
    wait_for_task(client, task_id, "waiting_approval")
    assert saved == []


def test_an_answer_is_resumed_only_once(assistant):
    client, sent = assistant(
        tool_reply("add"), tool_reply("slow"), tool_reply("slow"), text_reply("끝")
    )
    counting_tool(client, "add", changes=True)
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran)
    wait_until_running(ran, 2)
    restart(client)
    task = wait_for_task(client, task_id, "failed")
    assert task["error"] == f"{main.INTERRUPTED_TWICE} 끊기기 전에 한 일: add."
    assert len(sent) == 3
    restart(client)
    assert notices(client) == [("답하지 못했어요", task["error"])]


def test_an_old_question_is_not_answered_late(assistant, monkeypatch):
    client, sent = assistant(tool_reply("add"), text_reply("끝"))
    ran, _ = add_gate(client, "add", changes=True)
    monkeypatch.setattr(main, "RESUME_WITHIN", timedelta(0))
    task_id = cut_off(client, ran)
    error = wait_for_task(client, task_id, "failed")["error"]
    assert error == f"{main.INTERRUPTED_LONG_AGO} 됐는지 확인하지 못한 일: add."
    assert notices(client) == [("답하지 못했어요", error)] and len(sent) == 1


@pytest.mark.parametrize("status", ["queued", "running"])
def test_only_an_answer_whose_steps_were_recorded_is_resumed(assistant, status):
    """옛 서버는 툴을 부르기 직전에 적지 않았다. 답하던 중이었으면 무엇을 했는지 다 알 수 없다."""
    client, sent = assistant(text_reply("네"))
    store = client.app.state.runtime.store

    async def cut_off_by_old_server():
        await store.ensure_conversation(MAIN_CONVERSATION_ID)
        task = await store.create_task(kind="chat", conversation_id=MAIN_CONVERSATION_ID, title="?")
        await store.add_message(MAIN_CONVERSATION_ID, "user", "안녕", task_id=task.id)
        if status == "running":
            await store.update_task(task.id, status="running")
        return task.id

    task_id = client.portal.call(cut_off_by_old_server)
    restart(client)
    if status == "queued":
        assert wait_for_task(client, task_id, "completed")["result"] == "네"
    else:
        assert wait_for_task(client, task_id, "failed")["error"] == main.INTERRUPTED
        assert notices(client) == [("답하지 못했어요", main.INTERRUPTED)] and sent == []


@pytest.mark.parametrize("cut", ["run.started", "running"])
def test_an_answer_cut_off_as_it_starts_is_finished(assistant, monkeypatch, cut):
    """시작을 적는 두 기록 사이에서 꺼져도 옛 서버가 하던 답으로 보지 않는다."""
    client, sent = assistant(text_reply("네"))
    store = client.app.state.runtime.store
    held, release = (
        hold(monkeypatch, store, "add_audit", lambda *args: cut in args)
        if cut == "run.started"
        else hold(monkeypatch, store, "update_task", lambda _, **kw: kw.get("status") == cut)
    )
    task_id = chat(client, "안녕")["task_id"]
    wait_until_running(held)
    release()
    restart(client)
    assert wait_for_task(client, task_id, "completed")["result"] == "네"
    assert notices(client) == [("답변이 왔어요", "네")] and len(sent) == 1


def test_a_saved_answer_is_not_written_again(assistant, monkeypatch):
    client, sent = assistant(text_reply("3시예요"))
    store = client.app.state.runtime.store
    held, update = [], store.update_task

    async def hold(task_id, **fields):
        if fields.get("status") == "completed":
            held.append(True)
            await asyncio.Event().wait()
        return await update(task_id, **fields)

    monkeypatch.setattr(store, "update_task", hold)
    accepted = chat(client, "몇 시야?")
    wait_until_running(held)
    monkeypatch.setattr(store, "update_task", update)
    restart(client)
    assert wait_for_task(client, accepted["task_id"], "completed")["result"] == "3시예요"
    assert messages(client, MAIN_CONVERSATION_ID) == ["몇 시야?", "3시예요"]
    assert notices(client) == [("답변이 왔어요", "3시예요")] and len(sent) == 1


def test_a_file_made_before_the_restart_comes_with_the_answer(assistant):
    file = {"name": "표.txt", "format": "txt", "content": "# 표\n내용"}
    client, sent = assistant(
        tool_reply("create_file", json.dumps(file)), tool_reply("slow"), text_reply("만들었습니다")
    )
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran, "표로 정리해서 파일로 줘")
    wait_for_task(client, task_id, "completed")
    page = client.get(f"/api/v1/conversations/{MAIN_CONVERSATION_ID}/messages").json()
    assert [f["name"] for f in page["items"][-1]["attachments"]] == ["표.txt"]
    assert "create_file" not in offered(sent[2])


def test_a_page_photo_taken_before_the_restart_is_no_ground_for_other_claims(assistant):
    lie = "예약을 완료했습니다."
    client, sent = assistant(tool_reply(PAGE_PHOTO), tool_reply("slow"), *[text_reply(lie)] * 6)
    store = client.app.state.runtime.store

    async def take(arguments):
        photo = FileRecord(id="file_photo", name="화면.jpg", mime="image/jpeg", kind="image", size=1, data=b"x")
        await store.add_file(photo)
        made_files.get().append(photo.info)
        return f"붙였습니다: {photo.id}"

    add_tool(client, PAGE_PHOTO, take, changes=True)
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran, "예약하고 화면을 보여 줘")
    assert NOT_RUN in wait_for_task(client, task_id, "completed")["result"]
    page = client.get(f"/api/v1/conversations/{MAIN_CONVERSATION_ID}/messages").json()
    assert [f["name"] for f in page["items"][-1]["attachments"]] == ["화면.jpg"]
    assert PAGE_PHOTO not in offered(sent[2])


def test_a_download_before_the_restart_may_be_said_to_be_attached(assistant):
    said = "영수증을 받아 붙였습니다."
    client, sent = assistant(tool_reply("browser_visit"), tool_reply("slow"), text_reply(said))
    store = client.app.state.runtime.store

    async def visit(arguments):
        receipt = FileRecord(id="file_receipt", name="영수증.pdf", mime="application/pdf", kind="pdf", size=1, data=b"x")
        await store.add_file(receipt)
        made_files.get().append(receipt.info)
        return "받아서 붙였습니다"

    add_tool(client, "browser_visit", visit, returns_screen=True)
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran, "영수증 받아 줘")
    assert wait_for_task(client, task_id, "completed")["result"] == said and len(sent) == 3
    page = client.get(f"/api/v1/conversations/{MAIN_CONVERSATION_ID}/messages").json()
    assert [f["name"] for f in page["items"][-1]["attachments"]] == ["영수증.pdf"]


def test_a_file_that_is_gone_is_made_again(assistant, monkeypatch):
    make = tool_reply("create_file", json.dumps({"name": "표.txt", "format": "txt", "content": "표"}))
    client, _ = assistant(make, tool_reply("slow"), make, text_reply("만들었습니다"))
    ran, _ = add_gate(client)
    store = client.app.state.runtime.store

    async def gone(file_id):
        return None

    with monkeypatch.context() as patch:
        patch.setattr(store, "get_file", gone)
        task_id = cut_off(client, ran, "표로 정리해서 파일로 줘")
        wait_for_task(client, task_id, "completed")
    page = client.get(f"/api/v1/conversations/{MAIN_CONVERSATION_ID}/messages").json()
    assert [f["name"] for f in page["items"][-1]["attachments"]] == ["표.txt"]


def test_the_answer_says_that_the_job_it_started_has_stopped(with_jobs):  # noqa: F811
    client, sent, _ = with_jobs([START, tool_reply("slow"), text_reply("끝")], [tool_reply("work")])
    add_gate(client, "work")
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran, "청소기 비교해 줘")
    wait_for_task(client, task_id, "completed")
    assert "뒤에서 하던 일은 서버와 함께 멈췄고" in note_of(sent[-1])
    assert "start_background_job" not in offered(sent[-1])


def test_one_broken_answer_does_not_keep_the_server_from_starting(assistant, monkeypatch):
    client, _ = assistant(tool_reply("slow"), text_reply("끝"))
    ran, _ = add_gate(client)

    async def broken(*args, **kwargs):
        raise ValueError("깨진 기록")

    monkeypatch.setattr(main, "earlier_work", broken)
    task_id = cut_off(client, ran)
    assert wait_for_task(client, task_id, "failed")["error"] == main.INTERRUPTED


@pytest.mark.parametrize("broken", ["was_kept", "earlier_work"])
def test_one_broken_approval_does_not_keep_the_server_from_starting(assistant, monkeypatch, broken):
    """실행하다 꺼진 승인을 읽지 못하면, 그 일만 됐는지 확인하지 못했다고 알린다."""
    client, _ = assistant(tool_reply("mail"), text_reply("끝"))
    counting_tool(client, "mail", risk=RiskLevel.HIGH)
    task_id = chat(client, "메일 보내 줘")["task_id"]
    approval_id = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    store = client.app.state.runtime.store

    async def cut():
        await store.decide_approval(approval_id, "approve")
        await store.start_execution(approval_id)

    async def fail(*args, **kwargs):
        raise ValueError("깨진 기록")

    client.portal.call(cut)
    monkeypatch.setattr(main, broken, fail)
    restart(client)
    assert "직접 확인해 주세요" in wait_for_task(client, task_id, "failed")["error"]
    assert client.get(f"/api/v1/approvals/{approval_id}").json()["execution"] == "unknown"


def test_an_answer_that_changed_a_job_lost_in_a_restart_says_so(with_jobs):  # noqa: F811
    """조건을 전하고 답을 쓰다가 꺼졌다. 그 일은 서버와 함께 멈췄으니, 이어서 하고 있다고 답하지 않게 한다."""

    async def change(arguments):
        jobs_now = client.app.state.runtime.jobs
        (job,) = jobs_now.unfinished()
        return await jobs_now.change({"job_id": job.id, "change": "비용이 중요하다"})

    client, sent, _ = with_jobs(
        [START, text_reply("시작했어요"), tool_reply(CHANGE_JOB), tool_reply("slow"), text_reply("끝")],
        [tool_reply("work"), text_reply("끝")],
    )
    add_gate(client, "work")
    add_tool(client, CHANGE_JOB, change, changes=True)
    ran, _ = add_gate(client)
    wait_for_task(client, chat(client, "청소기 비교해 줘")["task_id"], "completed")
    task_id = cut_off(client, ran, "비용이 제일 중요해")
    wait_for_task(client, task_id, "completed")
    assert "서버와 함께 멈췄고" in note_of(sent[-1])


def test_one_broken_job_does_not_keep_the_server_from_starting(with_jobs, monkeypatch):  # noqa: F811
    client, sent, _ = with_jobs([START, tool_reply("slow"), text_reply("끝")], [tool_reply("work")])
    add_gate(client, "work")
    ran, _ = add_gate(client)

    async def fail(*args, **kwargs):
        raise ValueError("깨진 기록")

    monkeypatch.setattr(main, "_stop_job", fail)
    task_id = cut_off(client, ran, "청소기 비교해 줘")
    assert wait_for_task(client, task_id, "completed")["result"].startswith("끝")
    [job] = jobs(client)
    assert job["status"] == "failed" and job["error"] == main.INTERRUPTED


def broken(monkeypatch, *names, times=None):
    """서버를 켤 때 부르는 일이 실패하게 한다. times 면 그 횟수만."""
    for name in names:
        works, failed = getattr(main, name), []

        async def fail(*args, _works=works, _failed=failed, **kwargs):
            if times is not None and len(_failed) >= times:
                return await _works(*args, **kwargs)
            _failed.append(1)
            raise ValueError("깨진 기록")

        monkeypatch.setattr(main, name, fail)


def test_an_answer_that_could_not_be_resumed_is_told(assistant, monkeypatch):
    client, _ = assistant(tool_reply("slow"), text_reply("끝"))
    ran, _ = add_gate(client)
    broken(monkeypatch, "earlier_work")
    task_id = cut_off(client, ran)
    wait_for_task(client, task_id, "failed")
    assert notices(client) == [("답하지 못했어요", main.INTERRUPTED)]


@pytest.mark.parametrize("card", [False, True])
def test_a_job_that_could_not_be_stopped_cleanly_is_told(with_jobs, monkeypatch, card):  # noqa: F811
    """카드가 떠 있었으면 닫는다. 눌러도 아무 일이 없는 카드를 남기지 않는다."""
    client, *_ = with_jobs([START, text_reply("시작했어요")], [tool_reply("work"), text_reply("끝")])
    ran, _ = add_gate(client, "work", **({"risk": RiskLevel.HIGH} if card else {}))
    chat(client, "청소기 비교해 줘")
    if card:
        (job,) = wait_for_job(client, "waiting_approval")
    else:
        wait_until_running(ran)
    broken(monkeypatch, "_stop_job")
    monkeypatch.setattr(main, "_keep_card", None)
    restart(client)
    (job,) = jobs(client)
    assert (job["status"], job["error"]) == ("failed", main.INTERRUPTED)
    assert client.get("/api/v1/approvals").json()["items"] == []
    if card:
        assert decide(client, job["approval_id"], "approve").status_code == 409 and ran == []
    said = f"맡기신 일을 끝내지 못했습니다: 청소기 비교\n\n{main.INTERRUPTED}"
    assert messages(client, MAIN_CONVERSATION_ID)[-1] == said
    assert [title for title, _ in notices(client)].count("맡긴 일을 끝내지 못했어요") == 1


@pytest.mark.parametrize("telling", ["_finish_job", "_notify_answer"])
def test_the_server_starts_even_if_it_cannot_tell(with_jobs, monkeypatch, telling):  # noqa: F811
    client, *_ = with_jobs([START, tool_reply("slow"), text_reply("끝")], [tool_reply("work")])
    add_gate(client, "work")
    ran, _ = add_gate(client)
    broken(monkeypatch, "_stop_job", "earlier_work", telling)
    task_id = cut_off(client, ran, "청소기 비교해 줘")
    assert wait_for_task(client, task_id, "failed")["error"] == main.INTERRUPTED
    assert [job["status"] for job in jobs(client)] == ["failed"]


def test_a_schedule_that_could_not_be_resumed_is_told_once(assistant, monkeypatch):
    client, _ = assistant(tool_reply("slow"), text_reply("끝"))
    ran, _ = add_gate(client)
    schedule_id, task_id = run_schedule(client, ran)
    broken(monkeypatch, "_resume", times=1)
    restart(client)
    wait_for_schedule(client, schedule_id, "failed")
    wait_for_task(client, task_id, "failed")
    assert notices(client) == [("스케줄 · 브리핑", f"실패: {main.INTERRUPTED}")]


# --- 승인 카드가 떠 있을 때 다시 켠 경우 ---


def waiting_card(client, text="우유 추가하고 메일 보내고 저장해 줘"):
    """승인 카드가 뜰 때까지 답하게 한 뒤 다시 켠다. (태스크 id, 승인 id) 를 돌려준다."""
    task_id = chat(client, text)["task_id"]
    approval_id = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    restart(client)
    return task_id, approval_id


def answers(client):
    return [n for n in notices(client) if n[0] != "승인이 필요해요"]


@pytest.mark.parametrize("restarts", [1, 3])
def test_the_rest_is_answered_after_an_approval_from_before_the_restart(
    assistant, monkeypatch, restarts
):
    monkeypatch.setattr(main, "RESUME_WITHIN", timedelta(0))
    client, sent = assistant(
        tool_reply("add"),
        tool_reply("mail"),
        tool_reply("add"),
        tool_reply("mail"),
        tool_reply("save"),
        text_reply("셋 다 했습니다"),
    )
    added = counting_tool(client, "add", changes=True)
    mailed = counting_tool(client, "mail", "보낸 메일 번호 7", risk=RiskLevel.HIGH)
    saved = counting_tool(client, "save", changes=True)
    task_id, approval_id = waiting_card(client)
    for _ in range(restarts - 1):
        restart(client)
    assert mailed == [] and len(sent) == 2
    decide(client, approval_id, "approve")
    result = wait_for_task(client, task_id, "completed")["result"]
    assert result == "셋 다 했습니다\n\n[실행 기록]\n✅ mail: 승인 후 실행됨"
    assert (len(added), len(mailed), len(saved)) == (1, 1, 1)
    assert "이미 한 일: add, mail." in note_of(sent[2])
    assert "보낸 메일 번호 7" in sent[2]["messages"][-1]["content"]
    assert len(answers(client)) == 1
    assert messages(client, MAIN_CONVERSATION_ID)[1:] == [result]
    assert client.get("/api/v1/approvals").json()["items"] == []


def test_an_approved_action_that_failed_after_the_restart_is_told(assistant):
    client, sent = assistant(
        tool_reply("mail"), tool_reply("save"), text_reply("저장만 했습니다")
    )

    async def fail(arguments):
        raise ToolError("받는 사람이 없습니다")

    add_tool(client, "mail", fail, risk=RiskLevel.HIGH)
    saved = counting_tool(client, "save", changes=True)
    task_id, approval_id = waiting_card(client)
    decide(client, approval_id, "approve")
    error = wait_for_task(client, task_id, "failed")["error"]
    assert "mail" in error and "받는 사람이 없습니다" in error and len(saved) == 1
    assert "해 봤지만 하지 못한 일: mail." in note_of(sent[1])
    answer = messages(client, MAIN_CONVERSATION_ID)[-1]
    assert answer.startswith("저장만 했습니다") and "⚠️ mail: 실패" in answer
    assert answers(client) == [("답하지 못했어요", error)]


def test_an_unknown_result_after_the_restart_is_told_and_not_resumed(assistant):
    client, sent = assistant(tool_reply("add"), tool_reply("mail"), text_reply("끝"))
    counting_tool(client, "add", changes=True)
    ran = []

    async def lost(arguments):
        ran.append(arguments)
        raise ConnectionError("응답 끊김")

    add_tool(client, "mail", lost, risk=RiskLevel.HIGH)
    task_id, approval_id = waiting_card(client)
    decide(client, approval_id, "approve")
    error = wait_for_task(client, task_id, "failed")["error"]
    assert "미확인" in error and "끊기기 전에 한 일: add." in error
    assert answers(client) == [("답하지 못했어요", error)]
    restart(client)
    assert len(ran) == 1 and len(sent) == 2 and len(answers(client)) == 1


@pytest.mark.parametrize("optional", [True, False])
def test_a_denial_after_the_restart_ends_only_what_needs_it(assistant, optional):
    client, sent = assistant(tool_reply("page"), tool_reply("page"), text_reply("없이 답합니다"))
    opened = counting_tool(client, "page", risk=RiskLevel.MEDIUM, optional=optional)
    task_id, approval_id = waiting_card(client)
    decide(client, approval_id, "reject")
    if optional:
        result = wait_for_task(client, task_id, "completed")["result"]
        assert result.startswith("없이 답합니다") and "page: 승인하지 않아 하지 않음" in result
    else:
        assert "거절" in wait_for_task(client, task_id, "canceled")["error"]
        assert answers(client) == [] and len(sent) == 1
    assert opened == []


def test_the_approval_demo_does_not_ask_again_after_the_restart(assistant):
    client, sent = assistant(text_reply("끝"))
    task_id, approval_id = waiting_card(client, f"{main.DEMO_APPROVAL_TRIGGER} 송금")
    decide(client, approval_id, "approve")
    assert "송금" in wait_for_task(client, task_id, "completed")["result"]
    assert client.get("/api/v1/approvals").json()["items"] == [] and sent == []


def test_an_answer_cut_off_again_at_an_approval_tells_what_was_done(assistant):
    client, sent = assistant(tool_reply("slow"), tool_reply("mail"), text_reply("끝"))
    mailed = counting_tool(client, "mail", risk=RiskLevel.HIGH)
    ran, _ = add_gate(client)
    task_id = cut_off(client, ran)
    approval_id = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    restart(client)
    decide(client, approval_id, "approve")
    error = wait_for_task(client, task_id, "failed")["error"]
    assert error == f"{main.INTERRUPTED_TWICE} 끊기기 전에 한 일: mail."
    assert answers(client) == [("답하지 못했어요", error)]
    assert len(mailed) == 1 and len(sent) == 2


# --- 예약 실행 ---


def run_schedule(client, ran, **fields):
    schedule_id = create_schedule(client, title="브리핑", prompt="정리해 줘", **fields)["id"]
    task_id = client.post(f"{SCHEDULES_URL}/{schedule_id}/run").json()["task_id"]
    wait_until_running(ran)
    return schedule_id, task_id


def test_a_schedule_cut_off_by_a_restart_is_finished_once(assistant):
    client, sent = assistant(
        tool_reply("add"), tool_reply("slow"), tool_reply("add"), text_reply("오늘은 맑아요")
    )
    added = counting_tool(client, "add", changes=True)
    ran, _ = add_gate(client)
    schedule_id, task_id = run_schedule(client, ran)
    restart(client)
    done = wait_for_schedule(client, schedule_id, "completed")
    assert done["last_result"] == "오늘은 맑아요"
    assert wait_for_task(client, task_id, "completed")["result"] == "오늘은 맑아요"
    assert notices(client) == [("스케줄 · 브리핑", "오늘은 맑아요")]
    assert messages(client, MAIN_CONVERSATION_ID) == ["오늘은 맑아요"]
    assert len(added) == 1 and "정리해 줘" in sent[2]["messages"][-1]["content"]
    assert [t["id"] for t in client.get("/api/v1/tasks").json()["items"]] == [task_id]
    assert len(client.get("/api/v1/conversations").json()["items"]) == 1


def test_a_schedule_cut_off_twice_is_reported(assistant):
    client, sent = assistant(tool_reply("slow"))
    ran, _ = add_gate(client)
    schedule_id, task_id = run_schedule(client, ran)
    restart(client)
    wait_until_running(ran, 2)
    assert client.get(f"{SCHEDULES_URL}/{schedule_id}").json()["last_status"] == "running"
    restart(client)
    wait_for_schedule(client, schedule_id, "failed")
    assert wait_for_task(client, task_id, "failed")["error"] == main.INTERRUPTED_TWICE
    assert notices(client) == [("스케줄 · 브리핑", f"실패: {main.INTERRUPTED_TWICE}")]
    assert len(sent) == 2


def test_a_condition_cut_off_by_a_restart_is_checked_again(assistant):
    met = tool_reply("report_condition", '{"status": "met"}')
    client, _ = assistant(met, tool_reply("slow"), met, text_reply("비가 와요"))
    ran, _ = add_gate(client)
    schedule_id, _ = run_schedule(client, ran, condition="비가 오면")
    restart(client)
    assert wait_for_schedule(client, schedule_id, "completed")["last_result"] == "비가 와요"
    assert notices(client) == [("스케줄 · 브리핑", "비가 와요")]


def test_a_schedule_deleted_before_the_restart_is_not_run(assistant):
    client, sent = assistant(tool_reply("slow"), text_reply("끝"))
    ran, _ = add_gate(client)
    schedule_id, task_id = run_schedule(client, ran)
    client.delete(f"{SCHEDULES_URL}/{schedule_id}")
    restart(client)
    wait_for_task(client, task_id, "failed")
    assert notices(client) == [] and len(sent) == 1


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_schedule_goes_on_after_an_approval_from_before_the_restart(assistant, decision):
    client, _ = assistant(tool_reply("mail"), text_reply("메일을 보냈습니다"))
    mailed = counting_tool(client, "mail", risk=RiskLevel.HIGH)
    schedule_id = create_schedule(client, title="브리핑", prompt="메일 보내 줘")["id"]
    task_id = client.post(f"{SCHEDULES_URL}/{schedule_id}/run").json()["task_id"]
    approval_id = wait_for_task(client, task_id, "waiting_approval")["approval_id"]
    restart(client)
    assert client.get(f"{SCHEDULES_URL}/{schedule_id}").json()["last_status"] == "running"
    decide(client, approval_id, decision)
    if decision == "approve":
        assert "메일을 보냈습니다" in wait_for_schedule(client, schedule_id, "completed")["last_result"]
    else:
        wait_for_schedule(client, schedule_id, "failed")
    assert len(mailed) == (decision == "approve")
    [(title, body)] = answers(client)
    assert title == "스케줄 · 브리핑" and ("거절" in body) == (decision == "reject")


def hold(monkeypatch, owner, name, when=lambda *args, **kwargs: True):
    """name 을 부르면 끝나지 않게 붙잡는다. (부른 횟수, 되돌리는 함수) 를 돌려준다."""
    held, original = [], getattr(owner, name)

    async def wait(*args, **kwargs):
        if when(*args, **kwargs):
            held.append(True)
            await asyncio.Event().wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(owner, name, wait)
    return held, lambda: monkeypatch.setattr(owner, name, original)


@pytest.mark.parametrize("status", ["met", "not_met"])
@pytest.mark.parametrize("cut", ["before_completed", "before_shown", "before_finished"])
def test_a_written_result_is_announced_as_its_schedule_would(assistant, monkeypatch, cut, status):
    """답을 쓴 뒤 알리기 전에 꺼졌으면 다시 실행하지 않고, 조건이 맞을 때만 한 번 알린다."""
    if cut == "before_finished" and status == "met":
        pytest.skip("알림과 끝 표시는 함께 저장한다")
    client, sent = assistant(
        tool_reply("report_condition", json.dumps({"status": status})), text_reply("비 소식")
    )
    store = client.app.state.runtime.store
    held, release = {
        "before_completed": lambda: hold(
            monkeypatch, store, "update_task", lambda _, **kw: kw.get("status") == "completed"
        ),
        "before_shown": lambda: hold(monkeypatch, store, "delete_conversation")
        if status == "not_met"
        else hold(monkeypatch, main, "_show_in_main"),
        "before_finished": lambda: hold(monkeypatch, store, "finish_schedule_run"),
    }[cut]()
    schedule = create_schedule(client, title="비", prompt="비 오면 알려 줘", condition="비가 오면")
    due = main.utcnow() - timedelta(seconds=1)
    client.portal.call(partial(store.update_schedule, schedule["id"], next_run_at=due))
    client.portal.call(client.app.state.runtime.scheduler.run_once)
    wait_until_running(held)
    release()
    restart(client)
    wait_for_schedule(client, schedule["id"], "completed")
    told = status == "met"
    assert notices(client) == ([("스케줄 · 비", "비 소식")] if told else [])
    assert messages(client, MAIN_CONVERSATION_ID) == (["비 소식"] if told else [])
    assert len(sent) == 2 and len(client.get("/api/v1/tasks").json()["items"]) == 1


def test_an_earlier_run_is_not_announced_again(assistant):
    """실행을 시작하기 전에 꺼졌으면 지난번 결과를 이번 것으로 알리지 않는다."""
    client, _ = assistant(text_reply("지난 결과"))
    runtime = client.app.state.runtime
    schedule_id = create_schedule(client, title="브리핑", prompt="정리해 줘")["id"]
    client.post(f"{SCHEDULES_URL}/{schedule_id}/run")
    wait_for_schedule(client, schedule_id, "completed")
    assert len(notices(client)) == 1
    due = main.utcnow() - timedelta(seconds=1)
    client.portal.call(partial(runtime.store.update_schedule, schedule_id, next_run_at=due))
    client.portal.call(runtime.store.claim_due_schedule, main.utcnow())
    restart(client)
    wait_for_schedule(client, schedule_id, "failed")
    assert len(notices(client)) == 1


# --- 끄고 켜기 ---


def test_stopping_waits_for_the_answer_being_written(assistant):
    client, _ = assistant(tool_reply("slow"), text_reply("끝"), shutdown_wait_seconds=5)
    ran, release = add_gate(client)
    accepted = chat(client, "해 줘")
    wait_until_running(ran)
    threading.Timer(0.3, release).start()
    client.portal.call(client.app.state.runtime.finish_answers)
    task = client.get(f"/api/v1/tasks/{accepted['task_id']}").json()
    assert (task["status"], task["result"]) == ("completed", "끝")


def test_stopping_does_not_wait_long_or_for_an_approval(assistant):
    client, _ = assistant(tool_reply("slow"), tool_reply("mail"), shutdown_wait_seconds=0.2)
    runtime = client.app.state.runtime
    ran, release = add_gate(client)
    counting_tool(client, "mail", risk=RiskLevel.HIGH)
    accepted = chat(client, "해 줘")
    wait_until_running(ran)
    began = time.monotonic()
    client.portal.call(runtime.finish_answers)
    assert 0.2 <= time.monotonic() - began < 2
    release()
    wait_for_task(client, accepted["task_id"], "waiting_approval")
    runtime.settings.shutdown_wait_seconds = 30
    began = time.monotonic()
    client.portal.call(runtime.finish_answers)
    assert time.monotonic() - began < 2


@needs_postgres
def test_a_real_restart_answers_and_tells_the_reconnected_app(database_url):
    settings = {"store": "postgres", "database_url": database_url}
    with build_client(**settings) as client:
        client.portal.call(_hold_model, client.app.state.runtime)
        accepted = chat(client, "안녕")
        wait_for_task(client, accepted["task_id"], "running")
    with build_client(**settings) as client:
        assert "스텁" in wait_for_task(client, accepted["task_id"], "completed")["result"]
        with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
            told = receive_until(ws, "task.updated")[-1]["data"]["task"]
            assert (told["id"], told["status"]) == (accepted["task_id"], "completed")
        newer = chat(client, "또 안녕")
        wait_for_task(client, newer["task_id"], "completed")
        wait_until_idle(client)
        with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
            ws.send_json({"type": "ping"})
            assert [e["type"] for e in receive_until(ws, "pong")] == ["session.ready", "pong"]


def test_a_broken_store_does_not_silence_a_reconnected_app(assistant, monkeypatch):
    client, _ = assistant(tool_reply("slow"), text_reply("끝"))
    ran, _ = add_gate(client)
    wait_for_task(client, cut_off(client, ran), "completed")
    wait_until_idle(client)
    runtime = client.app.state.runtime
    get_task = runtime.store.get_task

    async def broken(task_id):
        raise OSError("끊김")

    monkeypatch.setattr(runtime.store, "get_task", broken)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        assert ws.receive_json()["type"] == "session.ready"
        client.portal.call(asyncio.sleep, 0.05)
        monkeypatch.setattr(runtime.store, "get_task", get_task)
        client.portal.call(runtime.publish, "chat.accepted", {})
        ws.send_json({"type": "ping"})
        assert [e["type"] for e in receive_until(ws, "pong")] == ["chat.accepted", "pong"]


async def _hold_model(runtime):
    async def stream(request):
        await asyncio.Event().wait()
        yield

    runtime.router.stream = stream


def test_what_the_user_said_is_known_after_a_restart(assistant):
    """승인을 기다리다 서버가 다시 켜져도, 부탁한 말을 보고 기억을 고친다."""
    change = {"content": "사용자는 대전에 산다"}

    class Save:
        """기억의 id 는 클라이언트를 만든 뒤에야 정해지므로 보낼 때 응답을 만든다."""

        status_code = 200

        @property
        def content(self):
            return tool_reply("memory_save", json.dumps(change, ensure_ascii=False)).content

    client, sent = assistant(
        tool_reply("page"),
        Save(),
        text_reply("그대로"),
        text_reply("기억했습니다"),
    )
    add_tool(client, "page", returns_untrusted=True)
    memory = client.post("/api/v1/memories", json={"content": "사용자는 대구에 산다"}).json()
    change["memory_id"] = memory["id"]
    accepted = chat(client, "이거 읽어 줘. 그리고 나 이사했어")
    waiting = wait_for_task(client, accepted["task_id"], "waiting_approval")
    restart(client)
    decide(client, waiting["approval_id"], "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    assert "그리고 나 이사했어" in sent[2]["messages"][1]["content"]

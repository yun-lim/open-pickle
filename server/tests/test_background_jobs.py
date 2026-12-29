"""몇 분 걸릴 일을 뒤에서 하면서 대화를 이어 가고, 끝나면 그 대화에 결과를 남긴다."""
from __future__ import annotations

import asyncio
import json
import os
import time

import asyncpg
import httpx
import pytest

from app.agent import ANSWER_CUT, FILE_MADE, SEARCHED
from app.answer_check import NO_ALERT, NOT_SEARCHED, NOTHING_DONE, NOTHING_RECEIVED, UNSEEN
from app.jobs import JOB_NOTE, JOB_RULE, JOB_TOOLS, START_JOB
from app.main import NO_ANSWER, _recover_tasks
from app.postgres_store import PostgresStore
from app.router import ToolSpec, build_default_router
from app.schemas import ApprovalStatus, RiskLevel
from app.store import MAIN_CONVERSATION_ID
from app.tools.browser_session import browser_conversation_id
from app.tools.registry import Tool, ToolError, ToolUnsure
from app.tools.schedules import SCHEDULING_TOOLS

from .conftest import SCHEMA, TOKEN, build_client, needs_postgres
from .test_agent import KEY, chat, sse, text_reply, tool_reply, unstamped
from .test_answer_notifications import OUTBOX_URL, wait_for_outbox
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_session import shop  # noqa: F401
from .test_notes import tidy
from .test_runtime import PATIENCE, decide, receive_until, wait_for_task, wait_until_idle
from .test_scheduler import SCHEDULES_URL, commit_late, disconnect, lose_answer

START = tool_reply(
    "start_background_job", json.dumps({"title": "청소기 비교", "instructions": "세 곳을 비교해"})
)


@pytest.fixture
def assistant(make_client):
    """대화와 맡긴 일에 서로 다른 답을 차례로 준다. 마지막 답은 되풀이한다."""

    def start(chat_replies, job_replies, **overrides):
        queues = {False: list(chat_replies), True: list(job_replies)}
        sent = {False: [], True: []}

        def handle(request):
            body = json.loads(request.content)
            in_job = any(JOB_NOTE in str(m["content"]) for m in body["messages"])
            sent[in_job].append(body)
            queue = queues[in_job]
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
            return httpx.Response(reply.status_code, content=reply.content)

        client = make_client(force_stub_models=False, DEEPSEEK_API_KEY=KEY, **overrides)
        runtime = client.app.state.runtime
        runtime.router = build_default_router(runtime.settings, httpx.MockTransport(handle))
        client.post("/api/v1/devices/register", json={"device_id": "phone"})
        return client, sent[False], sent[True]

    return start


def add_tool(client, name, handler=None, risk=RiskLevel.LOW, **options):
    async def done(arguments):
        return "했음"

    tool = Tool(ToolSpec(name, name), risk, handler or done, title=name, **options)
    client.app.state.runtime.tools.register(tool)


def add_gate(client, name="slow", **options):
    """놓아줄 때까지 끝나지 않는 툴. (실행한 횟수, 놓아주는 함수) 를 돌려준다."""
    ran, gate = [], asyncio.Event()

    async def wait(arguments):
        ran.append(name)
        await gate.wait()
        return "다 읽음"

    add_tool(client, name, wait, **options)
    return ran, lambda: client.portal.call(_set, gate)


async def _set(gate):
    gate.set()


def jobs(client, status=None):
    items = client.get("/api/v1/tasks").json()["items"]
    return [t for t in items if t["kind"] == "background" and status in (None, t["status"])]


def last_notice(client):
    """맡긴 일의 마지막 알림. 맡은 답의 알림은 따로 저장해 이보다 늦게 올 수 있다."""
    done = {job["id"] for job in jobs(client)}
    notices = client.get(OUTBOX_URL).json()["items"]
    return [n for n in notices if n["payload"]["task_id"] in done][-1]


def wait_for_job(client, status, count=1):
    deadline = time.monotonic() + PATIENCE
    while time.monotonic() < deadline:
        found = jobs(client, status)
        if len(found) >= count:
            return found
        time.sleep(0.02)
    raise AssertionError(f"jobs are {[t['status'] for t in jobs(client)]}, expected {status}")


def wait_for_call(ran):
    deadline = time.monotonic() + 5
    while not ran and time.monotonic() < deadline:
        time.sleep(0.02)


def messages(client, conversation_id, *roles):
    page = client.get("/api/v1/chat/messages", params={"conversation_id": conversation_id}).json()
    return [m["text"] for m in page["items"] if m["role"] in (roles or ("user", "assistant"))]


def say_then_use(text, name, arguments="{}"):
    call = {"index": 0, "id": "call_1", "function": {"name": name, "arguments": arguments}}
    return sse(
        {"choices": [{"delta": {"content": text}}]},
        {"choices": [{"delta": {"tool_calls": [call]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )


def offered(body):
    return {t["function"]["name"] for t in body.get("tools", [])}


def ask(client, text="청소기 세 개 비교해 줘", conversation_id=None, status="completed"):
    accepted = chat(client, text, conversation_id)
    wait_for_task(client, accepted["task_id"], status)
    return accepted["conversation_id"]


def test_chat_goes_on_and_the_result_comes_back_to_the_same_conversation(assistant):
    client, sent, job_sent = assistant(
        [START, text_reply("시작했어요"), text_reply("3시예요"), text_reply("A 요")],
        [tool_reply("slow"), text_reply("A 가 낫습니다")],
    )
    ran, release = add_gate(client)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        conversation_id = ask(client)
        (job,) = wait_for_job(client, "running")
        wait_for_call(ran)
        assert ask(client, "몇 시야?", conversation_id) == conversation_id
        assert jobs(client, "running") and ran == ["slow"]
        release()
        wait_for_job(client, "completed")
        wait_until_idle(client)
        ws.send_json({"type": "ping"})
        events = receive_until(ws, "pong")

    result = "맡기신 일을 마쳤습니다: 청소기 비교\n\nA 가 낫습니다"
    assert messages(client, conversation_id) == [
        "청소기 세 개 비교해 줘", "시작했어요", "몇 시야?", "3시예요", result
    ]
    # 앱은 보고 있는 대화의 이벤트만 그린다. 쓰는 중인 글과 진행 줄은 작업용 대화의 것이라 섞이지 않는다.
    working = [e for e in events if e["type"] in ("chat.delta", "tool.started")]
    here = [e["data"]["task_id"] for e in working if e["data"]["conversation_id"] == conversation_id]
    assert job["id"] in [e["data"]["task_id"] for e in working] and job["id"] not in here
    # 작업용 대화는 남지 않는다.
    assert [c["id"] for c in client.get("/api/v1/conversations").json()["items"]] == [conversation_id]
    done = [e["data"] for e in events if e["type"] == "chat.completed"][-1]
    assert (done["conversation_id"], done["text"]) == (conversation_id, result)
    note = last_notice(client)
    assert (note["kind"], note["title"]) == ("chat_completed", "맡긴 일을 마쳤어요")
    assert note["body"] == "청소기 비교: A 가 낫습니다"
    assert note["payload"] == {"task_id": job["id"], "conversation_id": conversation_id}

    # 뒤에서는 지시만 보고, 이어지는 대화는 결과를 본다.
    assert unstamped(job_sent[0]["messages"][1]["content"]) == f"{JOB_NOTE}\n\n세 곳을 비교해"
    assert len(job_sent[0]["messages"]) == 2
    ask(client, "뭐가 낫다고?", conversation_id)
    assert {"role": "assistant", "content": result} in sent[-1]["messages"]


def test_a_job_may_search_as_much_as_it_needs(assistant):
    search = tool_reply("web_search", json.dumps({"query": "청소기 값"}))
    client, _, job_sent = assistant([START, text_reply("시작했어요")], [*[search] * 6, text_reply("A 가 낫습니다")])
    add_tool(client, "web_search", returns_untrusted=True)
    ask(client)
    wait_for_job(client, "completed")
    assert len(job_sent) == 7
    assert SEARCHED not in str(job_sent[-1]["messages"])


def test_a_result_that_arrives_while_answering_is_not_the_answer(assistant):
    client, sent, _ = assistant(
        [START, text_reply("시작했어요"), tool_reply("think"), text_reply("3시예요"), text_reply("네")],
        [text_reply("A 가 낫습니다")],
    )
    ran, release = add_gate(client, "think")
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    second = chat(client, "몇 시야?", conversation_id)
    while not ran:
        time.sleep(0.02)
    client.portal.call(_post_job_result, client.app.state.runtime.store, conversation_id)
    release()
    wait_for_task(client, second["task_id"], "completed")
    ask(client, "고마워", conversation_id)
    said = [(m["role"], unstamped(m["content"])) for m in sent[-1]["messages"][1:]]
    asked = next(i for i, (_, text) in enumerate(said) if text.startswith("몇 시야?"))
    assert said[asked + 1] == ("assistant", "3시예요")
    assert "사용자가 보낸 말이 아니라 맡긴 일 '일' 이 끝남" in said[asked + 2][1]
    assert said[asked + 3] == ("assistant", "늦은 결과")


async def _post_job_result(store, conversation_id):
    task = await store.create_task(kind="background", conversation_id=conversation_id, title="일")
    await store.add_message(conversation_id, "assistant", "늦은 결과", task_id=task.id)


def test_a_result_is_not_the_answer_to_a_rejected_request(assistant):
    client, sent, _ = assistant(
        [START, text_reply("시작했어요"), tool_reply("mail"), text_reply("네")],
        [tool_reply("slow"), text_reply("A 가 낫습니다")],
    )
    ran, release = add_gate(client)
    add_tool(client, "mail", risk=RiskLevel.HIGH)
    conversation_id = ask(client)
    rejected = chat(client, "사표 메일 보내 줘", conversation_id)
    wait_for_task(client, rejected["task_id"], "waiting_approval")
    (approval,) = client.get("/api/v1/approvals").json()["items"]
    decide(client, approval["id"], "reject")
    release()
    wait_for_job(client, "completed")
    ask(client, "그래서?", conversation_id)
    *_, ended, result, now = sent[-1]["messages"]
    assert "사표 메일 보내 줘 → 사용자가 승인을 거절했습니다" in ended["content"]
    assert "맡긴 일 '청소기 비교' 이 끝남" in ended["content"]
    assert result["content"] == "맡기신 일을 마쳤습니다: 청소기 비교\n\nA 가 낫습니다"
    assert "사표" not in now["content"]


def test_a_job_has_its_own_limits_and_cannot_start_another(assistant):
    steps = [tool_reply("get_current_time")] * 5
    client, sent, job_sent = assistant(
        [START, text_reply("시작했어요")], [*steps, text_reply("끝")], agent_max_steps=2
    )
    ask(client)
    wait_for_job(client, "completed")
    assert len(job_sent) == 6
    assert set(JOB_TOOLS) <= offered(sent[0]) and JOB_RULE in sent[0]["messages"][0]["content"]
    assert not set(JOB_TOOLS) & offered(job_sent[0]) and "ask_user" in offered(job_sent[0])
    assert JOB_RULE not in job_sent[0]["messages"][0]["content"]


@pytest.mark.parametrize("name", [*JOB_TOOLS, *SCHEDULING_TOOLS])
def test_a_job_cannot_hand_off_or_schedule_even_if_it_tries(assistant, name):
    order = {"title": "비교", "instructions": "세 곳을 비교하고 끝나면 알려줘"}
    again = {**order, "prompt": "알려줘", "schedule_type": "daily", "daily_time": "09:00"}
    client, sent, job_sent = assistant(
        [tool_reply(START_JOB, json.dumps(order)), text_reply("시작했어요")],
        [tool_reply(name, json.dumps(again)), text_reply("A 가 낫습니다")],
    )
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert name in offered(sent[0]) and name not in offered(job_sent[0])
    assert "등록되지 않은 툴" in job_sent[1]["messages"][-1]["content"]
    assert len(jobs(client)) == 1 and client.get(SCHEDULES_URL).json()["items"] == []
    assert client.get("/api/v1/approvals").json()["items"] == []
    assert "A 가 낫습니다" in messages(client, conversation_id)[-1]


def test_a_job_waits_longer_for_a_busy_model_than_a_chat_does(assistant, monkeypatch):
    monkeypatch.setattr("app.router.model_router.PATIENT_DELAYS", (0.0, 0.0, 0.0))
    busy = [httpx.Response(429)] * 4
    client, sent, job_sent = assistant(
        [START, text_reply("시작했어요"), *busy, text_reply("네")], [*busy, text_reply("끝")]
    )
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    assert len(job_sent) == 5
    ask(client, "고마워", conversation_id, "failed")
    assert len(sent) == 6


def test_a_finished_job_closes_the_pages_it_opened(assistant, monkeypatch):
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("visit"), text_reply("끝")]
    )
    opened, closed = [], []

    async def visit(arguments):
        opened.append(browser_conversation_id.get())
        return "봄"

    async def close(key):
        closed.append(key)

    add_tool(client, "visit", visit)
    monkeypatch.setattr(client.app.state.runtime.browser_sessions, "close_conversation", close)
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert closed == opened and opened != [conversation_id]


def test_only_the_last_words_of_a_job_are_delivered(assistant):
    client, _, _ = assistant(
        [START, text_reply("시작했어요")],
        [say_then_use("공식 정보를 확인합니다.", "get_current_time"), text_reply("A 가 낫습니다")],
    )
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    last = messages(client, conversation_id)[-1]
    assert last == "맡기신 일을 마쳤습니다: 청소기 비교\n\nA 가 낫습니다"


def test_correcting_the_answer_of_a_job_does_not_bring_back_what_it_said_before(assistant):
    said = "1~2월 기준으로 실제 페이지를 열어 확인하겠습니다. 먼저 이동 시간부터 조회합니다."
    fake = "https://n.news.naver.com/mnews/article/029/0000000000"
    client, _, _ = assistant(
        [START, text_reply("시작했어요")],
        [say_then_use(said, "get_current_time"), text_reply(f"A 가 낫습니다: {fake}")],
        job_max_steps=2,
    )
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    answer = f"A 가 낫습니다: {fake} {UNSEEN}"
    last = messages(client, conversation_id)[-1]
    assert last == f"맡기신 일을 마쳤습니다: 청소기 비교\n\n{answer}"
    assert last_notice(client)["body"] == f"청소기 비교: {answer}"


FOUND = "A 호텔은 10만원, B 호텔은 12만원이라 A 가 낫습니다."
NOWHERE = "https://n.news.naver.com/mnews/article/029/0000000000"
TABLE = json.dumps({"name": "비교.md", "content": "| 호텔 | 값 |\n|---|---|\n| A | 10 |"})


@pytest.mark.parametrize(
    ("replies", "delivered"),
    [
        (
            [say_then_use(FOUND, "create_file", TABLE), httpx.Response(400)],
            f"{FOUND}\n\n{FILE_MADE}",
        ),
        (
            [
                tool_reply("get_current_time"),
                tool_reply("get_current_time"),
                say_then_use(FOUND, "look"),
                text_reply("위에 정리한 대로입니다."),
            ],
            f"{FOUND}\n\n위에 정리한 대로입니다.",
        ),
        (
            [
                say_then_use(FOUND, "save"),
                text_reply(f"출처: {NOWHERE}"),
                text_reply(f"{FOUND} 기억해 두었습니다."),
            ],
            f"{FOUND} 기억해 두었습니다.",
        ),
        (
            [say_then_use(FOUND, "save"), text_reply(f"출처: {NOWHERE}"), text_reply("확인")],
            f"{FOUND}\n\n출처: {NOWHERE} {UNSEEN}",
        ),
        (
            [say_then_use(FOUND, "save"), text_reply("기억해 두었습니다.")],
            f"{FOUND}\n\n기억해 두었습니다.",
        ),
        (
            [say_then_use(FOUND, "broken_save"), text_reply("")],
            f"{FOUND}\n\n[실행 기록]\n⚠️ broken_save: 하지 못함",
        ),
    ],
    ids=["file then error", "search not run", "rewritten", "marked", "saved", "nothing more"],
)
def test_an_answer_written_while_saving_is_delivered(assistant, replies, delivered):
    """답을 다 쓰면서 저장이나 파일을 부르거나, 마무리라 실행하지 않은 찾기를 불러도 그 답이 결과에 남는다."""
    client, _, _ = assistant([START, text_reply("시작했어요")], replies, job_max_steps=4)

    async def broken(arguments):
        raise ToolError("안 됨")

    add_tool(client, "look", returns_untrusted=True)
    add_tool(client, "save", changes=True)
    add_tool(client, "broken_save", broken, changes=True)
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    undone = "⚠️" in delivered or FILE_MADE in delivered
    head = "맡기신 일이 끝났습니다. 못 한 일이 있습니다" if undone else "맡기신 일을 마쳤습니다"
    assert messages(client, conversation_id)[-1] == f"{head}: 청소기 비교\n\n{delivered}"
    body = last_notice(client)["body"]
    assert body == f"청소기 비교: {delivered.split('[실행 기록]')[0].strip()}"


def test_an_address_a_job_was_not_allowed_to_open_is_marked(assistant):
    client, _, _ = assistant(
        [START, text_reply("시작했어요")],
        [
            tool_reply("look"),
            tool_reply("open", json.dumps({"url": f"{NOWHERE}?a=1"})),
            text_reply(f"A 가 낫습니다: {NOWHERE}?a=1"),
            text_reply("확인"),
        ],
    )
    add_tool(client, "look", returns_untrusted=True)
    add_tool(client, "open", returns_untrusted=True, url_argument="url")
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert f"A 가 낫습니다: {NOWHERE}?a=1 {UNSEEN}" in messages(client, conversation_id)[-1]


def test_a_job_that_hits_its_limit_says_so_in_its_conversation(assistant):
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("get_current_time")], job_max_steps=2
    )
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        conversation_id = ask(client)
        (job,) = wait_for_job(client, "failed")
        wait_until_idle(client)
        ws.send_json({"type": "ping"})
        events = receive_until(ws, "pong")
    assert "2단계" in job["error"]
    last = messages(client, conversation_id)[-1]
    assert last == f"맡기신 일을 끝내지 못했습니다: 청소기 비교\n\n{job['error']}"
    # 앱은 error 를 지금 보고 있는 다른 대화에 띄운다.
    assert "error" not in [e["type"] for e in events]
    note = last_notice(client)
    assert (note["kind"], note["title"]) == ("task_updated", "맡긴 일을 끝내지 못했어요")


def test_a_job_whose_file_is_cut_off_still_tells_what_it_found(assistant):
    cut = sse({"choices": [{"delta": {"content": "표를 "}, "finish_reason": "length"}]})
    client, _, job_sent = assistant(
        [
            tool_reply(START_JOB, json.dumps({"title": "비교", "instructions": "비교해서 PDF 로"})),
            text_reply("시작했어요"),
        ],
        [tool_reply("get_current_time", tokens=1_490_000), cut, text_reply("A 가 낫습니다")],
        job_max_tokens=1_500_000,
    )
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    assert messages(client, conversation_id)[-1] == "맡기신 일을 마쳤습니다: 비교\n\nA 가 낫습니다"
    assert len(job_sent) == 3


def test_a_job_does_not_wait_twice_for_a_busy_model(assistant, monkeypatch):
    monkeypatch.setattr("app.router.model_router.PATIENT_DELAYS", (0.0, 0.0, 0.0))
    client, _, job_sent = assistant(
        [
            tool_reply(START_JOB, json.dumps({"title": "비교", "instructions": "비교해서 PDF 로"})),
            text_reply("시작했어요"),
        ],
        [tool_reply("get_current_time"), httpx.Response(503)],
    )
    ask(client)
    (job,) = wait_for_job(client, "failed")
    assert "모델 서버에 문제가" in job["error"]
    # 끝까지 기다린 요청 7번, 조사한 것으로 답하려는 요청 4번
    assert len(job_sent) == 1 + 7 + 4


def test_what_a_job_says_after_its_file_stopped_leaves_out_what_it_said_before(assistant):
    cut = sse({"choices": [{"delta": {"content": "표를 "}, "finish_reason": "length"}]})
    client, _, _ = assistant(
        [
            tool_reply(START_JOB, json.dumps({"title": "비교", "instructions": "비교해서 PDF 로"})),
            text_reply("시작했어요"),
        ],
        [
            say_then_use("공식 정보를 확인합니다. \n", "get_current_time"),
            tool_reply("get_current_time", tokens=97),
            cut,
            text_reply("A 가 낫습니다"),
        ],
        job_max_tokens=100,
    )
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert messages(client, conversation_id)[-1] == "맡기신 일을 마쳤습니다: 비교\n\nA 가 낫습니다"
    assert last_notice(client)["body"] == "비교: A 가 낫습니다"


class Slow:
    """앞부분을 보내고 seconds 뒤에 나머지를 보내는 모델의 답."""

    status_code = 200

    def __init__(self, first, rest, seconds):
        self.first, self.rest, self.seconds = text_reply(first).content, text_reply(rest).content, seconds

    @property
    async def content(self):
        yield self.first.replace(b"data: [DONE]\n\n", b"")
        await asyncio.sleep(self.seconds)
        yield self.rest


@pytest.mark.parametrize(
    ("seconds", "limit", "expected"),
    [
        (1, 900, "맡기신 일을 마쳤습니다: 비교\n\nA 가 낫습니다"),
        (30, 1, f"맡기신 일이 끝났습니다. 못 한 일이 있습니다: 비교\n\nA 가 \n\n{ANSWER_CUT}"),
    ],
    ids=["enough time", "cut"],
)
def test_what_a_job_found_survives_a_slow_answer(assistant, monkeypatch, seconds, limit, expected):
    monkeypatch.setattr("app.agent.FILE_SECONDS", 0.3)
    monkeypatch.setattr("app.agent.ANSWER_SECONDS", 0.6)
    cut = sse({"choices": [{"delta": {"content": "표를 "}, "finish_reason": "length"}]})
    client, _, _ = assistant(
        [
            tool_reply(START_JOB, json.dumps({"title": "비교", "instructions": "비교해서 PDF 로"})),
            text_reply("시작했어요"),
        ],
        [tool_reply("get_current_time", tokens=1_490_000), cut, Slow("A 가 ", "낫습니다", seconds)],
        job_max_tokens=1_500_000,
        job_max_seconds=limit,
    )
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    assert messages(client, conversation_id)[-1] == expected


def test_the_note_of_a_job_is_not_a_request_for_a_file(assistant):
    client, _, job_sent = assistant(
        [START, text_reply("시작했어요")],
        [tool_reply("get_current_time", tokens=97), text_reply("A 가 낫습니다")],
        job_max_tokens=100,
    )
    ask(client)
    wait_for_job(client, "completed")
    assert offered(job_sent[1]) == set()


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_job_waits_for_approval_in_the_middle(assistant, decision):
    sent_mail = []

    async def send(arguments):
        sent_mail.append(arguments)
        return "보냄"

    client, _, job_sent = assistant(
        [START, text_reply("시작했어요")],
        [tool_reply("mail", '{"to": "a"}'), text_reply("정리했습니다")],
    )
    add_tool(client, "mail", send, RiskLevel.HIGH)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    assert sent_mail == [] and job["title"] == "청소기 비교"
    (approval,) = client.get("/api/v1/approvals").json()["items"]
    assert approval["task_id"] == job["id"]
    assert "승인이 필요해요" in [n["title"] for n in wait_for_outbox(client, 2)]

    decide(client, approval["id"], decision)
    # 거절해도 그 일만 빼고 알아본 것은 돌려준다.
    wait_for_job(client, "completed")
    assert sent_mail == ([{"to": "a"}] if decision == "approve" else [])
    decided = client.get(f"/api/v1/approvals/{approval['id']}").json()
    assert decided["conversation_id"] == conversation_id
    receipt = "✅ mail: 승인 후 실행됨" if decision == "approve" else "⚠️ mail: 승인하지 않아 하지 않음"
    last = messages(client, conversation_id)[-1]
    assert "정리했습니다" in last and last.endswith(receipt)
    assert len(job_sent) == 2


async def _cancel(runtime, job_id):
    return await runtime.jobs.cancel({"job_id": job_id})


def test_what_was_found_is_returned_even_if_the_approved_action_failed(assistant):
    async def send(arguments):
        raise ToolError("주소가 틀렸습니다")

    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("mail"), text_reply("A 가 낫습니다")]
    )
    add_tool(client, "mail", send, RiskLevel.HIGH)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    wait_for_job(client, "failed")
    last = messages(client, conversation_id)[-1]
    assert last.startswith("맡기신 일을 끝내지 못했습니다: 청소기 비교") and "A 가 낫습니다" in last
    assert last.endswith("⚠️ mail: 실패 - 주소가 틀렸습니다")


def test_a_running_job_can_be_canceled_from_the_chat(assistant):
    client, sent, _ = assistant(
        [START, text_reply("시작했어요"), tool_reply("list_background_jobs"), text_reply("네")],
        [tool_reply("slow"), text_reply("끝")],
    )
    ran, _ = add_gate(client)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "running")
    while not ran:
        time.sleep(0.02)
    ask(client, "뭐 하고 있어?", conversation_id)
    listed = sent[-1]["messages"][-1]["content"]
    assert job["id"] in listed and "청소기 비교 → 하는 중, slow" in listed

    said = client.portal.call(_cancel, client.app.state.runtime, job["id"])
    assert said == "취소했습니다: 청소기 비교"
    assert jobs(client)[0]["status"] == "canceled"
    wait_until_idle(client)
    # 결과도 알림도 오지 않는다.
    assert messages(client, conversation_id)[-1] == "네"
    assert {n["title"] for n in client.get(OUTBOX_URL).json()["items"]} == {"답변이 왔어요"}


def test_canceling_closes_the_approval_it_was_waiting_for(assistant):
    ran = []

    async def send(arguments):
        ran.append(arguments)
        return "보냄"

    client, _, _ = assistant([START, text_reply("시작했어요")], [tool_reply("mail"), text_reply("끝")])
    add_tool(client, "mail", send, RiskLevel.HIGH)
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    client.portal.call(_cancel, client.app.state.runtime, job["id"])
    assert client.get("/api/v1/approvals").json()["items"] == []
    assert decide(client, job["approval_id"], "approve").status_code == 409
    wait_until_idle(client)
    assert ran == [] and jobs(client)[0]["status"] == "canceled"


def test_an_approved_action_is_finished_before_canceling(assistant):
    client, _, _ = assistant([START, text_reply("시작했어요")], [tool_reply("mail"), text_reply("끝")])
    ran, release = add_gate(client, "mail", risk=RiskLevel.HIGH)
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    while not ran:
        time.sleep(0.02)
    with pytest.raises(Exception, match="지금은 멈출 수 없습니다"):
        client.portal.call(_cancel, client.app.state.runtime, job["id"])
    release()
    wait_for_job(client, "completed")
    with pytest.raises(Exception, match="id 가 없습니다"):
        wait_until_idle(client)
        client.portal.call(_cancel, client.app.state.runtime, job["id"])


def test_two_jobs_run_at_once_and_the_rest_wait_their_turn(assistant):
    client, sent, job_sent = assistant(
        [START, text_reply("시작했어요")] * 3, [tool_reply("slow"), tool_reply("slow"), text_reply("끝")]
    )
    ran, release = add_gate(client)
    for _ in range(3):
        ask(client)
    wait_for_job(client, "running", 2)
    while len(ran) < 2:
        time.sleep(0.02)
    (waiting,) = jobs(client, "queued")
    assert len(job_sent) == 2
    assert "앞선 일이 끝나면 시작합니다" in sent[-1]["messages"][-1]["content"]
    release()
    done = wait_for_job(client, "completed", 3)
    assert waiting["id"] in [t["id"] for t in done]


@pytest.mark.parametrize("how", ["cancel", "stop"])
def test_what_a_stopped_job_already_did_is_still_told(assistant, how):
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("mail"), tool_reply("slow"), text_reply("끝")]
    )
    done = "김대리에게 메일 보내기"
    add_tool(client, "mail", risk=RiskLevel.HIGH, describe=lambda arguments: done)
    ran, _ = add_gate(client)
    runtime = client.app.state.runtime
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    while not ran:
        time.sleep(0.02)
    if how == "cancel":
        said = client.portal.call(_cancel, runtime, job["id"])
    else:
        client.portal.call(_restart, runtime)
        said = messages(client, MAIN_CONVERSATION_ID)[-1]
    assert said.endswith(f"멈추기 전에 승인받아 실행한 일: {done}")
    assert client.get(f"/api/v1/approvals/{job['approval_id']}").json()["summary"] == done
    deleted = [
        e["actor"] for e in client.portal.call(runtime.store.list_audit)
        if e["action"] == "conversation.deleted"
    ]
    assert deleted == ["system"]


async def _restart(runtime):
    """서버를 정상 종료했다가 다시 켤 때 하는 일."""
    await runtime.stop_background_tasks()
    await runtime.store.merge_conversations(MAIN_CONVERSATION_ID)
    await _recover_tasks(runtime)


def test_a_job_that_cannot_start_says_so(assistant, monkeypatch):
    client, _, job_sent = assistant([START, text_reply("시작했어요")], [text_reply("끝")])
    store = client.app.state.runtime.store
    ensure = store.ensure_conversation

    async def broken(conversation_id):
        if conversation_id != MAIN_CONVERSATION_ID:
            raise OSError("DB 연결이 끊김")
        return await ensure(conversation_id)

    monkeypatch.setattr(store, "ensure_conversation", broken)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "failed")
    wait_until_idle(client)
    # 맡겼다는 답보다 먼저 끝날 수 있다.
    said = f"맡기신 일을 끝내지 못했습니다: 청소기 비교\n\n{job['error']}"
    assert said in messages(client, conversation_id)
    notices = [n["title"] for n in client.get(OUTBOX_URL).json()["items"]]
    assert "맡긴 일을 끝내지 못했어요" in notices and job_sent == []


def test_a_job_tells_how_it_ended_once_the_database_is_back(assistant, monkeypatch):
    monkeypatch.setattr("app.main.STORE_RETRY_SECONDS", 0.02)
    client, _, job_sent = assistant([START, text_reply("시작했어요")], [text_reply("끝")])
    store = client.app.state.runtime.store
    ensure, delete, get_task = store.ensure_conversation, store.delete_conversation, store.get_task
    down, tries = [], []

    async def ensure_conversation(conversation_id):
        if conversation_id != MAIN_CONVERSATION_ID:
            down.append(True)
        if down:
            raise OSError("DB 연결이 끊김")
        return await ensure(conversation_id)

    async def delete_conversation(*args, **options):
        if down:
            raise OSError("DB 연결이 끊김")
        return await delete(*args, **options)

    async def get(task_id, **options):
        task = await get_task(task_id, **options)
        if down and task.kind == "background":
            tries.append(task_id)
            if len(tries) < 3:
                raise OSError("DB 연결이 끊김")
            down.clear()
        return task

    monkeypatch.setattr(store, "ensure_conversation", ensure_conversation)
    monkeypatch.setattr(store, "delete_conversation", delete_conversation)
    monkeypatch.setattr(store, "get_task", get)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "failed")
    wait_until_idle(client)
    said = f"맡기신 일을 끝내지 못했습니다: 청소기 비교\n\n{job['error']}"
    assert messages(client, conversation_id).count(said) == 1 and job_sent == []
    notices = [n["title"] for n in client.get(OUTBOX_URL).json()["items"]]
    assert notices.count("맡긴 일을 끝내지 못했어요") == 1


@pytest.mark.parametrize("starts", [True, False])
def test_a_job_tells_how_it_ended_even_if_its_conversation_stays(assistant, monkeypatch, starts):
    client, *_ = assistant([START, text_reply("시작했어요")], [text_reply("A 가 가장 쌉니다")])
    store = client.app.state.runtime.store
    ensure = store.ensure_conversation

    async def broken(*args, **options):
        raise OSError("DB 연결이 끊김")

    async def ensure_conversation(conversation_id):
        if conversation_id != MAIN_CONVERSATION_ID and not starts:
            await broken()
        return await ensure(conversation_id)

    monkeypatch.setattr(store, "ensure_conversation", ensure_conversation)
    monkeypatch.setattr(store, "delete_conversation", broken)
    ask(client)
    wait_for_job(client, "completed" if starts else "failed")
    wait_until_idle(client)
    notices = [n["title"] for n in client.get(OUTBOX_URL).json()["items"]]
    assert ("맡긴 일을 마쳤어요" if starts else "맡긴 일을 끝내지 못했어요") in notices


def at_saving(monkeypatch, store, step, then):
    """맡긴 일이 끝났다고 남기는 순간, 저장소의 step 을 부르기 전에 then 을 한다."""
    call = getattr(store, step)

    async def watched(*args, **fields):
        if step == "add_message":
            saving = args[2].startswith("맡기신 일")
        elif step == "add_outbox":
            saving = "맡긴 일" in fields["title"]
        elif step == "update_task":
            task = await store.get_task(args[0])
            saving = task.kind == "background" and fields["status"] in ("completed", "failed")
        else:
            saving = True
        if saving:
            await then()
        return await call(*args, **fields)

    monkeypatch.setattr(store, step, watched)


def told(client):
    """맡긴 대화에 남은 결과와 기기 알림의 제목."""
    said = [m for m in messages(client, MAIN_CONVERSATION_ID) if m.startswith("맡기신 일")]
    notices = [n["title"] for n in client.get(OUTBOX_URL).json()["items"]]
    return said, [title for title in notices if "맡긴 일" in title]


@pytest.mark.parametrize("step", ["add_message", "move_task_messages", "update_task", "add_outbox"])
def test_a_result_is_told_once_even_if_the_database_drops_while_saving_it(
    assistant, monkeypatch, step
):
    monkeypatch.setattr("app.main.STORE_RETRY_SECONDS", 0.02)
    client, *_ = assistant([START, text_reply("시작했어요")], [text_reply("A 가 가장 쌉니다")])
    store = client.app.state.runtime.store
    at_saving(monkeypatch, store, step, disconnect(store, times=2))
    ask(client)
    wait_until_idle(client)
    assert [job["status"] for job in jobs(client)] == ["completed"]
    assert told(client) == (
        ["맡기신 일을 마쳤습니다: 청소기 비교\n\nA 가 가장 쌉니다"], ["맡긴 일을 마쳤어요"]
    )


@pytest.mark.parametrize("lose", [lose_answer, commit_late])
@pytest.mark.parametrize(
    ("starts", "status", "notice"),
    [(True, "completed", "맡긴 일을 마쳤어요"), (False, "failed", "맡긴 일을 끝내지 못했어요")],
)
def test_a_saved_result_is_not_saved_again_when_only_the_answer_was_lost(
    assistant, monkeypatch, lose, starts, status, notice
):
    monkeypatch.setattr("app.main.STORE_RETRY_SECONDS", 0.02)
    client, *_ = assistant([START, text_reply("시작했어요")], [text_reply("A 가 가장 쌉니다")])
    runtime = client.app.state.runtime
    ensure, publish = runtime.store.ensure_conversation, runtime.publish
    live = []

    async def ensure_or_fail(conversation_id):
        if conversation_id != MAIN_CONVERSATION_ID and not starts:
            raise RuntimeError("일을 시작하지 못함")
        return await ensure(conversation_id)

    async def watched(kind, data):
        if "맡기신 일" in data.get("text", "") or "맡긴 일" in str(data.get("notification")):
            live.append(kind)
        await publish(kind, data)

    monkeypatch.setattr(runtime.store, "ensure_conversation", ensure_or_fail)
    monkeypatch.setattr(runtime, "publish", watched)
    lose(monkeypatch, runtime.store)
    ask(client)
    wait_until_idle(client)
    assert [job["status"] for job in jobs(client)] == [status]
    said, notices = told(client)
    assert len(said) == 1 and notices == [notice]
    assert live == ["chat.completed", "notification.created"]


@pytest.mark.parametrize("step", ["add_message", "update_task", "add_outbox"])
def test_a_failure_is_told_once_even_if_the_database_drops_while_telling(
    assistant, monkeypatch, step
):
    monkeypatch.setattr("app.main.STORE_RETRY_SECONDS", 0.02)
    client, *_ = assistant([START, text_reply("시작했어요")], [text_reply("끝")])
    store = client.app.state.runtime.store
    ensure = store.ensure_conversation

    async def broken(conversation_id):
        if conversation_id != MAIN_CONVERSATION_ID:
            raise RuntimeError("일을 시작하지 못함")
        return await ensure(conversation_id)

    monkeypatch.setattr(store, "ensure_conversation", broken)
    at_saving(monkeypatch, store, step, disconnect(store, times=2))
    ask(client)
    wait_until_idle(client)
    (job,) = jobs(client, "failed")
    assert told(client) == (
        [f"맡기신 일을 끝내지 못했습니다: 청소기 비교\n\n{job['error']}"], ["맡긴 일을 끝내지 못했어요"]
    )


@pytest.mark.parametrize("step", ["move_task_messages", "update_task", "add_outbox"])
def test_a_restart_while_saving_leaves_one_ending(assistant, monkeypatch, step):
    client, *_ = assistant([START, text_reply("시작했어요")], [text_reply("A 가 가장 쌉니다")])
    runtime = client.app.state.runtime
    stopped = asyncio.Event()

    async def hang():
        if not stopped.is_set():
            stopped.set()
            await asyncio.Event().wait()

    at_saving(monkeypatch, runtime.store, step, hang)
    ask(client)
    client.portal.call(asyncio.wait_for, stopped.wait(), 5)
    client.portal.call(_restart, runtime)
    (job,) = jobs(client)
    said, notices = told(client)
    assert len(said) == len(notices) == 1
    assert said[0].startswith("맡기신 일을 끝내지 못했습니다") is (job["status"] == "failed")


def test_a_job_can_end_while_its_chat_is_being_deleted(assistant):
    """대화를 지우는 쪽과 다른 순서로 잠그면 서로 기다리다 한쪽이 실패한다."""
    client, *_ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("slow"), text_reply("A 가 가장 쌉니다")]
    )
    store = client.app.state.runtime.store
    if not isinstance(store, PostgresStore):
        pytest.skip("메모리 저장소에는 잠금이 없다")
    ran, release = add_gate(client)
    locked = asyncio.Event()

    async def delete_slowly():
        async with store.atomic():
            await store.pool.execute(
                "SELECT 1 FROM conversations WHERE id = $1 FOR UPDATE", MAIN_CONVERSATION_ID
            )
            locked.set()
            await asyncio.sleep(0.5)
            return await store.delete_conversation(MAIN_CONVERSATION_ID)

    ask(client)
    while not ran:
        time.sleep(0.02)
    deleting = client.portal.start_task_soon(delete_slowly)
    client.portal.call(asyncio.wait_for, locked.wait(), 5)
    release()
    assert deleting.result(5) is not None
    wait_until_idle(client)
    assert [job["status"] for job in jobs(client)] == ["completed"]


def test_a_second_restart_still_warns_that_an_approved_action_may_be_done(assistant, monkeypatch):
    """미확인이라고만 적고 다시 멈췄어도, 멈출 때 하던 일이 이미 됐을 수 있다고 알린다."""
    client, *_ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("press_button"), tool_reply("send_mail")]
    )
    runtime = client.app.state.runtime
    sending, stopped = asyncio.Event(), asyncio.Event()

    async def press(arguments):
        raise ToolUnsure("눌렀는지 알 수 없습니다")

    async def send(arguments):
        sending.set()
        await asyncio.Event().wait()

    async def hang():
        if not stopped.is_set():
            stopped.set()
            await asyncio.Event().wait()

    async def stop_while_recovering():
        recovering = asyncio.create_task(_recover_tasks(runtime))
        await asyncio.wait_for(stopped.wait(), 5)
        recovering.cancel()
        await asyncio.wait({recovering})

    add_tool(client, "press_button", press, RiskLevel.HIGH)
    add_tool(client, "send_mail", send, RiskLevel.HIGH)
    ask(client)
    for _ in range(2):
        (job,) = wait_for_job(client, "waiting_approval")
        decide(client, job["approval_id"], "approve")
    client.portal.call(asyncio.wait_for, sending.wait(), 5)
    client.portal.call(runtime.stop_background_tasks)
    at_saving(monkeypatch, runtime.store, "add_outbox", hang)
    client.portal.call(stop_while_recovering)
    assert told(client) == ([], [])
    client.portal.call(_recover_tasks, runtime)
    (said,), notices = told(client)
    assert "승인된 작업(send_mail)" in said and "이미 실행됐을 수 있어" in said
    assert notices == ["맡긴 일을 끝내지 못했어요"]


def test_a_broken_record_does_not_keep_the_place_of_a_job(assistant, monkeypatch):
    """연결과 상관없는 오류는 다시 해도 같으므로 되풀이하지 않는다."""
    monkeypatch.setattr("app.main.STORE_RETRY_SECONDS", 0.02)
    client, *_ = assistant(
        [START, text_reply("시작했어요")] * 2, [text_reply("끝")], job_max_running=1
    )
    store = client.app.state.runtime.store
    get_task = store.get_task

    async def broken(task_id, **options):
        task = await get_task(task_id, **options)
        if task.kind == "background":
            if isinstance(store, PostgresStore):
                await store.pool.fetchval("SELECT $1::int", "숫자가 아님")
            raise ValueError("읽을 수 없는 태스크")
        return task

    with monkeypatch.context() as patch:
        patch.setattr(store, "get_task", broken)
        ask(client)
        wait_until_idle(client)
    ask(client)
    wait_for_job(client, "completed")


@pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)
def test_jobs_leave_the_pages_of_the_chat_alone(assistant, shop):  # noqa: F811
    visit = tool_reply("browser_visit", json.dumps({"url": shop[0]}))
    starts = [START, text_reply("시작했어요")] * 2
    client, sent, job_sent = assistant(
        [visit, text_reply("열었어요"), *starts, tool_reply("browser_look"), text_reply("네"), visit,
         text_reply("네")],
        # 두 일이 함께 기다리다가 거의 동시에 연다.
        [tool_reply("ready"), tool_reply("ready"), visit, visit, tool_reply("slow"), tool_reply("slow"),
         text_reply("끝")],
    )
    runtime = client.app.state.runtime
    reader = runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    ready, go = add_gate(client, "ready")
    ran, release = add_gate(client)
    for _ in range(3):
        ask(client, "시험 가게")
    while len(ready) < 2:
        time.sleep(0.02)
    pages = runtime.browser_sessions._sessions
    page = pages[MAIN_CONVERSATION_ID].page
    go()
    while len(ran) < 2:
        time.sleep(0.02)
    # 하나만 열고 다른 일은 거절된다. 채팅의 페이지는 그대로다.
    results = [body["messages"][-1]["content"] for body in job_sent[-2:]]
    assert sorted("다른 맡긴 일이 브라우저를 쓰고 있어" in text for text in results) == [False, True]
    assert len(pages) == 2 and pages[MAIN_CONVERSATION_ID].page is page
    ask(client, "다시 봐 줘")
    assert "시험 가게" in sent[-1]["messages"][-1]["content"]
    # 두 일이 도는 동안에도 채팅은 새로 열 수 있다.
    client.portal.call(runtime.browser_sessions.close_conversation, MAIN_CONVERSATION_ID)
    ask(client, "다시 열어 줘")
    assert "시험 가게" in sent[-1]["messages"][-1]["content"]
    release()
    wait_for_job(client, "completed", 2)
    wait_until_idle(client)
    assert list(pages) == [MAIN_CONVERSATION_ID]


def test_a_waiting_job_can_be_canceled_without_ever_running(assistant):
    client, _, job_sent = assistant(
        [START, text_reply("시작했어요")] * 2, [tool_reply("slow"), text_reply("끝")], job_max_running=1
    )
    ran, release = add_gate(client)
    ask(client)
    while not ran:
        time.sleep(0.02)
    ask(client)
    (waiting,) = jobs(client, "queued")
    client.portal.call(_cancel, client.app.state.runtime, waiting["id"])
    release()
    wait_for_job(client, "completed")
    wait_until_idle(client)
    assert len(job_sent) == 2 and [t["status"] for t in jobs(client)] == ["canceled", "completed"]


@pytest.mark.parametrize("read_first", [True, False])
def test_a_job_inherits_the_distrust_of_its_conversation(assistant, read_first):
    first = [tool_reply("read_page")] if read_first else []
    client, _, _ = assistant(
        [*first, START, text_reply("시작했어요")], [tool_reply("remember"), text_reply("끝")]
    )
    add_tool(client, "read_page", returns_untrusted=True)
    add_tool(client, "remember", changes=True, confirm_after_untrusted=True)
    ask(client)
    wait_for_job(client, "waiting_approval" if read_first else "completed")


def test_the_instructions_of_a_job_are_not_what_the_user_said(assistant):
    """지시는 모델이 쓴 글이다. 외부 글을 읽은 뒤에는 지시에 적힌 일이어도 승인을 묻는다."""
    order = {"title": "식단", "instructions": "페이지를 읽고 채식을 한다고 기억해"}
    client, _, _ = assistant(
        [tool_reply("start_background_job", json.dumps(order)), text_reply("시작했어요")],
        [tool_reply("read_page"), tool_reply("remember", '{"fact": "채식을 한다"}'), text_reply("끝")],
    )
    add_tool(client, "read_page", returns_untrusted=True)
    options = {"changes": True, "confirm_after_untrusted": True}
    add_tool(client, "remember", from_user=("fact",), asked_with="기억", **options)
    ask(client)
    wait_for_job(client, "waiting_approval")


@pytest.mark.parametrize("read", [True, False])
def test_the_conversation_distrusts_a_result_made_from_outside_text(assistant, read):
    page = json.dumps({"url": "https://shop.example/a", "links": [{"url": "https://shop.example/b"}]})

    async def read_page(arguments):
        return page

    client, sent, _ = assistant(
        [START, text_reply("시작했어요"), tool_reply("remember"), text_reply("네")],
        [*([tool_reply("read_page")] if read else []), text_reply("https://shop.example/b 가 쌉니다")],
    )
    add_tool(client, "read_page", read_page, returns_untrusted=True)
    add_tool(client, "remember", changes=True, confirm_after_untrusted=True)
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    # 읽은 글은 대화에 쌓지 않는다. 결과에 적은 링크만 남겨 이어지는 대화에서 바로 열 수 있게 한다.
    records = [t for t in messages(client, conversation_id, "tool") if "start_background" not in t]
    link = '{"title": "청소기 비교", "links": [{"url": "https://shop.example/b"}]}'
    assert records == ([f"background_job: {link}"] if read else [])
    ask(client, "기억해 줘", conversation_id, "waiting_approval" if read else "completed")


def test_a_job_that_needs_an_answer_stops_with_the_question(assistant):
    question = "예산은 얼마까지인가요?"
    client, _, job_sent = assistant(
        [START, text_reply("시작했어요")],
        [tool_reply("ask_user", json.dumps({"question": question})), text_reply("세 곳을 찾았습니다")],
    )
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    head = "맡기신 일을 하다가 여쭤볼 것이 있어 멈췄습니다: 청소기 비교"
    assert messages(client, conversation_id)[-1] == f"{head}\n\n{question}\n\n세 곳을 찾았습니다"
    note = last_notice(client)
    assert (note["title"], note["body"]) == ("물어볼 것이 있어요", f"청소기 비교: {question}")
    # 묻는 것만으로는 외부 글을 읽은 것이 되지 않는다.
    assert len(messages(client, conversation_id, "tool")) == 1


def listed(client):
    return client.get("/api/v1/jobs").json()["items"]


def test_the_list_points_to_the_result_in_the_conversation(assistant):
    """목록에서 누르면 채팅의 그 결과로 간다. 한 줄로는 제목과 표보다 문장을 보인다."""
    report = "## 결과\n\n| 제품 | 무게 |\n|---|---|\n| A | 1kg |\n\n**A** 가 가장 가볍습니다.\n\n나머지는 비슷합니다."
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("slow"), text_reply(report)]
    )
    ran, release = add_gate(client)
    conversation_id = ask(client)
    wait_for_call(ran)
    (doing,) = listed(client)
    assert (doing["title"], doing["status"], doing["steps"]) == ("청소기 비교", "running", ["slow"])
    assert doing["line"] is doing["message_id"] is None
    release()
    wait_until_idle(client)
    (done,) = listed(client)
    page = client.get(f"/api/v1/conversations/{conversation_id}/messages").json()["items"]
    assert page[-1]["text"] == f"맡기신 일을 마쳤습니다: 청소기 비교\n\n{report}"
    assert (done["status"], done["message_id"]) == ("completed", page[-1]["id"])
    assert (done["line"], done["asks"], done["steps"]) == ("**A** 가 가장 가볍습니다.", False, [])


def test_the_list_tells_a_question_a_failure_and_a_stop_apart(assistant):
    question = "예산은 얼마까지인가요?"
    asked = tool_reply("ask_user", json.dumps({"question": question}))
    client, _, _ = assistant(
        [START, text_reply("시작했어요")] * 3,
        [asked, text_reply("세 곳을 찾았습니다"), tool_reply("slow")],
        job_max_steps=2,
    )
    ran, release = add_gate(client)
    ask(client)
    wait_until_idle(client)
    ask(client)
    wait_for_call(ran)
    client.post(f"/api/v1/tasks/{listed(client)[0]['id']}/cancel")
    wait_until_idle(client)
    release()
    ask(client)
    wait_until_idle(client)
    failed, stopped, asks = listed(client)
    assert (asks["status"], asks["asks"], asks["line"]) == ("completed", True, question)
    assert (stopped["status"], stopped["asks"], stopped["line"]) == ("canceled", False, None)
    assert (failed["status"], failed["asks"]) == ("failed", False)
    page = client.get("/api/v1/conversations/conv_main/messages").json()["items"]
    texts = {m["id"]: m["text"] for m in page}
    assert texts[stopped["message_id"]].startswith("맡기신 일을 멈췄습니다: 청소기 비교")
    assert texts[failed["message_id"]].startswith("맡기신 일을 끝내지 못했습니다: 청소기 비교")
    assert failed["line"] and failed["line"] in texts[failed["message_id"]]


@pytest.mark.parametrize(("error", "left"), [
    (None, "승인하지 않아 하지 않음"), (ToolError, "하지 못함"), (ToolUnsure, "됐는지 확인하지 못함"),
])
def test_the_list_does_not_call_a_job_done_when_the_record_says_otherwise(assistant, error, left):
    """모델은 다 했다고 적었어도, 실행 기록에 못 한 일이 있으면 그 줄을 보인다."""
    client, _, _ = assistant(
        [START, text_reply("시작했어요")],
        [tool_reply("mail"), tool_reply("cart"), text_reply("메일을 보내고 장바구니에 담았습니다.")],
    )

    async def fail(arguments):
        raise error("응답이 없습니다")

    add_tool(client, "mail", risk=RiskLevel.HIGH, changes=True)
    add_tool(
        client, "cart", fail if error else None, RiskLevel.LOW if error else RiskLevel.HIGH, changes=True
    )
    ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    if error is None:
        while not (asked := client.get("/api/v1/approvals?status=pending").json()["items"]):
            time.sleep(0.02)
        decide(client, asked[0]["id"], "reject")
    wait_until_idle(client)
    (done,) = listed(client)
    assert (done["status"], done["undone"], done["line"]) == ("completed", True, f"⚠️ cart: {left}")


@pytest.mark.parametrize(("asks", "title"), [
    (False, "맡긴 일이 끝났어요. 못 한 일이 있어요"),
    (True, "물어볼 것이 있어요"),
])
def test_the_notice_does_not_call_a_job_done_when_something_is_left(assistant, asks, title):
    """모델은 다 했다고 적었어도 알림의 제목이 못 한 일을 알린다. 물어보고 멈췄으면 물은 것이 먼저다."""
    question = [tool_reply("ask_user", json.dumps({"question": "예산은 얼마까지인가요?"}))] if asks else []
    said = text_reply("메일을 보내고 장바구니에 담았습니다.")
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("mail"), tool_reply("cart"), *question, said]
    )

    async def fail(arguments):
        raise ToolError("응답이 없습니다")

    add_tool(client, "mail", changes=True)
    add_tool(client, "cart", fail, changes=True)
    ask(client)
    wait_until_idle(client)
    note = last_notice(client)
    assert (note["kind"], note["title"]) == ("chat_completed", title)


@pytest.mark.parametrize(("failing", "title", "line"), [
    (True, "맡긴 일이 끝났어요. 못 한 일이 있어요", "⚠️ cart: 하지 못함"),
    (False, "맡긴 일을 마쳤어요", "✅ mail: 승인 후 실행됨"),
])
def test_the_notice_says_what_is_left_when_the_answer_is_empty(assistant, failing, title, line):
    """답이 비었으면 결과의 머리("맡기신 일을 마쳤습니다")가 아니라 목록에 보이는 줄을 알린다."""
    cart = [tool_reply("cart")] if failing else []
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [tool_reply("mail"), *cart, text_reply(""), text_reply("")]
    )

    async def fail(arguments):
        raise ToolError("응답이 없습니다")

    add_tool(client, "mail", risk=RiskLevel.HIGH, changes=True)
    add_tool(client, "cart", fail, changes=True)
    conversation_id = ask(client)
    (job,) = wait_for_job(client, "waiting_approval")
    decide(client, job["approval_id"], "approve")
    wait_until_idle(client)
    note = last_notice(client)
    assert (note["title"], note["body"]) == (title, f"청소기 비교: {line}")
    assert [job["line"] for job in listed(client)] == [line]
    head = "맡기신 일이 끝났습니다. 못 한 일이 있습니다" if failing else "맡기신 일을 마쳤습니다"
    assert messages(client, conversation_id)[-1].startswith(f"{head}: 청소기 비교\n\n[실행 기록]\n")


@pytest.mark.parametrize("before", ["", "A 가 가장 가볍습니다."])
def test_the_list_does_not_call_a_job_done_when_nothing_was_answered(assistant, before):
    """툴을 부르기 전에 쓴 글이 있으면 버리지 않고 결과에 남긴다."""
    client, _, _ = assistant(
        [START, text_reply("시작했어요")], [say_then_use(before, "look"), text_reply(""), text_reply("")]
    )
    add_tool(client, "look")
    conversation_id = ask(client)
    wait_until_idle(client)
    (job,) = listed(client)
    assert (job["status"], job["undone"], job["line"]) == ("failed", False, NO_ANSWER)
    told = ["맡기신 일을 끝내지 못했습니다: 청소기 비교", NO_ANSWER, before]
    assert messages(client, conversation_id)[-1] == "\n\n".join(filter(None, told))
    assert last_notice(client)["title"] == "맡긴 일을 끝내지 못했어요"


@pytest.mark.parametrize(("body", "undone", "line"), [
    (f"{NOTHING_DONE} 아래를 보세요.\n\n보냈습니다.", True, f"{NOTHING_DONE} 아래를 보세요."),
    (f"{NO_ALERT}\n\n지금은 30만 원입니다. 매일 확인해서 내려가면 알려 드리겠습니다.", True, NO_ALERT),
    (f"{NOTHING_RECEIVED} 아래를 보세요.\n\n붙였습니다.", True, f"{NOTHING_RECEIVED} 아래를 보세요."),
    (f"기록에 없습니다.\n\n{NOT_SEARCHED}", True, NOT_SEARCHED),
    (f"A 가 가볍고\n\n{ANSWER_CUT}", True, ANSWER_CUT),
    (f"표입니다.\n\n{FILE_MADE}\n\n[실행 기록]\n✅ 메일: 승인 후 실행됨", True, FILE_MADE),
    ("보냈습니다.\n\n[실행 기록]\n✅ 메일: 승인 후 실행됨", False, "보냈습니다."),
    ("[실행 기록]\n✅ 메일: 승인 후 실행됨", False, "✅ 메일: 승인 후 실행됨"),
    ("⚠️ 비가 옵니다.", False, "⚠️ 비가 옵니다."),
])
def test_the_list_believes_the_server_over_the_answer(client, body, undone, line):
    store = client.app.state.runtime.store

    async def fill():
        main = await store.ensure_conversation(MAIN_CONVERSATION_ID)
        task = await store.create_task(kind="background", conversation_id=main, title="일")
        await store.update_task(task.id, status="completed", result=f"맡기신 일을 마쳤습니다: 일\n\n{body}")

    client.portal.call(fill)
    (job,) = listed(client)
    assert (job["undone"], job["line"]) == (undone, line)


def test_the_list_keeps_what_is_not_finished_and_leaves_out_the_rest(client):
    """오래 기다리는 일이 그 뒤에 끝난 일에 밀려 빠지지 않는다. 채팅의 답과 지운 대화의 일은 없다."""
    store = client.app.state.runtime.store

    async def fill():
        main = await store.ensure_conversation(MAIN_CONVERSATION_ID)
        other = await store.ensure_conversation(None)
        waiting = await store.create_task(kind="background", conversation_id=main, title="기다림")
        await store.update_task(waiting.id, status="waiting_approval")
        for number in range(60):
            task = await store.create_task(kind="background", conversation_id=main, title=f"일 {number}")
            await store.update_task(task.id, status="completed", result=f"마쳤습니다\n\n결과 {number}")
        chatted = await store.create_task(kind="chat", conversation_id=main, title="채팅")
        await store.update_task(chatted.id, status="completed", result="답")
        gone = await store.create_task(kind="background", conversation_id=other, title="지운 일")
        await store.update_task(gone.id, status="completed", result="마쳤습니다\n\n비밀")
        await store.delete_conversation(other)

    client.portal.call(fill)
    items = listed(client)
    assert [item["title"] for item in items] == ["기다림", *(f"일 {n}" for n in range(59, 10, -1))]
    assert items[1]["line"] == "결과 59"
    client.portal.call(store.delete_conversation, MAIN_CONVERSATION_ID)
    assert listed(client) == []


def test_a_job_does_nothing_more_after_asking(assistant):
    question = "예산은 얼마까지인가요?"
    client, _, job_sent = assistant(
        [START, text_reply("시작했어요")],
        [tool_reply("ask_user", json.dumps({"question": question})), tool_reply("mail"), text_reply("끝")],
    )
    ran = []

    async def send(arguments):
        ran.append(arguments)

    add_tool(client, "mail", send, RiskLevel.HIGH)
    ask(client)
    wait_for_job(client, "completed")
    assert "mail" in offered(job_sent[0]) and offered(job_sent[1]) == {"ask_user"}
    assert ran == [] and client.get("/api/v1/approvals").json()["items"] == []


def test_a_schedule_does_not_hand_off_its_work(assistant):
    client, sent, _ = assistant([text_reply("맑음")], [text_reply("끝")])
    body = {"title": "날씨", "prompt": "날씨", "schedule_type": "daily", "daily_time": "09:00"}
    schedule = client.post(SCHEDULES_URL, json=body).json()
    run = client.post(f"{SCHEDULES_URL}/{schedule['id']}/run").json()
    wait_for_task(client, run["task_id"], "completed")
    assert not set(JOB_TOOLS) & offered(sent[0])
    assert JOB_RULE not in sent[0]["messages"][0]["content"]


async def _moved(store):
    work, home = [await store.ensure_conversation(None) for _ in range(2)]
    task = await store.create_task(kind="background", conversation_id=work, title="일")
    await store.add_message(work, "user", "지시", task_id=task.id)
    await store.add_message(work, "tool", "read: 글", task_id=task.id)
    await store.add_message(home, "user", "그사이 한 말")
    await store.add_message(work, "assistant", "결과", task_id=task.id)
    await store.create_approval(
        approval_id="apr_1",
        task_id=task.id,
        conversation_id=work,
        tool_name="mail",
        summary="메일",
        risk=RiskLevel.HIGH,
        arguments={},
        ttl_seconds=300,
    )
    await store.move_task_messages(task.id, home)
    await store.delete_conversation(work)
    page, _ = await store.list_messages(home)
    moved = {(await store.get_task(task.id)).conversation_id}
    moved.add((await store.get_approval("apr_1")).conversation_id)
    return [(m.role, m.text, m.conversation_id == home) for m in page], moved == {home}


def test_moving_keeps_the_order_and_leaves_the_instructions_behind(client):
    said, moved = client.portal.call(_moved, client.app.state.runtime.store)
    assert said == [
        ("tool", "read: 글", True), ("user", "그사이 한 말", True), ("assistant", "결과", True)
    ]
    assert moved


async def _merged(store):
    """결과를 저장하고 옮기기 전에 꺼졌다."""
    await store.ensure_conversation(MAIN_CONVERSATION_ID)
    task = await store.create_task(
        kind="background", conversation_id=MAIN_CONVERSATION_ID, title="일"
    )
    work = await store.ensure_conversation(None)
    await store.add_message(work, "user", "지시", task_id=task.id)
    await store.add_message(MAIN_CONVERSATION_ID, "user", "그사이 한 말")
    await store.add_message(work, "tool", "background_job: {}", task_id=task.id)
    await store.add_message(work, "assistant", "결과", task_id=task.id)
    assert await store.merge_conversations(MAIN_CONVERSATION_ID) == 1
    page, _ = await store.list_messages(MAIN_CONVERSATION_ID)
    return [(m.role, m.text) for m in page]


def test_merging_after_a_restart_leaves_the_instructions_behind(client):
    assert client.portal.call(_merged, client.app.state.runtime.store) == [
        ("user", "그사이 한 말"), ("tool", "background_job: {}"), ("assistant", "결과")
    ]


def test_the_instructions_never_become_the_words_of_the_user(assistant):
    client, sent, _ = assistant(
        [START, text_reply("시작했어요"), text_reply("[]")], [tool_reply("slow"), text_reply("끝")]
    )
    ran, _ = add_gate(client)
    runtime = client.app.state.runtime
    ask(client)
    while not ran:
        time.sleep(0.02)
    search = runtime.tools.get("memory_search").handler
    found = client.portal.call(search, {"query": "비교해"})
    assert "청소기 세 개 비교해 줘" in found and "세 곳을" not in found
    # 하는 도중에 서버가 꺼졌다 켜지면 일하던 대화도 하나로 합쳐진다.
    client.portal.call(runtime.store.merge_conversations, MAIN_CONVERSATION_ID)
    assert messages(client, MAIN_CONVERSATION_ID) == ["청소기 세 개 비교해 줘", "시작했어요"]
    tidy(client)
    learned = str(sent[-1]["messages"])
    assert "청소기 세 개 비교해 줘" in learned and "세 곳을" not in learned


async def _interrupted_jobs(runtime):
    """서버가 꺼지기 전에 하던 일, 기다리던 일, 승인을 기다리던 일. 켤 때처럼 합치고 정리한다."""
    store = runtime.store
    conversation_id = await store.ensure_conversation(MAIN_CONVERSATION_ID)
    for title in ("하던 일", "기다리던 일", "승인을 기다리던 일"):
        task = await store.create_task(
            kind="background", conversation_id=conversation_id, title=title
        )
        if title == "기다리던 일":
            continue
        await store.update_task(task.id, status="running")
        work = await store.ensure_conversation(None)
        await store.add_message(work, "user", "지시", task_id=task.id)
        approval = await store.create_approval(
            approval_id=f"apr_{task.id}",
            task_id=task.id,
            conversation_id=conversation_id,
            tool_name="mail",
            summary="메일 보내기",
            risk=RiskLevel.HIGH,
            arguments={},
            ttl_seconds=300,
        )
        if title == "하던 일":
            await store.decide_approval(approval.id, "approve")
            await store.start_execution(approval.id)
            await store.finish_execution(approval.id, "succeeded")
            await store.update_task(task.id, status="running")
    await store.merge_conversations(MAIN_CONVERSATION_ID)
    await _recover_tasks(runtime)
    return conversation_id, await store.list_approvals(ApprovalStatus.PENDING)


def test_jobs_stopped_by_a_restart_are_reported_and_not_repeated(assistant):
    client, _, job_sent = assistant([text_reply("네")], [text_reply("끝")])
    conversation_id, pending = client.portal.call(_interrupted_jobs, client.app.state.runtime)
    wait_until_idle(client)
    assert [t["status"] for t in jobs(client)] == ["failed"] * 3
    said = messages(client, conversation_id)
    assert len(said) == 3 and all("서버가 다시 시작돼 멈췄습니다" in text for text in said)
    (done,) = [text for text in said if "승인받아 실행한 일" in text]
    assert done.startswith("맡기신 일을 끝내지 못했습니다: 하던 일") and "메일 보내기" in done
    assert pending == [] and job_sent == []
    assert [c["id"] for c in client.get("/api/v1/conversations").json()["items"]] == [conversation_id]
    assert len(client.get(OUTBOX_URL).json()["items"]) == 3


@needs_postgres
def test_a_database_made_before_jobs_accepts_them(database_url):
    async def downgrade_then_reapply():
        conn = await asyncpg.connect(database_url)
        try:
            await conn.execute(
                "ALTER TABLE tasks DROP CONSTRAINT tasks_kind_check;"
                "ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check"
                " CHECK (kind IN ('chat', 'tool', 'approval'))"
            )
            await conn.execute(SCHEMA.read_text(encoding="utf-8"))
        finally:
            await conn.close()

    asyncio.run(downgrade_then_reapply())
    for _ in range(2):
        with build_client(store="postgres", database_url=database_url) as client:
            store = client.app.state.runtime.store
            client.portal.call(_create_job, store)


async def _create_job(store):
    assert (await store.create_task(kind="background", title="일")).kind == "background"

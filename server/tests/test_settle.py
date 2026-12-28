"""됐는지 모르는 채 끝난 일을 사용자가 "됐음", "안 됐음" 으로 매듭짓는다. 서버가 스스로 다시 하지는 않는다."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app import main
from app.approvals import USER_SETTLED
from app.main import CANNOT_ASK_AGAIN
from app.schemas import RiskLevel
from app.settling import NAME, UNSURE_HEADER
from app.store import MAIN_CONVERSATION_ID
from app.tools.memory import asking_message_id
from app.tools.registry import FIRST_MAY_BE_DONE, Card, Line, Plain, ToolError, ToolUnsure
from app.tools.schedules import asked_at

from .conftest import TOKEN, build_client, needs_postgres
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_approval_wait import (
    BRIEFING,
    add_mail,
    cards,
    lasts,
    needs_chromium,
    save_steps,
    shopping,
    wait_for_cards,
)
from .test_background_jobs import START, add_tool, offered, wait_for_job
from .test_background_jobs import assistant as with_jobs  # noqa: F401
from .test_browser_session import browser, shop  # noqa: F401
from .test_conditional_schedules import run_due
from .test_google_calendar import ACCOUNT, attach, open_link
from .test_google_calendar import SETTINGS as GOOGLE
from .test_google_mail import KIM, NOTE, google, part  # noqa: F401
from .test_resume import assistant, notices, restart  # noqa: F401
from .test_runtime import decide, receive_until, wait_for_task, wait_until_idle
from .test_scheduler import create_schedule

MAIL = '{"to": "kim@example.com"}'
ASKED_AGAIN = f"김대리에게 메일 보내기\n{FIRST_MAY_BE_DONE}"
SAID = "됐는지 확인하지 못했습니다. 이미 됐을 수 있어 다시 하지 않았습니다. 확인해 보고 됐는지 알려 주세요."


def settle(client, approval_id, done):
    return client.post(f"/api/v1/approvals/{approval_id}/settle", json={"done": done})


def unsure(client):
    return client.get("/api/v1/approvals", params={"execution": "unknown"}).json()["items"]


def talk_of(client):
    """대화에 보이는 글. 앱처럼 어느 태스크의 답인지도 함께 본다."""
    items = client.get(f"/api/v1/conversations/{MAIN_CONVERSATION_ID}/messages").json()["items"]
    return [(m["task_id"], m["text"]) for m in items if m["role"] == "assistant"]


def told(body):
    """모델에 보낸 이번 말."""
    return body["messages"][-1]["content"]


def lose_first(client, name="mail", lost=None, **options):
    """처음 한 번은 했는지 모르게 끝나고 그 뒤에는 되는 메일."""
    ran = []

    async def mail(arguments):
        ran.append(arguments)
        if len(ran) == 1:
            raise lost or ConnectionError("응답 끊김")
        return "보냈습니다"

    add_mail(client)
    options = {"risk": RiskLevel.HIGH, "describe": lambda a: "김대리에게 메일 보내기", **options}
    add_tool(client, name, mail, **options)
    return ran


@pytest.fixture
def lost(assistant):  # noqa: F811
    """승인받은 메일이 갔는지 모르게 끝난 대화. (클라이언트, 모델에 보낸 것, 보낸 메일, 그 승인) 을 돌려준다."""

    def start(*replies, **options):
        client, sent = assistant(tool_reply("mail", MAIL), *(replies or [text_reply("네")]))
        ran = lose_first(client, **options)
        accepted = chat(client, "김대리에게 늦는다고 메일 보내 줘")
        task = wait_for_task(client, accepted["task_id"], "waiting_approval")
        decide(client, task["approval_id"], "approve")
        wait_for_task(client, accepted["task_id"], "failed")
        wait_until_idle(client)
        return client, sent, ran, task["approval_id"]

    return start


def test_the_answer_stays_in_the_chat_and_the_app_is_told(assistant):  # noqa: F811
    client, _ = assistant(tool_reply("mail", MAIL), text_reply("네"))
    ran = lose_first(client)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, "김대리에게 메일 보내 줘")
        approval_id = wait_for_task(client, accepted["task_id"], "waiting_approval")["approval_id"]
        decide(client, approval_id, "approve")
        events = receive_until(ws, "error")
    kinds = [e["type"] for e in events]
    updated = kinds.index("approval.updated")
    assert events[updated]["data"]["approval"]["execution"] == "unknown"
    # 앱은 답이 보일 때 이미 단추를 띄울 일인 것을 안다.
    assert updated < kinds.index("chat.completed") and len(ran) == 1
    assert talk_of(client) == [(accepted["task_id"], f"김대리에게 메일 보내기\n{SAID}")]
    (item,) = unsure(client)
    assert (item["id"], item["task_id"]) == (approval_id, accepted["task_id"])
    assert item["settled"] is None
    assert "미확인" in client.get(f"/api/v1/tasks/{accepted['task_id']}").json()["error"]


def test_done_only_changes_the_record(lost):
    client, sent, ran, approval_id = lost()
    before = talk_of(client)
    done = settle(client, approval_id, True)
    assert done.status_code == 200
    # 서버가 본 결과를 됐다고 덮지 않는다.
    assert (done.json()["execution"], done.json()["settled"]) == ("unknown", "done")
    assert settle(client, approval_id, True).json() == done.json()
    assert settle(client, approval_id, False).status_code == 409
    assert unsure(client) == [done.json()] and cards(client) == []
    assert talk_of(client) == before and len(ran) == 1
    log = client.portal.call(client.app.state.runtime.store.list_audit)
    assert [e["detail"] for e in log if e["action"] == "approval.settled"] == [{"settled": "done"}]

    chat(client, "내일 뭐 하지?")
    wait_until_idle(client)
    assert NAME not in offered(sent[-1]) and UNSURE_HEADER not in told(sent[-1])
    assert f"{USER_SETTLED}김대리에게 메일 보내기 → 됐음" in told(sent[-1])
    assert SAID not in str(sent[-1]["messages"]), "안내를 비서의 답으로 보내면 다음 답이 따라 한다"


def test_not_done_asks_with_a_new_card_and_does_it_once(lost):
    client, sent, ran, approval_id = lost()
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        assert settle(client, approval_id, False).json()["settled"] == "not_done"
        events = receive_until(ws, "approval.requested")
    assert "approval.updated" in [e["type"] for e in events]
    (card,) = cards(client)
    assert card["id"] != approval_id and card["summary"] == ASKED_AGAIN
    assert card["arguments"] == json.loads(MAIL) and card["risk"] == "high"
    assert lasts(card) == 12 * 3600 and len(ran) == 1
    # 다시 눌러도 카드는 하나다.
    assert settle(client, approval_id, False).status_code == 200
    assert settle(client, approval_id, True).status_code == 409
    assert len(cards(client)) == 1

    decide(client, card["id"], "approve")
    wait_for_task(client, card["task_id"], "completed")
    wait_until_idle(client)
    assert ran == [json.loads(MAIL)] * 2 and len(sent) == 1, "모델이 글을 새로 쓰지 않는다"
    assert talk_of(client)[-1][1].startswith("승인하신 일을 했습니다: 김대리에게 메일 보내기\n\n")
    assert unsure(client)[0]["settled"] == "not_done"


@pytest.mark.parametrize("checked", [False, True])
def test_the_new_card_says_it_first_in_plain_words(lost, checked):
    """앱은 card 가 있으면 summary 를 보이지 않는다."""

    def plain(arguments, note=""):
        return Plain(("메일이 나감",), (Line("받는 사람", arguments["to"] + note, ("to",)),))

    async def check(arguments):
        return Card("김대리에게 메일 보내기", plain=plain(arguments, " (처음 보내는 주소)"))

    client, _, ran, approval_id = lost(plain=plain, check=check if checked else None)
    first = client.get(f"/api/v1/approvals/{approval_id}").json()["card"]
    to = "kim@example.com" + " (처음 보내는 주소)" * checked
    assert [(line["label"], line["text"]) for line in first["lines"]] == [("받는 사람", to)]
    settle(client, approval_id, False)
    (card,) = cards(client)
    warning = {"label": "", "text": FIRST_MAY_BE_DONE, "long": False}
    assert card["card"] == {**first, "lines": [warning, *first["lines"]]}
    assert card["summary"] == ASKED_AGAIN
    decide(client, card["id"], "approve")
    wait_for_task(client, card["task_id"], "completed")
    assert len(ran) == 2


def test_two_presses_at_once_make_one_card(lost):
    client, _, _, approval_id = lost()

    async def press():
        path = f"/api/v1/approvals/{approval_id}/settle"
        transport = httpx.ASGITransport(client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", headers=dict(client.headers)
        ) as http:
            presses = [http.post(path, json={"done": done}) for done in (False, False, True)]
            return [r.status_code for r in await asyncio.gather(*presses)]

    codes = client.portal.call(press)
    settled = unsure(client)[0]["settled"]
    assert sorted(codes) == ([200, 200, 409] if settled == "not_done" else [200, 409, 409])
    assert len(cards(client)) == (settled == "not_done")


def test_refusing_the_new_card_ends_there(lost):
    client, _, ran, approval_id = lost()
    settle(client, approval_id, False)
    (card,) = cards(client)
    decide(client, card["id"], "reject")
    wait_for_task(client, card["task_id"], "canceled")
    wait_until_idle(client)
    assert len(ran) == 1 and len(talk_of(client)) == 1


def test_the_second_try_can_be_settled_too(lost):
    client, _, ran, first = lost(lost=None)
    add_mail(client)

    async def again(arguments):
        ran.append(arguments)
        raise ConnectionError("또 끊김")

    add_tool(client, "mail", again, risk=RiskLevel.HIGH, describe=lambda a: "김대리에게 메일 보내기")
    settle(client, first, False)
    (card,) = cards(client)
    decide(client, card["id"], "approve")
    wait_for_task(client, card["task_id"], "failed")
    wait_until_idle(client)
    assert {(a["id"], a["settled"]) for a in unsure(client)} == {(first, "not_done"), (card["id"], None)}
    assert talk_of(client)[-1][0] == card["task_id"]
    settle(client, card["id"], False)
    assert [c["summary"] for c in cards(client)] == [ASKED_AGAIN], "같은 줄을 두 번 붙이지 않는다"


@pytest.mark.parametrize("done", [True, False])
def test_the_chat_can_settle_it(lost, done):
    client, sent, ran, approval_id = lost(text_reply("더미"))
    sent.clear()
    settling = tool_reply(NAME, json.dumps({"id": approval_id, "done": done}))
    client.app.state.runtime.router = _router(client, sent, [settling, text_reply("알겠습니다")])
    said = "그거 갔어" if done else "안 갔대"
    task_id = chat(client, said)["task_id"]
    wait_for_task(client, task_id, "completed")
    assert NAME in offered(sent[0]) and UNSURE_HEADER in told(sent[0])
    assert f"- {approval_id} (" in told(sent[0]) and "김대리에게 메일 보내기" in told(sent[0])
    assert unsure(client)[0]["settled"] == ("done" if done else "not_done")
    assert [c["summary"] for c in cards(client)] == ([] if done else [ASKED_AGAIN])
    assert len(ran) == 1 and talk_of(client)[-1] == (task_id, "알겠습니다")
    # 매듭지었으면 다음 말에는 툴을 주지 않는다.
    chat(client, "고마워, 내일 봐")
    time.sleep(0.2)
    wait_for_task(client, _last_task(client), "completed")
    assert NAME not in offered(sent[-1])
    # 툴 이름이 아니라 그 일의 이름으로 한 번만 남는다.
    assert str(sent[-1]["messages"]).count(USER_SETTLED) == 1 and NAME not in str(sent[-1]["messages"])
    record = client.app.state.runtime.tools.get("my_record")
    assert NAME not in client.portal.call(record.handler, {})


def _router(client, sent, replies):
    from app.router import build_default_router

    def handle(request):
        sent.append(json.loads(request.content))
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        return httpx.Response(reply.status_code, content=reply.content)

    return build_default_router(client.app.state.runtime.settings, httpx.MockTransport(handle))


def _last_task(client):
    return client.get("/api/v1/tasks", params={"kind": "chat"}).json()["items"][0]["id"]


def test_the_model_is_given_the_tool_only_when_there_is_something_to_settle(assistant):  # noqa: F811
    client, sent = assistant(text_reply("네"))
    wait_for_task(client, chat(client, "그거 갔어")["task_id"], "completed")
    assert NAME not in offered(sent[0]) and UNSURE_HEADER not in told(sent[0])


def test_an_old_one_is_left_to_the_buttons(lost):
    client, sent, _, approval_id = lost()

    async def make_old(store):
        past = datetime.now(UTC) - timedelta(days=8)
        if hasattr(store, "pool"):
            await store.pool.execute(
                "UPDATE approvals SET created_at = $2 WHERE id = $1", approval_id, past
            )
        else:
            old = store.approvals[approval_id].model_copy(update={"created_at": past})
            store.approvals[approval_id] = old

    client.portal.call(make_old, client.app.state.runtime.store)
    chat(client, "날씨 어때?")
    wait_until_idle(client)
    assert NAME not in offered(sent[-1]) and len(unsure(client)) == 1
    assert settle(client, approval_id, True).status_code == 200


def test_every_one_of_several_is_listed(assistant):  # noqa: F811
    """툴이 됐는지 모른다고 하면 모델은 답을 이어 간다. 그 답 하나에 매듭지을 일이 둘이다."""
    other = tool_reply("mail", '{"to": "park@example.com"}')
    client, sent = assistant(tool_reply("mail", MAIL), other, text_reply("확인하지 못했어요"))

    async def mail(arguments):
        raise ToolUnsure("답을 받지 못했습니다")

    add_tool(client, "mail", mail, risk=RiskLevel.HIGH, describe=lambda a: f"메일 보내기 · {a['to']}")
    task_id = chat(client, "두 사람에게 메일 보내 줘")["task_id"]
    for _ in range(2):
        decide(client, wait_for_cards(client, 1)[0]["id"], "approve")
    wait_for_task(client, task_id, "failed")
    wait_until_idle(client)
    both = unsure(client)
    assert {a["summary"] for a in both} == {"메일 보내기 · kim@example.com", "메일 보내기 · park@example.com"}
    assert {a["task_id"] for a in both} == {task_id} == {task for task, _ in talk_of(client)}
    settle(client, both[0]["id"], True)
    assert {a["settled"] for a in unsure(client)} == {"done", None}
    # 이미 답한 뒤에 알려 준 것도 다음 답이 안다.
    chat(client, "고마워")
    wait_until_idle(client)
    assert f"{USER_SETTLED}{both[0]['summary']} → 됐음" in told(sent[-1])


@pytest.mark.parametrize("restarted", [False, True])
def test_the_second_try_counts_from_when_it_was_asked(lost, restarted):
    """"30분 뒤에" 는 새 카드를 승인한 때가 아니라 그 말을 한 때부터 센다."""
    client, _, _, approval_id = lost()
    seen = []

    async def mail(arguments):
        seen.append((asked_at.get(), asking_message_id.get()))
        return "보냈습니다"

    add_tool(client, "mail", mail, risk=RiskLevel.HIGH)
    settle(client, approval_id, False)
    if restarted:
        restart(client)
    (card,) = cards(client)
    decide(client, card["id"], "approve")
    wait_for_task(client, card["task_id"], "completed")
    items = client.get(f"/api/v1/conversations/{MAIN_CONVERSATION_ID}/messages").json()["items"]
    (asked,) = [m for m in items if m["role"] == "user"]
    assert seen == [(datetime.fromisoformat(asked["created_at"]), asked["id"])]


@pytest.mark.parametrize("why", ["passed", "gone"])
def test_what_can_no_longer_be_done_is_told_instead_of_a_card(lost, why):
    checked = []

    async def check(arguments):
        checked.append(arguments)
        if len(checked) > 1:
            raise ToolError("그 시각이 이미 지났습니다")

    client, _, ran, approval_id = lost(check=check)
    if why == "gone":
        runtime = client.app.state.runtime
        runtime.tools = runtime.tools.without("mail")
    reason = "그 시각이 이미 지났습니다" if why == "passed" else "지금은 쓸 수 없는 기능입니다"
    assert settle(client, approval_id, False).json()["settled"] == "not_done"
    title, body = notices(client)[-1]
    assert cards(client) == [] and len(ran) == 1
    assert talk_of(client)[-1][1] == f"다시 할지 묻지 않았습니다: 김대리에게 메일 보내기\n\n{reason}"
    assert title == "다시 할지 묻지 않았어요" and body.endswith(reason)


def test_nothing_is_recorded_when_it_could_not_be_checked(lost):
    failing = []

    async def check(arguments):
        if failing:
            raise httpx.ConnectError("끊김")

    client, _, _, approval_id = lost(check=check)
    failing.append(True)
    response = settle(client, approval_id, False)
    assert (response.status_code, response.json()["error"]["message"]) == (503, CANNOT_ASK_AGAIN)
    assert unsure(client)[0]["settled"] is None and cards(client) == [] and len(talk_of(client)) == 1
    failing.clear()
    assert settle(client, approval_id, False).status_code == 200 and len(cards(client)) == 1


def test_a_card_that_cannot_be_saved_does_not_settle_it(lost, monkeypatch):
    """안 됐다고만 적히고 카드가 뜨지 않으면 다시 누를 수도 없다."""
    client, _, _, approval_id = lost()
    runtime = client.app.state.runtime

    async def broken(**card):
        raise RuntimeError("저장 실패")

    with monkeypatch.context() as patch:
        patch.setattr(runtime.store, "create_approval", broken)
        with pytest.raises(RuntimeError):
            settle(client, approval_id, False)
    assert unsure(client)[0]["settled"] is None and runtime.approval_waiters == {}
    assert settle(client, approval_id, False).status_code == 200 and len(cards(client)) == 1


def test_only_what_is_unknown_can_be_settled(assistant):  # noqa: F811
    client, _ = assistant(tool_reply("mail", MAIL), text_reply("보냈어요"))
    add_mail(client)
    task = wait_for_task(client, chat(client, "메일 보내 줘")["task_id"], "waiting_approval")
    assert settle(client, task["approval_id"], True).status_code == 409
    decide(client, task["approval_id"], "approve")
    wait_for_task(client, task["id"], "completed")
    assert settle(client, task["approval_id"], False).status_code == 409
    assert settle(client, "apr_none", True).status_code == 404


def test_reading_is_not_asked_about(assistant):  # noqa: F811
    """읽기만 하는 일은 됐는지 몰라도 다시 읽으면 된다."""
    client, sent = assistant(tool_reply("page", "{}"), text_reply("네"))

    async def read(arguments):
        raise ConnectionError("끊김")

    async def check(arguments):
        return Card("페이지 읽기", RiskLevel.HIGH)

    add_tool(client, "page", read, check=check)
    task = wait_for_task(client, chat(client, "읽어 줘")["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    wait_for_task(client, task["id"], "failed")
    wait_until_idle(client)
    assert unsure(client) == [] == talk_of(client)
    assert settle(client, task["approval_id"], True).status_code == 409


def test_what_was_done_in_a_deleted_chat_is_not_asked_about(lost):
    client, sent, _, approval_id = lost()
    client.delete(f"/api/v1/conversations/{MAIN_CONVERSATION_ID}")
    assert settle(client, approval_id, False).status_code == 409
    assert unsure(client) == [] == cards(client)


def test_a_restart_keeps_the_answer_and_the_card(assistant):  # noqa: F811
    client, _ = assistant(tool_reply("mail", MAIL), text_reply("네"))
    ran = []

    async def hang(arguments):
        ran.append(arguments)
        if len(ran) == 1:
            await asyncio.sleep(60)
        return "보냈습니다"

    add_tool(client, "mail", hang, risk=RiskLevel.HIGH, describe=lambda a: "김대리에게 메일 보내기")
    task = wait_for_task(client, chat(client, "메일 보내 줘")["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    while not ran:
        time.sleep(0.02)
    restart(client)
    wait_for_task(client, task["id"], "failed")
    assert talk_of(client) == [(task["id"], f"김대리에게 메일 보내기\n{SAID}")]
    settle(client, task["approval_id"], False)
    restart(client)
    (card,) = cards(client)
    decide(client, card["id"], "approve")
    wait_for_task(client, card["task_id"], "completed")
    assert len(ran) == 2


def test_a_card_left_by_a_schedule_can_be_settled(assistant):  # noqa: F811
    client, sent = assistant(tool_reply("mail", MAIL), BRIEFING, text_reply("네"))
    ran = lose_first(client)
    run_due(client, create_schedule(client, title="브리핑", prompt="메일 보내 줘")["id"])
    (first,) = cards(client)
    decide(client, first["id"], "approve")
    wait_for_job(client, "failed")
    wait_until_idle(client)
    assert talk_of(client)[-1][0] == first["task_id"] == unsure(client)[0]["task_id"]
    settle(client, first["id"], False)
    (card,) = cards(client)
    decide(client, card["id"], "approve")
    wait_for_task(client, card["task_id"], "completed")
    assert len(ran) == 2 and "승인하신 일을 했습니다" in talk_of(client)[-1][1]


def test_what_a_job_did_can_be_settled(with_jobs, monkeypatch):  # noqa: F811
    client, _, _ = with_jobs(
        [START, text_reply("시작했어요"), text_reply("네"), tool_reply("save"), text_reply("끝")],
        [tool_reply("mail", MAIL), text_reply("끝")],
    )
    lose_first(client)
    add_tool(client, "save", changes=True, confirm_after_untrusted=True)
    chat(client, "메일 보내는 일 맡길게")
    decide(client, wait_for_cards(client, 1)[0]["id"], "approve")
    (job,) = wait_for_job(client, "failed")
    wait_until_idle(client)
    (item,) = unsure(client)
    assert item["task_id"] == job["id"] in [task for task, _ in talk_of(client)]
    # 그 결과가 기록에서 밀려난 뒤에도, 일의 글에는 맡긴 일이 읽은 외부 글이 섞였을 수 있어 바꾸는 일은 묻는다.
    wait_for_task(client, chat(client, "고마워")["task_id"], "completed")
    monkeypatch.setattr(main, "HISTORY_LIMIT", 1)
    wait_for_task(client, chat(client, "그 일 적어 둬")["task_id"], "waiting_approval")
    assert settle(client, item["id"], True).status_code == 200


# --- 실제 툴 ---


@pytest.fixture
def lost_mail(deepseek, google):  # noqa: F811
    """답장을 보낸 뒤 답을 잃어, 갔는지 모르는 메일."""
    reply = json.dumps({**NOTE, "reply_to_message_id": "m1"})
    app, _ = deepseek([tool_reply("gmail_send", reply), text_reply("네")], **GOOGLE)
    attach(app, google)
    open_link(app, google)
    gmail = google.services["gmail.googleapis.com"]

    def lose(request, url):
        if url.path.endswith("/drafts/send"):
            raise httpx.ReadTimeout("lost")
        if request.method == "DELETE":
            return httpx.Response(503)
        return gmail(request, url)

    task = wait_for_task(app, chat(app, "10시라고 답장해 줘")["task_id"], "waiting_approval")
    google.services["gmail.googleapis.com"] = lose
    decide(app, task["approval_id"], "approve")
    wait_for_task(app, task["id"], "failed")
    google.services["gmail.googleapis.com"] = gmail
    wait_until_idle(app)
    return app, task["approval_id"]


@pytest.mark.parametrize("since", ["mail", "nothing"])
def test_a_mail_is_not_offered_again_if_the_thread_went_on(lost_mail, google, since):  # noqa: F811
    app, approval_id = lost_mail
    if since == "mail":
        google.receive("m2", KIM, "Re: 회의 시간", part("text/plain", "회의는 취소입니다"))
        # 앞의 카드를 띄운 뒤, 매듭짓기 전에 왔다.
        google.mail["m2"]["internalDate"] = str(int(time.time() * 1000))
        time.sleep(0.01)
    settle(app, approval_id, False)
    wait_for_mail = time.monotonic() + 5
    while since == "mail" and len(talk_of(app)) < 2:
        assert time.monotonic() < wait_for_mail
        time.sleep(0.02)
    assert len(cards(app)) == (since == "nothing")
    if since == "mail":
        assert "이 메일에 새 메일이 이어져 있어 다시 보낼지 묻지 않았습니다" in talk_of(app)[-1][1]
        return
    (card,) = cards(app)
    assert card["summary"].endswith(FIRST_MAY_BE_DONE)
    assert card["card"]["lines"][0]["text"] == FIRST_MAY_BE_DONE
    decide(app, card["id"], "approve")
    wait_for_task(app, card["task_id"], "completed")
    assert len(google.sent_mail) == 1


def test_a_calendar_change_can_be_made_from_the_new_card(deepseek, google):  # noqa: F811
    """일정 툴은 승인한 카드의 글이 지금 할 일과 같은지 견준다. 새 카드에 더한 줄 때문에 막히면 안 된다."""
    times = ("2027-01-18T10:00:00+09:00", "2027-01-18T11:00:00+09:00")
    event_id = google.add("치과", *times)
    change = {"event_id": event_id, "title": "치과", "location": "3층"}
    change |= {"start": "2027-01-18T10:00", "weekday": "월"}
    client, _ = deepseek(
        [tool_reply("calendar_update_event", json.dumps(change, ensure_ascii=False)), text_reply("네")],
        **GOOGLE,
    )
    attach(client, google)
    open_link(client, google)
    task = wait_for_task(client, chat(client, "치과 장소 3층으로")["task_id"], "waiting_approval")
    handle = google.services["www.googleapis.com"]

    def lose(request, url):
        if request.method == "PATCH":
            raise httpx.ReadTimeout("lost")
        return handle(request, url)

    google.services["www.googleapis.com"] = lose
    decide(client, task["approval_id"], "approve")
    wait_for_task(client, task["id"], "failed")
    google.services["www.googleapis.com"] = handle
    wait_until_idle(client)
    settle(client, task["approval_id"], False)
    (card,) = cards(client)
    assert card["summary"].endswith(f"\n{FIRST_MAY_BE_DONE}")
    assert card["card"]["lines"][0]["text"] == FIRST_MAY_BE_DONE and len(card["card"]["lines"]) > 1
    decide(client, card["id"], "approve")
    wait_for_task(client, card["task_id"], "completed")
    assert google.events[ACCOUNT][event_id]["location"] == "3층"


@needs_chromium
def test_a_press_on_a_page_is_done_again_by_opening_the_page(with_jobs, shop, monkeypatch):  # noqa: F811
    url, seen = shop
    visit, press = save_steps(url)
    client, _, job_sent = with_jobs(
        [visit, press, text_reply("네")], [visit, press, text_reply("저장을 눌렀습니다")]
    )
    sessions = shopping(client)
    act = sessions.act

    async def lose(arguments):
        await act(arguments)
        raise ConnectionError("끊김")

    tool = client.app.state.runtime.tools.get("browser_act")
    handler = tool.handler
    monkeypatch.setitem(vars(tool), "handler", lose)
    asked = f"{url} 에서 저장 눌러 줘"
    task = wait_for_task(client, chat(client, asked)["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    wait_for_task(client, task["id"], "failed")
    monkeypatch.setitem(vars(tool), "handler", handler)
    assert seen.count("POST /js-post") == 1
    settle(client, task["approval_id"], False)
    (card,) = wait_for_cards(client, 1)
    assert card["summary"] == f"shop.example: '저장' 누르기\n{FIRST_MAY_BE_DONE}"
    assert [line["text"] for line in card["card"]["lines"][:2]] == [FIRST_MAY_BE_DONE, "shop.example"]
    order = job_sent[0]["messages"][-1]["content"]
    assert asked in order and "먼저 확인한다" in order and seen.count("POST /js-post") == 1
    decide(client, card["id"], "approve")
    wait_for_task(client, card["task_id"], "completed")
    assert seen.count("POST /js-post") == 2 and sessions._again == set()
    assert "저장을 눌렀습니다" in talk_of(client)[-1][1]


@needs_postgres
def test_a_database_made_before_this_is_opened(database_url):
    import asyncpg

    def start():
        return build_client(store="postgres", database_url=database_url)

    async def lost_one(store):
        conversation_id = await store.ensure_conversation(MAIN_CONVERSATION_ID)
        task = await store.create_task(kind="chat", conversation_id=conversation_id)
        approval = await store.create_approval(
            approval_id="apr_old",
            task_id=task.id,
            conversation_id=conversation_id,
            tool_name="mail",
            summary="김대리에게 메일 보내기",
            risk=RiskLevel.HIGH,
            arguments=json.loads(MAIL),
            ttl_seconds=300,
        )
        await store.decide_approval(approval.id, "approve")
        await store.start_execution(approval.id)
        await store.finish_execution(approval.id, "unknown")

    async def drop_column():
        conn = await asyncpg.connect(database_url)
        await conn.execute("ALTER TABLE approvals DROP COLUMN settled")
        await conn.close()

    with start() as client:
        client.portal.call(lost_one, client.app.state.runtime.store)
    asyncio.run(drop_column())
    for settled in (None, "done"):
        with start() as client:
            (item,) = unsure(client)
            assert (item["id"], item["settled"]) == ("apr_old", settled)
            assert settle(client, "apr_old", True).json()["settled"] == "done"

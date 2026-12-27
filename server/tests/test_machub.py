"""맥헙 연결을 루프백의 가짜 Control Plane 으로 처음부터 끝까지 확인한다."""
from __future__ import annotations

import json
import logging
import time

import httpx
import pytest
from cryptography.exceptions import InvalidTag

from app.machub import client as machub_client
from app.machub import crypto, runs
from app.machub.enrollment import MacHubError, check_origin

from . import fake_machub as fake
from .conftest import TOKEN, needs_postgres
from .fake_machub import FakeMacHub, answer, event, until
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import receive_until, wait_for_task

VAULT_KEY = "ab" * 32
URL = "/api/v1/machub"
RUN = tool_reply("machub_run", json.dumps({"instruction": "캘린더에서 내일 일정 알려줘"}))
APPROVAL = {"approval_id": "apr_" + "1a" * 16, "action": {"b": 1, "a": "한글"}}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(machub_client, "BACKOFF_FIRST_SECONDS", 0.02)
    monkeypatch.setattr(runs, "ANSWER_WAIT_SECONDS", 3.0)


@pytest.fixture
def hub():
    return FakeMacHub()


@pytest.fixture
def start(deepseek, hub):  # noqa: F811
    """모델 응답을 정해 서버를 켜고 가짜 맥헙에 붙인다."""
    clients = []

    def factory(replies=(text_reply("네"),), **overrides):
        client, sent = deepseek(replies, vault_key=VAULT_KEY, **overrides)
        if not hub.port:
            client.portal.call(hub.start)
            clients.append(client)
        hub.attach(machub(client))
        return client, sent

    yield factory
    for client in clients:
        client.portal.call(hub.stop)


def machub(client):
    return client.app.state.runtime.machub


def wait(client, condition):
    client.portal.call(until, condition)


def submit(client, /, **changes):
    prepared = client.post(f"{URL}/enroll/prepare", json=fake.prepare_body())
    assert prepared.status_code == 200, prepared.text
    agent_key = prepared.json()["agent_key"]
    body = fake.submit_body(agent_key, **changes)
    return agent_key, client.post(f"{URL}/enroll/submit", json=body)


def link(client, hub):
    agent_key, response = submit(client)
    assert response.json() == {"status": "pending_local_confirmation"}
    result = fake.enroll_result(agent_key["key_id"])
    client.portal.call(hub.notify, "node.enroll_result", result)
    wait(client, lambda: machub(client).status().status == "linked")
    return agent_key


def messages(client, conversation_id):
    params = {"conversation_id": conversation_id}
    return client.get("/api/v1/chat/messages", params=params).json()["items"]


def wait_for_message(client, conversation_id, text):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        found = [m for m in messages(client, conversation_id) if text in m["text"]]
        if found:
            return found
        time.sleep(0.02)
    raise AssertionError(f"no message with {text!r}")


def outbox(client):
    return client.get("/api/v1/devices/broadcast/notifications/outbox").json()["items"]


# --- 등록 ---


def test_enrollment_from_qr_to_linked(start, hub):
    client, _ = start()
    assert client.get(URL).json()["status"] == "not_linked"
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        agent_key, response = submit(client)
        assert response.json() == {"status": "pending_local_confirmation"}
        pending = client.get(URL).json()
        assert (pending["status"], pending["connected"]) == ("pending", True)
        result = fake.enroll_result(agent_key["key_id"])
        client.portal.call(hub.notify, "node.enroll_result", result)
        assert receive_until(ws, "machub.enroll_result")[-1]["data"] == {"payload": result}
    assert client.get(URL).json() == {
        "status": "linked",
        "connected": True,
        "device_key_id": fake.DEVICE_KEY["key_id"],
        "agent_key_id": agent_key["key_id"],
        "executor_node_id": fake.EXECUTOR,
        "executor_key": fake.EXECUTOR_KEY,
        "enroll_result": result,
    }

    headers = hub.headers[0]
    assert headers["authorization"] == f"Bearer {fake.TOKEN}"
    assert headers["sec-websocket-protocol"] == "machub.v2"
    assert "origin" not in headers
    first, second = (f["params"]["payload"] for f in hub.sent("node.register"))
    assert (first["node_id"], first["role"]) == (fake.COMMANDER, "commander")
    assert "app_enrollment" not in first
    enrollment = second["app_enrollment"]
    assert set(enrollment) == set(fake.VECTOR["app_enrollment"])
    preimage = crypto.enroll_preimage(enrollment["statement_canonical"])
    agent_sig = enrollment["agent_sig"]["p1363_b64u"]
    assert crypto.verify(agent_key["public_key_x963_b64u"], agent_sig, preimage)


def test_results_that_are_not_ours_do_not_link(start, hub):
    client, _ = start()
    agent_key, _ = submit(client)
    good = fake.enroll_result(agent_key["key_id"])
    for payload in (
        {**good, "device_key_id": agent_key["key_id"]},
        {k: v for k, v in good.items() if k != "executor_seal"},
        fake.enroll_result(agent_key["key_id"], enroll_id="enr_" + "0" * 32),
        fake.enroll_result(fake.DEVICE_KEY["key_id"]),
        fake.enroll_result(agent_key["key_id"], device_key_id="ck_" + "0" * 32),
    ):
        client.portal.call(hub.notify, "node.enroll_result", payload)
    # 뒤에 보낸 요청에 답했으면 앞의 알림은 모두 처리됐다.
    rpc_id = client.portal.call(hub.request, "unknown.method", {})
    wait(client, lambda: any(f.get("id") == rpc_id for f in hub.frames))
    assert client.get(URL).json()["status"] == "pending"
    assert client.portal.call(client.app.state.runtime.store.get_machub_link) is None


def test_declined_enrollment_keeps_the_previous_link(start, hub):
    client, _ = start()
    linked = link(client, hub)
    agent_key, _ = submit(client)
    declined = fake.enroll_result(
        agent_key["key_id"],
        status="rejected",
        reject_reason="user_declined",
        device_key_id=None,
        agent_key_id=None,
    )
    client.portal.call(hub.notify, "node.enroll_result", declined)
    wait(client, lambda: machub(client).status().status == "linked")
    wait(client, lambda: machub(client).status().connected)
    status = client.get(URL).json()
    assert (status["agent_key_id"], status["enroll_result"]) == (linked["key_id"], declined)


def test_rejected_submission_is_not_linked(start, hub):
    client, _ = start()
    hub.enrollment_status = "rejected"
    assert submit(client)[1].json() == {"status": "rejected"}
    assert client.get(URL).json()["status"] == "not_linked"
    body = fake.submit_body(fake.VECTOR["statement"]["agent_key"])
    assert client.post(f"{URL}/enroll/submit", json=body).status_code == 409


def test_reconnecting_does_not_repeat_the_enrollment(start, hub):
    client, _ = start()
    agent_key, _ = submit(client)
    client.portal.call(hub.disconnect)
    wait(client, lambda: len(hub.sent("node.register")) == 3)
    enrollments = [
        f for f in hub.sent("node.register") if "app_enrollment" in f["params"]["payload"]
    ]
    assert len(enrollments) == 1
    wait(client, lambda: machub(client).status().connected)
    result = fake.enroll_result(agent_key["key_id"])
    client.portal.call(hub.notify, "node.enroll_result", result)
    wait(client, lambda: machub(client).status().status == "linked")


def test_statement_must_be_about_this_server_and_mac(start, hub):
    client, _ = start()
    for changes in (
        {"agent_key": fake.DEVICE_KEY},
        {"agent_key": fake.VECTOR["statement"]["agent_key"]},
        {"executor_node_id": "nd_other"},
        {"executor_key_id": "xk_" + "0" * 32},
        {"v": 2},
        {"extra": 1},
    ):
        response = submit(client, **changes)[1]
        assert (response.status_code, response.json()["error"]["code"]) == (422, "machub_mismatch")
    agent_key = client.post(f"{URL}/enroll/prepare", json=fake.prepare_body()).json()["agent_key"]
    body = fake.submit_body(agent_key)
    body["device_sig"] = fake.VECTOR["app_enrollment"]["device_sig"]["p1363_b64u"]
    assert client.post(f"{URL}/enroll/submit", json=body).status_code == 422
    assert hub.frames == []


def test_submit_without_prepare(start):
    client, _ = start()
    body = fake.submit_body(fake.VECTOR["statement"]["agent_key"])
    response = client.post(f"{URL}/enroll/submit", json=body)
    assert (response.status_code, response.json()["error"]["code"]) == (409, "machub_not_prepared")


def test_enrollment_needs_a_vault_key(client):
    response = client.post(f"{URL}/enroll/prepare", json=fake.prepare_body())
    assert (response.status_code, response.json()["error"]["code"]) == (503, "vault_disabled")
    assert client.get(URL).json()["status"] == "not_linked"


@pytest.mark.parametrize(
    "origin",
    [
        "http://mac.example.ts.net",
        "https://example.com",
        "https://ts.net",
        "https://evilts.net",
        "https://mac.ts.net.example.com",
        "https://mac.example.ts.net.",
        "https://user@mac.example.ts.net",
        "https://mac.example.ts.net/path",
        "https://mac.example.ts.net:99999",
        "https://mac.example.ts.net\n",
        "https://127.0.0.1",
        "https://[::1]",
    ],
)
def test_origins_outside_the_allowed_hosts(start, origin):
    client, _ = start()
    response = client.post(f"{URL}/enroll/prepare", json=fake.prepare_body(origin=origin))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "machub_origin_not_allowed"


def test_allowed_hosts_are_configurable():
    assert check_origin("https://mac.lan:1", (".ts.net", "mac.lan")) == "mac.lan"
    with pytest.raises(MacHubError):
        check_origin("https://a.mac.lan", ("mac.lan",))
    with pytest.raises(MacHubError):
        check_origin("https://mac.example.ts.net", ())


@pytest.mark.parametrize(
    "changes",
    [
        {"cp_url": "ws://mac.example.ts.net:9443/ws"},
        {"cp_url": "wss://other.example.ts.net:9443/ws"},
        {"cp_url": "wss://mac.example.ts.net@other.ts.net/ws"},
        {"executor_node_id": "nd_other"},
        {"executor_key": {**fake.EXECUTOR_KEY, "key_id": "xk_" + "0" * 32}},
        {"executor_key": {**fake.EXECUTOR_KEY, **fake.VECTOR["statement"]["agent_key"]}},
        {"executor_key": None},
        {"v": 2},
    ],
)
def test_config_must_match_the_qr(start, hub, changes):
    client, _ = start()
    hub.attach(machub(client), fake.config(**changes))
    response = client.post(f"{URL}/enroll/prepare", json=fake.prepare_body())
    assert (response.status_code, response.json()["error"]["code"]) == (422, "machub_mismatch")


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(302, headers={"location": "https://example.com/config.json"}),
        httpx.Response(200, content=b" " * 70_000),
        httpx.Response(200, content=b"<html>"),
        httpx.ConnectError("mac.example.ts.net refused"),
    ],
)
def test_config_is_read_without_redirects_and_with_limits(start, reply):
    client, _ = start()
    asked = []

    def handle(request):
        asked.append(request.url.host)
        if isinstance(reply, Exception):
            raise reply
        return httpx.Response(reply.status_code, headers=reply.headers, content=reply.content)

    machub(client).http_transport = httpx.MockTransport(handle)
    response = client.post(f"{URL}/enroll/prepare", json=fake.prepare_body())
    assert (response.status_code, response.json()["error"]["code"]) == (502, "machub_unreachable")
    assert asked == ["mac.example.ts.net"]


def test_secrets_stay_out_of_responses_logs_and_storage(start, hub, caplog):
    caplog.set_level(logging.DEBUG)
    client, _ = start([RUN, text_reply("네")])
    hub.after_answer = [answer(0, "일정이 없습니다")]
    link(client, hub)
    wait_for_task(client, chat(client)["task_id"], "completed")
    client.portal.call(hub.disconnect)
    wait(client, lambda: len(hub.sent("node.register")) == 3)
    private = machub(client)._link.agent_private_key
    runtime = client.app.state.runtime
    ciphertext = client.portal.call(runtime.store.get_machub_link)
    bad = client.post(f"{URL}/enroll/prepare", json=fake.prepare_body(executor_node_id="?"))
    assert bad.status_code == 422
    # 가짜 맥헙 쪽 웹소켓 서버의 기록은 뺀다.
    logs = [r.getMessage() for r in caplog.records if r.name != "websockets.server"]
    assert any("맥헙에 연결했습니다" in line for line in logs)
    shown = client.get(URL).text + bad.text + "\n".join(logs) + repr(machub(client)._link)
    for secret in (fake.TOKEN, private):
        assert secret not in shown
        assert secret.encode() not in ciphertext
    with pytest.raises(InvalidTag):
        runtime.vault.unseal("other", ciphertext)


def test_deleting_forgets_everything(start, hub):
    client, _ = start()
    link(client, hub)
    assert client.delete(URL).status_code == 204
    assert client.get(URL).json()["status"] == "not_linked"
    assert client.portal.call(client.app.state.runtime.store.get_machub_link) is None
    wait(client, lambda: not hub._sockets)
    assert client.delete(URL).status_code == 204


@pytest.mark.parametrize("path", ["", "/enroll/prepare", "/enroll/submit", "/relay"])
def test_endpoints_need_the_api_token(client, path):
    method = "POST" if path else "GET"
    response = client.request(method, URL + path, headers={"Authorization": "Bearer no"}, json={})
    assert response.status_code == 401


# --- 일 맡기기 ---


def machub_notices(client):
    """대화의 답 알림("답변이 왔어요")을 뺀, 늦게 온 맥헙 답의 알림"""
    return [n for n in outbox(client) if n["title"].startswith("맥헙 · ")]


def test_quick_answer_is_the_tool_result(start, hub):
    client, sent = start([RUN, text_reply("내일은 일정이 없어요")])
    agent_key = link(client, hub)
    hub.before_answer = [event(0, "progress", {"text": "보는 중", "produced_by": "executor"})]
    hub.after_answer = [answer(1, "일정이 없습니다")]
    accepted = chat(client, "내일 일정 알려줘")
    wait_for_task(client, accepted["task_id"], "completed")
    assert "일정이 없습니다" in sent[1]["messages"][-1]["content"]
    assert machub_notices(client) == []

    params = hub.sent("task.submit")[0]["params"]
    auth = params["payload"]["instruction_auth"]
    assert params["idempotency_key"] == f"idem_{auth['instruction_id']}"
    assert params["payload"]["target_hint"] == {"node_id": fake.EXECUTOR}
    assert auth["not_after_ms"] - auth["signed_at_ms"] == 120_000
    instruction = params["payload"]["instruction"]
    assert instruction == {"modality": "text", "text": "캘린더에서 내일 일정 알려줘"}
    signature = auth.pop("p1363_b64u")
    preimage = crypto.instruction_preimage(**instruction, **auth)
    assert crypto.verify(agent_key["public_key_x963_b64u"], signature, preimage)


def test_answer_that_arrives_before_the_submit_reply(start, hub):
    client, sent = start([RUN, text_reply("네")])
    link(client, hub)
    hub.before_answer = [answer(0, "벌써 끝냈습니다")]
    wait_for_task(client, chat(client)["task_id"], "completed")
    assert "벌써 끝냈습니다" in sent[1]["messages"][-1]["content"]


def test_late_answer_is_posted_to_the_conversation(start, hub, monkeypatch):
    monkeypatch.setattr(runs, "ANSWER_WAIT_SECONDS", 0.05)
    client, sent = start([RUN, text_reply("맡겼어요"), text_reply("네")])
    link(client, hub)
    accepted = chat(client)
    wait_for_task(client, accepted["task_id"], "completed")
    assert "아직 하는 중" in sent[1]["messages"][-1]["content"]
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        client.portal.call(hub.notify, "task.event", answer(3, "일정은 두 개입니다"))
        completed = receive_until(ws, "chat.completed")[-1]["data"]
        assert "일정은 두 개입니다" in completed["text"]
        assert completed["conversation_id"] == accepted["conversation_id"]
        receive_until(ws, "notification.created")
    # 다시 붙은 뒤 되풀이해 온 사건은 한 번만 남긴다. 그 뒤에 더 온 답은 이어서 남긴다.
    client.portal.call(hub.notify, "task.event", answer(3, "일정은 두 개입니다"))
    client.portal.call(hub.notify, "task.event", answer(4, "하나 더 있습니다"))
    wait_for_message(client, accepted["conversation_id"], "하나 더 있습니다")
    assert len(wait_for_message(client, accepted["conversation_id"], "두 개입니다")) == 1
    assert [n["body"] for n in machub_notices(client)] == ["일정은 두 개입니다", "하나 더 있습니다"]
    assert machub_notices(client)[0]["payload"]["conversation_id"] == accepted["conversation_id"]


def test_forged_events_are_dropped(start, hub, monkeypatch):
    monkeypatch.setattr(runs, "ANSWER_WAIT_SECONDS", 0.3)
    client, sent = start([RUN, text_reply("네")])
    link(client, hub)
    unsealed = answer(1, "봉인 없음")
    del unsealed["executor_seal"]
    changed = answer(2, "원래 글")
    changed["body"]["text"] = "바꾼 글"
    hub.after_answer = [answer(0, "다른 키", private=fake.DEVICE_PRIVATE), unsealed, changed]
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client)
        events = receive_until(ws, "chat.completed")
    assert not [e for e in events if e["type"] == "machub.task_event"]
    wait_for_task(client, accepted["task_id"], "completed")
    assert "아직 하는 중" in sent[1]["messages"][-1]["content"]


def test_run_that_ends_without_an_answer(start, hub):
    client, sent = start([RUN, text_reply("네")])
    link(client, hub)
    line = {"text": "비서에 연결하지 못했습니다", "produced_by": "executor"}
    hub.after_answer = [event(0, "log", line)]
    wait_for_task(client, chat(client)["task_id"], "completed")
    assert "답 없이 끝났습니다: 비서에" in sent[1]["messages"][-1]["content"]


def test_silent_run_is_given_up(start, hub, monkeypatch):
    monkeypatch.setattr(runs, "ANSWER_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(runs, "SILENCE_LIMIT_SECONDS", 0.3)
    client, _ = start([RUN, text_reply("네")])
    link(client, hub)
    accepted = chat(client)
    wait_for_message(client, accepted["conversation_id"], "한동안 소식이 없어")


def test_lost_submit_is_not_repeated(start, hub):
    client, sent = start([RUN, text_reply("네")])
    link(client, hub)
    hub.drop_on = "task.submit"
    wait_for_task(client, chat(client)["task_id"], "completed")
    assert "확인하지 못했습니다" in sent[1]["messages"][-1]["content"]
    wait(client, lambda: machub(client).status().connected)
    assert len(hub.sent("task.submit")) == 1


def test_refused_submit_tells_why(start, hub):
    client, sent = start([RUN, text_reply("네")])
    link(client, hub)
    data = {"symbol": "ERR_NODE_OFFLINE", "detail": "not_queueable"}
    error = {"code": -32004, "message": "ERR_NODE_OFFLINE", "data": data}
    hub.replies["task.submit"] = {"error": error}
    wait_for_task(client, chat(client)["task_id"], "completed")
    assert "ERR_NODE_OFFLINE" in sent[1]["messages"][-1]["content"]


def test_tools_explain_a_missing_link(start, hub):
    client, sent = start([RUN, tool_reply("machub_status"), tool_reply("machub_stop"), text_reply("네")])
    wait_for_task(client, chat(client)["task_id"], "completed")
    results = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"]
    assert len(results) == 3
    assert all("맥헙이 연결되어 있지 않습니다" in r and "QR" in r for r in results)


def test_second_request_after_an_answer_does_not_ask_again(start, hub):
    """맥헙의 답은 외부 글이지만, 되돌릴 수 없는 일은 맥헙이 따로 승인을 묻는다."""
    client, _ = start([RUN, RUN, text_reply("네")])
    link(client, hub)
    hub.after_answer = [answer(0, "내일 일정은 없습니다")]
    wait_for_task(client, chat(client)["task_id"], "completed")
    assert len(hub.sent("task.submit")) == 2


def test_stop_reaches_machub_and_ends_the_run(start, hub, monkeypatch):
    monkeypatch.setattr(runs, "ANSWER_WAIT_SECONDS", 0.05)
    client, sent = start([RUN, text_reply("맡겼어요"), tool_reply("machub_stop"), text_reply("네")])
    link(client, hub)
    accepted = chat(client)
    wait_for_task(client, accepted["task_id"], "completed")
    stopped = chat(client, "멈춰", accepted["conversation_id"])
    wait_for_task(client, stopped["task_id"], "completed")
    payload = hub.sent("session.interrupt")[0]["params"]["payload"]
    assert (payload["origin_node_id"], payload["reason"]) == (fake.COMMANDER, "user_stop")
    assert "id" not in hub.sent("session.interrupt")[0]
    assert "맥헙이 하던 일을 멈췄습니다" in sent[-1]["messages"][-1]["content"]
    wait_for_message(client, accepted["conversation_id"], "답 없이 끝났습니다")


def test_unconfirmed_stop_is_not_reported_as_done(start, hub, monkeypatch):
    monkeypatch.setattr(runs, "STOP_WAIT_SECONDS", 0.05)
    client, sent = start([tool_reply("machub_stop"), text_reply("네")])
    link(client, hub)
    hub.answer_interrupts = False
    wait_for_task(client, chat(client)["task_id"], "completed")
    assert "확인하지 못했습니다" in sent[1]["messages"][-1]["content"]


def test_status_lists_recent_runs(start, hub):
    client, sent = start([RUN, tool_reply("machub_status"), text_reply("네")])
    link(client, hub)
    hub.after_answer = [answer(0, "일정이 없습니다")]
    accepted = chat(client)
    wait_for_task(client, accepted["task_id"], "completed")
    status = json.loads(sent[2]["messages"][-1]["content"])
    assert status["connected"] is True
    assert status["recent"][0]["instruction"] == "캘린더에서 내일 일정 알려줘"


# --- 승인 옮기기 ---


def test_approval_is_forwarded_and_signed_decision_is_relayed_unchanged(start, hub):
    client, _ = start()
    link(client, hub)
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        receive_until(ws, "session.ready")
        rpc_id = client.portal.call(hub.request, "safety.request_approval", APPROVAL)
        assert receive_until(ws, "machub.approval_requested")[-1]["data"] == {"payload": APPROVAL}
    wait(client, lambda: any(f.get("id") == rpc_id for f in hub.frames))
    reply = next(f for f in hub.frames if f.get("id") == rpc_id)
    assert reply["result"] == {"delivery": "delivered_live"}

    decision = {
        "approval_id": APPROVAL["approval_id"],
        "decision": "approve",
        "sig_version": 1,
        "sig_alg": "webcrypto-es256-p1363",
        "key_id": fake.DEVICE_KEY["key_id"],
        "signed_at_ms": 1798300020123,
        "signature": {"p1363_b64u": "A" * 86},
    }
    hub.replies["safety.resolve_approval"] = {"result": {"status": "accepted"}}
    body = {"method": "safety.resolve_approval", "payload": decision}
    for _ in range(2):
        assert client.post(f"{URL}/relay", json=body).json() == {"result": {"status": "accepted"}}
    first, second = (f["params"] for f in hub.sent("safety.resolve_approval"))
    assert first["payload"] == decision
    assert first["idempotency_key"] == second["idempotency_key"]
    client.post(f"{URL}/relay", json={**body, "payload": {**decision, "signed_at_ms": 1}})
    changed = hub.sent("safety.resolve_approval")[-1]["params"]
    assert changed["idempotency_key"] != first["idempotency_key"]


def test_task_events_are_forwarded_unchanged(start, hub):
    client, _ = start()
    link(client, hub)
    state = event(7, "approval_state", {"approval_id": APPROVAL["approval_id"], "state": "executed"})
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        receive_until(ws, "session.ready")
        client.portal.call(hub.notify, "task.event", state)
        assert receive_until(ws, "machub.task_event")[-1]["data"] == {"payload": state}


def test_relay_allows_only_the_two_approval_methods(start, hub):
    client, _ = start()
    link(client, hub)
    before = len(hub.frames)
    for method in ("task.submit", "node.revoke_key", "session.interrupt"):
        body = {"method": method, "payload": {}}
        assert client.post(f"{URL}/relay", json=body).status_code == 422
    assert len(hub.frames) == before
    data = {"symbol": "ERR_INVALID_SIGNATURE", "detail": "unknown_key"}
    hub.replies["safety.fetch_pending"] = {
        "error": {"code": -32008, "message": "ERR_INVALID_SIGNATURE", "data": data}
    }
    body = {"method": "safety.fetch_pending", "payload": {"executor_node_id": fake.EXECUTOR}}
    assert client.post(f"{URL}/relay", json=body).json() == {"error": {"code": -32008, **data}}
    assert "idempotency_key" not in hub.sent("safety.fetch_pending")[0]["params"]


def test_requests_while_disconnected(start, hub, monkeypatch):
    client, sent = start([RUN, text_reply("네")])
    body = {"method": "safety.fetch_pending", "payload": {}}
    unlinked = client.post(f"{URL}/relay", json=body)
    assert (unlinked.status_code, unlinked.json()["error"]["code"]) == (409, "machub_not_linked")
    link(client, hub)
    monkeypatch.setattr("app.machub.link.RECONNECT_WAIT_SECONDS", 0.05)
    client.portal.call(hub.stop)
    client.portal.call(hub.disconnect)
    wait(client, lambda: not machub(client).status().connected)
    offline = {"code": -32004, "symbol": "ERR_NODE_OFFLINE", "detail": "not_queueable"}
    assert client.post(f"{URL}/relay", json=body).json() == {"error": offline}
    wait_for_task(client, chat(client)["task_id"], "completed")
    assert "접속하지 못했습니다" in sent[1]["messages"][-1]["content"]
    assert hub.sent("task.submit") == []


def test_request_cut_off_midway_is_answered_as_uncertain(start, hub):
    client, _ = start()
    link(client, hub)
    hub.drop_on = "safety.fetch_pending"
    body = {"method": "safety.fetch_pending", "payload": {}}
    assert client.post(f"{URL}/relay", json=body).json()["error"]["detail"] == "uncertain_effect"


def test_unknown_requests_and_broken_frames_keep_the_connection(start, hub):
    client, _ = start()
    link(client, hub)

    async def send_broken():
        for socket in hub._sockets:
            await socket.send('{"a":1.5}')
            await socket.send(b"\x00")
            await socket.send("[]")
        return await hub.request("vm.start", {})

    rpc_id = client.portal.call(send_broken)
    wait(client, lambda: any(f.get("id") == rpc_id for f in hub.frames))
    reply = next(f for f in hub.frames if f.get("id") == rpc_id)
    assert reply["error"]["code"] == -32601
    assert reply["error"]["data"]["symbol"] == "ERR_METHOD_NOT_FOUND"


# --- 다시 붙기, 재시작 ---


def test_answer_after_a_reconnect(start, hub, monkeypatch):
    monkeypatch.setattr(runs, "ANSWER_WAIT_SECONDS", 0.05)
    client, _ = start([RUN, text_reply("네")])
    link(client, hub)
    accepted = chat(client)
    wait_for_task(client, accepted["task_id"], "completed")
    client.portal.call(hub.disconnect)
    wait(client, lambda: len(hub.sent("node.register")) == 3)
    wait(client, lambda: machub(client).status().connected)
    client.portal.call(hub.notify, "task.event", answer(0, "다시 붙어 답합니다"))
    wait_for_message(client, accepted["conversation_id"], "다시 붙어 답합니다")
    assert len(hub.sent("task.submit")) == 1


def restart(client, hub, start):
    """같은 저장소로 서버를 새로 켠다. 메모리 저장소는 내용을 옮긴다."""
    old = client.app.state.runtime
    client.portal.call(old.machub.close)
    fresh, _ = start()
    runtime = fresh.app.state.runtime
    if old.settings.store == "memory":
        vars(runtime.store).update(vars(old.store))
    fresh.portal.call(runtime.machub.start)
    return fresh


def test_restart_keeps_the_link_and_does_not_resubmit(start, hub, monkeypatch):
    monkeypatch.setattr(runs, "ANSWER_WAIT_SECONDS", 0.05)
    client, _ = start([RUN, text_reply("네")])
    agent_key = link(client, hub)
    accepted = chat(client)
    wait_for_task(client, accepted["task_id"], "completed")

    fresh = restart(client, hub, start)
    wait(fresh, lambda: machub(fresh).status().connected)
    status = fresh.get(URL).json()
    assert (status["status"], status["agent_key_id"]) == ("linked", agent_key["key_id"])
    assert status["enroll_result"]["status"] == "enrolled"
    assert len(wait_for_message(fresh, accepted["conversation_id"], "다시 시작돼")) == 1
    [task] = fresh.portal.call(fresh.app.state.runtime.store.list_machub_tasks)
    assert task.status == "unknown"
    assert len(hub.sent("task.submit")) == 1
    enrollments = [f for f in hub.sent("node.register") if "app_enrollment" in f["params"]["payload"]]
    assert len(enrollments) == 1


def test_changed_vault_key_means_not_linked(start, hub):
    client, _ = start()
    link(client, hub)
    runtime = client.app.state.runtime
    client.portal.call(runtime.machub.close)
    other = start()[0].app.state.runtime.vault.seal("machub.link.v2", b"{}")
    client.portal.call(runtime.store.save_machub_link, other)
    client.portal.call(runtime.machub.start)
    assert client.get(URL).json()["status"] == "not_linked"


@needs_postgres
def test_existing_database_gets_the_tables(database_url):
    """이 기능이 없던 때 만든 DB 도 시작할 때 표를 얻는다."""
    import asyncio

    import asyncpg

    from app.postgres_store import PostgresStore

    async def upgrade():
        conn = await asyncpg.connect(database_url)
        await conn.execute("DROP TABLE machub_link, machub_tasks")
        await conn.close()
        for _ in range(2):
            store = PostgresStore(database_url)
            await store.open()
            try:
                assert await store.list_machub_tasks() == []
                await store.save_machub_link(b"a")
                await store.save_machub_link(b"b")
                assert await store.get_machub_link() == b"b"
                assert await store.delete_machub_link()
                assert not await store.delete_machub_link()
            finally:
                await store.close()

    asyncio.run(upgrade())

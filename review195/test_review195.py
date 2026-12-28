"""#195 검토의 재현 시험. 기대하는 동작을 적었으므로 실패하면 재현된 것이다."""
from __future__ import annotations

import asyncio

import pytest

from app import main
from app.schemas import RiskLevel
from app.tools.registry import ToolError

from .test_agent import text_reply, tool_reply
from .test_background_jobs import add_tool
from .test_resume import _restart
from .test_runtime import decide, wait_for_task, wait_until_idle
from .test_stop import Thinking, _release, counting, last_said, stop
from .test_turns import HAND_OVER, messages, running, say, talk, until  # noqa: F401


def sending(client, monkeypatch, text="메일 보내 줘", end=None):
    """승인받은 메일이 나가는 중에 멈추기를 누른다."""
    monkeypatch.setattr(main, "STOP_WAIT_SECONDS", 0.05)
    began, gate = [], client.portal.call(asyncio.Event)

    async def send(arguments):
        began.append(arguments)
        await gate.wait()
        if end is not None:
            raise end
        return "보냄"

    add_tool(client, "mail", send, RiskLevel.HIGH)
    first = say(client, text)
    card = wait_for_task(client, first["task_id"], "waiting_approval")["approval_id"]
    decide(client, card, "approve")
    until(lambda: began)
    return first, gate


async def _restart_while_sending(runtime, gate):
    runtime.settings.shutdown_wait_seconds = 20
    asyncio.get_running_loop().call_later(0.2, gate.set)
    await _restart(runtime)


@pytest.mark.parametrize("n", range(20))
def test_a_stop_survives_a_restart(talk, monkeypatch, n):  # noqa: F811
    client, old, _ = talk(
        [tool_reply("mail"), tool_reply("add"), text_reply("다 했습니다")], [text_reply("끝")]
    )
    added = counting(client, "add", changes=True)
    first, gate = sending(client, monkeypatch, "메일 보내고 일정 넣어 줘")
    assert stop(client, first["task_id"])["status"] == "running"
    client.portal.call(_restart_while_sending, client.app.state.runtime, gate)
    wait_until_idle(client)
    task = client.get(f"/api/v1/tasks/{first['task_id']}").json()
    log = client.portal.call(client.app.state.runtime.store.task_log, first["task_id"])
    print("SEEN", n, task["status"], len(added), len(old), [f"{a}:{d.get('tool_name', '')}" for a, d in log])
    assert (task["status"], added) == ("canceled", [])


@pytest.mark.parametrize("n", range(40))
def test_a_failed_action_is_told(talk, monkeypatch, n):  # noqa: F811
    client, _, _ = talk([tool_reply("mail"), Thinking()], [text_reply("끝")])
    first, gate = sending(client, monkeypatch, end=ToolError("주소가 틀림"))
    stop(client, first["task_id"])
    client.portal.call(_release, gate)
    wait_for_task(client, first["task_id"], "canceled")
    wait_until_idle(client)
    log = client.portal.call(client.app.state.runtime.store.task_log, first["task_id"])
    print("SEEN", n, repr(last_said(client)), [f"{a}:{d.get('tool_name', '')}" for a, d in log])
    assert last_said(client) == "멈췄습니다. 하지 못한 일: mail."


def test_stop_in_reply_to_another_message_does_not_cut_the_answer(talk):  # noqa: F811
    client, _, new = talk(
        [text_reply("물 마실 시간이에요"), tool_reply("slow"), text_reply("맑습니다")],
        [text_reply("그 알림을 끌게요")],
    )
    notice = say(client, "물 마시라고 해 줘")
    wait_for_task(client, notice["task_id"], "completed")
    old_answer = messages(client)[-1]["id"]
    first, release = running(client)
    second = say(client, "그만", reply_to_message_id=old_answer)
    wait_for_task(client, second["task_id"], "completed")
    status = client.get(f"/api/v1/tasks/{first['task_id']}").json()["status"]
    release()
    wait_until_idle(client)
    assert (status, len(new)) == ("running", 1)


@pytest.mark.parametrize("n", range(20))
def test_a_word_handed_to_a_stopped_answer_is_answered_once(talk, monkeypatch, n):  # noqa: F811
    client, _, new = talk(
        [tool_reply("mail"), Thinking()], [HAND_OVER, text_reply("부산은 맑습니다")]
    )
    first, gate = sending(client, monkeypatch)
    second = say(client, "부산 날씨도")
    turns = client.app.state.runtime.turns
    until(lambda: (word := turns.get(second["task_id"])) and word.handed_to)
    stop(client, first["task_id"])
    client.portal.call(_release, gate)
    wait_for_task(client, first["task_id"], "canceled")
    wait_for_task(client, second["task_id"], "completed")
    wait_until_idle(client)
    said = [m["text"] for m in messages(client) if m["role"] == "assistant"]
    assert sorted(said) == sorted(["멈췄습니다. 멈추기 전에 한 일: mail.", "부산은 맑습니다"])


@pytest.mark.parametrize("n", range(40))
def test_a_word_said_while_stopping_is_answered(talk, monkeypatch, n):  # noqa: F811
    """멈추기를 누른 뒤, "멈추고 있습니다." 가 보이는 동안 다른 말을 한다."""
    client, _, new = talk(
        [tool_reply("mail"), Thinking()], [HAND_OVER, text_reply("부산은 맑습니다")]
    )
    first, gate = sending(client, monkeypatch)
    assert stop(client, first["task_id"])["status"] == "running"
    second = say(client, "부산 날씨도 알려 줘")
    until(lambda: new)
    client.portal.call(asyncio.sleep, 0.05)
    client.portal.call(_release, gate)
    wait_for_task(client, first["task_id"], "canceled")
    task = wait_for_task(client, second["task_id"], "completed")
    wait_until_idle(client)
    said = [(m["role"], m["text"], m.get("answered_by_task_id")) for m in messages(client)]
    print("SEEN", n, len(new), task["result"], said)
    assert task["result"] == "부산은 맑습니다"


def test_a_stop_survives_a_crash(talk, monkeypatch):  # noqa: F811
    """승인받은 일이 끝나기를 기다리지 못하고 꺼진다."""
    client, old, _ = talk([tool_reply("mail"), tool_reply("add"), text_reply("다 했습니다")], [text_reply("끝")])
    added = counting(client, "add", changes=True)
    first, _ = sending(client, monkeypatch, "메일 보내고 일정 넣어 줘")
    stop(client, first["task_id"])
    client.portal.call(_restart, client.app.state.runtime)
    wait_until_idle(client)
    task = client.get(f"/api/v1/tasks/{first['task_id']}").json()
    print("CRASH", task["status"], task["error"], len(added), len(old), repr(last_said(client)))
    assert (task["status"], added) == ("canceled", [])

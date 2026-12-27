"""답하기 전에 생각하는 단계: 언제 켜는지, 생각한 글이 다음 요청에만 가고 어디에도 남지 않는지."""
from __future__ import annotations

import json
import logging

import pytest

from app.config import Settings
from app.store import MAIN_CONVERSATION_ID

from .conftest import TOKEN
from .test_agent import chat, deepseek, sse, text_reply, tool_reply  # noqa: F401
from .test_answer_notifications import wait_for_outbox
from .test_notes import facts, tidy
from .test_runtime import receive_until, wait_for_task, wait_until_idle

THOUGHT = "속으로만 한 생각"


def thinking(reply, *parts):
    """reply 앞에 생각한 글을 조각으로 붙인다. 이 업체는 같은 글을 두 이름으로 보낸다."""
    events = [json.loads(x[6:]) for x in reply.text.splitlines() if x.startswith("data: {")]
    before = [
        {"choices": [{"delta": {"reasoning_content": p, "reasoning": p}}]}
        for p in parts or (THOUGHT[:4], THOUGHT[4:])
    ]
    return sse(*before, *events)


def modes(sent):
    return [body["thinking"]["type"] for body in sent]


def test_it_is_off_unless_asked_for(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("안녕하세요")])
    wait_for_task(client, chat(client)["task_id"], "completed")
    assert modes(sent) == ["disabled"]
    assert not Settings(_env_file=None).model_thinking


def test_a_thought_goes_back_to_the_model_and_nowhere_else(deepseek, caplog):  # noqa: F811
    client, sent = deepseek(
        [
            thinking(tool_reply("get_current_time", '{"timezone": "UTC"}')),
            thinking(text_reply("지금은 ", "낮입니다"), THOUGHT, " 둘째"),
        ],
        model_thinking=True,
    )
    client.post("/api/v1/devices/register", json={"device_id": "phone"})
    with caplog.at_level(logging.DEBUG), client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, "몇 시야?")
        events = receive_until(ws, "chat.completed")
        task = wait_for_task(client, accepted["task_id"], "completed")
        outbox = wait_for_outbox(client, 1)
    assert modes(sent) == ["enabled", "enabled"]
    assert sent[1]["messages"][-2]["reasoning_content"] == THOUGHT
    assert events[-1]["data"]["text"] == "지금은 낮입니다"

    store = client.app.state.runtime.store
    seen = [
        events,
        task,
        outbox,
        client.get("/api/v1/chat/messages").json(),
        client.get("/api/v1/memories").json(),
        client.portal.call(store.list_audit),
        client.portal.call(store.get_notes, MAIN_CONVERSATION_ID),
        caplog.text,
    ]
    assert "낮입니다" in str(seen) and "속으로" not in json.dumps(seen, ensure_ascii=False, default=str)

    wait_for_task(client, chat(client, "고마워")["task_id"], "completed")
    assert "속으로" not in json.dumps(sent[2]["messages"], ensure_ascii=False)


def test_picking_memories_does_not_think(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네"), facts()], model_thinking=True, tidy_enabled=False)
    wait_for_task(client, chat(client, "나 매운 거 못 먹어")["task_id"], "completed")
    wait_until_idle(client)
    tidy(client)
    assert modes(sent) == ["enabled", "disabled"]


def test_the_last_step_answers_without_thinking(deepseek):  # noqa: F811
    client, sent = deepseek(
        [*[thinking(tool_reply("get_current_time"))] * 2, text_reply("정리한 답")],
        model_thinking=True,
        agent_max_steps=3,
    )
    task = wait_for_task(client, chat(client)["task_id"], "completed")
    assert task["result"] == "정리한 답" and modes(sent) == ["enabled", "enabled", "disabled"]
    assert not sent[-1].get("tools")


def test_a_thought_cut_by_the_token_limit_is_not_an_answer(deepseek):  # noqa: F811
    client, _ = deepseek([thinking(text_reply(finish="length"))], model_thinking=True)
    task = wait_for_task(client, chat(client)["task_id"], "failed")
    assert "토큰 상한" in task["error"] and "속으로" not in json.dumps(task, ensure_ascii=False)


def test_a_false_claim_made_after_thinking_is_still_rewritten(deepseek):  # noqa: F811
    client, sent = deepseek(
        [thinking(text_reply("캘린더에 등록했습니다.")), thinking(text_reply("아직 등록하지 않았습니다."))],
        model_thinking=True,
    )
    task = wait_for_task(client, chat(client, "내일 3시 치과 넣어 줘")["task_id"], "completed")
    assert task["result"] == "아직 등록하지 않았습니다."
    assert sent[1]["messages"][-2]["reasoning_content"] == THOUGHT


@pytest.mark.parametrize("value, on", [("true", True), ("false", False)])
def test_the_setting_is_read_from_the_environment(monkeypatch, value, on):
    monkeypatch.setenv("OPEN_PICKLE_MODEL_THINKING", value)
    assert Settings(_env_file=None).model_thinking is on

"""답을 쓰는 중에 앱이 다시 연결하면, 여기까지의 글을 한 번 받고 그 뒤를 이어 받는다."""
from __future__ import annotations

import asyncio

import pytest

from app.relay import Relay
from app.schemas import TaskStatus
from app.turns import Turns, answer_message_id

from .conftest import TOKEN
from .test_agent import text_reply
from .test_background_jobs import _set, say_then_use
from .test_runtime import receive_until, wait_for_task
from .test_turns import add_gate, running, say, talk, until  # noqa: F401

SOCKET = f"/ws/chat?token={TOKEN}"


class Writing:
    """조각을 하나씩, allow 로 허락한 만큼만 보내는 모델의 답."""

    status_code = 200

    def __init__(self, *parts):
        self.parts, self.allowed = parts, 0

    def allow(self, count):
        self.allowed += count

    @property
    async def content(self):
        for number, part in enumerate(self.parts):
            while self.allowed <= number:
                await asyncio.sleep(0.005)
            yield text_reply(part).content.split(b"\n\n")[1] + b"\n\n"
        yield text_reply("").content


def joined(events):
    """앱이 하는 대로 조각을 이은 글."""
    text = ""
    for event in events:
        if event["type"] == "chat.delta":
            data = event["data"]
            text = data["delta"] if data.get("replace") else text + data["delta"]
    return text


def deltas(events):
    return [e["data"] for e in events if e["type"] == "chat.delta"]


def written(client, task_id):
    turn = client.app.state.runtime.turns.get(task_id)
    return turn.written() if turn is not None else ""


PARTS = ("첫째 문장입니다. ", "둘째 👩‍💻 문장입니다. ", "셋째 문장입니다. ", "넷째 문장입니다.")


@pytest.mark.parametrize("seen", [1, 3])
def test_a_reconnected_app_gets_the_answer_so_far_once(talk, seen):  # noqa: F811
    reply = Writing(*PARTS)
    client, _, _ = talk([reply], [text_reply("끝")])
    with client.websocket_connect(SOCKET) as first:
        task_id = say(client, "길게 써 줘")["task_id"]
        reply.allow(seen)
        until(lambda: written(client, task_id) == "".join(PARTS[:seen]))
        with client.websocket_connect(SOCKET) as second:
            ready, so_far = second.receive_json(), second.receive_json()
            reply.allow(len(PARTS))
            events = [so_far, *receive_until(second, "chat.completed")]
        whole = receive_until(first, "chat.completed")
    assert ready["type"] == "session.ready"
    assert so_far["data"]["delta"] == "".join(PARTS[:seen]) and so_far["data"]["replace"] is True
    assert [d["seq"] for d in deltas(events)] == list(range(seen, len(PARTS) + 1))
    assert [d["seq"] for d in deltas(whole)] == list(range(1, len(PARTS) + 1))
    done = events[-1]["data"]
    assert joined(events) == joined(whole) == done["text"] == "".join(PARTS)
    assert {d["message_id"] for d in deltas(events)} == {done["message_id"]}


def test_an_app_closed_and_opened_while_an_answer_is_written_misses_nothing(talk):  # noqa: F811
    """셋째 문장까지 본 앱을 껐다 켠다. 그사이 두 문장을 더 썼다."""
    sentences = [f"{number}번째 문장입니다. " for number in range(1, 15)]
    reply = Writing(*sentences)
    client, _, _ = talk([reply], [text_reply("끝")])
    with client.websocket_connect(SOCKET) as ws:
        task_id = say(client, "길게 써 줘")["task_id"]
        reply.allow(3)
        seen = []
        while joined(seen) != "".join(sentences[:3]):
            seen.append(ws.receive_json())
    reply.allow(2)
    until(lambda: written(client, task_id) == "".join(sentences[:5]))
    with client.websocket_connect(SOCKET) as ws:
        assert ws.receive_json()["type"] == "session.ready"
        reply.allow(len(sentences))
        events = receive_until(ws, "chat.completed")
    assert deltas(events)[0]["delta"].startswith("".join(sentences[:5]))
    assert joined(events).strip() == events[-1]["data"]["text"].strip() == "".join(sentences).strip()


def test_every_answer_being_written_is_sent(talk):  # noqa: F811
    reply = Writing("부산은 ", "흐립니다.")
    client, _, _ = talk([say_then_use("서울을 찾아볼게요. ", "slow"), text_reply("맑습니다.")], [reply])
    first, release = running(client)
    second = say(client, "부산 날씨도 알려 줘")
    reply.allow(1)
    until(lambda: written(client, second["task_id"]) == "부산은 ")
    with client.websocket_connect(SOCKET) as ws:
        ws.receive_json()
        # 첫 답의 글과 도는 툴, 둘째 답의 글
        so_far = deltas([ws.receive_json() for _ in range(3)])
        reply.allow(1)
        release()
        for task in (first, second):
            wait_for_task(client, task["task_id"], "completed")
    assert {d["task_id"]: d["delta"].split()[0] for d in so_far} == {
        first["task_id"]: "서울을",
        second["task_id"]: "부산은",
    }


def test_words_said_before_a_tool_are_sent_while_it_runs(talk):  # noqa: F811
    client, _, _ = talk([say_then_use("찾아볼게요. ", "slow"), text_reply("맑습니다.")], [text_reply("끝")])
    first, release = running(client)
    with client.websocket_connect(SOCKET) as ws:
        assert ws.receive_json()["type"] == "session.ready"
        so_far = ws.receive_json()
        release()
        events = [so_far, *receive_until(ws, "chat.completed")]
    assert so_far["data"]["delta"].startswith("찾아볼게요.")
    assert joined(events).strip() == events[-1]["data"]["text"]


def started(events):
    return [e["data"] for e in events if e["type"] == "tool.started"]


def turn_of(client, task):
    return client.app.state.runtime.turns.get(task["task_id"])


def test_the_tool_running_now_is_told_again_after_the_words(talk):  # noqa: F811
    """앱은 글을 받으면 하는 일을 감춘다. 처음에 보낸 것을 그대로 다시 보내므로 새로 나가는 글은 없다."""
    client, _, _ = talk([say_then_use("찾아볼게요. ", "slow"), text_reply("맑습니다.")], [text_reply("끝")])
    with client.websocket_connect(SOCKET) as first:
        _, release = running(client)
        whole = receive_until(first, "tool.started")
        with client.websocket_connect(SOCKET) as second:
            events = [second.receive_json(), second.receive_json()]
            release()
            events += receive_until(second, "chat.completed")
        whole += receive_until(first, "chat.completed")
    assert [e["type"] for e in events[:3]] == ["session.ready", "chat.delta", "tool.started"]
    assert started(events) == started(whole) and len(started(whole)) == 1
    numbers = [e["data"]["seq"] for e in whole if e["type"] in ("chat.delta", "tool.started")]
    assert numbers == list(range(1, len(numbers) + 1))


def test_only_the_last_of_two_tools_is_told_again(talk):  # noqa: F811
    client, _, _ = talk(
        [say_then_use("찾아볼게요. ", "slow"), say_then_use("", "slower"), text_reply("맑습니다.")], [text_reply("끝")]
    )
    ran, release_second = add_gate(client, "slower")
    _, release = running(client)
    release()
    until(lambda: ran)
    with client.websocket_connect(SOCKET) as ws:
        ws.receive_json()
        so_far = ws.receive_json()
        release_second()
        events = [so_far, *receive_until(ws, "chat.completed")]
    assert [e["type"] for e in events[:2]] == ["chat.delta", "tool.started"]
    assert [d["tool_name"] for d in started(events)] == ["slower"]


def test_a_tool_that_ended_is_not_told_again(talk):  # noqa: F811
    reply = Writing("맑습니다.")
    client, _, _ = talk([say_then_use("찾아볼게요. ", "slow"), reply], [text_reply("끝")])
    first, release = running(client)
    assert turn_of(client, first).doing["tool_name"] == "slow"
    release()
    until(lambda: turn_of(client, first).doing is None)
    with client.websocket_connect(SOCKET) as ws:
        ws.receive_json()
        reply.allow(1)
        events = receive_until(ws, "chat.completed")
    assert deltas(events)[0]["delta"].startswith("찾아볼게요.") and started(events) == []


def test_a_tool_running_before_the_first_word_is_in_the_steps(talk):  # noqa: F811
    """글이 없으면 앱이 연결할 때 묻는 태스크에서 안다. 여기서도 보내면 앱은 같은 일을 두 번 한 것으로 적는다."""
    client, _, _ = talk([say_then_use("", "slow"), text_reply("맑습니다.")], [text_reply("끝")])
    first, release = running(client)
    label = turn_of(client, first).doing["text"]
    with client.websocket_connect(SOCKET) as ws:
        ws.receive_json()
        task = client.get(f"/api/v1/tasks/{first['task_id']}", headers={"Authorization": f"Bearer {TOKEN}"}).json()
        release()
        events = receive_until(ws, "chat.completed")
    assert task["steps"] == [label] and started(events) == []
    assert joined(events) == "맑습니다."


def test_nothing_is_sent_before_the_first_word_or_after_the_last(talk):  # noqa: F811
    reply = Writing("맑습니다.")
    client, _, _ = talk([reply], [text_reply("끝")])
    task_id = say(client, "날씨 알려 줘")["task_id"]
    until(lambda: client.app.state.runtime.turns.get(task_id))
    with client.websocket_connect(SOCKET) as ws:
        reply.allow(1)
        events = receive_until(ws, "chat.completed")
    assert [(d["delta"], d.get("replace")) for d in deltas(events)] == [("맑습니다.", None)]
    wait_for_task(client, task_id, "completed")
    until(lambda: client.app.state.runtime.turns.get(task_id) is None)
    with client.websocket_connect(SOCKET) as ws:
        ws.receive_json()
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"


def test_an_app_connecting_while_the_answer_is_saved_gets_the_saved_one(talk, monkeypatch):  # noqa: F811
    client, _, _ = talk([text_reply("맑습니다.")], [text_reply("끝")])
    store = client.app.state.runtime.store
    add, saving, go_on = store.add_message, [], asyncio.Event()

    async def slow(conversation_id, role, *args, **fields):
        if role == "assistant":
            saving.append(role)
            await go_on.wait()
        return await add(conversation_id, role, *args, **fields)

    monkeypatch.setattr(store, "add_message", slow)
    say(client, "날씨 알려 줘")
    until(lambda: saving)
    with client.websocket_connect(SOCKET) as ws:
        assert ws.receive_json()["type"] == "session.ready"
        client.portal.call(asyncio.sleep, 0.1)
        client.portal.call(_set, go_on)
        events = receive_until(ws, "chat.completed")
    assert deltas(events) == [] and events[-1]["data"]["text"] == "맑습니다."


# --- 연결마다 맞추기 ---


def answer_in(turns, *parts, task_id="task_1"):
    """조각을 여럿 쓴 답과, 그 조각을 버스가 나르는 이벤트들."""
    answer = turns.start(task_id, "conv_main")
    text, events = [], []
    answer.written = lambda: "".join(text)
    for part in parts:
        text.append(part)
        answer.number()
        events.append(delta(answer, part))
    return answer, events


def delta(answer, part, **more):
    data = {"task_id": answer.task_id, "message_id": answer_message_id(answer.task_id), "delta": part, **more}
    return {"type": "chat.delta", "ts": "2026-12-28T00:00:00+00:00", "data": {**data, "seq": answer.pieces}}


def tool(answer, text):
    """툴을 시작했다."""
    answer.doing = {"task_id": answer.task_id, "tool_name": "web_search", "text": text, "seq": answer.number()}
    return {"type": "tool.started", "ts": "2026-12-28T00:00:00+00:00", "data": answer.doing}


def sent(relay, events):
    return [e for event in events for e in relay.fit(event)]


async def test_pieces_still_on_the_way_are_not_sent_twice():
    """Redis 를 거치면 여기까지의 글에 이미 든 조각이 그 뒤에 온다."""
    turns = Turns()
    _, events = answer_in(turns, "가", "나", "다")
    relay = Relay(turns)
    ((_, so_far),) = relay.catch_up()
    assert (so_far["delta"], so_far["seq"]) == ("가나다", 3)
    assert sent(relay, events) == []


async def test_a_piece_the_bus_dropped_is_made_up_for():
    turns = Turns()
    answer, events = answer_in(turns, "가", "나", "다", "라")
    relay = Relay(turns)
    out = sent(relay, [events[0], events[2], events[3]])
    assert joined(out) == "가나다라" == answer.written()
    assert [e["data"].get("replace") for e in out] == [None, True]


async def test_a_tool_still_on_the_way_is_not_started_again():
    """앱은 같은 툴을 두 번 들으면 한 번 끝낸 것으로 적는다."""
    turns = Turns()
    answer, events = answer_in(turns, "찾아볼게요. ")
    events += [tool(answer, "웹 검색"), tool(answer, "웹페이지 읽기")]
    relay = Relay(turns)
    assert [(kind, data.get("text")) for kind, data in relay.catch_up()] == [("chat.delta", None), ("tool.started", "웹페이지 읽기")]
    assert sent(relay, events) == []
    third = tool(answer, "지도 보기")
    assert sent(relay, [third]) == [third]


async def test_words_written_after_a_tool_mean_it_ended():
    """시간이 다 되면 도는 툴이 끊기고, 끝났다는 말 없이 마무리하는 글이 나온다."""
    turns = Turns()
    answer, _ = answer_in(turns, "찾아볼게요. ")
    tool(answer, "웹 검색")
    answer.number()
    assert [kind for kind, _ in Relay(turns).catch_up()] == ["chat.delta"]


async def test_a_piece_dropped_before_a_tool_is_made_up_for():
    turns = Turns()
    answer, events = answer_in(turns, "찾아", "볼게요. ")
    started = tool(answer, "웹 검색")
    out = sent(Relay(turns), [events[0], started])
    assert joined(out) == answer.written() and out[-1] == started
    assert [e["type"] for e in out] == ["chat.delta", "chat.delta", "tool.started"]


async def test_a_rewritten_answer_replaces_what_was_dropped():
    turns = Turns()
    answer, events = answer_in(turns, "가", "나")
    answer.number()
    out = sent(Relay(turns), [events[0], delta(answer, "고쳐 쓴 답", replace=True)])
    assert joined(out) == "고쳐 쓴 답" and len(out) == 2


async def test_a_rewrite_still_on_the_way_is_not_sent_again():
    """이미 받은 고쳐 쓴 글이 늦게 또 오면 번호를 거기서부터 다시 세어, 그 뒤의 툴도 두 번 시작한다."""
    turns = Turns()
    answer, events = answer_in(turns, "가", "고쳐 쓴 답")
    events[1]["data"]["replace"] = True
    events.append(tool(answer, "웹 검색"))
    relay = Relay(turns)
    assert [kind for kind, _ in relay.catch_up()] == ["chat.delta", "tool.started"]
    assert sent(relay, events) == []


async def test_an_answer_begun_again_replaces_the_old_one_on_the_same_connection():
    """답을 쓰던 서버만 다시 켜지고 앱은 다른 서버에 연결된 채일 수 있다. 번호는 1부터 다시 온다."""
    turns = Turns()
    _, old = answer_in(Turns(), "쓰다 ", "만 ", "글")
    answer, new = answer_in(turns, "다시 ", "쓴 ", "글")
    new[0]["data"]["replace"] = True
    relay = Relay(Turns())
    assert joined(sent(relay, [*old, *new])) == "다시 쓴 글"
    # 여기까지의 글을 이미 받은 연결에 그 조각들이 늦게 와도 끝은 같다.
    late = Relay(turns)
    first = [{"type": kind, "data": data} for kind, data in late.catch_up()]
    assert joined([*first, *sent(late, new)]) == "다시 쓴 글" == answer.written()


async def test_an_answer_begun_again_here_is_not_taken_for_a_late_rewrite():
    """다른 서버가 쓰던 답을 이 서버가 이어서 하면, 벌써 그만큼 썼더라도 옛 글 뒤에 붙이지 않는다."""
    turns = Turns()
    relay = Relay(turns)
    _, old = answer_in(Turns(), "쓰다 ", "만 ", "글")
    before = sent(relay, old)
    answer, new = answer_in(turns, "다시 ", "쓴 ", "긴 ", "글")
    new[0]["data"]["replace"] = True
    assert joined([*before, *sent(relay, new)]) == answer.written() == "다시 쓴 긴 글"


async def test_an_answer_being_saved_is_left_to_the_saved_text():
    """저장한 글에는 붙은 파일이 있다. 쓰다 만 글로 덮으면 파일이 사라져 보인다."""
    turns = Turns()
    answer, events = answer_in(turns, "가", "나")
    answer.saved = True
    relay = Relay(turns)
    assert list(relay.catch_up()) == []
    assert sent(relay, events[1:]) == events[1:]


async def test_events_without_a_number_pass_as_they_are():
    """맡긴 일과 예약 실행의 조각, 다른 서버가 쓰는 답, 답이 아닌 이벤트."""
    turns = Turns()
    answer, events = answer_in(Turns(), "가", "나")
    unnumbered = delta(answer, "다")
    del unnumbered["data"]["seq"]
    other = {"type": "tool.started", "ts": "", "data": {"task_id": answer.task_id}}
    given = [unnumbered, unnumbered, events[1], other]
    assert sent(Relay(turns), given) == given


async def test_a_finished_answer_is_forgotten():
    turns = Turns()
    answer, events = answer_in(turns, "가")
    relay = Relay(turns)
    assert sent(relay, events) == events and relay._sent == {answer.task_id: 1}
    done = {"type": "task.updated", "ts": "", "data": {"task": {"id": answer.task_id, "status": TaskStatus.COMPLETED.value}}}
    assert sent(relay, [done]) == [done] and relay._sent == {}

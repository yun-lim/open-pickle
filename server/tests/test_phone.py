"""폰의 연락처와 일정 찾기. 앱이 할 일은 시험이 대신한다."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime

import pytest

from app import schemas as s
from app.jobs import Job, JobOrigin
from app.tools import phone
from app.tools.addresses import KnownAddresses
from app.tools.phone import CALENDAR, CONTACTS, PHONE_TOOLS, PhoneLookups
from app.tools.registry import ToolError, ToolRegistry

from .conftest import TOKEN
from .test_agent import chat, deepseek, receive_until, text_reply, tool_reply  # noqa: F401
from .test_runtime import wait_for_task

URL = f"/ws/chat?token={TOKEN}"
NEW_APP = {"url": URL, "headers": {"X-App-Phone": "contacts=on, calendar=ask"}}
NUMBER = "010-1234-5678"
KIM = {"name": "김철수", "company": "한빛상사", "title": "대리", "phones": [{"number": NUMBER, "label": "휴대전화"}]}
ASKS_KIM = tool_reply(CONTACTS, json.dumps({"names": ["김대리"]}))


def lookup_of(ws):
    return receive_until(ws, "phone.lookup.requested")[-1]["data"]["lookup"]


def answer(client, lookup, **body):
    return client.post(f"/api/v1/phone/lookups/{lookup['id']}/answer", json=body)


def offered(request):
    return {t["function"]["name"]: t["function"]["description"] for t in request["tools"]}


def told(sent):
    """모델이 마지막으로 받은 툴 결과"""
    return [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][-1]


def ask(client, lookup_answers, text="김대리 번호 뭐야?"):
    """앱이 lookup_answers 를 차례로 답하게 하고 끝난 답의 태스크 id 를 돌려준다."""
    with client.websocket_connect(**NEW_APP) as ws:
        accepted = chat(client, text)
        lookup = lookup_of(ws)
        for body in lookup_answers:
            assert answer(client, lookup, **body).status_code == 204
        receive_until(ws, "chat.completed")
    wait_for_task(client, accepted["task_id"], "completed")
    return accepted, lookup


def test_only_what_the_phone_found_reaches_the_model_and_it_is_not_kept(deepseek):  # noqa: F811
    client, sent = deepseek([ASKS_KIM, text_reply("한빛상사 김철수 대리입니다"), text_reply("네")])
    accepted, lookup = ask(client, [{"status": "found", "contacts": [KIM], "total": 1}])

    assert (lookup["kind"], lookup["names"], lookup["limit"]) == ("contacts", ["김대리"], 10)
    assert json.loads(told(sent)) == {"contacts": [KIM]}

    runtime = client.app.state.runtime
    conversation = accepted["conversation_id"]
    wait_for_task(client, chat(client, "고마워", conversation)["task_id"], "completed")
    messages = client.get("/api/v1/chat/messages", params={"conversation_id": conversation}).json()["items"]
    record = next(m["text"] for m in messages if m["role"] == "tool")
    assert record.startswith(f"{CONTACTS}: 찾아봤습니다")
    assert NUMBER not in json.dumps(messages, ensure_ascii=False)
    assert NUMBER not in str(client.portal.call(runtime.store.list_audit))
    assert NUMBER not in json.dumps(sent[2], ensure_ascii=False)


def test_an_app_that_cannot_look_is_not_offered_the_tools(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    for headers in ({}, {"X-App-Phone": ""}, {"X-App-Phone": "contacts=maybe, photos=on"}):
        with client.websocket_connect(URL, headers=headers) as ws:
            chat(client)
            receive_until(ws, "chat.completed")
        assert not offered(sent[-1]).keys() & {*PHONE_TOOLS}
        about = client.portal.call(client.app.state.runtime.tools.get("about_me").handler, {})
        assert "폰 연락처 찾기" not in about


def test_a_mac_does_not_change_what_the_phone_can_do(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    runtime = client.app.state.runtime
    mac = {"url": URL, "headers": {"X-App": "mac", "X-App-Phone": "contacts=off", "X-App-Cards": ""}}
    with client.websocket_connect(**mac):
        assert not runtime.app_connected.is_set()
    phone_app = {"X-App-Phone": "contacts=on, calendar=ask", "X-App-Cards": "login"}
    with client.websocket_connect(URL, headers=phone_app), client.websocket_connect(**mac) as ws:
        chat(client)
        receive_until(ws, "chat.completed")
    assert offered(sent[-1]).keys() >= {*PHONE_TOOLS}
    assert runtime.app_cards == {"login"}


def test_how_often_the_calendar_is_read_depends_on_what_the_user_allowed(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    for state, when in (("ask", phone.ONLY_WHEN_NEEDED), ("off", phone.ONLY_WHEN_NAMED), ("on", phone.WITH_GOOGLE)):
        with client.websocket_connect(URL, headers={"X-App-Phone": f"contacts=off, calendar={state}"}) as ws:
            chat(client, "내일 일정 뭐야")
            receive_until(ws, "chat.completed")
        described = offered(sent[-1])
        assert CONTACTS in described
        assert described[CALENDAR].endswith(when)


@pytest.mark.parametrize("status", ["denied", "off", "closed", "failed"])
def test_not_being_able_to_look_is_not_told_as_nobody_there(deepseek, status):  # noqa: F811
    client, sent = deepseek([ASKS_KIM, text_reply("폰의 연락처를 보지 못했습니다")])
    ask(client, [{"status": status}])
    assert told(sent) == phone.WHY_NOT[status].format("연락처")
    assert "없다고 하지 말고" in told(sent)
    assert phone.NOBODY not in told(sent)


def test_nobody_found_is_told_as_such(deepseek):  # noqa: F811
    client, sent = deepseek([ASKS_KIM, text_reply("연락처에 없습니다")])
    ask(client, [{"status": "found"}])
    assert json.loads(told(sent)) == {"contacts": [], "note": phone.NOBODY}


def test_the_model_is_told_when_there_are_more(deepseek):  # noqa: F811
    client, sent = deepseek([ASKS_KIM, text_reply("어느 김대리인가요?")])
    ask(client, [{"status": "found", "contacts": [KIM] * 10, "total": 23}])
    found = json.loads(told(sent))
    assert len(found["contacts"]) == 10
    assert found["note"] == phone.MORE_PEOPLE.format(23, 10)


def test_more_than_the_limit_is_refused(client):
    assert answer(client, {"id": "phl_x"}, status="found", contacts=[KIM] * 11).status_code == 422
    assert answer(client, {"id": "phl_x"}, status="found").status_code == 404


def test_an_app_that_does_not_answer_is_not_waited_for_long(deepseek, monkeypatch):  # noqa: F811
    monkeypatch.setattr(phone, "ANSWER_SECONDS", 0.05)
    client, sent = deepseek([ASKS_KIM, text_reply("폰이 답하지 않았습니다")])
    accepted, lookup = ask(client, [])
    assert told(sent) == phone.NO_ANSWER.format("연락처")
    # 늦게 온 답은 어디에도 가지 않는다.
    assert answer(client, lookup, status="found", contacts=[KIM]).status_code == 404


def test_a_mac_does_not_wait_long_for_a_phone_that_is_off(deepseek, monkeypatch):  # noqa: F811
    monkeypatch.setattr(phone, "AWAY_SECONDS", 0.05)
    client, sent = deepseek([ASKS_KIM, text_reply("폰이 답하지 않았습니다")])
    with client.websocket_connect(**NEW_APP):
        pass
    with client.websocket_connect(URL, headers={"X-App": "mac"}) as ws:
        started = time.monotonic()
        chat(client, "김대리 번호 뭐야?")
        receive_until(ws, "chat.completed")
    assert time.monotonic() - started < phone.ANSWER_SECONDS / 2
    assert told(sent) == phone.NO_ANSWER.format("연락처")


def test_a_phone_that_connects_meanwhile_is_given_time_to_look(monkeypatch):
    monkeypatch.setattr(phone, "AWAY_SECONDS", 0.05)

    async def look():
        found = lookups()
        found.left()
        looking = asyncio.create_task(found.contacts({"names": ["김대리"]}))
        await asyncio.sleep(0)
        found.connected("contacts=on")
        await asyncio.sleep(0.2)
        assert found.answer(found.waiting()[0].id, s.PhoneAnswer(status="found", contacts=[KIM], total=1))
        return json.loads(await looking)

    assert asyncio.run(look()) == {"contacts": [KIM]}


def test_the_phone_asking_for_permission_is_given_longer(deepseek, monkeypatch):  # noqa: F811
    monkeypatch.setattr(phone, "ANSWER_SECONDS", 1.0)
    monkeypatch.setattr(phone, "ASKING_SECONDS", 1.5)
    client, sent = deepseek([ASKS_KIM, text_reply("권한 창에 답하지 않으셨습니다")])
    ask(client, [{"status": "asking"}])
    assert told(sent) == phone.NOT_PRESSED.format("연락처")


def test_an_app_that_comes_back_is_asked_again(deepseek):  # noqa: F811
    client, sent = deepseek([ASKS_KIM, text_reply("김철수 대리입니다")])
    with client.websocket_connect(**NEW_APP) as ws:
        accepted = chat(client, "김대리 번호 뭐야?")
        lookup = lookup_of(ws)
    with client.websocket_connect(**NEW_APP) as ws:
        assert lookup_of(ws) == lookup
        assert answer(client, lookup, status="found", contacts=[KIM], total=1).status_code == 204
        receive_until(ws, "chat.completed")
    wait_for_task(client, accepted["task_id"], "completed")
    assert json.loads(told(sent)) == {"contacts": [KIM]}


def test_the_days_are_read_like_the_google_calendar(deepseek):  # noqa: F811
    days = json.dumps({"start": "2027-01-18", "end": "2027-01-19", "query": "치과"})
    client, sent = deepseek([tool_reply(CALENDAR, days), text_reply("치과가 있습니다")])
    event = {"title": "치과", "start": "2027-01-18T10:00+09:00", "end": "2027-01-18T11:00+09:00", "calendar": "내 캘린더"}
    _, lookup = ask(client, [{"status": "found", "events": [event], "total": 1}], "폰 캘린더에 치과 언제야?")
    span = [datetime.fromisoformat(lookup[at]).isoformat() for at in ("start", "end")]
    assert span == ["2027-01-18T00:00:00+09:00", "2027-01-20T00:00:00+09:00"]
    assert (lookup["kind"], lookup["query"], lookup["limit"]) == ("calendar", "치과", 50)
    assert json.loads(told(sent)) == {"events": [event]}


def test_work_done_without_the_user_does_not_look_at_the_phone(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("했습니다")])
    runtime = client.app.state.runtime
    with client.websocket_connect(**NEW_APP):
        body = {"title": "안부", "prompt": "김대리 번호 알려 줘", "schedule_type": "daily", "daily_time": "07:00"}
        schedule = client.post("/api/v1/schedules", json=body).json()
        run = client.post(f"/api/v1/schedules/{schedule['id']}/run").json()
        wait_for_task(client, run["task_id"], "completed")
        wait_for_task(client, chat(client)["task_id"], "completed")
    assert not offered(sent[0]).keys() & {*PHONE_TOOLS}
    assert offered(sent[-1]).keys() >= {*PHONE_TOOLS}
    job = Job("task_1", "조사", "조사해 줘", JobOrigin("conv_1", "msg_1", KnownAddresses()))
    assert not {t.spec.name for t in job.tools(runtime.tools).tools} & {*PHONE_TOOLS}


# --- 앱 없이 ---


def lookups(respond=None, header="contacts=on, calendar=ask"):
    async def announce(lookup):
        if respond is not None:
            assert found.answer(lookup.id, respond)

    found = PhoneLookups(announce)
    if header is not None:
        found.connected(header)
    return found


@pytest.mark.parametrize("names", [None, "김대리", [], [""], ["  "], ["%"], [3], ["가"] * 6, ["가" * 41]])
def test_a_search_for_nothing_is_not_sent_to_the_phone(names):
    with pytest.raises(ToolError, match="names"):
        asyncio.run(lookups(s.PhoneAnswer(status="found")).contacts({"names": names}))


def test_a_long_mail_address_is_looked_for_whole():
    async def look():
        found = lookups()
        looking = asyncio.create_task(found.contacts({"names": [address]}))
        await asyncio.sleep(0)
        asked = found.waiting()[0]
        found.answer(asked.id, s.PhoneAnswer(status="found", contacts=[KIM], total=1))
        return asked.names, json.loads(await looking)["contacts"][0]["name"]

    address = "firstname.lastname@overseas-sales.example.com"
    assert asyncio.run(look()) == ([address], KIM["name"])


@pytest.mark.parametrize(
    ("before", "status", "after"),
    [("ask", "found", "on"), ("ask", "denied", "off"), ("on", "off", "off"), ("off", "found", "on"), ("ask", "closed", "ask")],
)
def test_what_the_app_answers_is_remembered_until_it_connects_again(before, status, after):
    async def look():
        found = lookups(s.PhoneAnswer(status=status), f"calendar={before}")
        try:
            await found.calendar({})
        except ToolError:
            pass
        return phone.WITH_GOOGLE in found.fit(ToolRegistry(found.tools())).get(CALENDAR).spec.description, found._app

    always, app = asyncio.run(look())
    assert (always, app) == (after == "on", {"calendar": after})


def test_an_old_app_that_connects_after_a_restart_is_told_to_update(monkeypatch):
    monkeypatch.setattr(phone, "ANSWER_SECONDS", 0.01)

    async def look(header):
        found = lookups(header=None)
        assert found.unseen() == ()
        if header is not None:
            found.connected(header)
        await found.contacts({"names": ["엄마"]})

    with pytest.raises(ToolError, match="앱을 업데이트하면"):
        asyncio.run(look(""))
    with pytest.raises(ToolError, match="답하지 않아"):
        asyncio.run(look(None))


def test_several_people_are_not_chosen_between_by_the_model():
    two = s.PhoneAnswer(status="found", contacts=[KIM, {**KIM, "company": "새빛"}], total=2)
    assert json.loads(asyncio.run(lookups(two).contacts({"names": ["김대리"]})))["note"] == phone.WHICH_ONE


def test_nothing_that_waits_is_left_behind():
    async def look():
        found = lookups()
        looking = asyncio.create_task(found.contacts({"names": ["엄마"]}))
        await asyncio.sleep(0)
        assert [one.names for one in found.waiting()] == [["엄마"]]
        looking.cancel()
        await asyncio.gather(looking, return_exceptions=True)
        return found.waiting()

    assert asyncio.run(look()) == []

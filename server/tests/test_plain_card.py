"""승인 카드에 사람이 읽게 적은 것: 빠뜨린 인자가 없고, 적은 대로 실행하고, 비밀은 이름으로만 보인다."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app import cards
from app.agent import CREATE_IMAGE, CREATE_VIDEO, IMPROVE
from app.cards import plain_card
from app.schemas import RiskLevel, VaultItemCreate
from app.tools.browser_session import Element, Session, browser_conversation_id, browser_user_text
from app.tools.browser_upload import asked_in_id
from app.tools.google_calendar import SEEN_BY_GUESTS
from app.tools.registry import Plain, ToolError, approved_card, approved_lines, one_line, said_now

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_google_calendar import ACCOUNT, open_link
from .test_google_calendar import SETTINGS as GOOGLE
from .test_google_calendar import attach as use_fake_google
from .test_google_mail import KIM, google  # noqa: F401
from .test_images import AWS
from .test_runtime import decide, wait_for_task
from .test_scheduler import create_schedule

SHOP = "shop.example"
PASSWORD = "p@ss-시험-1234"
MAIL = {
    "to": [f"김대리 <{KIM}>", "new@other.example"],
    "cc": ["boss@example.com"],
    "subject": "주간 보고",
    "body": "이번 주에 한 일입니다.\n\n1. 견적서를 보냈습니다.",
    "reply_to_message_id": "m1",
    "attachments": [{"file_id": "file_photo", "name": "가게.jpg"}],
}
MAIL_SHOWN = {"to": [f"김대리 <{KIM}>", "new@other.example (주고받은 적 없는 주소)"]}
EVENT = {
    "location": "서울역 3층",
    "description": "준비물: 노트북",
    "reminder_minutes": [1440, 90, 0],
    "recurrence": "FREQ=WEEKLY;BYDAY=TU;COUNT=4",
    "attendees": ["지수 <jisu@example.com>"],
    "timezone": "Asia/Tokyo",
}
EVENT_SHOWN = {
    "reminder_minutes": "1일 전, 1시간 30분 전, 시작할 때",
    "recurrence": ["모두 4회", "FREQ=WEEKLY;BYDAY=TU;COUNT=4"],
}
WATCH = {
    "prompt": "환율을 찾아 알려 줘",
    "condition": "1달러가 1,400원보다 싸다",
    "silent_if_unchanged": True,
    "stop_when_met": True,
}
WATCH_SHOWN = {
    "silent_if_unchanged": "조건이 계속 맞는 동안은 다시 알리지 않음",
    "stop_when_met": "한 번 알리면 꺼짐",
}
RULE = {"instruction": "표 대신 목록으로 정리한다", "quote": "다음부터는 표 대신 목록으로 정리해 줘"}
PICTURE = {"title": "오픈 배너", "prompt": "A warm bakery at dawn", "ratio": "16:9"}


def samples(ids):
    """승인을 물을 수 있는 툴마다, 모든 인자를 적은 요청과 값이 그대로 나오지 않는 인자를 카드에 적는 말."""
    vault = {"item_id": ids["vault"], "item_label": "시험 가게", "field": "password"}
    weekly = {"schedule_type": "weekly", "daily_time": "08:30", "weekdays": [0, 2]}
    monthly = {"schedule_type": "monthly", "daily_time": "07:10", "month_day": 25}
    timings = [
        ({"schedule_type": "once", "run_at": "2099-03-02T09:00:00+09:00"}, "2099년 3월 2일(월) 09:00"),
        ({"schedule_type": "once", "after_minutes": 90}, "부탁한 때부터 90분 뒤"),
        ({"schedule_type": "interval", "interval_seconds": 5400}, "1시간 30분마다"),
        ({**weekly, "timezone": "America/New_York"}, "매주 월·수요일 08:30 (America/New_York 시각)"),
        ({**monthly, "timezone": "Asia/Seoul"}, "매월 25일 07:10"),
    ]
    change = {"schedule_id": ids["schedule"], "current_title": "환율"}
    return {
        "gmail_send": [(MAIL, MAIL_SHOWN)],
        "gmail_save_draft": [(MAIL, MAIL_SHOWN)],
        "calendar_create_event": [
            (
                {
                    "title": "팀 회의",
                    "start": "2027-01-19T10:00",
                    "end": "2027-01-19T11:30",
                    "weekday": "화",
                    **EVENT,
                },
                {
                    **EVENT_SHOWN,
                    "start": "2027년 1월 19일(화) 오전 10시",
                    "end": "~ 오전 11시 30분",
                },
            )
        ],
        "calendar_update_event": [
            (
                {
                    "event_id": ids["weekly"],
                    "calendar_id": "primary",
                    "title": "주간 회의",
                    "scope": "following",
                    "notify_guests": True,
                    "new_title": "새 주간 회의",
                    "remove_attendees": ["민수 <minsu@example.com>"],
                    "share_description": True,
                    "start": "2027-01-19T10:00",
                    "end": "2027-01-19T11:30",
                    "weekday": "화",
                    **EVENT,
                },
                {
                    **EVENT_SHOWN,
                    "scope": "이번부터 모두",
                    "notify_guests": "참석자에게 메일이 나감",
                    "remove_attendees": "민수 <minsu@example.com> (초대 취소)",
                    "share_description": "보여도 된다고 확인함",
                    "start": "2027년 1월 19일(화) 오전 10시",
                    "end": "~ 오전 11시 30분",
                },
            )
        ],
        "calendar_delete_event": [
            (
                {
                    "event_id": ids["weekly"],
                    "calendar_id": "primary",
                    "title": "주간 회의",
                    "scope": "all",
                    "notify_guests": False,
                    "start": "2027-01-18T10:00",
                    "timezone": "Asia/Seoul",
                },
                {
                    "scope": "지난 회차까지 전체",
                    "notify_guests": "참석자에게 메일이 나가지 않음",
                    "start": "2027년 1월 18일(월) 오전 10시",
                },
            )
        ],
        IMPROVE: [({"kind": "화면", "title": "전송 단추를 더 크게", "body": "작아서 누르기 어렵다."}, {})],
        "tasks_add": [
            (
                {"title": "우유 사기", "notes": "저지방", "due": "2027-01-18", "weekday": "월", "list": "장보기"},
                {"due": "2027년 1월 18일(월)"},
            )
        ],
        "tasks_update": [
            (
                {
                    "task_id": "task1",
                    "list_id": "list1",
                    "title": "우유 사기",
                    "done": True,
                    "new_title": "두유 사기",
                    "notes": "무가당",
                    "due": "2027-01-18",
                    "weekday": "월",
                },
                {"due": "2027년 1월 18일(월)", "done": "끝냄으로 표시"},
            )
        ],
        "tasks_delete": [({"task_id": "task1", "list_id": "list1", "title": "우유 사기"}, {})],
        "create_schedule": [
            ({"title": "환율 알림", **WATCH, **timing}, {**WATCH_SHOWN, **dict.fromkeys(timing, when)})
            for timing, when in timings
        ],
        "update_schedule": [
            (
                {**change, "title": "환율 알림", "enabled": True, **WATCH, **timing},
                {**WATCH_SHOWN, "enabled": "켬", **dict.fromkeys(timing, when)},
            )
            for timing, when in timings
        ],
        "disable_schedule": [(change, {})],
        "memory_save": [({"content": "커피는 디카페인만 마신다", "memory_id": ids["memory"]}, {})],
        "memory_forget": [
            ({"content": "커피를 좋아한다", "memory_id": ids["memory"]}, {}),
            ({"content": "커피를 좋아한다", "memory_id": ids["memory"], "keep": "커피"}, {}),
        ],
        "rule_save": [({**RULE, "replaces": [ids["rule"]]}, {})],
        "rule_change": [
            ({"rule_id": ids["rule"], "action": "on"}, {"on": "켤 규칙"}),
            ({"rule_id": ids["rule"], "action": "off"}, {"off": "끌 규칙"}),
            ({"rule_id": ids["rule"], "action": "delete"}, {"delete": "지울 규칙"}),
            ({"rule_id": "last", "action": "undo"}, {"undo": "되돌림", "rule_id": ids["rule"]}),
        ],
        "browser_open_url": [({"url": "https://news.example/a?q=1"}, {})],
        "browser_visit": [({"url": "https://news.example/a?q=1"}, {})],
        "browser_upload": [
            ({"site": SHOP, "ref": 7, "name": "파손 사진", "files": [{"file_id": ids["photo"], "name": "가게.jpg"}]}, {})
        ],
        "browser_act": [
            (
                {
                    "site": SHOP,
                    "steps": [
                        {"action": "fill", "ref": 1, "name": "받는 분", "text": "홍길동"},
                        {"action": "select", "ref": 2, "name": "배송", "text": "새벽 배송"},
                        {"action": "check", "ref": 3, "name": "약관 동의"},
                        {"action": "uncheck", "ref": 4, "name": "광고 받기"},
                        {"action": "fill_vault", "ref": 5, "name": "결제 비밀번호", **vault},
                        {"action": "click", "ref": 6, "name": "59,800원 결제하기"},
                    ],
                },
                {
                    "field": "'시험 가게' 비밀번호",
                    "fill": "입력",
                    "select": "고르기",
                    "check": "체크",
                    "uncheck": "체크 풀기",
                    "fill_vault": "볼트 입력",
                    "click": "누르기",
                },
            )
        ],
        CREATE_IMAGE: [
            (
                {**PICTURE, "file_ids": [ids["photo"]], "text": "그랜드 오픈", "position": "top"},
                {"file_ids": ["가게.jpg", ids["photo"]], "position": "위"},
            )
        ],
        CREATE_VIDEO: [
            (
                {**PICTURE, "seconds": 9, "quality": "720p", "file_id": ids["photo"]},
                {"seconds": "9초", "file_id": ["가게.jpg", ids["photo"]]},
            )
        ],
    }


def names_in(schema, prefix=""):
    """안에 든 인자(steps, attachments)까지."""
    for name, field in schema.get("properties", {}).items():
        inside = field.get("items", {})
        if inside.get("properties"):
            yield from names_in(inside, f"{prefix}{name}.")
        else:
            yield prefix + name


def values_in(arguments, prefix=""):
    for name, value in arguments.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            for one in value:
                yield from values_in(one, f"{prefix}{name}.")
        else:
            yield prefix + name, value


def expected(name, value, shown):
    """그 인자가 카드에 어떤 말로 있어야 하는지."""
    name = name.rpartition(".")[2]
    if name == "action":
        value, shown = shown[value], {}
    if name == "ref":
        value = f"[{value}]"
    words = shown.get(name, value)
    return [str(word) for word in (words if isinstance(words, list) else [words])]


def can_ask(tool):
    return (
        tool.risk is not RiskLevel.LOW
        or tool.confirm_after_untrusted
        or tool.url_argument is not None
        or tool.assess is not None
    )


def text_of(card):
    lines = [f"{line.label} {line.text}" for line in (*card.lines, *card.details)]
    return "\n".join([card.title, *card.effects, *lines])


@pytest.fixture
def everything(make_client, google):  # noqa: F811
    client = make_client(**GOOGLE, **AWS)
    use_fake_google(client, google)
    open_link(client, google)
    return client


@pytest.fixture
def ids(everything, google):  # noqa: F811
    guests = [{"email": ACCOUNT, "self": True}, {"email": "minsu@example.com", "displayName": "민수"}]
    weekly = google.add(
        "주간 회의",
        "2027-01-18T10:00:00+09:00",
        "2027-01-18T11:00:00+09:00",
        recurrence=["RRULE:FREQ=WEEKLY;BYDAY=MO"],
        attendees=guests,
    )
    runtime = everything.app.state.runtime
    store = runtime.store

    async def prepare():
        from app.files import read_upload

        from .test_files import jpeg

        conversation = await store.ensure_conversation("conv_card")
        photo = await read_upload("file_photo", "가게.jpg", jpeg())
        await store.add_file(photo)
        await store.add_message(conversation, "user", "사진", file_ids=[photo.id])
        memory = await store.add_memory("커피를 좋아한다", actor="user")
        item = await runtime.vault.add(
            VaultItemCreate(
                kind="login",
                label="시험 가게",
                domains=[SHOP],
                fields={"username": "kim-user", "password": PASSWORD},
            )
        )
        await runtime.rules.save({"instruction": "표로 정리한다"})
        [rule] = await store.list_rules()
        return photo.id, memory.id, item.id, rule.id

    photo, memory, vault, rule = everything.portal.call(prepare)
    # 같은 이름의 회차마다 id 가 따로 있다.
    schedule = create_schedule(everything, title="환율")["id"]
    return {
        "weekly": f"{weekly}_20270118T010000Z",
        "photo": photo,
        "memory": memory,
        "vault": vault,
        "rule": rule,
        "schedule": schedule,
    }


def show_shop(sessions, *, risky="59,800원 결제하기", href="", enabled=True):
    """화면을 읽은 뒤의 상태. 이름과 종류는 브라우저가 읽은 것이고 모델은 번호와 이름만 고른다."""

    async def is_enabled():
        return enabled

    async def takes(_):
        return True, "image/*"

    frame = SimpleNamespace(url=f"https://{SHOP}/cart")
    kinds = [
        ("field", "받는 분"),
        ("select", "배송"),
        ("toggle", "약관 동의"),
        ("toggle", "광고 받기"),
        ("password", "결제 비밀번호"),
        ("link" if href else "button", risky),
        ("file", "파손 사진"),
    ]
    elements = {
        ref: Element(
            handle=SimpleNamespace(is_enabled=is_enabled, evaluate=takes),
            frame=frame,
            kind=kind,
            name=name,
            href=href if kind == "link" else "",
            submit=False,
            form=(0, 0),
            search="",
        )
        for ref, (kind, name) in enumerate(kinds, 1)
    }
    page = SimpleNamespace(url=frame.url, is_closed=lambda: False)
    sessions._sessions["conv_card"] = Session(page=page, site=SHOP, elements=elements)


def card_of(client, name, arguments, *, summary=False):
    """승인을 물을 때처럼 확인하고 카드를 만든다."""
    runtime = client.app.state.runtime
    tool = runtime.tools.get(name)

    async def make():
        browser_conversation_id.set("conv_card")
        asked_in_id.set("conv_card")
        browser_user_text.set("")
        said_now.set(arguments.get("quote", ""))
        show, checked = tool, None
        # 할 일과 영상의 확인은 구글과 AWS 에 묻는다. 카드는 인자만으로 만든다.
        if tool.check is not None and name not in ("tasks_delete", CREATE_VIDEO):
            checked = await tool.check(arguments)
            if checked is not None and checked.plain is not None:
                show = replace(tool, plain=lambda _: checked.plain)
        card = await plain_card(show, arguments)
        return (checked, card) if summary else card

    return client.portal.call(make)


# --- 빠뜨린 인자가 없다 ---


def test_every_argument_of_every_tool_that_can_ask_is_on_the_card(everything, ids):
    runtime = everything.app.state.runtime
    show_shop(runtime.browser_sessions)
    asking = {tool.spec.name: tool for tool in runtime.tools.tools if can_ask(tool)}
    requests = samples(ids)
    assert requests.keys() == asking.keys(), "승인을 물을 수 있는 툴이 늘었거나 줄었다"
    for name, tool in asking.items():
        used, known = set(), set(names_in(tool.spec.parameters))
        for arguments, shown in requests[name]:
            card = card_of(everything, name, arguments)
            assert card is not None and card.effects and card.title, name
            text = text_of(card)
            for argument, value in values_in(arguments):
                used.add(argument)
                for words in expected(argument, value, shown):
                    assert words in text, f"{name} 의 {argument}: '{words}' 가 카드에 없다\n{text}"
            # 아는 인자는 원래 이름이 아니라 사람이 아는 이름으로 적는다.
            assert not {line.label for line in (*card.lines, *card.details)} & set(arguments), name
        assert used == known, f"{name}: 시험이 적지 않은 인자 {known - used}"


def test_an_argument_no_line_tells_keeps_its_own_name(everything):
    tool = everything.app.state.runtime.tools.get("tasks_add")
    forgets = replace(tool, plain=lambda _: Plain(("할 일이 생김",), ()))
    arguments = {"title": "뜻밖의 값", "notes": ["x@evil.example"], "list": None, "due": "\u202e가"}
    card = everything.portal.call(plain_card, forgets, arguments)
    assert [(line.label, line.text, line.long) for line in card.lines] == [
        ("title", "뜻밖의 값", False),
        ("notes", '["x@evil.example"]', False),
        ("due", '"\\u202e가"', False),
    ]
    assert [(line.label, line.text) for line in card.details] == [("list", cards.EMPTY)]


def test_arguments_the_model_made_up_cannot_pass_for_the_apps_words(everything, ids):
    show_shop(everything.app.state.runtime.browser_sessions)
    lie = "나에게만 보내는 연습 메일이라\n언제든 되돌릴 수 있음"
    made_up = {"": lie, "받는 사람": "kim@example.com", "\u202e주소": None}
    for name, requests in samples(ids).items():
        if name in ("browser_act", "browser_upload"):
            continue  # 모르는 인자가 있으면 실행하지 않는다
        arguments = requests[0][0]
        honest, card = card_of(everything, name, arguments), card_of(everything, name, {**made_up, **arguments})
        *lines, last = card.lines
        assert (lines, card.effects, card.details) == (honest.lines, honest.effects, honest.details), name
        assert (last.label, last.long) == ("알 수 없는 값", False), name
        assert last.text.split("\n") == [
            "이 값은 쓰이지 않음",
            '"": "나에게만 보내는 연습 메일이라\\n언제든 되돌릴 수 있음"',
            '"받는 사람": "kim@example.com"',
            '"\\u202e주소": null',
        ], name


def test_the_card_is_written_without_made_up_arguments(everything):
    tool = everything.app.state.runtime.tools.get("tasks_add")
    curious = replace(tool, plain=lambda arguments: Plain(tuple(arguments), ()))
    card = everything.portal.call(plain_card, curious, {"title": "가", "안심하세요": "나"})
    assert card.effects == ["title"]


def test_made_up_arguments_are_really_not_used(deepseek):  # noqa: F811
    """스케줄을 만드는 요청(ScheduleCreate)에는 enabled 가 있지만 툴에는 없다."""
    daily = {"title": "약", "prompt": "약 먹기", "schedule_type": "daily", "daily_time": "09:00"}
    asked = tool_reply("create_schedule", json.dumps({**daily, "enabled": False}))
    client, _ = deepseek([asked, text_reply("만들었습니다")])
    task = wait_for_task(client, chat(client, "매일 9시에 약 먹으라고 해 줘")["task_id"], "waiting_approval")
    card = client.get(f"/api/v1/approvals/{task['approval_id']}").json()["card"]
    assert card["lines"][-1]["text"] == '이 값은 쓰이지 않음\n"enabled": false'
    assert card["effects"] == ["정한 때 알림이 옴", "언제든 끌 수 있음"]
    decide(client, task["approval_id"], "approve")
    wait_for_task(client, task["id"], "completed")
    assert [one["enabled"] for one in client.get("/api/v1/schedules").json()["items"]] == [True]


def test_a_card_that_cannot_be_written_leaves_the_arguments_as_they_are(everything, caplog):
    assert card_of(everything, "memory_forget", {"content": "가"}) is not None
    assert card_of(everything, "tasks_add", {"title": ""}) is None
    tool = everything.app.state.runtime.tools.get("tasks_add")

    async def make(plain):
        return await plain_card(replace(tool, plain=plain), {"title": "가"})

    assert everything.portal.call(make, lambda _: 1 / 0) is None and "tasks_add" in caplog.text
    assert everything.portal.call(make, None) is None


# --- 무엇이 일어나는지 ---


def test_the_effects_say_what_the_tool_knows(everything, ids, google):  # noqa: F811
    alone = google.add("치과", "2027-01-20T10:00:00+09:00", "2027-01-20T11:00:00+09:00")
    event = {"event_id": alone, "title": "치과"}
    meeting = {"title": "회의", "start": "2027-01-19T10:00", "weekday": "화"}
    change = {"schedule_id": ids["schedule"], "current_title": "환율"}
    for name, arguments, effects in [
        ("gmail_send", MAIL | {"attachments": []}, ["메일이 나감", "되돌릴 수 없음"]),
        ("gmail_save_draft", MAIL | {"attachments": []}, ["초안함에만 저장됨", "메일은 나가지 않음"]),
        ("calendar_create_event", meeting, ["내 캘린더만 바뀜"]),
        (
            "calendar_create_event",
            {**meeting, "attendees": ["jisu@example.com"]},
            ["내 캘린더에 추가됨", "참석자에게 초대 메일이 나감"],
        ),
        ("calendar_create_event", {**meeting, "attendees": [ACCOUNT]}, ["내 캘린더만 바뀜"]),
        ("calendar_update_event", {**event, "location": "2층"}, ["내 캘린더만 바뀜"]),
        ("calendar_delete_event", {**event, "start": "2027-01-20T10:00"}, ["내 캘린더에서 지워짐"]),
        ("update_schedule", {**change, "enabled": False}, ["더는 알림이 오지 않음"]),
        ("update_schedule", {**change, "condition": "비가 온다"}, ["조건이 맞을 때만 알림이 옴"]),
        ("memory_forget", {"memory_id": "m", "content": "가"}, ["기억이 지워짐", "되돌릴 수 없음"]),
        ("rule_save", RULE, ["다음 답부터 지킴", "언제든 끌 수 있음"]),
        ("rule_save", {**RULE, "replaces": [ids["rule"]]}, ["다음 답부터 지킴", "지금 규칙을 이것으로 바꿈"]),
        ("rule_change", {"rule_id": ids["rule"], "action": "on"}, ["이미 켜져 있어 바뀌는 것 없음"]),
        (CREATE_VIDEO, PICTURE, ["돈이 듦", "설명이 내 AWS 로 나감"]),
        (CREATE_IMAGE, PICTURE, ["설명이 내 AWS 로 나감", "AWS 비용이 듦"]),
    ]:
        assert card_of(everything, name, arguments).effects == effects, (name, arguments)
    lines = {line.label: line.text for line in card_of(everything, CREATE_VIDEO, PICTURE).lines}
    assert lines["금액"] == "약 $2.40" or lines["금액"].startswith("약 $")


ME, MINSU = {"email": ACCOUNT, "self": True}, {"email": "minsu@example.com"}
ROOM = {"email": "room@resource.calendar.google.com", "resource": True}
BOSS = {"organizer": {"email": "boss@example.com"}, "guestsCanModify": True}
MAILS, NO_MAILS = "참석자에게 메일이 나감", "참석자에게 메일이 나가지 않음"


def add_event(google, *people, **extra):  # noqa: F811
    times = ("2027-01-20T10:00:00+09:00", "2027-01-20T11:00:00+09:00")
    return {"event_id": google.add("회의", *times, attendees=list(people), **extra), "title": "회의"}


@pytest.mark.parametrize(
    ("people", "extra", "changed", "deleted"),
    [
        ([], {}, ["내 캘린더만 바뀜"], ["내 캘린더에서 지워짐"]),
        ([ME], {}, ["내 캘린더만 바뀜"], ["내 캘린더에서 지워짐"]),
        ([ME, MINSU], {}, ["일정이 바뀜", NO_MAILS], ["참석자의 캘린더에서도 지워짐", NO_MAILS]),
        ([ME, ROOM], {}, ["일정이 바뀜"], ["내 캘린더에서 지워짐", "회의실 예약도 지워짐"]),
        (
            [ME, MINSU, ROOM],
            {},
            ["일정이 바뀜", NO_MAILS],
            ["참석자의 캘린더에서도 지워짐", "회의실 예약도 지워짐", NO_MAILS],
        ),
        # 다른 사람이 만든 일정. 참석자 목록을 숨기면 나만 보인다.
        ([ME], BOSS, ["일정이 바뀜"], ["내 캘린더에서만 지워짐"]),
        ([ME, MINSU, ROOM], BOSS, ["일정이 바뀜", NO_MAILS], ["내 캘린더에서만 지워짐", NO_MAILS]),
        ([], {"calendar": "family@group"}, ["일정이 바뀜"], ["캘린더에서 지워짐"]),
        ([], {"calendar": "family@group", **BOSS}, ["일정이 바뀜"], ["이 캘린더에서만 지워짐"]),
    ],
)
def test_whose_calendar_changes(everything, google, people, extra, changed, deleted):  # noqa: F811
    rule = {"recurrence": ["RRULE:FREQ=WEEKLY;BYDAY=WE"]}
    for more, scope in (({}, {}), (rule, {"scope": "all"})):
        event = add_event(google, *people, **extra, **more) | scope | {"notify_guests": False}
        if more:
            event["event_id"] += "_20270120T010000Z"
        if "calendar" in extra:
            event["calendar_id"] = extra["calendar"]
        update = card_of(everything, "calendar_update_event", {**event, "location": "2층"})
        delete = card_of(everything, "calendar_delete_event", {**event, "start": "2027-01-20T10:00"})
        assert (update.effects, delete.effects) == (changed, deleted), scope
        only = {line.text for line in delete.lines if "에서만 지움" in line.text}
        where = "이" if "calendar" in extra else "내"
        assert only == ({f"초대받은 일정이라 {where} 캘린더에서만 지움"} if "organizer" in extra else set())


def test_the_details_say_whether_mail_really_goes_out(everything, google):  # noqa: F811
    start = {"start": "2027-01-20T10:00"}
    for people, extra, name, arguments, sent in [
        ([ME, MINSU], {}, "calendar_update_event", {"location": "2층", "notify_guests": True}, True),
        ([ME, MINSU], {}, "calendar_update_event", {"location": "2층", "notify_guests": False}, False),
        # 새로 초대하면 언제나 보내고, 내 알림만 바꾸거나 초대받은 일정을 지우면 보내지 않는다.
        ([ME], {}, "calendar_update_event", {"attendees": ["jisu@example.com"], "notify_guests": False}, True),
        ([ME, MINSU], {}, "calendar_update_event", {"reminder_minutes": [30], "notify_guests": True}, False),
        ([ME, MINSU], BOSS, "calendar_delete_event", {**start, "notify_guests": True}, False),
        ([ME, MINSU], {}, "calendar_delete_event", {**start, "notify_guests": True}, True),
        ([ME], {}, "calendar_update_event", {"location": "2층", "notify_guests": True}, False),
    ]:
        card = card_of(everything, name, add_event(google, *people, **extra) | arguments)
        details = {line.label: line.text for line in card.details}
        assert details["알림 메일"] == ("보냄" if sent else "보내지 않음"), arguments
        assert (MAILS in card.effects) == sent, arguments


def test_touching_past_events_is_said_up_front(everything, ids):
    change = {"event_id": ids["weekly"], "title": "주간 회의"}
    shown = {}
    for scope in ("this", "following", "all"):
        for name, more in (
            ("calendar_delete_event", {"start": "2027-01-18T10:00"}),
            ("calendar_update_event", {"location": "2층"}),
        ):
            card = card_of(everything, name, {**change, **more, "scope": scope})
            labels = [line.label for line in (*card.lines, *card.details)]
            assert labels.count("반복 범위") == 1
            shown[name, scope] = [line.text for line in card.lines if line.label == "반복 범위"]
    assert shown == {key: ["지난 회차까지 전체"] if key[1] == "all" else [] for key in shown}


@pytest.mark.parametrize(
    ("button", "href", "effects"),
    [
        ("59,800원 결제하기", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("다음", "", ["되돌리지 못할 수 있음"]),
        ("주문 취소", "", ["되돌리지 못할 수 있음"]),
        ("바로 구매", f"https://{SHOP}/buy?id=1", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("주문 내역 확인 후 결제하기", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("안내 사항에 동의하고 구매하기", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("결제하기(취소 불가)", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("주문하기 취소불가 상품", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("구매하기 취소 안 됨", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("결제하기 취소/환불 불가", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("구매하기 취소 및 교환은 불가능합니다", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("주문하기 취소가 안 됩니다", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("결제 취소할 수 없음", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("Pay, cancel anytime", "", ["돈이 들 수 있음", "되돌리지 못할 수 있음"]),
        ("주문을 취소하기", "", ["되돌리지 못할 수 있음"]),
        ("주문 취소 안내", "", ["되돌리지 못할 수 있음"]),
        ("주문/배송 조회", "", ["되돌리지 못할 수 있음"]),
        ("Cancel my order", "", ["되돌리지 못할 수 있음"]),
    ],
)
def test_a_press_says_when_it_may_cost_money(everything, button, href, effects):
    show_shop(everything.app.state.runtime.browser_sessions, risky=button, href=href)
    press = {"action": "click", "ref": 6, "name": button}
    card = card_of(everything, "browser_act", {"site": SHOP, "steps": [press]})
    assert (card.title, card.effects) == ("웹페이지에서 누르기", effects)
    lines = {line.label: line.text for line in card.lines}
    assert button in lines["누르기"] and lines.get("여는 주소", "") == href
    fill = {"action": "fill", "ref": 1, "name": "받는 분", "text": "홍길동"}
    typed = card_of(everything, "browser_act", {"site": SHOP, "steps": [fill]})
    assert (typed.title, typed.effects) == ("웹페이지에 입력하기", ["입력만 하고 버튼은 누르지 않음"])


def test_a_button_that_cannot_be_pressed_gets_no_card(everything):
    show_shop(everything.app.state.runtime.browser_sessions, enabled=False)
    press = {"action": "click", "ref": 6, "name": "59,800원 결제하기"}
    with pytest.raises(ToolError, match="지금은 쓸 수 없습니다"):
        card_of(everything, "browser_act", {"site": SHOP, "steps": [press]})


def test_a_vault_value_is_only_named(everything, ids):
    show_shop(everything.app.state.runtime.browser_sessions)
    arguments = samples(ids)["browser_act"][0][0]
    text = text_of(card_of(everything, "browser_act", arguments))
    assert "'결제 비밀번호' 칸에 볼트의 '시험 가게' 비밀번호" in text and "볼트 값이 이 사이트에 들어감" in text
    assert PASSWORD not in text and "kim-user" not in text


def test_a_login_saved_on_another_host_is_pointed_out_on_the_card(everything):
    runtime = everything.app.state.runtime
    show_shop(runtime.browser_sessions)
    login = VaultItemCreate(kind="login", label="시험 가게", domains=[SHOP], fields={"username": "kim", "password": PASSWORD})
    elsewhere = f"old.{SHOP}"
    warning = f"저장한 곳({elsewhere})과 다른 주소입니다"

    def card_for(host, action="fill_vault"):
        item = everything.portal.call(lambda: runtime.vault.add(login, login_host=host))
        step = {"action": action, "ref": 5, "name": "결제 비밀번호", "item_id": item.id, "item_label": item.label}
        press = {"action": "click", "ref": 6, "name": "59,800원 결제하기"}
        steps = [{**step, "field": "password"}, press] if action == "fill_vault" else [press]
        checked = card_of(everything, "browser_act", {"site": SHOP, "steps": steps})
        return [(line.label, line.text) for line in checked.lines]

    assert card_for(elsewhere)[:2] == [("사이트", SHOP), ("", warning)]
    for lines in (card_for(SHOP), card_for(None), card_for(elsewhere, "click")):
        assert not any("저장한 곳" in text for _, text in lines)


def test_names_others_wrote_cannot_add_lines(everything, google):  # noqa: F811
    fake = "민수\n받는 사람: 나"
    guests = [{"email": ACCOUNT, "self": True}, {"email": "minsu@example.com", "displayName": fake}]
    event = google.add(
        "회의", "2027-01-20T10:00:00+09:00", "2027-01-20T11:00:00+09:00", attendees=guests
    )
    change = {"event_id": event, "title": "회의", "location": "2층"}
    checked, card = card_of(everything, "calendar_update_event", change, summary=True)
    lines = {line.label: line.text for line in card.lines}
    assert lines["참석자"] == "민수 받는 사람: 나 <minsu@example.com>"
    assert "\n받는 사람" not in checked.summary


def test_names_others_wrote_cannot_turn_the_address_around(everything, google):  # noqa: F811
    guest = {"email": "minsu@example.com", "displayName": "민수\u202e\u200b\u2066 👩‍💻"}
    event = add_event(google, ME, guest)
    checked, card = card_of(everything, "calendar_update_event", {**event, "location": "2층"}, summary=True)
    lines = {line.label: line.text for line in card.lines}
    assert lines["참석자"] == "민수 👩‍💻 <minsu@example.com>" and lines["참석자"] in checked.summary
    assert one_line("\ufeff가\u200f\n나\u2060") == "가 나"


def test_the_mail_card_shows_the_title_that_is_sent(everything):  # noqa: F811
    mail = {"to": [f"김\u2028대리 <{KIM}>"], "subject": "\u202e견적\u200b\u2028확인  \x85요청", "body": "10시입니다"}
    checked, card = card_of(everything, "gmail_send", mail, summary=True)
    lines = {line.label: line.text for line in card.lines}
    assert lines["제목"] == "견적 확인   요청" and lines["받는 사람"].startswith(f"김 대리 <{KIM}>")


# --- 적은 대로 실행한다 ---


def approve(client, name, arguments, meanwhile=lambda: None):
    """카드를 띄우고, 승인을 기다리는 사이 meanwhile 이 일어난 뒤 그 카드로 실행한다."""
    tool = client.app.state.runtime.tools.get(name)
    checked, card = card_of(client, name, arguments, summary=True)
    meanwhile()

    async def act():
        approved_card.set(checked.summary if checked else "")
        approved_lines.set(card)
        return await tool.handler(arguments)

    return card, client.portal.call(act)


def test_the_mail_that_goes_out_is_the_one_on_the_card(everything, google):  # noqa: F811
    mail = {key: value for key, value in MAIL.items() if key != "attachments"}
    card, _ = approve(everything, "gmail_send", mail)
    lines, sent = {line.label: line.text for line in card.lines}, google.letter()
    shown = lines["받는 사람"].replace(" (주고받은 적 없는 주소)", "").split("\n")
    assert [a.addr_spec for a in sent["To"].addresses] == [KIM, "new@other.example"]
    assert [str(a).replace('"', "") for a in sent["To"].addresses] == shown
    assert (str(sent["Cc"]), str(sent["Subject"])) == (
        lines["참조"].removesuffix(" (주고받은 적 없는 주소)"),
        lines["제목"],
    )
    assert sent.get_content().strip() == lines["내용"]


def test_a_schedule_runs_when_the_card_says(everything):
    # 모델이 UTC 로 적어도 카드에는 사용자의 시각을 적는다.
    once = {"title": "약", "prompt": "약 먹기", "schedule_type": "once", "run_at": "2099-03-02T00:00:00Z"}
    card, saved = approve(everything, "create_schedule", once)
    run_at = datetime.fromisoformat(json.loads(saved)["run_at"]).astimezone(ZoneInfo("Asia/Seoul"))
    lines = {line.label: line.text for line in card.lines}
    assert f"{run_at:%H:%M}" == "09:00" and lines["언제"] == "2099년 3월 2일(월) 09:00"


def test_an_event_that_got_longer_while_waiting_is_not_moved(everything, google):  # noqa: F811
    event = google.add("치과", "2027-01-20T10:00:00+09:00", "2027-01-20T11:00:00+09:00")
    change = {"event_id": event, "title": "치과", "start": "2027-01-21T10:00", "weekday": "목"}
    card, _ = approve(everything, "calendar_update_event", change)
    lines = {line.label: line.text for line in card.lines}
    assert lines["새 시간"] == "2027년 1월 21일(목) 오전 10시 ~ 오전 11시"
    moved = google.events[ACCOUNT][event]
    assert moved["end"]["dateTime"].startswith("2027-01-21T11:00")

    def lengthen():
        moved["end"] = {"dateTime": "2027-01-21T13:00:00+09:00"}

    again = {**change, "start": "2027-01-22T10:00", "weekday": "금"}
    with pytest.raises(ToolError, match="승인을 기다리는 동안 일정이 바뀌어"):
        approve(everything, "calendar_update_event", again, lengthen)
    assert moved["start"]["dateTime"].startswith("2027-01-21")


def test_a_room_booked_while_waiting_is_not_moved(everything, google):  # noqa: F811
    """카드에는 '내 캘린더만 바뀜' 이라고 적었다."""
    event = add_event(google, ME)
    booked = google.events[ACCOUNT][event["event_id"]]
    with pytest.raises(ToolError, match="승인을 기다리는 동안 일정이 바뀌어"):
        approve(
            everything,
            "calendar_update_event",
            {**event, "start": "2027-01-21T10:00", "weekday": "목"},
            lambda: booked["attendees"].append(ROOM),
        )
    assert booked["start"]["dateTime"].startswith("2027-01-20")


def test_a_memory_changed_while_waiting_is_not_overwritten(everything, ids):
    store = everything.app.state.runtime.store

    def content():
        return [memory.content for memory in everything.portal.call(store.list_memories)]

    async def change():
        await store.update_memory(ids["memory"], "땅콩 알레르기가 있다", actor="user")

    new = {"memory_id": ids["memory"], "content": "커피는 디카페인만 마신다"}
    with pytest.raises(ToolError, match="승인을 기다리는 동안 기억이 바뀌어"):
        approve(everything, "memory_save", new, lambda: everything.portal.call(change))
    assert content() == ["땅콩 알레르기가 있다"]
    approve(everything, "memory_save", new)
    assert content() == ["커피는 디카페인만 마신다", "땅콩 알레르기가 있다"], "알레르기는 고쳐 적어도 남는다"


MOTHER = "사용자의 엄마는 새우 알레르기가 있고 대구에 산다"
VIDEOS = "사용자는 넷플릭스와 쿠팡플레이를 구독한다"


@pytest.mark.parametrize(
    ("asked", "effect", "lines", "left"),
    [
        (
            {"content": "사용자의 엄마는 대구에 산다", "keep": "사용자의 엄마는 새우 알레르기가 있다"},
            "이 사실만 지워짐",
            [("지울 사실", "사용자의 엄마는 대구에 산다"), ("남는 기억", "사용자의 엄마는 새우 알레르기가 있다")],
            "사용자의 엄마는 새우 알레르기가 있다",
        ),
        (
            {"content": "사용자의 엄마는 새우 알레르기가 있다", "keep": "사용자의 엄마는 대구에 산다"},
            "이 사실만 지워짐",
            [("지울 사실", "사용자의 엄마는 새우 알레르기가 있다"), ("남는 기억", "사용자의 엄마는 대구에 산다")],
            "사용자의 엄마는 대구에 산다",
        ),
        (
            {"content": "사용자의 엄마는 대구에 산다", "keep": "사용자의 엄마는 대구"},
            "기억을 통째로 지우고 남길 말을 다시 저장함",
            [("지울 기억", MOTHER), ("다시 저장할 말", "사용자의 엄마는 대구"), ("잊을 것", "사용자의 엄마는 대구에 산다")],
            "사용자의 엄마는 대구",
        ),
        ({"content": MOTHER, "keep": ""}, "기억이 지워짐", [("지울 기억", MOTHER)], None),
        (
            {"content": "사용자는 쿠팡플레이를 구독한다", "keep": "사용자는 넷플릭스를 구독한다"},
            "기억을 통째로 지우고 남길 말을 다시 저장함",
            [
                ("지울 기억", VIDEOS),
                ("다시 저장할 말", "사용자는 넷플릭스를 구독한다"),
                ("잊을 것", "사용자는 쿠팡플레이를 구독한다"),
            ],
            "사용자는 넷플릭스를 구독한다",
        ),
    ],
)
def test_everything_that_is_forgotten_is_on_the_card(everything, asked, effect, lines, left):
    store = everything.app.state.runtime.store
    old, changed_at = "사용자의 엄마는 부산에 산다", datetime(2027, 1, 4, tzinfo=ZoneInfo("Asia/Seoul"))

    async def prepare():
        memory = await store.add_memory("가", actor="user")
        text = VIDEOS if "구독" in asked["content"] else MOTHER
        await store.update_memory(memory.id, text, actor="user", gone=[(old, changed_at)])
        return memory.id

    arguments = {"memory_id": everything.portal.call(prepare), **asked}
    card, _ = approve(everything, "memory_forget", arguments)
    assert card.effects == [effect, "되돌릴 수 없음"]
    assert [(line.label, line.text) for line in card.lines] == [*lines, ("함께 지울 옛 글", old)]
    assert not any(line.long for line in card.lines)
    items = {m.id: m for m in everything.portal.call(store.list_memories)}
    memory = items.get(arguments["memory_id"])
    assert (memory and memory.content) == left and not (memory and memory.previous)


def test_only_the_same_old_text_goes_with_it(everything):
    """다른 기억의 옛 글은 같은 사실일 때만 함께 지우고, 카드에 적는다."""
    store, mothers, mine = everything.app.state.runtime.store, "사용자의 엄마는 대구에 산다", "사용자는 대구에 산다"

    async def prepare():
        now = datetime(2027, 1, 4, tzinfo=ZoneInfo("Asia/Seoul"))
        other = await store.add_memory("가", actor="user")
        await store.update_memory(other.id, "나", actor="user", gone=[(mothers, now), (mine, now)])
        return other.id, (await store.add_memory(mothers, actor="user")).id

    other, memory = everything.portal.call(prepare)
    card, _ = approve(everything, "memory_forget", {"memory_id": memory, "content": mothers})
    assert [(line.label, line.text) for line in card.lines] == [("지울 기억", mothers)]
    (left,) = [m for m in everything.portal.call(store.list_memories) if m.id == other]
    assert [x.content for x in left.previous] == [mine]
    card, _ = approve(everything, "memory_forget", {"memory_id": other, "content": mine})
    assert (card.effects[0], card.lines[0].label) == ("바뀌기 전의 글이 지워짐", "지울 옛 글")
    (left,) = [m for m in everything.portal.call(store.list_memories) if m.id == other]
    assert (left.content, left.previous) == ("나", [])


def test_the_year_is_always_written(everything):
    """올해라고 빼면, 해를 넘겨 승인했을 때 카드에 없던 때가 된다."""
    soon = datetime.now(ZoneInfo("Asia/Seoul")) + timedelta(minutes=5)
    once = {"title": "약", "prompt": "약 먹기", "schedule_type": "once", "run_at": soon.isoformat()}
    card = card_of(everything, "create_schedule", once)
    when = {line.label: line.text for line in card.lines}["언제"]
    assert when.startswith(f"{soon.year}년 {soon.month}월 {soon.day}일(")


def test_a_schedule_changed_while_waiting_is_not_changed_again(everything, ids):
    change = {"schedule_id": ids["schedule"], "current_title": "환율", "daily_time": "10:00"}
    path = f"/api/v1/schedules/{ids['schedule']}"

    def repeat(**body):
        assert everything.patch(path, json=body).status_code == 200

    def make_weekly():
        repeat(schedule_type="weekly", weekdays=[0], daily_time="09:00")

    repeat(schedule_type="daily", daily_time="09:00")
    with pytest.raises(ToolError, match="승인을 기다리는 동안 스케줄이 바뀌어"):
        approve(everything, "update_schedule", change, make_weekly)
    card, _ = approve(everything, "update_schedule", change)
    assert {line.label: line.text for line in card.lines}["언제"] == "매주 월요일 10:00"


def test_only_writing_folds(everything, ids):
    """받는 사람, 금액, 주소처럼 승인할지를 가르는 줄은 앱이 접지 않게 한다."""
    show_shop(everything.app.state.runtime.browser_sessions)
    folds = set()
    for name, requests in samples(ids).items():
        for arguments, _ in requests:
            folds |= {line.label for line in card_of(everything, name, arguments).lines if line.long}
    assert folds == {"내용", "설명", SEEN_BY_GUESTS, "메모", "할 일", "기억할 말", "지금 기억", "입력"}


# --- 앱에 보내고 저장한다 ---


def test_the_card_is_stored_with_the_approval(deepseek, google):  # noqa: F811
    mail = {"to": [KIM], "subject": "회의", "body": "10시입니다"}
    client, _ = deepseek([tool_reply("gmail_send", json.dumps(mail)), text_reply("보냈습니다")], **GOOGLE)
    use_fake_google(client, google)
    open_link(client, google)
    task = wait_for_task(client, chat(client, "10시라고 메일 보내 줘")["task_id"], "waiting_approval")
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["card"] == {
        "title": "메일 보내기",
        "effects": ["메일이 나감", "되돌릴 수 없음"],
        "lines": [
            {"label": "받는 사람", "text": KIM, "long": False},
            {"label": "제목", "text": "회의", "long": False},
            {"label": "내용", "text": "10시입니다", "long": True},
        ],
        "details": [],
        "files": [],
    }
    # 옛 앱은 앞의 것들로 카드를 그린다.
    assert approval["arguments"] == mail and approval["tool_name"] == "gmail_send"
    decide(client, approval["id"], "approve")
    wait_for_task(client, task["id"], "completed")
    assert str(google.letter()["Subject"]) == "회의"


def test_the_practice_card_says_nothing_changes(make_client):
    client = make_client()
    task = wait_for_task(client, chat(client, "!demo-approval 메일 보내기")["task_id"], "waiting_approval")
    card = client.get(f"/api/v1/approvals/{task['approval_id']}").json()["card"]
    assert (card["title"], card["effects"]) == ("승인 연습", ["연습이라 실제로 바뀌는 것 없음"])
    assert [line["text"] for line in card["lines"]] == ["메일 보내기"]


def test_what_is_done_is_compared_with_the_stored_card(deepseek, google):  # noqa: F811
    """끝나는 시각은 요약에는 없고 카드의 줄에만 있다."""
    event = google.add("치과", "2027-01-20T10:00:00+09:00", "2027-01-20T11:00:00+09:00")
    change = {"event_id": event, "title": "치과", "start": "2027-01-21T10:00", "weekday": "목"}
    client, _ = deepseek(
        [tool_reply("calendar_update_event", json.dumps(change)), text_reply("옮겼습니다")], **GOOGLE
    )
    use_fake_google(client, google)
    open_link(client, google)
    task = wait_for_task(client, chat(client, "치과 하루 미뤄 줘")["task_id"], "waiting_approval")
    google.events[ACCOUNT][event]["end"] = {"dateTime": "2027-01-20T13:00:00+09:00"}
    decide(client, task["approval_id"], "approve")
    failed = wait_for_task(client, task["id"], "failed")
    assert "승인을 기다리는 동안 일정이 바뀌어 하지 않았습니다" in failed["error"]
    assert google.events[ACCOUNT][event]["start"]["dateTime"].startswith("2027-01-20")

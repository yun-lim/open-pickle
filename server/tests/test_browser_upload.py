"""웹사이트에 파일 올리기(browser_upload): 고를 수 있는 파일, 승인 카드, 실제 Chromium 과 로컬 시험 사이트에서의 올리기."""
from __future__ import annotations

import asyncio
import io
import json
import os
from dataclasses import replace
from email import message_from_bytes
from email.policy import HTTP
from types import SimpleNamespace

import pytest
from PIL import Image

from app.approvals import assess_risk, card_about
from app.cards import plain_card
from app.documents import make_file
from app.files import FileRecord, read_scenes, read_upload
from app.schemas import RiskLevel, VaultItemCreate
from app.tools import browser_session
from app.tools.browser_session import (
    SCREEN_GONE,
    STOPPED_BEFORE,
    browser_conversation_id,
    browser_in_chat,
)
from app.tools.browser_upload import CHANGED, MAX_BYTES, PageUploads, asked_in_id
from app.tools.registry import (
    ToolError,
    ToolUnsure,
    approved_card,
    approved_lines,
    made_files,
    stop_wanted,
)

from . import test_browser_session
from .test_agent import deepseek, text_reply, tool_reply  # noqa: F401
from .test_approval_wait import run_due, shopping, wait_for_cards, with_jobs  # noqa: F401
from .test_background_jobs import START, wait_for_job
from .test_browser_session import KEY, PASSWORD, browser, shop  # noqa: F401
from .test_files import attach, jpeg, pdf, send
from .test_look_around import asks_every_time, click, looks, press
from .test_runtime import decide, wait_for_task
from .test_scheduler import create_schedule

chromium = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)

PHOTO, RECEIPT = jpeg(), pdf("Receipt 12345")

CARD_NUMBER = "4111111111111111"
SEND_NOW = "const f = new FormData(); for (const x of {0}.files) f.append('photo', x);"
SEND_NOW += "fetch('/kept', {{method: 'POST', body: f}}).then(r => r.text()).then(t => document.body.append(t))"
NOW, MADE = SEND_NOW.format("this"), SEND_NOW.format("i")
RETURN = f"""
<h1>반품 신청</h1>
<form action="/sent" method="post" enctype="multipart/form-data">
  <div class="row"><b>파손 사진</b> <button type="button" onclick="photos.click()">사진 고르기</button>
    <input type="file" id="photos" name="photos" multiple accept="image/*" style="display:none"></div>
  <div class="row"><label for="bill">영수증 첨부</label>
    <input type="file" id="bill" name="bill" accept=".pdf,.jpg" hidden></div>
  <input type="file" name="off" title="꺼진 칸" disabled>
  <button>반품 신청하기</button>
</form>
<input type="file" aria-label="바로 올리는 칸" onchange="{NOW}">
<button onclick="const i = document.createElement('input'); i.type = 'file'; i.onchange = () => {{{MADE}}}; i.click()">
  새로 만든 칸</button>
<button onclick="fetch('/wrong', {{method: 'POST'}})">엉뚱한 버튼</button>
<section style="display:none"><p>후기 사진</p><input type="file"></section>
<iframe src="/inside" name="inside"></iframe>
"""
INSIDE = f'<input type="file" aria-label="안쪽 칸" onchange="{NOW}">'


def png():
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(out, "PNG")
    return out.getvalue()


@pytest.fixture(autouse=True)
def kept(monkeypatch):
    """가게가 받은 파일: (칸, 이름, 종류, 내용)."""
    got = []

    def keep(handler):
        head = f"Content-Type: {handler.headers['Content-Type']}\r\n\r\n".encode()
        for part in message_from_bytes(head + handler.body, policy=HTTP).iter_parts():
            if part.get_filename():
                field = part.get_param("name", header="content-disposition")
                got.append((field, part.get_filename(), part.get_content_type(), part.get_payload(decode=True)))
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.end_headers()
        handler.wfile.write(f"받은 파일 {len(got)}개".encode())

    pages = {"/": RETURN, "/inside": INSIDE, "/sent": keep, "/kept": keep}
    monkeypatch.setattr(
        test_browser_session, "page_for", lambda method, path, form: pages.get(path, "<h1>기타</h1>")
    )
    return got


class Desk:
    """사용자가 파일을 붙이고 비서가 올리는 자리."""

    def __init__(self, sessions, vault):
        self.vault, self.store = vault, vault._store
        self.sessions = sessions
        self.uploads = PageUploads(sessions, vault, self.store)
        self.tool = self.uploads.tool()
        self.count = 0

    async def keep(self, name, data, *, role="user", talk="conv_test", made=False):
        self.count += 1
        file = data if isinstance(data, FileRecord) else await read_upload(f"file_{self.count}", name, data)
        file = replace(file, made=made or file.made)
        await self.store.add_file(file)
        if role:
            await self.store.ensure_conversation(talk)
            await self.store.add_message(talk, role, "여기요", file_ids=[file.id])
        return file

    def asked(self, page, name, *files):
        return {
            "site": page.page["site"],
            "ref": page.ref(name),
            "name": name,
            "files": [{"file_id": file.id, "name": file.name} for file in files],
        }

    async def card(self, arguments):
        """승인을 물을 때처럼 확인하고 카드를 만든다."""
        card = await self.tool.check(arguments)
        return card.summary, await plain_card(self.tool.with_card(card), arguments)

    async def approve(self, arguments):
        summary, plain = await self.card(arguments)
        approved_card.set(summary)
        approved_lines.set(plain)

    async def put(self, page, name, *files):
        arguments = self.asked(page, name, *files)
        await self.approve(arguments)
        page.page = json.loads(await self.tool.handler(arguments))
        return page.page


@pytest.fixture
async def desk(browser):  # noqa: F811
    browser_conversation_id.set("conv_test")
    asked_in_id.set("conv_test")
    made_files.set([])
    approved_card.set(None)
    approved_lines.set(None)
    return Desk(browser.sessions, browser.vault)


# --- 화면 ---


@chromium
async def test_file_fields_are_listed_with_names_people_know(desk, browser, shop):  # noqa: F811
    page = await browser.call("browser_visit", url=shop[0])
    lines = [line.partition("] ")[2] for line in page["elements"] if "] file " in line]
    assert lines == [
        "file '파손 사진 사진 고르기' (image/* 만 받음) (여러 개 받음) (비어 있음)",
        "file '영수증 첨부' (.pdf,.jpg 만 받음) (비어 있음)",
        "file '바로 올리는 칸' (비어 있음)",
        "file '안쪽 칸 (shop.example)' (비어 있음)",
        "file '후기 사진' (지금 화면에는 숨겨져 있을 수 있음) (비어 있음)",
    ]


@chromium
async def test_a_field_that_sends_at_once_gets_the_file_only_after_approval(desk, browser, shop, kept):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    photo = await desk.keep("가게 앞.jpg", PHOTO)
    arguments = desk.asked(browser, "바로 올리는 칸", photo)
    await desk.approve(arguments)
    session = browser.sessions._sessions["conv_test"]
    await asyncio.sleep(0.3)
    assert kept == [] and not any(
        [await i.evaluate("i => i.files.length") for i in await session.page.query_selector_all("[type=file]")]
    )
    page = json.loads(await desk.tool.handler(arguments))
    assert kept == [("photo", "가게 앞.jpg", "image/jpeg", PHOTO)]
    assert "받은 파일 1개" in page["text"]
    assert "file '바로 올리는 칸' 넣어 둔 파일: 가게 앞.jpg" in "\n".join(page["elements"])
    [audit] = [entry for entry in desk.store.audit_log if entry["action"] == "file.uploaded"]
    assert (audit["target"], audit["detail"]) == (photo.id, {"name": "가게 앞.jpg", "site": "shop.example"})


@chromium
async def test_files_of_one_field_go_together_and_the_form_is_pressed_apart(desk, browser, shop, kept):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    front, back = await desk.keep("앞.jpg", PHOTO), await desk.keep("뒤.jpg", jpeg(color="blue"))
    page = await desk.put(browser, "파손 사진 사진 고르기", front, back)
    assert kept == [] and "넣어 둔 파일: 앞.jpg, 뒤.jpg" in "\n".join(page["elements"])
    # 앞에서 받은 승인은 제출하는 버튼으로 이어지지 않는다.
    assert await browser.risk(("click", "반품 신청하기", {})) is RiskLevel.HIGH
    await browser.act(("click", "반품 신청하기", {}))
    assert [(field, name) for field, name, *_ in kept] == [("photos", "앞.jpg"), ("photos", "뒤.jpg")]
    assert [data for *_, data in kept] == [front.data, back.data]


@chromium
async def test_every_press_is_asked_after_a_file_went_in(desk, browser, shop):  # noqa: F811
    """넣은 파일은 '다음' 처럼 평범한 버튼으로도 나간다. 찾아보기를 승인받았어도 그 사이트에서는 누를 때마다 묻는다."""
    browser_in_chat.set(True)
    await browser.call("browser_visit", url=shop[0])
    assert await looks(browser, "엉뚱한 버튼")
    assert await press(browser, click("엉뚱한 버튼")) is None
    await desk.put(browser, "영수증 첨부", await desk.keep("영수증.pdf", RECEIPT))
    assert await asks_every_time(browser, "엉뚱한 버튼")


@chromium
async def test_a_button_that_makes_the_field_itself(desk, browser, shop, kept):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    receipt, photo = await desk.keep("영수증.pdf", RECEIPT), await desk.keep("앞.jpg", PHOTO)
    page = await desk.put(browser, "새로 만든 칸", receipt)
    assert kept == [("photo", "영수증.pdf", "application/pdf", RECEIPT)] and "받은 파일 1개" in page["text"]
    # 여러 개를 받는지는 눌러 봐야 안다.
    with pytest.raises(ToolError, match="하나만 받습니다") as told:
        await desk.put(browser, "새로 만든 칸", receipt, photo)
    assert not isinstance(told.value, ToolUnsure) and len(kept) == 1


@chromium
async def test_a_button_that_asks_for_no_file_may_have_done_something(desk, browser, shop, kept, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.tools.browser_upload.CHOOSER_MS", 500)
    await browser.call("browser_visit", url=shop[0])
    with pytest.raises(ToolUnsure, match="파일은 올리지 않았습니다"):
        await desk.put(browser, "엉뚱한 버튼", await desk.keep("앞.jpg", PHOTO))
    assert kept == [] and "POST /wrong" in shop[1]


@chromium
async def test_a_field_in_a_frame(desk, browser, shop, kept):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    photo = await desk.keep("앞.jpg", PHOTO)
    summary, _ = await desk.card(desk.asked(browser, "안쪽 칸 (shop.example)", photo))
    assert summary == "shop.example: '안쪽 칸 (shop.example)' 에 파일 올리기 · 앞.jpg"
    await desk.put(browser, "안쪽 칸 (shop.example)", photo)
    assert [name for _, name, *_ in kept] == ["앞.jpg"]


@chromium
@pytest.mark.parametrize(
    ("name", "files", "why"),
    [
        ("영수증 첨부", ["앞.png"], ".pdf,.jpg 만 받습니다: 앞.png"),
        ("영수증 첨부", ["앞.jpeg", "영수증.pdf"], "하나만 받습니다"),
        ("파손 사진 사진 고르기", ["앞.jpeg", "영수증.pdf"], "image/* 만 받습니다: 영수증.pdf"),
        ("영수증 첨부", ["앞.jpeg"], None),
        ("파손 사진 사진 고르기", ["앞.png"], None),
        ("바로 올리는 칸", ["메모.txt"], None),
    ],
)
async def test_a_file_the_field_does_not_take_is_not_asked_about(desk, browser, shop, name, files, why):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    data = {"앞.jpeg": PHOTO, "앞.png": png(), "영수증.pdf": RECEIPT, "메모.txt": "메모".encode()}
    kept_files = [await desk.keep(file, data[file]) for file in files]
    arguments = desk.asked(browser, name, *kept_files)
    if why is None:
        await desk.card(arguments)
        return
    with pytest.raises(ToolError) as told:
        await desk.card(arguments)
    assert why in str(told.value)


# --- 승인을 기다리는 동안 달라진 것 ---


@chromium
@pytest.mark.parametrize(
    "change",
    [
        "document.querySelector('[aria-label=\"바로 올리는 칸\"]').ariaLabel = '다른 칸'",
        "document.querySelector('[aria-label=\"바로 올리는 칸\"]').remove()",
        "document.querySelector('[aria-label=\"바로 올리는 칸\"]').disabled = true",
    ],
)
async def test_a_field_that_changed_gets_nothing(desk, browser, shop, kept, change):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    arguments = desk.asked(browser, "바로 올리는 칸", await desk.keep("앞.jpg", PHOTO))
    await desk.approve(arguments)
    await browser.sessions._sessions["conv_test"].page.evaluate(change)
    with pytest.raises(ToolError, match="바뀌어"):
        await desk.tool.handler(arguments)
    assert kept == [] and not any(e["action"] == "file.uploaded" for e in desk.store.audit_log)


@chromium
async def test_a_screen_that_closed_is_asked_about_again(desk, browser, shop, kept):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    arguments = desk.asked(browser, "바로 올리는 칸", await desk.keep("앞.jpg", PHOTO))
    await desk.approve(arguments)
    await browser.sessions.close_conversation("conv_test")
    await browser.call("browser_visit", url=shop[0])
    # 다시 연 화면에 이름과 번호가 같은 칸이 있어도, 앞의 카드로는 넣지 않는다.
    assert desk.asked(browser, "바로 올리는 칸", *[]) | {"files": arguments["files"]} == arguments
    with pytest.raises(ToolError, match=SCREEN_GONE[:20]):
        await desk.tool.handler(arguments)
    assert kept == []
    summary, plain = await desk.card(arguments)
    assert summary.endswith("(화면이 닫혀 다시 열었습니다)")
    assert plain.lines[1].text == "화면이 닫혀 다시 열었습니다"
    approved_card.set(summary)
    approved_lines.set(plain)
    await desk.tool.handler(arguments)
    assert len(kept) == 1


@chromium
async def test_a_file_that_is_not_the_one_on_the_card_is_not_sent(desk, browser, shop, kept):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    photo = await desk.keep("앞.jpg", PHOTO)
    arguments = desk.asked(browser, "바로 올리는 칸", photo)
    await desk.approve(arguments)
    [stored] = [file for file in desk.store.files.values()]
    desk.store.files[photo.id] = replace(stored, size=9_999_999)
    with pytest.raises(ToolError, match=CHANGED[:20]):
        await desk.tool.handler(arguments)
    desk.store.files.clear()
    with pytest.raises(ToolError, match="파일이 아닙니다"):
        await desk.tool.handler(arguments)
    assert kept == []


@chromium
async def test_a_stop_before_the_file_goes_in(desk, browser, shop, kept):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    stop_wanted.set(lambda: True)
    with pytest.raises(ToolError, match=STOPPED_BEFORE):
        await desk.put(browser, "바로 올리는 칸", await desk.keep("앞.jpg", PHOTO))
    assert kept == []


@chromium
async def test_a_screen_the_user_holds_gets_nothing(desk, browser, shop, kept):  # noqa: F811
    await browser.call("browser_visit", url=shop[0])
    arguments = desk.asked(browser, "바로 올리는 칸", await desk.keep("앞.jpg", PHOTO))
    await desk.approve(arguments)
    async with browser.sessions.lend():
        for ask in (desk.tool.check, desk.tool.handler):
            with pytest.raises(ToolError, match="직접 쓰고 있어"):
                await ask(arguments)
    assert kept == []
    await desk.tool.handler(arguments)
    assert len(kept) == 1


# --- 올릴 수 있는 파일 ---


def field_only(desk):
    """화면은 있는 셈 치고 파일만 본다."""
    async def evaluate(_):
        return [True, ""]

    frame = SimpleNamespace(url="https://shop.example/")
    element = browser_session.Element(
        handle=SimpleNamespace(evaluate=evaluate), frame=frame, kind="file", name="사진", href="",
        submit=False, form=(0, 0), search=False,
    )
    page = SimpleNamespace(url=frame.url, is_closed=lambda: False)
    desk.sessions._sessions["conv_test"] = browser_session.Session(
        page=page, site="shop.example", elements={1: element}
    )

    async def ask(*files):
        chosen = [{"file_id": file.id, "name": file.name} for file in files]
        return await desk.card({"site": "shop.example", "ref": 1, "name": "사진", "files": chosen})

    return ask


@pytest.fixture
def ask(desk):
    yield field_only(desk)
    desk.sessions._sessions.clear()


@pytest.mark.parametrize(
    ("where", "allowed"),
    [
        ({}, True),
        ({"role": "assistant", "made": True}, True),
        # 메일, 드라이브, 웹에서 받아 답에 붙인 파일이나 화면 사진
        ({"role": "assistant"}, False),
        # 글자를 얹기 전의 그림처럼 사용자가 보지 못한 것
        ({"role": "tool", "made": True}, False),
        ({"talk": "conv_other"}, False),
        ({"talk": "conv_other", "role": "assistant", "made": True}, False),
        # 올렸지만 아직 보내지 않은 것
        ({"role": ""}, False),
        ({"role": "", "made": True}, False),
    ],
)
async def test_only_what_the_user_gave_or_we_made_here(desk, ask, where, allowed):
    file = await desk.keep("앞.jpg", PHOTO, **where)
    if allowed:
        _, card = await ask(file)
        assert [f.id for f in card.files] == [file.id]
        return
    with pytest.raises(ToolError, match="사용자가 이 대화에 붙인 파일과 비서가 만든 파일만"):
        await ask(file)


async def test_what_this_answer_made_can_go_before_the_answer_ends(desk, ask):
    file = await make_file("file_made", "신청서.md", "# 반품 신청서", None)
    await desk.keep("신청서.md", file, role="")
    received = await desk.keep("받은 것.jpg", PHOTO, role="")
    made_files.get().extend([file.info, received.info])
    await ask(file)
    with pytest.raises(ToolError, match="받은 것.jpg"):
        await ask(received)


async def test_a_file_must_be_named_as_it_is(desk, ask):
    file = await desk.keep("앞.jpg", PHOTO)
    with pytest.raises(ToolError, match="파일이 아닙니다"):
        await ask(replace(file, name="뒤.jpg"))
    with pytest.raises(ToolError, match="두 번"):
        await ask(file, file)
    big = [await desk.keep(f"{n}.jpg", replace(file, id=f"big_{n}", size=MAX_BYTES // 2 + 1)) for n in "12"]
    with pytest.raises(ToolError, match="나눠서"):
        await ask(*big)


async def test_scenes_are_not_the_video(desk, ask):
    scenes = await read_scenes("file_video", "여행.mp4", 3000, [0, 1000], [PHOTO, PHOTO])
    await desk.keep("여행.mp4", scenes)
    with pytest.raises(ToolError, match="폰에만"):
        await ask(scenes)


async def test_a_file_with_a_vault_secret_stays(desk, ask):
    login = {"username": "kim-user", "password": PASSWORD}
    card = {"number": CARD_NUMBER, "exp_month": "12", "exp_year": "2030", "holder": "KIM MINJUN"}
    home = {"name": "김민준", "line1": "서울시 중구 세종대로 110", "phone": "01012345678"}
    for kind, label, fields in (
        ("login", "가게", login), ("card", "카드", card), ("address", "집", home), ("secret", "현관", {"value": "1234"}),
    ):
        domains = ["shop.example"]
        await desk.vault.add(VaultItemCreate(kind=kind, label=label, domains=domains, fields=fields))
    form = "김민준, 서울시 중구 세종대로 110, 010-1234-5678, kim-user, KIM MINJUN, 12/2030"
    await ask(await desk.keep("신청서.txt", form.encode()))
    # 쪽이 나뉘는 자리에 걸친 것까지
    padding = "가" * 3_990
    for text in (f"{form} {PASSWORD}", "4111 1111-1111 1111", f"{padding} {CARD_NUMBER}"):
        file = await desk.keep("신청서.txt", text.encode())
        with pytest.raises(ToolError, match="비밀 값이 적혀 있습니다") as told:
            await ask(file)
        assert PASSWORD not in str(told.value) and CARD_NUMBER not in str(told.value)
    named = await desk.keep(f"{CARD_NUMBER}.txt", b"-")
    with pytest.raises(ToolError, match="비밀 값이"):
        await ask(named)
    # 짐작한 비밀번호를 적은 파일을 만들어, 거절하는지 보고 맞는지 알아내지 못한다.
    await ask(await desk.keep("짐작.txt", PASSWORD.encode(), role="assistant", made=True))


# --- 승인 카드 ---


async def test_the_card_shows_where_what_and_how_big(desk, ask):
    photo = await desk.keep("앞.jpg", PHOTO)
    big = await desk.keep("계약서.pdf", replace(await read_upload("file_big", "계약서.pdf", RECEIPT), size=2_202_010))
    summary, card = await ask(photo, big)
    assert summary == "shop.example: '사진' 에 파일 올리기 · 앞.jpg 외 1개"
    assert card.title == "사이트에 파일 올리기"
    assert card.effects == ["넣자마자 이 사이트로 올라갈 수 있음", "되돌리지 못할 수 있음"]
    assert [(line.label, line.text) for line in card.lines] == [
        ("사이트", "shop.example"),
        ("넣을 칸", "'사진'"),
        ("파일", "앞.jpg (사진, 1KB)"),
        ("파일", "계약서.pdf (PDF, 2.1MB)"),
    ]
    assert [(line.label, line.text) for line in card.details] == [
        ("화면 번호", "[1] 사진"), ("파일 ID", f"{photo.id}\n{big.id}"),
    ]
    assert card.files == [photo.info, big.info]


async def test_every_upload_is_asked_even_if_medium_is_not(desk):
    arguments = {"site": "shop.example", "ref": 1, "name": "사진", "files": [{"file_id": "a", "name": "앞.jpg"}]}
    assert assess_risk(desk.tool, arguments) is RiskLevel.HIGH
    other = arguments | {"files": [{"file_id": "b", "name": "뒤.jpg"}]}
    assert card_about(desk.tool, arguments) != card_about(desk.tool, other)
    assert card_about(desk.tool, arguments) == card_about(desk.tool, arguments | {"ref": 7})


# --- 대화에서 ---


class Upload:
    """마지막에 읽은 화면에서 칸의 번호를 찾아 올리는 모델의 답."""

    status_code = 200

    def __init__(self):
        self.plan = {"site": "shop.example", "name": "바로 올리는 칸", "ref": 0, "files": []}
        self.sent = []

    @property
    def content(self):
        read = [m["content"] for m in self.sent[-1]["messages"] if m["role"] == "tool"][-1]
        [line] = [line for line in json.loads(read)["elements"] if "'바로 올리는 칸'" in line]
        self.plan["ref"] = int(line[1 : line.index("]")])
        return tool_reply("browser_upload", json.dumps(self.plan, ensure_ascii=False)).content


def visit(shop):  # noqa: F811
    return tool_reply("browser_visit", json.dumps({"url": shop[0]}))


@chromium
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_chat_puts_the_photo_in_after_one_approval(deepseek, shop, kept, decision):  # noqa: F811
    upload = Upload()
    client, upload.sent = deepseek([visit(shop), upload, text_reply("사진을 올렸습니다.")], vault_key=KEY)
    shopping(client)
    photo = attach(client, "앞.jpg", PHOTO)
    upload.plan["files"] = [{"file_id": photo, "name": "앞.jpg"}]
    accepted = send(client, f"{shop[0]} 에 이 사진 올려 줘", photo).json()
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["risk"] == "high" and approval["arguments"] == upload.plan
    [shown] = approval["card"]["files"]
    assert (shown["id"], shown["name"], shown["kind"], shown["width"]) == (photo, "앞.jpg", "image", 40)
    assert kept == []
    decide(client, task["approval_id"], decision)
    if decision == "approve":
        wait_for_task(client, accepted["task_id"], "completed")
        decide(client, task["approval_id"], decision)
        assert [name for _, name, *_ in kept] == ["앞.jpg"]
    else:
        wait_for_task(client, accepted["task_id"], "canceled")
        assert kept == []


@chromium
def test_a_job_puts_in_the_photo_of_the_chat_that_asked(with_jobs, shop, kept):  # noqa: F811
    """맡긴 일은 작업용 대화에서 하지만, 사진은 맡긴 대화에 붙어 있다."""
    upload = Upload()
    client, _, upload.sent = with_jobs([START, text_reply("시작했어요")], [visit(shop), upload, text_reply("올렸습니다")])
    shopping(client)
    photo = attach(client, "앞.jpg", PHOTO)
    upload.plan["files"] = [{"file_id": photo, "name": "앞.jpg"}]
    send(client, f"{shop[0]} 에 이 사진 올려 줘", photo)
    (card,) = wait_for_cards(client, 1)
    assert kept == [] and [file["id"] for file in card["card"]["files"]] == [photo]
    decide(client, card["id"], "approve")
    wait_for_job(client, "completed")
    assert [name for _, name, *_ in kept] == ["앞.jpg"]


@chromium
def test_a_schedule_asks_again_on_the_page_it_opens_again(with_jobs, shop, kept):  # noqa: F811
    """예약 실행이 끝나면 화면이 닫힌다. 늦게 승인하면 다시 열어 새 카드로 묻고, 그때까지 아무것도 보내지 않는다."""
    first, again = Upload(), Upload()
    client, first.sent, again.sent = with_jobs(
        [text_reply("네"), visit(shop), first, text_reply("카드를 남겼습니다")],
        [visit(shop), again, text_reply("올렸습니다")],
    )
    shopping(client)
    photo = attach(client, "앞.jpg", PHOTO)
    first.plan["files"] = again.plan["files"] = [{"file_id": photo, "name": "앞.jpg"}]
    wait_for_task(client, send(client, "내일 쓸 사진이야", photo).json()["task_id"], "completed")
    run_due(client, create_schedule(client, title="사진 올리기", prompt=f"{shop[0]} 에 앞.jpg 올려 줘")["id"])
    (left,) = wait_for_cards(client, 1)
    decide(client, left["id"], "approve")
    (card,) = wait_for_cards(client, 1)
    assert card["id"] != left["id"] and "화면이 닫혀 다시 열었습니다" in card["summary"] and kept == []
    decide(client, card["id"], "approve")
    wait_for_job(client, "completed")
    assert [name for _, name, *_ in kept] == ["앞.jpg"]

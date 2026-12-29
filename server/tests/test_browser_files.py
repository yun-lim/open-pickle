"""웹사이트에서 내려받은 파일(browser_files): 실제 Chromium 과 로컬 시험 사이트로 확인한다. 외부 인터넷은 쓰지 않는다."""
from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote, unquote

import pytest

from app import schemas as s
from app.answer_check import (
    NO_FILE,
    NOT_MADE,
    NOT_RECEIVED,
    NOT_RUN,
    NOTHING_MADE,
    NOTHING_RECEIVED,
)
from app.files import RECEIVABLE, UNREAD, FileRejected, hide_pieces, read_download
from app.resume import TOOL_EXECUTED, earlier_work
from app.schemas import RiskLevel
from app.store import InMemoryStore
from app.tools import browser_files, egress_proxy
from app.tools.browser_files import LEFT, STILL_COMING, TOO_BIG, TOO_MANY, TOO_SLOW, UNASKED
from app.tools.browser_session import browser_task_id, browser_user_text
from app.tools.browser_worker import BrowserLoadError, WebPageReader
from app.tools.files import build_file_tools, made_files
from app.tools.registry import ToolError, ToolUnsure

from . import test_browser_session
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_answer_check import add_tool
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_handover import PHONE, phone  # noqa: F401
from .test_browser_login import free_port
from .test_browser_session import (  # noqa: F401
    PASSWORD,
    SEND_CUT,
    add_login,
    login_steps,
    pay_script,
    shop,
)
from .test_files import jpeg, pdf
from .test_office_files import hwp, links, ole, p, word, zipped
from .test_runtime import wait_for_task

chromium = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)

RECEIPT = pdf("Receipt 12345 for kim-minjun")
# 줄바꿈이 없어 4,000자에서 나뉘고, 그 자리에 비밀번호가 걸친다.
EXPORT = "날짜,금액," * 665 + "x" * 5 + PASSWORD + ",1일,100" * 100
PROGRAM = b"MZ\x90\x00\x03" + b"\x00" * 60 + b"PE\x00\x00"
LOCKED_PDF = pdf("secret").replace(
    b"/Root 1 0 R",
    b"/Root 1 0 R /ID [<00> <00>] /Encrypt << /Filter /Standard /V 1 /R 2 /P -4 /O <" + b"11" * 32 + b"> /U <"
    + b"22" * 32 + b"> >>",
)
MACRO_WORD = word(p("본문"), "application/vnd.ms-word.document.macroEnabled.main+xml", **{"word/vbaProject.bin": b"x"})
BINARY_EXCEL = {"_rels/.rels": links(("officeDocument", "xl/workbook.bin")), "xl/workbook.bin": b"x"}
HOME = """<h1>주문 내역</h1>
<form action="/login" method="post"><input name="id" aria-label="아이디"><input type="password" name="pw" placeholder="비밀번호">
<button>로그인</button></form>
<a href="/receipt">영수증</a> <a href="/moved">다른 곳의 영수증</a> <a href="/inside">내부 파일</a>
<a id="inside" href="/" download>내부 주소</a> <a href="/setup">설치</a>
<button onclick="window.open('/receipt')">새 창으로 받기</button>
<form action="/made" method="post"><button>신청서 받기</button></form>
<button onclick="fetchFile()">거래내역 받기</button> <button onclick="save(['날짜,금액\\n1일,100'], '표.csv')">표 받기</button>
<a href="data:text/csv,a%2Cb" download="자료.csv">자료 받기</a>
<button onclick="many()">모두 받기</button> <button onclick="location = '/big'">큰 파일</button>
<button onclick="location = '/big?told'">크기를 아는 큰 파일</button> <button onclick="location = '/slow'">느린 파일</button>
<script>
document.getElementById('inside').href = 'https://10.0.0.5:' + location.port + '/receipt';
const save = (parts, name) => {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(parts));
  link.download = name;
  link.click();
};
const fetchFile = async () => save([await (await fetch('/data')).blob()], '거래내역.pdf');
const many = () => { for (let n = 1; n <= 7; n++) {
  const frame = document.createElement('iframe');
  frame.src = '/receipt?' + n;
  document.body.append(frame);
} };
</script>"""
# 열기만 해도 파일을 밀어 넣는 페이지들
PUSH = {
    "주소로": "<script>location = '/receipt?'</script>",
    "계속": "<script>let n = 0; setInterval(() => { location = '/receipt?' + ++n }, 150)</script>",
    "프레임으로": "<iframe src='/receipt?'></iframe>",
    "스크립트로": """<script>const link = document.createElement('a'); link.href = URL.createObjectURL(new Blob(['a,b']));
link.download = '영수증.csv'; link.click()</script>""",
}
NEWS = "<h1>오늘의 뉴스</h1><p>날씨가 맑습니다.</p>"
# 뒤로 돌아왔을 때만 파일을 계속 밀어 넣는다. 처음부터 그러면 다른 주소를 여는 것이 가끔 끊긴다.
WHEN_BACK = PUSH["계속"].replace("setInterval", "performance.getEntriesByType('navigation')[0].type === 'back_forward' && setInterval")
MORE = """<h1>발급</h1><form action="/issued" method="post"><button>발급하기</button></form>
<a href="/news?%EC%A3%BC%EC%86%8C%EB%A1%9C">기사</a>
<form action="/news" method="get"><input name="q" aria-label="검색어"><button>찾기</button></form>
<form action="/receipt" method="get"><button>엑셀로</button></form>
<button onclick="stream()">상담</button> <button onclick="location = '/endless'">끝없는 파일</button>
<button onclick="pay()">결제하기</button>
<a href="/prepare">준비한 확인서</a> <a href="/prepare?cancel=1">취소 확인서</a> <a href="/later">늦은 안내</a>
<form id="bill" action="/pay" method="post" target="bill"></form>
<script>
const stream = () => { fetch('/stream') };
const pay = () => {
  window.open('', 'bill');
  location = '/receipt';
  setTimeout(() => document.getElementById('bill').submit(), 1200);
};
</script>"""
TAP = PHONE + """<input aria-label="이름" style="top:100px">
<button style="top:200px" onclick="window.open('/for?' + encodeURIComponent(document.querySelector('input').value))">받기</button>"""


def file(name, data, wait=0.0):
    def send(handler):
        time.sleep(wait)
        handler.send_response(200)
        handler.send_header("Content-Type", "application/octet-stream")
        handler.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name)}")
        handler.end_headers()
        handler.wfile.write(data)

    return send


class Big:
    """끝나지 않는 파일. 몇 MB 를 보냈을 때 끊겼는지 남긴다."""

    def __init__(self):
        self.cut, self.sent = threading.Event(), 0

    def __call__(self, handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/zip")
        if handler.path.endswith("told"):
            handler.send_header("Content-Length", str(10**9))
        handler.end_headers()
        try:
            for self.sent in range(1, 1000):
                handler.wfile.write(b"x" * 1_000_000)
                time.sleep(0.02)
        except OSError:
            self.cut.set()


def trickle(handler):
    """1초에 걸쳐 조금씩 온다."""
    handler.send_response(200)
    handler.send_header("Content-Type", "application/octet-stream")
    handler.send_header("Content-Disposition", "attachment; filename=slow.pdf")
    handler.end_headers()
    for start in range(0, len(RECEIPT), 100):
        handler.wfile.write(RECEIPT[start : start + 100])
        time.sleep(1 / (len(RECEIPT) / 100))


class Endless:
    """머리만 보내고 조금씩 끝없이 온다. 끊으면 cut 이 된다."""

    def __init__(self, kind):
        self.kind, self.cut = kind, threading.Event()

    def __call__(self, handler):
        handler.send_response(200)
        handler.send_header("Content-Type", self.kind)
        handler.end_headers()
        try:
            while not self.cut.wait(0.05):
                handler.wfile.write(b"data: 1\n\n")
        except OSError:
            self.cut.set()


def twice(handler, seen=[]):  # noqa: B006
    """처음에는 스스로 새로 고치는 페이지를, 같은 주소를 다시 부르면 파일을 준다."""
    seen.append(handler.path)
    if len(seen) % 2 == 0:
        return file("영수증.pdf", RECEIPT)(handler)
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.end_headers()
    handler.wfile.write(f"{NEWS}<script>setTimeout(() => location.reload(), 100)</script>".encode())


def later(handler):
    time.sleep(3)
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.end_headers()
    handler.wfile.write("<h1>늦게 온 안내</h1>".encode())


def moved(host):
    def send(handler):
        handler.send_response(302)
        handler.send_header("Location", f"https://{host}:{handler.server.server_port}/receipt")
        handler.end_headers()

    return send


@pytest.fixture
def endless():
    files = {"/stream": Endless("text/event-stream"), "/endless": Endless("application/octet-stream")}
    yield files
    for each in files.values():
        each.cut.set()


@pytest.fixture(autouse=True)
def big(monkeypatch, endless):
    big = Big()

    def page_for(method, path, form):
        where, _, query = path.partition("?")
        if where == "/news":
            return NEWS + PUSH.get(unquote(query), PUSH["주소로"])
        if where == "/order":
            return pay_script(f"{SEND_CUT}.catch(() => 0); location = '{query}'")
        if where == "/cut":
            raise ConnectionError("받고 나서 끊는다")
        if where == "/for":
            return file(f"{unquote(query)} 영수증.pdf", pdf(unquote(query)))
        pages = {
            "/": HOME,
            "/tap": TAP,
            "/login": "<h1>환영합니다</h1><a href='/moved'>다른 곳의 영수증</a>",
            "/receipt": file(f"영수증{query}.pdf", RECEIPT),
            "/made": file("신청서.do", RECEIPT, wait=1.5),
            "/data": file("data", RECEIPT, wait=1.5),
            "/prepare": file("신청서.do", RECEIPT, wait=3),
            "/later": later,
            "/setup": file("영수증.pdf", PROGRAM),
            "/moved": moved("cdn.example"),
            "/inside": moved("10.0.0.5"),
            "/big": big,
            "/slow": trickle,
            "/more": MORE,
            "/issued": f"<h1>발급했습니다</h1>{PUSH['주소로']}",
            "/again": NEWS + WHEN_BACK,
            "/twice": twice,
            "/pay": "<h1>결제창</h1>",
            "/export": file("거래내역.csv", EXPORT.encode()),
            **endless,
        }
        return pages.get(where, "<h1>기타</h1>")

    monkeypatch.setattr(test_browser_session, "page_for", page_for)
    return big


class Desk:
    """받은 파일을 사용자가 보는 것처럼 꺼내 본다."""

    def __init__(self, phone, store):  # noqa: F811
        self.phone, self.store = phone, store
        phone.sessions._store = store
        self.made = []
        made_files.set(self.made)

    async def open(self, shop, path="/"):  # noqa: F811
        return await self.phone.call("browser_visit", url=shop[0] + path)

    async def press(self, name):
        return await self.phone.act(("click", name, {}))

    async def only(self):
        (info,) = self.made
        return await self.store.get_file(info.id)

    @property
    def windows(self):
        return [page.url for page in self.phone.window.context.pages]


@pytest.fixture
def desk(phone):  # noqa: F811
    return Desk(phone, InMemoryStore())


# --- 받을 파일 고르기 ---


def received(name, data):
    return asyncio.run(read_download("file_1", name, data))


@pytest.mark.parametrize(
    ("name", "data", "saved", "mime"),
    [
        ("영수증.pdf", RECEIPT, "영수증.pdf", "application/pdf"),
        ("2026.12.28 영수증.do", RECEIPT, "2026.12.28 영수증.pdf", "application/pdf"),
        ("receipt.exe", RECEIPT, "receipt.pdf", "application/pdf"),
        ("2026.12", RECEIPT, "2026.12.pdf", "application/pdf"),
        ("표.JPEG", jpeg(), "표.JPEG", "image/jpeg"),
        ("표.csv", b"MZ\xec\x84\xb8\xeb\x8c\x80,1", "표.csv", "text/csv"),
        ("거래내역.xls", b"<table><tr><td>1</td></tr></table>", "거래내역.xls", "application/vnd.ms-excel"),
        # 서버가 읽지 못해도 사용자는 열 수 있다.
        ("명세서.pdf", LOCKED_PDF, "명세서.pdf", "application/pdf"),
        ("거래내역.xls", ole({"Workbook": b"x"}), "거래내역.xls", "application/vnd.ms-excel"),
        ("공고.hwp", hwp(b"", flags=5), "공고.hwp", "application/x-hwp"),
        (
            "급여.xlsx", ole({"EncryptedPackage": b"x"}), "급여.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
    ],
)
def test_the_name_follows_what_is_inside(name, data, saved, mime):
    file = received(name, data)
    assert (file.name, file.mime, file.data) == (saved, mime, data)
    unread = data is LOCKED_PDF or data[:4] == b"\xd0\xcf\x11\xe0"
    assert (file.pages == [UNREAD]) is unread
    assert file.kind == ("image" if "image" in mime else "pdf" if "pdf" in mime else "text")


@pytest.mark.parametrize(
    ("name", "data", "why"),
    [
        ("영수증.pdf", PROGRAM, "실행 파일"),
        ("영수증.pdf", PROGRAM + RECEIPT, "실행 파일"),
        ("표.csv", b"#!/bin/sh\nrm -rf ~", "실행 파일"),
        ("영수증.pdf", b"\x7fELF\x02\x01\x01" + b"\x00" * 60, "실행 파일"),
        ("앱.apk", zipped({"AndroidManifest.xml": "x", "classes.dex": "x"}), "만 받습니다"),
        ("설치.msi", ole({"Property": b"x"}), "만 받습니다"),
        ("보고서.docx", zipped({"readme.txt": "x"}), "만 받습니다"),
        # 누르지 않아도 열기만 하면 실행될 수 있다.
        ("신청서.docm", MACRO_WORD, "매크로"),
        ("신청서.docx", MACRO_WORD, "매크로"),
        ("신청서.docm", word(p("본문"), "application/vnd.ms-word.document.macroEnabled.main+xml"), "매크로"),
        ("신청서.docx", word(p("본문"), **{"word/vbaProject.bin": b"x"}), "매크로"),
        ("표.xlsb", zipped(BINARY_EXCEL), "매크로"),
        ("거래내역.xls", ole({"Workbook": b"x", "VBA/_VBA_PROJECT": b"x"}), "매크로"),
        ("신청서.doc", b"MIME-Version: 1.0\nContent-Type: application/x-mso\n\nQWN0aXZlTWltZQAAAfAEAAAA", "매크로"),
        ("모름.bin", ole({"EncryptedPackage": b"x"}), "만 받습니다"),
        ("영수증.pdf", "로그인이 필요합니다".encode(), "내용이 이름과 다르거나"),
        ("영수증.html", b"<script>alert(1)</script>", "내용이 이름과 다르거나"),
        ("run.bat", b"@echo off", "내용이 이름과 다르거나"),
        ("영수증.pdf", b"", "빈 파일"),
        ("영수증.pdf", b"%PDF-1.4 cut", "손상"),
    ],
)
def test_programs_and_unknown_kinds_are_refused(name, data, why):
    with pytest.raises(FileRejected, match=why) as refused:
        received(name, data)
    assert "올릴 수 있습니다" not in str(refused.value)


def test_a_value_cut_in_two_is_hidden_in_both():
    def hide(text):
        return text.replace("S3cret-pw-value", "[볼트 값 숨김]")

    for at in range(1, 15):
        whole = "a" * (20 - at) + "S3cret-pw-value" + "b" * 25
        pieces = hide_pieces([whole[:20], whole[20:40], whole[40:]], hide)
        assert "".join(pieces) == hide(whole)
    assert hide_pieces(["ab", "cd"], hide) == ["ab", "cd"] and hide_pieces([], hide) == []


async def test_a_file_received_before_a_restart_is_still_attached(client):
    store, tools = InMemoryStore(), client.app.state.runtime.tools
    add_tool(client, "mail_attachment", returns_untrusted=True)
    # 늦게 온 파일은 browser_look 에서 붙는다. 메일의 첨부는 다시 읽을 수 있어 그때 다시 붙는다.
    files = []
    for name in ("browser_visit", "browser_look", "mail_attachment"):
        files.append(await read_download(f"file_{name}", "영수증.pdf", RECEIPT))
        await store.add_file(files[-1])
        detail = {"tool_name": name, "ok": True, "files": [files[-1].id, "file_gone"]}
        await store.add_audit("system", TOOL_EXECUTED, "task_1", detail)
    work = await earlier_work(store, tools, "task_1")
    assert work.files == tuple(file.info for file in files[:2]) and not work.changed
    assert work.downloaded == ("영수증.pdf",) * 2


# --- 실제 브라우저 ---


@chromium
async def test_a_file_behind_a_link_is_attached(desk, shop):  # noqa: F811
    await desk.open(shop)
    assert await desk.phone.risk(("click", "영수증", {})) is RiskLevel.LOW
    page = await desk.press("영수증")
    file = await desk.only()
    assert (file.name, file.data) == ("영수증.pdf", RECEIPT)
    assert page["downloads"] == [f"영수증.pdf: 받아서 이번 답에 붙였습니다 ({file.id}, PDF)"]
    assert "주문 내역" in page["text"] and "still_loading" not in page
    # 다음 화면에는 앞의 화면이 모델에 다시 가지 않아도 무엇을 붙였는지 남는다.
    page = await desk.phone.call("browser_look")
    assert "downloads" not in page and page["attached_files"] == [f"{file.id}: 영수증.pdf"]
    read = next(t for t in build_file_tools(desk.store, str, None) if t.spec.name == "read_file")
    assert "Receipt 12345" in (await read.handler({"file_id": file.id})).text


@chromium
@pytest.mark.parametrize(
    ("name", "saved", "data"),
    [
        ("새 창으로 받기", "영수증.pdf", RECEIPT),
        # 서버가 1.5초 뒤에 답한다.
        ("신청서 받기", "신청서.pdf", RECEIPT),
        ("거래내역 받기", "거래내역.pdf", RECEIPT),
        ("표 받기", "표.csv", "날짜,금액\n1일,100".encode()),
        ("자료 받기", "자료.csv", b"a,b"),
    ],
)
async def test_a_file_a_button_brings_is_attached_and_the_page_stays(desk, shop, name, saved, data):  # noqa: F811
    await desk.open(shop)
    page = await desk.press(name)
    file = await desk.only()
    assert (file.name, file.data) == (saved, data)
    assert "주문 내역" in page["text"] and desk.windows == [f"{shop[0]}/"]


@chromium
@pytest.mark.parametrize("path", ["/receipt", "/moved"])
async def test_the_address_of_a_file_is_attached(desk, shop, path):  # noqa: F811
    page = await desk.open(shop, path)
    assert (await desk.only()).data == RECEIPT and len(page["downloads"]) == 1
    # 읽기만 하는 브라우저는 파일을 받지 않고, 어떻게 받는지 알린다.
    with pytest.raises(BrowserLoadError, match="browser_visit 으로 열면"):
        await desk.phone.sessions._reader.read(shop[0] + "/receipt")


@chromium
@pytest.mark.parametrize("how", PUSH)
async def test_a_file_the_page_sends_by_itself_is_thrown_away(desk, shop, how):  # noqa: F811
    page = await desk.open(shop, f"/news?{quote(how)}")
    name = "영수증.csv" if how == "스크립트로" else "영수증"
    assert "날씨가 맑습니다" in page["text"] and "attached_files" not in page
    await asyncio.sleep(0.5)
    page = await desk.phone.call("browser_look")
    # 이름은 모델이 알 수 있다. 여는 동안이나 그 뒤에 온다.
    assert desk.made == [] and not desk.store.files and "still_loading" not in page
    page = await desk.open(shop, f"/news?{quote(how)}")
    await asyncio.sleep(0.5)
    told = page.get("downloads", []) + (await desk.phone.call("browser_look")).get("downloads", [])
    assert told and all(line.startswith(name) and line.endswith(UNASKED) for line in told)
    # 버린 것이 다음에 누른 것이나 연 주소를 막지 않는다.
    await desk.open(shop, "/receipt")
    assert (await desk.only()).data == RECEIPT


@chromium
async def test_a_link_or_a_search_brings_only_the_file_at_its_address(desk, shop):  # noqa: F811
    await desk.open(shop, "/more")
    page = await desk.press("기사")
    assert "날씨가 맑습니다" in page["text"] and desk.made == []
    await desk.open(shop, "/more")
    browser_user_text.set("날씨 찾아 줘")
    search = ("fill", "검색어", {"text": "날씨"}), ("click", "찾기", {})
    assert await desk.phone.risk(*search) is RiskLevel.LOW
    page = await desk.phone.act(*search)
    await asyncio.sleep(0.3)
    await desk.phone.call("browser_look")
    assert "날씨가 맑습니다" in page["text"] and desk.made == []
    # 승인 없이 누른 것이 바로 파일이면 붙인다.
    await desk.open(shop, "/more")
    assert await desk.phone.risk(("click", "엑셀로", {})) is RiskLevel.LOW
    await desk.press("엑셀로")
    assert (await desk.only()).data == RECEIPT


@chromium
async def test_a_page_that_reloads_into_a_file_is_not_the_file(desk, shop):  # noqa: F811
    page = await desk.open(shop, "/twice")
    assert "날씨가 맑습니다" in page["text"]
    await asyncio.sleep(0.5)
    await desk.phone.call("browser_look")
    assert shop[1].count("GET /twice") == 2 and desk.made == []


@chromium
async def test_an_approved_press_brings_the_file_of_the_next_page(desk, shop):  # noqa: F811
    await desk.open(shop, "/more")
    assert await desk.phone.risk(("click", "발급하기", {})) is RiskLevel.HIGH
    page = await desk.press("발급하기")
    if not desk.made:
        page = await desk.phone.call("browser_look")
    assert "발급했습니다" in page["text"] and (await desk.only()).data == RECEIPT


@chromium
async def test_the_next_answer_does_not_get_what_the_last_one_left(desk, shop, monkeypatch):  # noqa: F811
    # 답이 끝난 뒤에도 페이지가 파일을 계속 밀어 넣는다.
    await desk.open(shop, f"/news?{quote('계속')}")
    desk.phone.sessions.release("task_1")
    browser_task_id.set("task_2")
    await asyncio.sleep(0.5)
    page = await desk.phone.call("browser_look")
    assert page["downloads"] and all(line.endswith(UNASKED) for line in page["downloads"])
    page = await desk.open(shop, "/")
    assert "주문 내역" in page["text"] and desk.made == [] and not desk.store.files
    # 눌러서 받던 것도 답이 끝나면 버린다.
    monkeypatch.setattr(browser_files, "DOWNLOAD_SECONDS", 0.2)
    page = await desk.press("느린 파일")
    assert page["downloads"] == [f"slow.pdf: {STILL_COMING}"]
    desk.phone.sessions.release("task_2")
    browser_task_id.set("task_3")
    await asyncio.sleep(1.2)
    page = await desk.phone.call("browser_look")
    assert page["downloads"] == [f"slow.pdf: {LEFT}"] and desk.made == []
    # 답이 끝난 뒤에야 오기 시작한 파일도 마찬가지다. 까닭은 온 때가 아니라 무엇이 시작했는지로 적는다.
    monkeypatch.setattr(browser_files, "PAGE_SECONDS", 0.2)
    assert "still_loading" in await desk.press("신청서 받기")
    desk.phone.sessions.release("task_3")
    browser_task_id.set("task_4")
    await asyncio.sleep(2)
    page = await desk.phone.call("browser_look")
    assert page["downloads"] == [f"신청서.do: {LEFT}"] and desk.made == []


@chromium
@pytest.mark.parametrize("action", ["scroll", "back"])
async def test_only_what_the_user_pressed_is_attached_after_a_handover(desk, shop, action):  # noqa: F811
    await desk.open(shop, f"/news?{quote('계속')}" if action == "scroll" else "/again")
    if action == "back":
        await desk.open(shop, "/tap")
    running, handover = await desk.phone.ask("화면을 봐 주세요")
    if action == "back":
        await desk.phone.tap(handover, 100)
    await desk.phone.send(handover, type=action, **({"dy": 0.3} if action == "scroll" else {}))
    await asyncio.sleep(0.5)
    await desk.phone.handovers.finish(handover.id, "done")
    page = json.loads(await running)
    assert desk.made == [] and all(line.endswith(UNASKED) for line in page["downloads"])


@chromium
async def test_an_endless_file_does_not_hold_the_next_page(desk, shop, endless, monkeypatch):  # noqa: F811
    monkeypatch.setattr(browser_files, "DOWNLOAD_SECONDS", 2)
    monkeypatch.setattr(browser_files, "FILE_SECONDS", 5)
    await desk.open(shop, "/more")
    began = time.monotonic()
    (line,) = (await desk.press("끝없는 파일"))["downloads"]
    assert line.endswith(STILL_COMING) and time.monotonic() - began >= 2
    # 다른 페이지를 열 때는 기다리지 않는다.
    page = await desk.open(shop, "/")
    assert page["downloads"] == [line] and time.monotonic() - began < 4
    # 다시 볼 때마다 기다리지도 않는다. 정한 시간이 되면 끊는다.
    while line.endswith(STILL_COMING):
        (line,) = (await desk.phone.call("browser_look"))["downloads"]
    assert line.endswith(TOO_SLOW) and 5 <= time.monotonic() - began < 8 and desk.made == []
    assert await asyncio.to_thread(endless["/endless"].cut.wait, 5)
    assert "downloads" not in await desk.phone.call("browser_look")


@chromium
async def test_a_page_that_always_loads_something_is_waited_for_only_twice(desk, shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(browser_files, "DATA_SECONDS", 1)
    monkeypatch.setattr(browser_files, "LATE_SECONDS", 3)
    await desk.open(shop, "/more")

    async def timed(call):
        began = time.monotonic()
        return await call, time.monotonic() - began

    page, _ = await timed(desk.press("상담"))
    assert "still_loading" in page
    page, late = await timed(desk.phone.call("browser_look"))
    assert "still_loading" not in page and late >= 3
    page, again = await timed(desk.phone.call("browser_look"))
    assert "still_loading" not in page and again < late - 2


@chromium
async def test_a_window_waiting_for_a_payment_stays_open(desk, shop):  # noqa: F811
    await desk.open(shop, "/more")
    await desk.press("결제하기")
    async with asyncio.timeout(5):
        while f"{shop[0]}/pay" not in desk.windows:
            await asyncio.sleep(0.05)
    assert "POST /pay" in shop[1] and (await desk.only()).data == RECEIPT


@chromium
async def test_a_program_is_not_attached(desk, shop):  # noqa: F811
    await desk.open(shop)
    page = await desk.press("설치")
    assert page["downloads"] == [f"영수증.pdf: 붙이지 않았습니다. 실행 파일은 받지 않습니다. {RECEIVABLE}"]
    assert desk.made == [] and not desk.store.files


@chromium
@pytest.mark.parametrize(
    ("path", "told"),
    [
        ("/setup", f"영수증.pdf: 붙이지 않았습니다. 실행 파일은 받지 않습니다. {RECEIVABLE}"),
        ("/receipt", "영수증.pdf: 받아서 이번 답에 붙였습니다"),
    ],
)
async def test_a_file_that_came_with_a_cut_off_press_is_still_told(desk, shop, path, told):  # noqa: F811
    """버튼 하나가 주문도 보내고 파일도 받을 때, 주문이 끊겨 그 화면을 버려도 파일 소식은 다음 화면에서 알린다."""
    await desk.open(shop, f"/order?{path}")
    with pytest.raises(ToolUnsure):
        await desk.press("결제하기")
    (line,) = (await desk.phone.call("browser_look"))["downloads"]
    assert line.startswith(told) and len(desk.made) == (path == "/receipt")


@chromium
@pytest.mark.parametrize("name", ["내부 파일", "내부 주소"])
async def test_a_file_at_an_internal_address_is_not_attached(desk, shop, name):  # noqa: F811

    async def connect(address, port):
        return await asyncio.open_connection("127.0.0.1", port)

    # 막지 않으면 이 시험 사이트의 영수증을 받는 주소다.
    desk.phone.sessions._reader._connect = connect
    await desk.open(shop)
    try:
        page = await desk.press(name)
    except ToolError:
        page = {}
    assert "downloads" not in page and "attached_files" not in page
    assert "GET /receipt" not in shop[1] and ("GET /inside" in shop[1]) == (name == "내부 파일")
    assert desk.made == [] and not desk.store.files


@chromium
@pytest.mark.parametrize("name", ["큰 파일", "크기를 아는 큰 파일"])
async def test_a_big_file_is_cut_while_it_comes(desk, shop, big, monkeypatch, name):  # noqa: F811
    monkeypatch.setattr(browser_files, "MAX_FILE_BYTES", 5_000_000)
    await desk.open(shop)
    page = await desk.press(name)
    assert page["downloads"] == [f"big.zip: {TOO_BIG}"] and desk.made == []
    assert await asyncio.to_thread(big.cut.wait, 5) and big.sent < 100


@chromium
async def test_an_answer_takes_only_so_many_files(desk, shop):  # noqa: F811
    await desk.open(shop)
    page = await desk.press("모두 받기")
    assert len(desk.made) == s.MAX_MESSAGE_FILES
    assert sum(TOO_MANY in line for line in page["downloads"]) == 2 and len(page["downloads"]) == 7
    assert "주문 내역" in page["text"]
    page = await desk.press("영수증")
    assert page["downloads"] == [f"영수증.pdf: {TOO_MANY}"] and len(desk.made) == s.MAX_MESSAGE_FILES


@chromium
async def test_a_late_file_is_not_lost(desk, shop, monkeypatch):  # noqa: F811
    await desk.open(shop)
    # 답이 오기 전에 화면을 돌려줬다.
    monkeypatch.setattr(browser_files, "PAGE_SECONDS", 0.2)
    page = await desk.press("신청서 받기")
    assert "still_loading" in page and desk.made == []
    page = await desk.phone.call("browser_look")
    assert "still_loading" not in page and (await desk.only()).name == "신청서.pdf"
    # 답은 왔지만 다 받기 전에 화면을 돌려줬다.
    desk.made.clear()
    monkeypatch.setattr(browser_files, "DOWNLOAD_SECONDS", 0.2)
    page = await desk.press("느린 파일")
    assert page["downloads"] == [f"slow.pdf: {STILL_COMING}"] and desk.made == []
    monkeypatch.undo()
    page = await desk.phone.call("browser_look")
    assert (await desk.only()).data == RECEIPT and len(page["downloads"]) == 1


@chromium
async def test_a_link_that_answers_late_waits_like_a_button(desk, shop, monkeypatch):  # noqa: F811
    reader = desk.phone.sessions._reader
    patient = reader.timeout_ms

    async def press(name, seconds):
        monkeypatch.setattr(reader, "timeout_ms", patient)
        await desk.open(shop, "/more")
        monkeypatch.setattr(reader, "timeout_ms", 500)
        monkeypatch.setattr(browser_files, "PAGE_SECONDS", seconds)
        # 답을 기다리는 동안 읽기가 멈춰도 실패하지 않는다. 보통은 30초이다.
        desk.phone.window.context.set_default_timeout(500)
        return await desk.press(name)

    # 승인 없이 여는 링크와 승인을 받는 링크
    for name in ("준비한 확인서", "취소 확인서"):
        desk.made.clear()
        page = await press(name, 10)
        assert "발급" in page["text"] and "still_loading" not in page
        assert (await desk.only()).name == "신청서.pdf"
    desk.made.clear()
    page = await press("준비한 확인서", 0.2)
    if not desk.made:
        assert "still_loading" in page
        await desk.phone.call("browser_look")
    assert (await desk.only()).name == "신청서.pdf"
    page = await press("늦은 안내", 10)
    assert "늦게 온 안내" in page["text"] and "still_loading" not in page
    with monkeypatch.context() as patch:
        patch.setattr(egress_proxy, "IDLE_TIMEOUT_SECONDS", 2)
        with pytest.raises(ToolError, match="열지 못했습니다"):
            await press("늦은 안내", 10)
    # 주소를 바로 열 때는 주소가 틀렸을 수 있다.
    desk.phone.window.context.set_default_timeout(30_000)
    with pytest.raises(ToolError, match="열지 못했습니다"):
        await desk.open(shop, "/later")
    monkeypatch.setattr(browser_files, "LATE_SECONDS", 0.2)
    assert "still_loading" not in await desk.phone.call("browser_look")


@chromium
@pytest.mark.parametrize("login_first", [True, False])
async def test_a_password_cut_in_two_does_not_reach_the_model(desk, shop, login_first):  # noqa: F811
    assert 3990 < EXPORT.index(PASSWORD) < 4000 < EXPORT.index(PASSWORD) + len(PASSWORD)
    item = await add_login(desk.phone.vault)
    for logs_in in (login_first, not login_first):
        if logs_in:
            await desk.open(shop)
            await desk.phone.act(*login_steps(item))
        else:
            await desk.open(shop, "/export")
    file = await desk.only()
    assert file.data.decode() == EXPORT and len(file.pages) == 2
    read = next(t for t in build_file_tools(desk.store, desk.phone.vault.redact, None) if t.spec.name == "read_file")
    said = [(await read.handler({"file_id": file.id, "page": page})).text for page in (1, 2)]
    # 로그인한 뒤에 받은 파일은 저장한 글에도 남지 않는다.
    for text in said + (file.pages if login_first else []):
        assert "숨김" in "".join(said)
        assert not any(PASSWORD[at : at + 4] in text for at in range(len(PASSWORD) - 3))


@chromium
async def test_a_login_does_not_follow_a_file_to_another_site(desk, shop):  # noqa: F811
    url, seen = shop
    await desk.open(shop)
    item = await add_login(desk.phone.vault)
    await desk.phone.act(*login_steps(item))
    page = await desk.press("다른 곳의 영수증")
    assert (await desk.only()).data == RECEIPT
    assert page["logged_in_elsewhere"] == ["shop.example"]
    assert "GET /receipt" in seen and "shop.example /moved" in seen.logged_in
    assert not any(line.startswith("cdn.example") for line in seen.logged_in)
    assert "환영합니다" in (await desk.open(shop, "/login"))["text"] and seen.logged_in[-1] == "shop.example /login"


@chromium
async def test_a_file_the_user_downloads_is_attached_without_what_was_typed(desk, shop):  # noqa: F811
    await desk.open(shop, "/tap")
    running, handover = await desk.phone.ask("영수증을 받아 주세요")
    await desk.phone.tap(handover, 100)
    await desk.phone.send(handover, type="text", text="minjun-kim")
    await desk.phone.tap(handover, 200)
    async with asyncio.timeout(5):
        while len(desk.windows) == 1:
            await asyncio.sleep(0.02)
        # 받은 뒤 남는 빈 창은 폰에서도 곧 사라진다.
        while len(desk.windows) > 1:
            await asyncio.sleep(0.02)
    await desk.phone.handovers.finish(handover.id, "done")
    page = json.loads(await running)
    file = await desk.only()
    assert file.name == "○○○ 영수증.pdf" and b"minjun-kim" in file.data
    assert "minjun" not in "".join(file.pages) and "minjun" not in json.dumps(page)


@chromium
async def test_files_come_from_a_browser_in_another_container(desk, shop, big, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(browser_files, "MAX_FILE_BYTES", 5_000_000)
    config = json.loads((Path(__file__).parents[1] / "browser-server.json").read_text())
    config |= {"host": "127.0.0.1", "port": free_port(), "args": [*config["args"], "--ignore-certificate-errors"]}
    (tmp_path / "browser.json").write_text(json.dumps(config))
    browser = await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "playwright", "launch-server", "--browser", "chromium"),
        *("--config", str(tmp_path / "browser.json")),
        stdout=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    reader = WebPageReader(
        resolver=public_resolver,
        connect=connect_public_to_local,
        server_url=(await browser.stdout.readline()).decode().strip(),
        proxy_url=f"http://127.0.0.1:{free_port()}",
    )
    try:
        desk.phone.sessions._reader = reader
        await desk.open(shop)
        await desk.press("새 창으로 받기")
        assert (await desk.only()).data == RECEIPT and desk.windows == [f"{shop[0]}/"]
        assert (await desk.press("큰 파일"))["downloads"] == [f"big.zip: {TOO_BIG}"]
        assert await asyncio.to_thread(big.cut.wait, 5)
    finally:
        await desk.phone.sessions.close()
        await reader.close()
        os.killpg(browser.pid, signal.SIGTERM)
        await browser.wait()


def the_answer(client, shop, said):  # noqa: F811
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    accepted = chat(client, said)
    wait_for_task(client, accepted["task_id"], "completed")
    where = {"conversation_id": accepted["conversation_id"]}
    messages = client.get("/api/v1/chat/messages", params=where).json()["items"]
    return next(m for m in messages if m["role"] == "assistant")


@chromium
@pytest.mark.parametrize(
    "asked, answer, mark",
    [
        ("예약하고 영수증도 줘", "예약을 완료했습니다.", NOT_RUN),
        ("영수증으로 엑셀 파일 만들어 줘", "엑셀 파일을 만들었어요.", NOT_MADE),
        ("영수증으로 엑셀 파일 만들어 줘", "영수증을 정리한 엑셀 파일을 붙였습니다.", NOT_MADE),
        ("영수증 받아서 보내 줘", "영수증 PDF를 받아 보내 드렸습니다.", ""),
        ("영수증 받아서 김대리에게 메일로 보내 줘", "영수증을 보냈습니다.", NOT_RUN),
    ],
)
def test_a_download_is_no_ground_for_other_claims(deepseek, shop, asked, answer, mark):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/receipt"})),
            *[text_reply(answer)] * 6,
        ]
    )
    told = the_answer(client, shop, f"{shop[0]}/receipt {asked}")
    assert [file["name"] for file in told["attachments"]] == ["영수증.pdf"]
    if mark:
        assert mark in told["text"] and len(sent) > 2
    else:
        assert told["text"] == answer and len(sent) == 2


@chromium
@pytest.mark.parametrize(
    "asked, answer, marked",
    [
        ("영수증 받아 줘", "영수증을 받아 이 답에 붙였습니다.", True),
        ("영수증 PDF 파일로 받아 줘", "영수증 PDF를 받아 붙였습니다.", True),
        ("영수증 내려받아 줘", "영수증을 내려받았습니다.", True),
        ("영수증 다운로드해 줘", "영수증 다운로드를 완료했습니다.", True),
        ("영수증 첨부해 줘", "영수증을 첨부했습니다.", True),
        ("영수증 받아 줘", "영수증이 실행 파일이라 받지 못했습니다.", False),
    ],
)
def test_a_refused_file_is_not_said_to_be_attached(deepseek, shop, asked, answer, marked):  # noqa: F811
    client, sent = deepseek(
        [tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/setup"})), *[text_reply(answer)] * 6]
    )
    told = the_answer(client, shop, f"{shop[0]}/setup {asked}")
    assert told["attachments"] == [] and RECEIVABLE in json.dumps(sent[1], ensure_ascii=False)
    if marked:
        assert told["text"].startswith(NOTHING_MADE) and told["text"].endswith(f"{answer} {NO_FILE}")
        # 한 번은 모델이 고쳐 쓸 수 있다.
        assert len(sent) == 3 and "이번 답에 붙은 파일은 없다" in json.dumps(sent[2], ensure_ascii=False)
    else:
        assert told["text"] == answer and len(sent) == 2


@chromium
def test_a_photo_does_not_stand_in_for_a_refused_file(deepseek, shop):  # noqa: F811
    lie = "영수증을 받아 붙였습니다."
    client, _ = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/"})),
            tool_reply("browser_photo", '{"title": "주문 내역"}'),
            tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/setup"})),
            *[text_reply(lie)] * 6,
        ]
    )
    told = the_answer(client, shop, f"{shop[0]}/ 화면을 찍고 {shop[0]}/setup 영수증도 받아 줘")
    assert len(told["attachments"]) == 1
    assert told["text"].startswith(NOTHING_RECEIVED) and told["text"].endswith(f"{lie} {NOT_RECEIVED}")


@chromium
@pytest.mark.parametrize(
    "answer, marked", [("영수증을 받아 붙였습니다.", True), ("주문 내역을 표로 만들어 붙였습니다.", False)]
)
def test_a_made_file_does_not_stand_in_for_a_refused_file(deepseek, shop, answer, marked):  # noqa: F811
    client, _ = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/setup"})),
            tool_reply("create_file", json.dumps({"name": "주문.md", "content": "| 주문 |\n|---|\n| 1 |"})),
            *[text_reply(answer)] * 6,
        ]
    )
    told = the_answer(client, shop, f"{shop[0]}/setup 영수증 받아 주고 주문 내역은 표 파일로 만들어 줘")
    assert [file["name"] for file in told["attachments"]] == ["주문.md"]
    if marked:
        assert told["text"].startswith(NOTHING_RECEIVED) and told["text"].endswith(f"{answer} {NOT_RECEIVED}")
    else:
        assert told["text"] == answer


@chromium
def test_an_answer_about_a_page_does_not_carry_what_the_page_sent(deepseek, shop):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/news?{quote('계속')}"})),
            tool_reply("browser_look", "{}"),
            text_reply("날씨가 맑다는 뉴스입니다."),
        ]
    )
    told = the_answer(client, shop, f"{shop[0]}/news 이 뉴스 요약해 줘")
    assert told["attachments"] == [] and told["text"] == "날씨가 맑다는 뉴스입니다."
    assert UNASKED in json.dumps(sent[2], ensure_ascii=False)


@chromium
def test_an_answer_carries_the_downloaded_file(deepseek, shop):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/receipt"})),
            text_reply("영수증 PDF 를 받아 붙였습니다"),
        ]
    )
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    accepted = chat(client, f"{shop[0]}/receipt 영수증을 PDF 파일로 만들어서 붙여 줘")
    wait_for_task(client, accepted["task_id"], "completed")
    where = {"conversation_id": accepted["conversation_id"]}
    messages = client.get("/api/v1/chat/messages", params=where).json()["items"]
    answer = next(m for m in messages if m["role"] == "assistant")
    # 붙은 파일이 없다는 표시가 붙지 않는다.
    assert answer["text"] == "영수증 PDF 를 받아 붙였습니다" and len(sent) == 2
    (file,) = answer["attachments"]
    assert (file["name"], file["kind"]) == ("영수증.pdf", "pdf")
    assert client.get(f"/api/v1/files/{file['id']}").content == RECEIPT
    log = client.portal.call(client.app.state.runtime.store.task_log, accepted["task_id"])
    assert dict(log)[TOOL_EXECUTED]["files"] == [file["id"]]

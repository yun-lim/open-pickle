"""대화형 브라우저: 실제 Chromium 과 로컬 HTTPS 시험 사이트로 확인한다. 외부 인터넷은 쓰지 않는다."""
from __future__ import annotations

import asyncio
import datetime
import json
import os
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.agent import SUPERSEDED
from app.approvals import assess_risk
from app.router import ToolSpec
from app.schemas import RiskLevel, VaultItemCreate
from app.store import InMemoryStore
from app.tools import browser_session, browser_worker
from app.tools.addresses import KnownAddresses, known_addresses
from app.tools.browser_session import BrowserSessions, browser_conversation_id, browser_user_text
from app.tools.browser_worker import WebPageReader
from app.tools.registry import Tool, ToolError, ToolUnsure
from app.vault import REDACTED, Vault

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_runtime import decide, wait_for_task

pytestmark = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)

KEY = "ab" * 32
PASSWORD = "S3cret-pw-값"
LOGIN_COOKIE = "login=kim; Domain=shop.example; Path=/; Secure; HttpOnly; SameSite=Lax"
HOME = """
<h1>시험 가게</h1>
<form action="/login" method="post">
  <label>아이디 <input name="id"></label>
  <input type="password" name="pw" placeholder="비밀번호">
  <label><input type="checkbox" name="keep"> 로그인 유지</label>
  <select name="lang" aria-label="언어"><option>한국어</option><option>English</option></select>
  <button>로그인</button>
</form>
<form action="/search" method="get"><input name="q" aria-label="검색어"><button>검색</button></form>
<form method="get" onsubmit="fetch('/js-post', {method: 'POST'}); return false">
  <input name="memo" aria-label="메모"><button>저장</button></form>
<a href="/orders" onclick="fetch('/tracked', {method: 'POST'})">주문 내역</a>
<a href="/leave">회원 탈퇴</a>
<a href="#" onclick="document.title = '눌림'; return false">더 보기</a>
<button onclick="if (confirm('정말 지울까요?')) fetch('/deleted', {method: 'POST'})">모두 지우기</button>
<button onclick="window.open('/popup')">새 창</button>
<input type="hidden" name="token" value="hidden-token">
<button style="display:none">숨은 버튼</button>
"""
# 역 목록과 추천은 메뉴 링크 90개보다 뒤에 생긴다.
TRAINS = f"""
<input aria-label="출발역" value="서울" readonly onclick="openList()">
<button onclick="openList()">역 고르기</button>
<input aria-label="역 검색" oninput="suggest()">
<button onclick="redraw()">다시 그리기</button>
<nav>{"".join(f'<a href="/menu/{n}">메뉴 {n}</a> ' for n in range(1, 91))}</nav>
<div id="late"></div>
<script>
const late = document.getElementById('late');
const pick = name => {{ document.querySelector('[readonly]').value = name; late.innerHTML = ''; }};
const openList = () => {{
  late.innerHTML = [...Array(59).keys()].map(n => `역 ${{n + 1}}`).concat('부산')
    .map(name => `<button onclick="pick('${{name}}')">${{name}}</button>`).join('');
}};
const suggest = () => {{ late.innerHTML = '<ul><li role="option">부산역</li><li role="option">부전역</li></ul>'; }};
const redraw = () => {{
  const nav = document.querySelector('nav');
  nav.innerHTML = nav.innerHTML;
  late.innerHTML = '<button>새 버튼</button>';
}};
</script>
"""
# 광고 링크 90개는 주소와 값이 계속 바뀌고, 이름까지 바뀌는 것이 있다. 프레임 안이나 맨 위 페이지에 있다.
ADS_JS = """<div id="ads"></div><script>
const ads = document.getElementById('ads'), word = () => Math.random().toString(36).replace(/[^a-z]/g, '');
ads.innerHTML = '<a>광고</a> '.repeat(90);
const change = () => { for (const ad of ads.children) {
  ad.href = '/ad/' + Math.random();
  ad.textContent = `광고 ${RENAMED ? word() : ''} ${Date.now() % 1000}원`;
} };
change(); setInterval(change, 100);
</script>"""
CART = """
<nav>{menu}</nav>
<input aria-label="수량" value="1"><button>결제하기</button>
<button onclick="document.getElementById('late').innerHTML = '<button>파랑</button><button>빨강</button>'">색 고르기</button>
<button onclick="document.getElementById('late').innerHTML = '<iframe src=/address></iframe>'">주소 찾기</button>
{ads}<div id="late"></div>
"""
# 누르거나 적을 때마다 광고 프레임을 새로 만든다.
NEW_ADS = """
<nav>{menu}<a href="/basket">장바구니</a></nav>
<input aria-label="수량" value="1"><button onclick="show()">옵션</button>
<div id="late"></div><div id="ads"></div><script>
let again = () => {{ document.getElementById('ads').innerHTML = '<iframe src="/links?{links}"></iframe>'; }};
const show = () => {{
  document.getElementById('late').innerHTML = '<input aria-label="문구" oninput="again()"><button>결제하기</button>';
  again();
}};
again();
</script>"""
ADDRESS = f"""<input aria-label="도로명" oninput="document.getElementById('found').innerHTML = '<button>세종대로 1</button>'">
<nav>{"".join(f'<a href="/menu/{n}">안내 {n}</a> ' for n in range(1, 91))}</nav><div id="found"></div>"""
COPY = """
<input name="orderer" aria-label="주문자"> <input name="receiver" aria-label="받는 사람">
<input aria-label="메모"> <label><input type="checkbox"> 선물</label>
<select aria-label="고를 달"><option>01</option><option>02</option></select>
<button onclick="put(orderer.value)">주문자와 같음</button> <button onclick="put('김민준')">김민준</button>
<button onclick="location = '/copied?' + encodeURIComponent(orderer.value)">다음</button>
<script>const [orderer, receiver] = document.querySelectorAll('input'), put = text => { receiver.value = text; };</script>
"""
COPIED = """<input aria-label="보내는 분"><script>
document.querySelector('input').value = decodeURIComponent(location.search.slice(1));</script>"""
# 수량을 적으면 상품 90개를 더 그린다.
SHELF = """<nav></nav><input aria-label="수량" oninput="more(90)"><button>장바구니</button><script>
const nav = document.querySelector('nav');
const more = n => { while (n--) nav.insertAdjacentHTML('beforeend', '<a href="/p/' + nav.children.length + '">상품</a> '); };
more(30);
</script>"""
# 사이트가 미리 채워 둔 칸. 가까이에 다른 글이 없게 하나씩 긴 글 사이에 둔다.
SECRETS = {
    "확인 코드": "482913", "Enter the 6-digit code": "482915", "API key": "sk-live-abcdef", "액세스 토큰": "ghp-abcdef",
    "개인통관고유부호": "P12345678901", "운전면허": "11-12-345678-90", "번호": "4111\u00a01111\u00a01111\u00a01111",
    "번호 2": "4111.1111.1111.1111", "user_pass": "hunter22", "userPwConfirm": "hunter23", "userpw": "hunter24", "loginpwd": "hunter25",
}
PLAIN = {
    "휴대폰": "010-1234-5678", "기간": "2026-12-28 ~ 2026-12-31", "출발일": "2026-12-28(월) 10:00", "passenger": "2명",
}
LONG = "<p>" + "안내 글입니다. " * 20 + "</p>"
KNOWN = LONG + LONG.join(
    f"<div><input value='{value}' " + (f"name='{name}'>" if name.isascii() and " " not in name else f"aria-label='{name}'>") + "</div>"
    for name, value in (SECRETS | PLAIN).items()
) + LONG + f"""<table><tr><th>유효기간</th><td>
<select aria-label="월">{"".join(f"<option {'selected' if n == 8 else ''}>{n:02}월</option>" for n in range(1, 13))}</select>
<select aria-label="년">{"".join(f"<option {'selected' if n == 2029 else ''}>{n}년</option>" for n in range(2026, 2050))}</select>
</td></tr></table>"""
FORM = f"""
<p><label>이름 <input name="who" value="김민준"></label></p>
<p><label>남길 말 <textarea name="memo">{"가" * 200}</textarea></label></p>
<p><label>빈칸 <input name="empty"></label></p>
<p><select aria-label="태어난 해">{"".join(f"<option>{y}</option>" for y in range(1950, 2010))}</select></p>
<p><input type="password" aria-label="비번" value="pw-secret-1"></p>
<p><input aria-label="보이는 비밀번호" value="pw-secret-2"></p>
<p><input aria-label="점으로 보이는 칸" value="pw-secret-3" style="-webkit-text-security: disc"></p>
<p>카드번호 <input id="a1" value="4111"> <input id="a2" value="2222"></p>
<p><input aria-label="번호" autocomplete="cc-number" value="5555"></p>
<p><input aria-label="뒷자리" name="cardCvc" value="737"></p>
<p><select aria-label="유효기간"><option>07월</option><option selected>08월</option></select></p>
<p><input aria-label="알 수 없는 칸" value="3782 8224 6310 005"></p>
"""
# 로그인하지 않고 누를 것들. 고르기만 하는 것과 승인을 받을 것이 섞여 있다.
PICKS = """
<button onclick="late.innerHTML = '<button>29</button><button>적용</button>'">출발일 선택</button><div id="late"></div>
<select aria-label="좌석"><option>일반석</option><option>특실</option><option>예약 취소</option></select>
<select aria-label="태어난 해"><option>1990</option><option>1991</option></select>
<label><input type="checkbox"> 직통</label><label><input type="checkbox"> 약관에 동의</label>
<input type="date" aria-label="가는 날"><input type="date" aria-label="생년월일">
<input aria-label="이름"><input aria-label="역 이름 검색">
<button>조회하기</button><button>예매하기</button><button>선택 완료</button><button id="btnPay">계속</button><button style="width:9px;height:9px"></button>
<form method="post" action="/next"><button>다음</button></form>
<form action="/order/cancel"><button>보기</button></form>
<button onclick="location.href = '/plain'">신청하기</button>
"""
NOTICE = "<h1>안내</h1><button>확인</button><button>더 보기</button>"
SOON = (datetime.date.today() + datetime.timedelta(days=7)).isoformat()


def page_for(method, path, form):
    if method == "POST" and path == "/login":
        return f"<h1>환영합니다 {form['id'][0]}</h1><p>입력한 비밀번호: {form['pw'][0]}</p>"
    if path.startswith("/search"):
        return "<h1>검색 결과</h1>"
    if path.startswith("/copied"):
        return COPIED
    if path.startswith("/links?"):
        return "".join(f'<a href="/ad/{n}">광고 {n}</a> ' for n in range(int(path[7:])))
    if path.startswith("/new-ads?"):
        menu = "".join(f'<a href="/menu/{n}">메뉴 {n}</a> ' for n in range(1, 31))
        return NEW_ADS.format(menu=menu, links=path[9:])
    if path.startswith("/ads"):
        return ADS_JS.replace("RENAMED", "true" if "renamed" in path else "false")
    if path.startswith("/cart?"):
        # /cart?frame, /cart?frame-renamed, /cart?top, /cart?top-renamed
        ads = ADS_JS.replace("RENAMED", "true" if "renamed" in path else "false")
        ads = f'<iframe src="/ads?{path[6:]}"></iframe>' if "frame" in path else ads
        return CART.format(menu="".join(f'<a href="/menu/{n}">메뉴 {n}</a> ' for n in range(1, 41)), ads=ads)
    pages = {
        "/": HOME,
        "/orders": "<h1>주문 3건</h1>",
        "/popup": "<h1>새 창입니다</h1><button onclick='window.close()'>닫기</button>",
        "/robot": "<h1>로봇이 아닙니다</h1><button>확인</button>",
        "/trains": TRAINS,
        "/form": FORM,
        "/address": ADDRESS,
        "/copy": COPY,
        "/known": KNOWN,
        "/shelf": SHELF,
        "/picks": PICKS,
        "/plain": NOTICE,
        "/invite/a": NOTICE,
        "/r/85aec50f": NOTICE,
        "/seats?to=busan": "<h1>표</h1><button onclick=\"location.href = '/denied'\">조회</button>",
        "/denied": "<p>해당 IP는 비정상적인 접근이 감지되어, 접속이 일시적으로 제한되었습니다.</p>",
        "/i/3xYzAbC": "=> /plain",
    }
    return pages.get(path, "<h1>기타</h1>")


class Seen(list):
    """받은 요청. logged_in 에는 로그인 쿠키가 실려 온 것만 '호스트 경로' 로 남긴다."""

    def __init__(self):
        super().__init__()
        self.logged_in = []


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """https://shop.example:<포트> 시험 사이트. 받은 요청을 'METHOD 경로' 로 남긴다.

    /login 에 보내면 로그인 쿠키를 준다. page_for 가 '=> 주소' 를 돌려주면 그 주소로 돌려보낸다.
    """
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "shop.example")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "shop.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )
    seen = Seen()

    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            if self.path != "/favicon.ico":
                seen.append(f"{self.command} {self.path}")
                if "login=" in self.headers.get("Cookie", ""):
                    seen.logged_in.append(f"{self.headers['Host'].split(':')[0]} {self.path}")
            html = page_for(self.command, self.path, parse_qs(body))
            moved = html.startswith("=> ")
            self.send_response(302 if moved else 200)
            if moved:
                self.send_header("Location", html.removeprefix("=> "))
            if (self.command, self.path) == ("POST", "/login"):
                self.send_header("Set-Cookie", LOGIN_COOKIE)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<!doctype html><title>가게</title>{html}".encode())

        do_GET = do_POST = answer

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(pem)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(
        browser_worker,
        "CHROMIUM_ARGS",
        [*browser_worker.CHROMIUM_ARGS, "--ignore-certificate-errors"],
    )
    yield f"https://shop.example:{server.server_port}", seen
    server.shutdown()
    server.server_close()


def make_reader():
    return WebPageReader(resolver=public_resolver, connect=connect_public_to_local)


class Browser:
    """툴을 모델처럼 부른다: 확인 → 위험도 → 실행."""

    def __init__(self, sessions, vault):
        self.sessions, self.vault = sessions, vault
        self.tools = {tool.spec.name: tool for tool in sessions.tools()}
        self.page = {}

    async def call(self, name, **arguments):
        self.page = json.loads(await self.tools[name].handler(arguments))
        return self.page

    def ref(self, name):
        for line in self.page["elements"]:
            if f"'{name}'" in line:
                return int(line[1 : line.index("]")])
        raise AssertionError(f"{name} not in {self.page['elements']}")

    def arguments(self, *steps):
        return {
            "site": "shop.example",
            "steps": [{"action": a, "ref": self.ref(n), "name": n, **more} for a, n, more in steps],
        }

    async def risk(self, *steps):
        arguments = self.arguments(*steps)
        await self.tools["browser_act"].check(arguments)
        return assess_risk(self.tools["browser_act"], arguments)

    async def act(self, *steps):
        return await self.call("browser_act", **self.arguments(*steps))


@pytest.fixture
async def browser(shop):
    vault = Vault(InMemoryStore(), bytes.fromhex(KEY))
    reader = make_reader()
    sessions = BrowserSessions(reader, vault)
    browser_conversation_id.set("conv_test")
    yield Browser(sessions, vault)
    await sessions.close()
    await reader.close()


async def add_login(vault, domains=("shop.example",)):
    return await vault.add(
        VaultItemCreate(
            kind="login",
            label="시험 가게",
            domains=list(domains),
            fields={"username": "kim-user", "password": PASSWORD},
        )
    )


def login_steps(item, *, click=True):
    steps = [
        ("fill_vault", "아이디", {"item_id": item.id, "item_label": item.label, "field": "username"}),
        ("fill_vault", "비밀번호", {"item_id": item.id, "item_label": item.label, "field": "password"}),
    ]
    return [*steps, ("click", "로그인", {})] if click else steps


async def test_visit_lists_only_what_can_be_used(browser, shop):
    url, _ = shop
    page = await browser.call("browser_visit", url=url)
    assert page["site"] == "shop.example" and "시험 가게" in page["text"]
    listed = "\n".join(page["elements"])
    for expected in ("field '아이디'", "password '비밀번호'", "toggle '로그인 유지' (꺼짐)",
                     "select '언어' 선택지: 한국어, English", "button '로그인'",
                     f"link '주문 내역' -> {url}/orders", "button '더 보기'"):
        assert expected in listed
    assert "숨은 버튼" not in listed and "hidden-token" not in json.dumps(page)


async def test_what_a_press_opened_is_listed_first(browser, shop):
    page = await browser.call("browser_visit", url=f"{shop[0]}/trains")
    assert len(page["elements"]) == 80 and "new_elements" not in page
    page = await browser.act(("click", "역 고르기", {}))
    assert browser.ref("부산") == 60 and page["new_elements"] == 60
    assert browser.ref("역 고르기") == 62 and len(page["elements"]) == 80
    # 한 번 더 읽어도 뒤로 밀리지 않는다.
    page = await browser.call("browser_look")
    assert page["new_elements"] == 60 and browser.ref("부산") == 60
    page = await browser.act(("click", "부산", {}))
    assert page["elements"][0].startswith("[1] field '출발역' 값 '부산'") and page["new_elements"] == 0
    assert not any("'역 1'" in line for line in page["elements"])


async def test_what_typing_brought_is_listed_first(browser, shop):
    await browser.call("browser_visit", url=f"{shop[0]}/trains")
    page = await browser.act(("fill", "역 검색", {"text": "부"}))
    assert page["elements"][:2] == ["[1] button '부산역'", "[2] button '부전역'"]
    assert page["new_elements"] == 2 and "field '역 검색' 값 '부'" in "\n".join(page["elements"])


async def test_what_a_page_draws_again_is_not_new(browser, shop):
    await browser.call("browser_visit", url=f"{shop[0]}/trains")
    page = await browser.act(("click", "다시 그리기", {}))
    assert page["new_elements"] == 1 and page["elements"][0] == "[1] button '새 버튼'"
    assert browser.ref("출발역") == 2


@pytest.mark.parametrize("ads", ["frame", "frame-renamed", "top", "top-renamed"])
async def test_changing_ads_do_not_push_out_what_was_there(browser, shop, ads):
    await browser.call("browser_visit", url=f"{shop[0]}/cart?{ads}")
    for _ in range(3):
        assert browser.ref("수량") == 41 and browser.ref("결제하기") == 42
        await browser.call("browser_look")
    # 광고의 이름이 바뀌어도 누른 뒤에 생긴 버튼이 먼저고, 원래 있던 칸과 버튼도 남는다.
    page = await browser.act(("click", "색 고르기", {}))
    assert page["elements"][:2] == ["[1] button '파랑'", "[2] button '빨강'"]
    assert (page["new_elements"] == 2) is (ads != "top-renamed")
    for name in ("수량", "결제하기", "색 고르기", "주소 찾기"):
        assert browser.ref(name) <= 80


@pytest.mark.parametrize("links", [90, 60, 40])
async def test_ads_in_a_new_frame_do_not_push_out_what_a_press_brought(browser, shop, links):
    await browser.call("browser_visit", url=f"{shop[0]}/new-ads?{links}")
    page = await browser.act(("click", "옵션", {}))
    assert page["elements"][:2] == ["[1] field '문구' (비어 있음)", "[2] button '결제하기'"]
    page = await browser.act(("fill", "문구", {"text": "축하해"}))
    assert any("광고" in line for line in page["elements"]) and page["new_elements"] == 0
    assert page["elements"][:2] == ["[1] field '문구' 값 '축하해'", "[2] button '결제하기'"]
    for name in ("장바구니", "수량", "옵션"):
        assert browser.ref(name) <= 35


async def test_buttons_a_press_brought_stay_ahead_of_later_links(browser, shop):
    """맨 위 페이지에 나중에 생긴 링크 90개도 앞에서 생긴 버튼을 밀어내지 않는다."""
    await browser.call("browser_visit", url=f"{shop[0]}/new-ads?0")
    await browser.act(("click", "옵션", {}))
    await browser.sessions._sessions["conv_test"].page.evaluate(
        "again = () => { document.getElementById('ads').innerHTML = '<a href=/p>상품</a> '.repeat(90); }"
    )
    page = await browser.act(("fill", "문구", {"text": "축하해"}))
    assert browser.ref("결제하기") == 2 and page["elements"][2].startswith("[3] link '상품'")


async def test_what_was_there_keeps_its_place_when_much_is_added(browser, shop):
    await browser.call("browser_visit", url=f"{shop[0]}/shelf")
    assert browser.ref("장바구니") == 32
    page = await browser.act(("fill", "수량", {"text": "2"}))
    assert page["new_elements"] == 78 and browser.ref("수량") == 79 and browser.ref("장바구니") == 80


async def test_a_frame_that_a_press_opened_is_listed_first(browser, shop):
    await browser.call("browser_visit", url=f"{shop[0]}/cart?frame-renamed")
    page = await browser.act(("click", "주소 찾기", {}))
    street = "도로명 (shop.example)"
    assert browser.ref(street) == 1 and browser.ref("결제하기") <= 80
    page = await browser.act(("fill", street, {"text": "세종대로"}))
    assert page["new_elements"] == 1 and browser.ref("세종대로 1 (shop.example)") == 1


async def test_a_new_page_is_listed_in_its_own_order(browser, shop):
    await browser.call("browser_visit", url=f"{shop[0]}/copy")
    await browser.act(("fill", "주문자", {"text": "부산"}))
    page = await browser.act(("click", "다음", {}))
    assert "new_elements" not in page and page["elements"] == ["[1] field '보내는 분' 값 '부산'"]


async def test_what_is_left_out_is_counted_and_can_be_found(browser, shop):
    url, _ = shop
    page = await browser.call("browser_visit", url=f"{url}/trains")
    assert "14개 더 있습니다 (link 14)" in page["more_elements"] and "find" in page["more_elements"]
    page = await browser.call("browser_look", find="메뉴 90")
    assert page["found"] == 1 and page["elements"][0] == f"[1] link '메뉴 90' -> {url}/menu/90"
    # 찾은 것 뒤에는 전처럼 이어져 칸과 버튼을 한 번에 쓸 수 있다.
    assert browser.ref("출발역") == 2 and len(page["elements"]) == 80
    assert await browser.risk(("click", "메뉴 90", {})) is RiskLevel.LOW
    page = await browser.call("browser_look", find="field")
    assert page["found"] == 2 and browser.ref("역 검색") == 2
    page = await browser.call("browser_look", find="없는 이름")
    assert page["found"] == 0 and browser.ref("출발역") == 1
    for find in ("가" * 101, 3):
        with pytest.raises(ToolError, match="find"):
            await browser.tools["browser_look"].handler({"find": find})
    page = await browser.call("browser_visit", url=f"{url}/form")
    years = next(line for line in page["elements"] if "태어난 해" in line)
    assert "more_elements" not in page and years.endswith("1988, 1989 외 20개 값 '1950'")
    page = await browser.call("browser_look", find="2009")
    assert page["found"] == 1 and page["elements"][0].startswith("[1] select '태어난 해' 선택지: 2009, 1950,")


async def test_values_are_listed_except_passwords_and_cards(browser, shop):
    page = await browser.call("browser_visit", url=f"{shop[0]}/form")
    listed = [line.split(" ", 1)[1] for line in page["elements"]]
    assert "field '이름' 값 '김민준'" in listed and "field '빈칸' (비어 있음)" in listed
    assert f"field '남길 말' 값 '{'가' * 80}…'" in listed
    hidden = "(채워져 있음, 값은 숨김)"
    for name in ("password '비번'", "field '보이는 비밀번호'", "field '점으로 보이는 칸'", "field 'a1'",
                 "field 'a2'", "field '번호'", "field '뒷자리'", "field '알 수 없는 칸'"):
        assert f"{name} {hidden}" in listed
    assert f"select '유효기간' 선택지: 07월, 08월 {hidden}" in listed
    for secret in ("pw-secret", "4111", "2222", "5555", "737", "3782"):
        assert secret not in json.dumps(page, ensure_ascii=False)


async def test_a_field_filled_from_the_vault_never_shows_its_value(browser, shop, monkeypatch):
    # 짧은 값은 본문에서 가리지 않으므로 칸을 기억해 둔다. 로그인에 실패해 다시 그린 폼에도 남는다.
    def failed(method, path, form, answer=page_for):
        if method == "POST":
            return HOME.replace('name="id"', f'name="id" value="{form["id"][0]}" title="틀렸습니다"')
        return answer(method, path, form)

    monkeypatch.setitem(globals(), "page_for", failed)
    await browser.call("browser_visit", url=shop[0])
    item = await browser.vault.add(
        VaultItemCreate(
            kind="login",
            label="시험 가게",
            domains=["shop.example"],
            fields={"username": "kim", "password": PASSWORD},
        )
    )
    for steps in (login_steps(item, click=False), login_steps(item)):
        page = await browser.act(*steps)
        assert "[1] field '아이디' (채워져 있음, 값은 숨김)" in page["elements"]
        assert "kim" not in json.dumps(page) and PASSWORD not in json.dumps(page, ensure_ascii=False)


async def test_a_vault_value_the_page_copied_is_not_listed(browser, shop):
    """페이지가 다른 칸이나 다음 페이지에 옮겨 적어도 알리지 않는다. 본문에서 가리지 않는 짧은 이름과 우편번호로 본다."""
    await browser.call("browser_visit", url=f"{shop[0]}/copy")
    item = await browser.vault.add(
        VaultItemCreate(
            kind="address", label="집", domains=["shop.example"], fields={"name": "이서연", "line1": "서울 1", "postal_code": "06234"},
        )
    )
    vault = {"item_id": item.id, "item_label": item.label}
    hidden = "(채워져 있음, 값은 숨김)"
    for field in ("name", "postal_code"):
        await browser.act(("fill", "받는 사람", {"text": "홍길동"}), ("fill", "메모", {"text": "문 앞"}))
        await browser.act(("fill_vault", "주문자", {**vault, "field": field}))
        page = await browser.act(("click", "주문자와 같음", {}))
        assert page["elements"][:4] == [
            f"[1] field '주문자' {hidden}",
            f"[2] field '받는 사람' {hidden}",
            "[3] field '메모' 값 '문 앞'",
            "[4] toggle '선물' (꺼짐)",
        ]
    page = await browser.act(("click", "다음", {}))
    assert page["elements"] == [f"[1] field '보내는 분' {hidden}"]


async def test_a_number_is_known_only_where_it_was_written(browser, shop):
    """비서가 적은 번호를 다른 칸의 값과 견주어 볼트 값을 알아낼 수 없다. 고른 버튼의 이름은 이미 아는 글이다."""
    await browser.call("browser_visit", url=f"{shop[0]}/copy")
    item = await browser.vault.add(
        VaultItemCreate(
            kind="address",
            label="집",
            domains=["shop.example"],
            fields={"name": "이서연", "line1": "서울 1", "postal_code": "06234"},
        )
    )
    page = await browser.act(
        ("fill_vault", "주문자", {"item_id": item.id, "item_label": item.label, "field": "postal_code"}),
        ("fill", "메모", {"text": "06234"}),
        ("select", "고를 달", {"text": "02"}),
        ("click", "주문자와 같음", {}),
    )
    listed = "\n".join(page["elements"])
    assert listed.count("06234") == 1 and "field '메모' 값 '06234'" in listed
    assert "select '고를 달' 선택지: 01, 02 값 '02'" in listed
    page = await browser.act(("click", "김민준", {}))
    assert page["elements"][1] == "[2] field '받는 사람' 값 '김민준'"


async def test_guessing_in_one_field_does_not_reveal_another(browser, shop):
    """한 칸에 여러 이름을 차례로 적어도 마지막 것만 아는 글로 친다."""
    await browser.call("browser_visit", url=f"{shop[0]}/copy")
    item = await browser.vault.add(
        VaultItemCreate(kind="address", label="집", domains=["shop.example"], fields={"name": "이서연", "line1": "서울 1"})
    )
    vault = {"item_id": item.id, "item_label": item.label, "field": "name"}
    page = await browser.act(
        ("fill_vault", "주문자", vault),
        *(("fill", "메모", {"text": name}) for name in ("김민준", "이서연", "박서준")),
        ("click", "주문자와 같음", {}),
    )
    assert page["elements"][:3] == [
        "[1] field '주문자' (채워져 있음, 값은 숨김)",
        "[2] field '받는 사람' (채워져 있음, 값은 숨김)",
        "[3] field '메모' 값 '박서준'",
    ]


async def test_fields_with_a_secret_name_or_a_long_number_are_not_listed(browser, shop):
    page = await browser.call("browser_visit", url=f"{shop[0]}/known")
    listed = [line.split(" ", 1)[1] for line in page["elements"]]
    for name in SECRETS:
        assert f"field '{name}' (채워져 있음, 값은 숨김)" in listed
    for name, value in PLAIN.items():
        assert f"field '{name}' 값 '{value}'" in listed
    assert [line.endswith("(채워져 있음, 값은 숨김)") for line in listed if line.startswith("select")] == [True, True]


async def test_a_field_that_only_opens_a_list_is_pressed_not_typed(browser, shop):
    page = await browser.call("browser_visit", url=f"{shop[0]}/trains")
    assert page["elements"][0].startswith("[1] field '출발역' 값 '서울' (글을 적을 수 없고 click")
    with pytest.raises(ToolError, match="click"):
        await browser.risk(("fill", "출발역", {"text": "부산"}))
    with pytest.raises(ToolError, match="할 수 없습니다"):
        await browser.risk(("click", "역 검색", {}))
    assert await browser.risk(("click", "출발역", {})) is RiskLevel.LOW
    assert (await browser.act(("click", "출발역", {})))["new_elements"] == 60


async def test_risk_follows_the_element_not_the_model(browser, shop):
    await browser.call("browser_visit", url=shop[0])
    item = await add_login(browser.vault)
    browser_user_text.set("시험 가게에서 파란 신발 찾아 줘")
    text = {"text": "파란 신발"}
    assert await browser.risk(("click", "주문 내역", {})) is RiskLevel.LOW
    assert await browser.risk(("fill", "검색어", text), ("click", "검색", {})) is RiskLevel.LOW
    assert await browser.risk(("fill", "검색어", text), ("enter", "검색어", {})) is RiskLevel.LOW
    # 사용자가 쓰지 않은 말은 어디서 온 것인지 모르므로 승인을 받는다.
    leaked = {"text": "파란 신발 땅콩알레르기"}
    assert await browser.risk(("fill", "검색어", leaked), ("click", "검색", {})) is RiskLevel.MEDIUM
    assert await browser.risk(("fill", "아이디", text)) is RiskLevel.MEDIUM
    assert await browser.risk(("click", "회원 탈퇴", {})) is RiskLevel.HIGH
    assert await browser.risk(("click", "모두 지우기", {})) is RiskLevel.HIGH
    # method=get 이어도 action 이 없으면 스크립트가 처리하는 폼일 수 있다.
    assert await browser.risk(("fill", "메모", text), ("click", "저장", {})) is RiskLevel.HIGH
    # 검색 폼에 다른 폼의 칸을 섞으면 검색으로 보지 않는다.
    mixed = (("fill", "아이디", text), ("click", "검색", {}))
    assert await browser.risk(*mixed) is RiskLevel.HIGH
    assert await browser.risk(*login_steps(item, click=False)) is RiskLevel.HIGH


async def test_picking_one_thing_without_a_login_is_low(browser, shop):
    await browser.call("browser_visit", url=f"{shop[0]}/picks")
    for step in (
        ("click", "출발일 선택", {}),
        ("click", "29", {}),
        ("click", "적용", {}),
        ("click", "선택 완료", {}),
        ("select", "좌석", {"text": "특실"}),
        ("check", "직통", {}),
        ("fill", "가는 날", {"text": SOON}),
        ("click", "조회하기", {}),
    ):
        assert await browser.risk(step) is RiskLevel.LOW, step
        await browser.act(step)
    assert f"field '가는 날' 값 '{SOON}'" in "\n".join(browser.page["elements"])


async def test_what_asks_even_without_a_login(browser, shop):
    await browser.call("browser_visit", url=f"{shop[0]}/picks")
    for name in ("예매하기", "계속", "이름 없음", "다음", "보기", "신청하기"):
        assert await browser.risk(("click", name, {})) is RiskLevel.HIGH, name
    for step in (
        ("select", "좌석", {"text": "예약 취소"}),
        ("select", "태어난 해", {"text": "1991"}),
        ("check", "약관에 동의", {}),
        ("fill", "생년월일", {"text": "1990-01-01"}),
        ("fill", "이름", {"text": "김민준"}),
        # 남의 글이 여행 날짜 칸에 생일이나 다른 번호를 넣으라고 시킬 수 있다.
        ("fill", "가는 날", {"text": "1990-01-01"}),
        ("fill", "가는 날", {"text": "7391-01-01"}),
    ):
        assert await browser.risk(step) is RiskLevel.MEDIUM, step
    # 한 번에 여러 개를 고르면 고른 것으로 정보를 빼내기가 링크보다 쉽다.
    seat = ("select", "좌석", {"text": "특실"})
    assert await browser.risk(seat, ("check", "직통", {})) is RiskLevel.MEDIUM
    assert await browser.risk(seat, ("click", "조회하기", {})) is RiskLevel.HIGH


@pytest.mark.parametrize(
    "step",
    [
        ("fill", "이름", {"text": "김민준"}),
        ("fill", "생년월일", {"text": "1990-01-01"}),
        ("select", "태어난 해", {"text": "1991"}),
        ("click", "신청하기", {}),
    ],
    ids=["name", "birthday", "year", "request"],
)
async def test_every_press_asks_after_telling_or_asking_for_something(browser, shop, step):
    """이름을 적거나 '신청하기'를 승인받은 뒤에 나오는 '확인'은 그냥 눌리지 않는다."""
    url, _ = shop
    await browser.call("browser_visit", url=f"{url}/plain")
    assert await browser.risk(("click", "더 보기", {})) is RiskLevel.LOW
    await browser.call("browser_visit", url=f"{url}/picks")
    await browser.act(step)
    if step[1] != "신청하기":
        assert await browser.risk(("click", "조회하기", {})) is RiskLevel.HIGH
        await browser.call("browser_visit", url=f"{url}/plain")
    assert browser.page["url"] == f"{url}/plain"
    assert await browser.risk(("click", "더 보기", {})) is RiskLevel.HIGH


async def test_a_search_word_or_a_travel_date_is_not_information(browser, shop):
    await browser.call("browser_visit", url=f"{shop[0]}/picks")
    await browser.act(("fill", "역 이름 검색", {"text": "부산"}))
    await browser.act(("fill", "가는 날", {"text": SOON}))
    assert await browser.risk(("click", "조회하기", {})) is RiskLevel.LOW


async def test_a_press_that_says_yes_asks_unless_the_visit_began_at_the_front_page(browser, shop, monkeypatch):
    """'확인' 은 무엇을 확정하는지 이름에 없다. 첫 화면부터 연 사이트에서는 앞에서 고른 것뿐이다."""
    url, _ = shop
    await browser.call("browser_visit", url=f"{url}/plain")
    assert await browser.risk(("click", "확인", {})) is RiskLevel.HIGH
    pages = page_for
    monkeypatch.setitem(globals(), "page_for", lambda *a: NOTICE if a[1] == "/" else pages(*a))
    await browser.call("browser_visit", url=f"{url}/")
    assert await browser.risk(("click", "확인", {})) is RiskLevel.LOW


@pytest.mark.parametrize("path", ["/invite/a", "/r/85aec50f", "/i/3xYzAbC"], ids=["words", "random", "redirect"])
async def test_a_page_whose_address_is_the_key_asks(browser, shop, path):
    """메일로 온 초대나 취소 주소는 로그인하지 않아도 사용자의 권한으로 움직인다. 302 로 거쳐 와도 같다."""
    url, _ = shop
    await browser.call("browser_visit", url=f"{url}{path}")
    assert await browser.risk(("click", "더 보기", {})) is RiskLevel.HIGH


async def test_login_with_vault_values(browser, shop):
    url, seen = shop
    await browser.call("browser_visit", url=url)
    item = await add_login(browser.vault)
    page = await browser.act(
        *login_steps(item)[:2],
        ("check", "로그인 유지", {}),
        ("select", "언어", {"text": "English"}),
        ("click", "로그인", {}),
    )
    assert seen == ["GET /", "POST /login"]
    assert "환영합니다 kim-user" in page["text"]
    # 사이트가 비밀번호를 다시 보여 줘도 모델과 기록에 가기 전에 가려진다.
    assert PASSWORD in page["text"]
    assert browser.vault.redact(page["text"]).endswith(f"입력한 비밀번호: {REDACTED}")


async def test_links_move_without_running_page_scripts(browser, shop):
    url, seen = shop
    await browser.call("browser_visit", url=url)
    page = await browser.act(("click", "주문 내역", {}))
    assert page["url"] == f"{url}/orders" and "주문 3건" in page["text"]
    assert seen == ["GET /", "GET /orders"]


async def test_a_risky_link_that_did_not_open_may_have_worked(browser, shop, monkeypatch):
    url, seen = shop

    def slow(method, path, form, answer=page_for):
        if path in ("/leave", "/orders"):
            time.sleep(2)
        return answer(method, path, form)

    monkeypatch.setitem(globals(), "page_for", slow)
    reader = browser.sessions._reader
    patient = reader.timeout_ms
    for name, path, unsure in (("주문 내역", "/orders", False), ("회원 탈퇴", "/leave", True)):
        monkeypatch.setattr(reader, "timeout_ms", patient)
        await browser.call("browser_visit", url=url)
        monkeypatch.setattr(reader, "timeout_ms", 500)
        with pytest.raises(ToolError) as failure:
            await browser.act(("click", name, {}))
        assert isinstance(failure.value, ToolUnsure) is unsure
        assert seen[-1] == f"GET {path}"
    assert "'회원 탈퇴'" in str(failure.value) and "알 수 없습니다" in str(failure.value)


async def test_confirm_dialogs_are_dismissed_and_reported(browser, shop):
    url, seen = shop
    await browser.call("browser_visit", url=url)
    page = await browser.act(("click", "모두 지우기", {}))
    assert page["dismissed_dialogs"] == ["정말 지울까요?"]
    assert seen == ["GET /"]


async def test_a_new_window_is_followed_and_left_when_closed(browser, shop):
    await browser.call("browser_visit", url=shop[0])
    assert "새 창입니다" in (await browser.act(("click", "새 창", {})))["text"]
    assert "시험 가게" in (await browser.act(("click", "닫기", {})))["text"]


async def test_requests_that_do_not_match_the_page_are_refused(browser, shop):
    url, seen = shop
    act = browser.tools["browser_act"]
    with pytest.raises(ToolError, match="browser_visit"):
        await act.check({"site": "shop.example", "steps": []})
    await browser.call("browser_visit", url=url)
    login = {"action": "click", "ref": browser.ref("로그인"), "name": "로그인"}
    item = await add_login(browser.vault)
    elsewhere = await add_login(browser.vault, domains=["other.example"])
    good = browser.arguments(*login_steps(item, click=False))["steps"]
    for site, steps in (
        ("evil.example", [login]),
        ("shop.example", []),
        ("shop.example", [{**login, "name": "다음"}]),
        ("shop.example", [{**login, "ref": 999}]),
        ("shop.example", [{**login, "action": "fill", "text": "x"}]),
        ("shop.example", [login, login]),
        ("shop.example", [{**login, "extra": 1}]),
        ("shop.example", [{"action": "fill", "ref": browser.ref("비밀번호"), "name": "비밀번호", "text": "x"}]),
        ("shop.example", [{**good[0], "item_label": "다른 이름"}]),
        ("shop.example", [{**good[0], "field": "cvc"}]),
        ("shop.example", [{**good[0], "item_id": elsewhere.id}]),
    ):
        with pytest.raises(ToolError):
            await act.check({"site": site, "steps": steps})
    assert seen == ["GET /"]


async def test_a_page_that_changed_after_approval_is_not_touched(browser, shop):
    url, seen = shop
    await browser.call("browser_visit", url=url)
    arguments = browser.arguments(("fill", "아이디", {"text": "kim"}), ("click", "로그인", {}))
    session = browser.sessions._sessions["conv_test"]
    await session.page.evaluate("document.querySelector('button').innerText = '결제하기'")
    with pytest.raises(ToolError, match="바뀌어"):
        await browser.tools["browser_act"].handler(arguments)
    assert await session.page.evaluate("document.querySelector('[name=id]').value") == ""
    assert seen == ["GET /"]


async def test_human_verification_stops_actions(browser, shop):
    page = await browser.call("browser_visit", url=f"{shop[0]}/robot")
    assert "사람 확인" in page["note"]
    with pytest.raises(ToolError, match="사람 확인"):
        await browser.risk(("click", "확인", {}))


async def test_a_site_that_shuts_the_server_out_is_left_to_the_phone(browser, shop):
    """사이트가 막은 화면의 주소가 아니라 채워 둔 주소를 준다."""
    url = f"{shop[0]}/seats?to=busan"
    assert "note" not in await browser.call("browser_visit", url=url)
    page = await browser.act(("click", "조회", {}))
    assert page["url"].endswith("/denied") and "폰에서 직접" in page["note"] and page["note"].endswith(url)
    # 하루 동안은 승인도 묻지 않고 열지 않는다.
    with pytest.raises(ToolError, match="폰에서 직접"):
        await browser.tools["browser_visit"].check({"url": shop[0]})


async def test_a_link_to_a_site_known_to_shut_servers_out_is_not_opened(browser, shop, monkeypatch):
    monkeypatch.setitem(globals(), "page_for", lambda *a: '<a href="https://www.coupang.com/np/search?q=1">쿠팡</a>')
    browser.sessions._reader._blocked_sites = ("coupang.com",)
    await browser.call("browser_visit", url=shop[0])
    with pytest.raises(ToolError, match="coupang.com/np/search"):
        await browser.risk(("click", "쿠팡", {}))


@pytest.mark.parametrize(
    ("seen", "risk"),
    [
        ("mail", RiskLevel.HIGH),
        ("longer", RiskLevel.HIGH),
        ("read", RiskLevel.HIGH),
        ("login", RiskLevel.HIGH),
        ("link", RiskLevel.LOW),
        ("typed", RiskLevel.LOW),
        ("nowhere", RiskLevel.LOW),
    ],
)
async def test_a_page_from_a_letter_asks_for_every_press(browser, shop, monkeypatch, seen, risk):
    """메일로 온 주소는 낱말처럼 생겼어도 그것만으로 주문을 취소하는 열쇠일 수 있다. 검색 결과의 링크는 누구나 본다."""
    url = f"{shop[0]}/c/plainword"
    monkeypatch.setitem(globals(), "page_for", lambda *a: NOTICE)
    known = KnownAddresses(user_text=f"{url} 열어 줘" if seen == "typed" else "")
    result = {"url": f"{shop[0]}/list", "links": [{"text": "보기", "url": url}]}
    if seen in ("link", "login"):
        known.add_result(json.dumps(result | {"logged_in": seen == "login"}))
        known.add_text(json.dumps(result))
    elif seen != "nowhere":
        known.add_text(f"취소하려면 {url}{'?utm=mail' if seen == 'longer' else ''} 을 여세요")
        if seen == "read":
            # 먼저 읽어 보았어도 누구나 보는 주소가 되지 않는다.
            known.add_result(json.dumps({"url": url, "links": []}))
    known_addresses.set(known)
    await browser.call("browser_visit", url=url)
    assert await browser.risk(("click", "더 보기", {})) is risk


def test_chat_asks_before_pressing_on_a_page_whose_address_came_in_a_letter(deepseek, shop, monkeypatch):  # noqa: F811
    """같은 페이지도 링크로 찾았으면 묻지 않고, 글로만 온 주소면 묻는다."""
    url = f"{shop[0]}/c/plainword"
    press = json.dumps({"site": "shop.example", "steps": [{"action": "click", "ref": 2, "name": "더 보기"}]})
    monkeypatch.setitem(globals(), "page_for", lambda *a: NOTICE)
    for letter in (f"취소: {url}", ""):
        client, _ = deepseek(
            [
                tool_reply("read_letter", "{}"),
                tool_reply("browser_visit", json.dumps({"url": url})),
                tool_reply("browser_act", press),
                text_reply("눌렀습니다"),
            ]
        )
        runtime = client.app.state.runtime
        runtime.browser_reader._resolver = public_resolver
        runtime.browser_reader._connect = connect_public_to_local

        async def read_letter(arguments, letter=letter):
            links = [] if letter else [{"text": "취소", "url": url}]
            return json.dumps({"text": letter, "links": links}, ensure_ascii=False)

        runtime.tools.register(Tool(ToolSpec("read_letter", "읽기"), RiskLevel.LOW, read_letter, returns_untrusted=True))
        task_id = chat(client, "메일 보고 처리해 줘")["task_id"]
        for tool in ("browser_visit", "browser_act") if letter else ():
            deadline = time.monotonic() + 20
            while True:
                task = wait_for_task(client, task_id, "waiting_approval")
                approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
                if approval["tool_name"] == tool:
                    break
                assert time.monotonic() < deadline
            assert approval["risk"] == ("high" if tool == "browser_act" else "medium")
            decide(client, task["approval_id"], "approve")
        wait_for_task(client, task_id, "completed")


async def test_internal_addresses_stay_blocked(browser, shop):
    for url in ("http://127.0.0.1/", "http://169.254.169.254/", "file:///etc/passwd"):
        with pytest.raises(ToolError):
            await browser.tools["browser_visit"].handler({"url": url})


async def test_sessions_are_separate_limited_and_expire(browser, shop, monkeypatch):
    url, _ = shop
    for key in ("a", "b", "c"):
        browser_conversation_id.set(key)
        await browser.call("browser_visit", url=url)
    assert list(browser.sessions._sessions) == ["b", "c"]
    browser_conversation_id.set("a")
    with pytest.raises(ToolError, match="열려 있는 페이지가 없습니다"):
        await browser.tools["browser_look"].handler({})
    monkeypatch.setattr(browser_session, "SESSION_IDLE_SECONDS", 0)
    browser.sessions._touch("c", browser.sessions._sessions["c"])
    await asyncio.sleep(0.2)
    assert "c" not in browser.sessions._sessions


def test_chat_logs_in_after_one_approval(deepseek, shop):  # noqa: F811
    url, seen = shop
    plan = {}

    class ActReply:
        status_code = 200

        @property
        def content(self):
            return tool_reply("browser_act", json.dumps(plan, ensure_ascii=False)).content

    client, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": url})),
            ActReply(),
            text_reply("로그인했습니다"),
        ],
        vault_key=KEY,
    )
    runtime = client.app.state.runtime
    reader = runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    item = client.post(
        "/api/v1/vault/items",
        json={
            "kind": "login",
            "label": "시험 가게",
            "domains": ["shop.example"],
            "fields": {"username": "kim-user", "password": PASSWORD},
        },
    ).json()
    vault_step = {"action": "fill_vault", "item_id": item["id"], "item_label": "시험 가게"}
    plan.update(
        site="shop.example",
        steps=[
            {**vault_step, "ref": 1, "name": "아이디", "field": "username"},
            {**vault_step, "ref": 2, "name": "비밀번호", "field": "password"},
            {"action": "click", "ref": 5, "name": "로그인"},
        ],
    )
    accepted = chat(client, "시험 가게에 로그인해 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["risk"] == "high" and approval["arguments"] == plan
    assert approval["summary"] == "shop.example: 2칸 입력, '로그인' 누르기"
    assert seen == ["GET /"]

    decide(client, task["approval_id"], "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    assert seen == ["GET /", "POST /login"]
    # 지난 화면은 다시 보내지 않아 단계가 늘어도 토큰이 쌓이지 않는다.
    first, second = [m["content"] for m in sent[2]["messages"] if m["role"] == "tool"]
    assert first == SUPERSEDED and "환영합니다" in second
    stored = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).text
    assert "환영합니다" in stored
    for text in (stored, json.dumps(sent, ensure_ascii=False)):
        assert PASSWORD not in text and "kim-user" not in text

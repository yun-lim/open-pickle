"""웹 화면 사진(browser_photo): 실제 Chromium 과 로컬 시험 사이트로 찍은 그림의 화소를 본다. 외부 인터넷은 쓰지 않는다."""
from __future__ import annotations

import io
import json
import os
from urllib.parse import quote, unquote

import pytest
from PIL import Image

from app import schemas as s
from app.answer_check import NOT_MADE, NOT_RUN
from app.approvals import assess_risk
from app.media import photo_of
from app.schemas import RiskLevel, VaultItemCreate
from app.store import InMemoryStore
from app.tools import browser_photo
from app.tools.browser_photo import COVER, PagePhotos
from app.tools.files import made_files
from app.tools.registry import ToolError

from . import test_browser_session
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_browser_egress import connect_public_to_local, public_resolver
from .test_browser_handover import USER_ID, phone  # noqa: F401
from .test_browser_session import OWN_MAP, shop  # noqa: F401
from .test_runtime import wait_for_task

pytestmark = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)

STYLE = """<meta name="viewport" content="width=device-width"><style>
* { box-sizing: border-box } body { margin: 0; font: 16px sans-serif } header { position: fixed; top: 0; width: 100%;
height: 60px; background: rgb(0, 40, 80); color: #fff } footer { position: fixed; bottom: 0; width: 100%; height: 40px;
background: rgb(0, 120, 0) } main { padding: 80px 20px } p, input { display: block; margin: 0 0 10px; height: 30px }
</style>"""
FORM = STYLE + """<main><form action="/done" method="post"><input name="who" aria-label="받는 분"><input name="zip" aria-label="우편">
<input name="card" aria-label="번호"><input name="mm" aria-label="달"><input name="yy" aria-label="해">
<input name="memo" aria-label="남길 말"><button>주문</button></form></main>"""
# 볼트 값이 본문, 나뉜 요소, 칸, 단추, 프레임, shadow DOM 에 다시 나오는 주문 완료 화면
DONE = STYLE + """<header>시험 가게</header><main><h1>주문이 완료되었습니다</h1>
<p id="order">주문번호 <b id="number">A1B2-3344</b></p><p>도착 <b id="day">2029-08-29</b></p>
<p><b id="who">WHO님</b></p><p>우편번호 <b id="zip">ZIP</b> 서울</p>
<p id="card">VISA<br><i>4111</i> <i>1111</i> <i>1111</i> <i>1111</i><br><i id="until">08/29</i></p>
<input id="memo" aria-label="남길 말" value="문 앞에"><input id="pw" type="password" value="pw-secret">
<input id="off" aria-label="받는 분" value="WHO" disabled><input id="out" type="submit" value="WHO 로그아웃">
<iframe srcdoc="<p style='margin:20px'>받는 분 <b>WHO</b></p>" style="border:7px solid red;width:300px;height:90px"></iframe>
<iframe id="other" style="width:300px;height:90px"></iframe><div id="shadow"></div></main>
<script>document.getElementById('other').src = 'https://pay.example:' + location.port + '/pay?WHO';
document.getElementById('shadow').attachShadow({mode: 'open'}).innerHTML = '<p>받는 분 <b>WHO</b></p>';</script>"""
LONG = STYLE + """<header>머리띠</header><main style="height:2500px"><p id="top">맨 위</p><div style="height:600px;overflow:auto" id="box">
<div style="height:1500px">상자 속</div></div><p id="part" style="margin-top:900px">접수 번호 777</p>
<img id="late" loading="lazy" width="200" height="100" style="display:block;margin-top:500px"
src="data:image/svg+xml,&lt;svg xmlns='http://www.w3.org/2000/svg'>&lt;rect width='200' height='100' fill='rgb(255,140,0)'/>&lt;/svg>">
</main><footer>아래 막대</footer>"""
HERO = STYLE + "<section style='height:100vh;background:rgb(200,0,0)'></section><div style='height:1500px'>다음</div>"
MOVING = STYLE + """<main><input id="pw" type="password" value="pw-secret" style="position:absolute"><p>글</p></main><script>
let at = 0; const pw = document.getElementById('pw'); setInterval(() => { pw.style.top = (at++ % 500) + 'px'; }, 5);</script>"""
# 요소 하나가 4만 픽셀쯤 된다. 찾을 줄에만 빨간 상자가 있다.
NOTES = STYLE + "<pre>" + "안내\n" * 1000 + "찾을 줄 777 <i style='background:rgb(255,0,0)'>여기</i>\n" + "안내\n" * 1000 + "</pre>"
# 창의 크기가 바뀌면 새로 고치는 주문 완료 화면
RESIZED = STYLE + """<main style="height:1500px"><h1>주문이 완료되었습니다</h1><p>주문번호 777</p></main><script>
let felt = 0; const feel = () => { felt++; location.reload(); };
addEventListener('resize', feel); visualViewport.addEventListener('resize', feel);
new ResizeObserver(() => { document.body.dataset.sizes = 1 + +(document.body.dataset.sizes || 0); }).observe(document.documentElement);
</script>"""
# 바깥 페이지나 프레임을 확대하고, 줄이고, 돌리고, 뒤집은 결제 화면. 프레임 안의 자리는 바깥에서 잰 자리와 다르다.
PAY = STYLE + """<main style="BODY"><iframe id="pay" style="width:300px;height:100px;border:5px solid red;padding:3px;FRAME"
srcdoc="<body style='margin:0'><p style='margin:20px 30px'>받는 분 WHO</p></body>"></iframe><br>
<iframe id="map" style="width:300px;height:100px;FRAME" srcdoc="<p>지도</p>"></iframe></main>"""
# 볼트 값이 글 요소가 아닌 데와, 스크롤해야 나오는 데, 나눠 찍는 자리(900픽셀)에 다시 나오는 화면
AGAIN = STYLE + """<main style="position:relative;height:2400px"><h1>주문 WHO 님</h1><input id="hint" aria-label="받는 분"
placeholder="WHO" style="width:300px"><select id="list" size="3"><option>고르세요</option><option id="one">WHO</option></select>
<img id="broken" src="/none.png" alt="WHO 님의 사진" style="display:block;width:200px;height:40px;margin:20px 0"><p id="plain">주문번호 777</p>
<p id="seam" style="position:absolute;top:885px;width:200px;overflow:hidden"><b>WHO</b></p>
<p id="far" style="position:absolute;top:2000px"><b>WHO</b></p></main>"""
# 페이지가 아니라 그 안의 상자가 스크롤된다.
INNER = STYLE + """<div style="height:50px;background:rgb(0,40,80)"></div><div id="box" style="height:850px;overflow:auto">
<h2 style="position:sticky;top:0;margin:0;height:50px;background:rgb(0,120,0)">표 머리</h2><div style="height:1950px"></div>
<p id="end" style="margin:0;height:50px;background:rgb(200,0,0)">끝</p></div>"""
POPUP = STYLE + """<main style="height:2500px">글</main><div style="position:fixed;inset:0;background:rgb(90,90,90)">
<p id="told" style="margin:400px auto;width:300px;background:#fff">예약번호 777</p></div>"""
# 팝업을 띄우며 스크롤을 막은 페이지. html 의 높이가 0 이다.
LOCKED = STYLE + "<body style='position:fixed;width:100%'><main><p id='told'>예약번호 777</p></main></body>"
ROWS = "".join(f"<div style='height:40px;background:rgb(255,{255 - n * 4},0)'>{n}</div>" for n in range(60))
# 내리면 숨고 올리면 다시 나오는 머리띠
SHY = STYLE + f"""<header id="bar" style="transition:transform .2s">머리띠</header><div style="height:80px"></div>{ROWS}<script>
let last = 0; addEventListener('scroll', () => {{ bar.style.transform = scrollY > last ? 'translateY(-60px)' : ''; last = scrollY; }});
</script>"""
# 내리면 120픽셀에서 50픽셀로 줄어드는 머리띠. 그 아래의 줄이 모두 당겨 올라온다.
SHRINKING = STYLE + f"""<div id="bar" style="position:sticky;top:0;height:120px;background:rgb(0,40,80)"></div>{ROWS}<script>
addEventListener('scroll', () => {{ bar.style.height = scrollY > 10 ? '50px' : '120px'; }});</script>"""
# 스크롤하면 읽었다고 알리고 폼을 보내는 화면
SENDS = STYLE + """<main style="height:2500px"><form id="agree" action="/agree" method="post"></form></main><script>
addEventListener('scroll', () => { fetch('/more'); fetch('/read', {method: 'POST'}).catch(() => {}); navigator.sendBeacon('/seen', 'x');
if (scrollY > 900) agree.submit(); });</script>"""
# 결제 상태를 계속 묻는 긴 화면. 묻지 못하면 실패했다고 적는다. 스크롤하면 다른 사이트에 읽었다고 알린다.
PAYING = STYLE + """<main style="height:2500px"><p id="state">확인하는 중</p></main><script>
setInterval(() => fetch('/status?at=' + Date.now(), {method: 'POST'}).catch(() => { state.textContent = '결제에 실패했습니다'; }), 200);
addEventListener('scroll', () => fetch('https://pay.example:' + location.port + '/read', {method: 'POST', mode: 'no-cors'})
.catch(() => {}));</script>"""
LEAVES = STYLE + """<main style="height:2500px"></main><script>addEventListener('scroll', () => { location.href = '/next'; });</script>"""
# go() 를 부르면 숨길 칸이 1.5초 동안 움직인다.
SLOW = STYLE + """<main><input id="pw" type="password" value="pw-secret" style="position:absolute"></main><script>function go() {
const began = Date.now(), timer = setInterval(() => { const at = Math.min(Date.now() - began, 1500);
pw.style.top = 100 + at / 5 + 'px'; if (at === 1500) clearInterval(timer); }, 5); }</script>"""
CODE = STYLE + """<main><input id="code" aria-label="칸" oninput="echo.textContent = '입력: ' + value"
style="position:absolute;top:100px;left:20px;width:380px;height:40px"><p id="echo" style="position:absolute;top:200px"></p></main>"""


def page_for(method, path, form):
    path, _, query = path.partition("?")
    if path == "/resized":
        return RESIZED if method == "POST" else "<form method='post'><button>주문</button></form>"
    if path == "/done":
        return DONE.replace("WHO", form["who"][0]).replace("ZIP", form["zip"][0])
    if path == "/pay":
        return f"<p style='margin:20px'>보내는 분 <b>{unquote(query)}</b></p>"
    if path == "/zoom":
        body, frame = json.loads(unquote(query))
        return PAY.replace("BODY", body).replace("FRAME", frame).replace("WHO", "이서연")
    pages = {
        "/": FORM, "/long": LONG, "/hero": HERO, "/moving": MOVING, "/code": CODE, "/notes": NOTES, "/inner": INNER,
        "/again": AGAIN.replace("WHO", "이서연"), "/popup": POPUP, "/locked": LOCKED, "/shy": SHY, "/shrinking": SHRINKING,
        "/sends": SENDS, "/leaves": LEAVES, "/paying": PAYING, "/slow": SLOW,
    }  # fmt: skip
    return pages.get(path, "<h1>기타</h1>")


@pytest.fixture(autouse=True)
def pages(monkeypatch):
    monkeypatch.setattr(test_browser_session, "page_for", page_for)


class Camera:
    def __init__(self, phone, store):  # noqa: F811
        self.phone, self.store = phone, store
        self.tool = PagePhotos(phone.sessions, phone.vault, store).tool()
        self.made = []
        made_files.set(self.made)

    async def take(self, **arguments):
        self.told = await self.tool.handler({"title": "주문 확인", **arguments})
        self.file = await self.store.get_file(self.made[-1].id)
        self.image = Image.open(io.BytesIO(self.file.data))
        return self.image

    async def patch(self, selector, frame=None):
        """맨 위까지 올린 화면에서 그 요소의 자리를 잘라 낸 그림"""
        element = await (frame or self.phone.window).query_selector(selector)
        box = await element.bounding_box()
        scale = self.image.width / 1280
        left, top = box["x"] + 1, box["y"] + 1
        right, bottom = box["x"] + box["width"] - 1, box["y"] + box["height"] - 1
        return self.image.crop([round(at * scale) for at in (left, top, right, bottom)])

    async def is_hidden(self, selector, frame=None):
        colors = (await self.patch(selector, frame)).getextrema()
        return all(abs(at - want) <= 12 for (low, high), want in zip(colors, COVER, strict=True) for at in (low, high))


@pytest.fixture
def camera(phone):  # noqa: F811
    return Camera(phone, InMemoryStore())


async def order(phone, url):  # noqa: F811
    await phone.call("browser_visit", url=url)
    fields = {
        "address": {"name": "이서연", "line1": "서울 1", "postal_code": "06234"},
        "card": {"number": "4111111111111111", "exp_month": "08", "exp_year": "2029"},
    }
    steps = []
    for kind, values in fields.items():
        item = await phone.vault.add(
            VaultItemCreate(kind=kind, label=kind, domains=["shop.example"], fields=values)
        )
        for name in {"address": ("name", "postal_code"), "card": ("number", "exp_month", "exp_year")}[kind]:
            label = {"name": "받는 분", "postal_code": "우편", "number": "번호", "exp_month": "달", "exp_year": "해"}[name]
            steps.append(("fill_vault", label, {"item_id": item.id, "item_label": kind, "field": name}))
    return await phone.act(*steps, ("fill", "남길 말", {"text": "문 앞에"}), ("click", "주문", {}))


async def test_vault_values_are_covered_and_the_rest_is_shown(camera, shop):  # noqa: F811
    page = await order(camera.phone, shop[0])
    assert "주문이 완료되었습니다" in page["text"]
    assert assess_risk(camera.tool, {}) is RiskLevel.LOW
    await camera.take()
    for selector in ("#who", "#zip", "#card i", "#until", "#pw", "#off", "#out", "#shadow b"):
        assert await camera.is_hidden(selector), selector
    # 같은 사이트의 프레임과 다른 사이트의 프레임
    for frame in camera.phone.window.frames[1:]:
        assert await camera.is_hidden("b", frame) and not await camera.is_hidden("p", frame), frame.url
    assert len(camera.phone.window.frames) == 3
    # 비서가 적은 글, 사이트가 적은 번호, 볼트의 유효기간과 닮은 날짜는 그대로 보인다.
    for selector in ("h1", "#number", "#day", "#memo"):
        assert not await camera.is_hidden(selector), selector
    assert "가렸습니다" in camera.told and "이서연" not in camera.told
    assert (camera.file.name, camera.file.mime, camera.file.kind) == ("주문 확인.jpg", "image/jpeg", "image")
    assert (camera.file.width, camera.file.height) == camera.image.size
    assert camera.file.images == [] and camera.made == [camera.file.info]


async def test_a_frame_that_cannot_be_read_is_covered_whole(camera, shop, monkeypatch):  # noqa: F811
    await order(camera.phone, shop[0])
    see = PagePhotos._see

    async def fails_inside(self, frame):
        if frame.parent_frame is not None:
            raise TimeoutError
        return await see(self, frame)

    monkeypatch.setattr(PagePhotos, "_see", fails_inside)
    await camera.take()
    assert await camera.is_hidden("iframe")


async def test_a_photo_does_not_send_the_order_again(camera, shop):  # noqa: F811
    phone = camera.phone  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/resized")
    await phone.act(("click", "주문", {}))
    image = await camera.take()
    await camera.take(around="주문번호")
    await phone.window.wait_for_timeout(500)
    assert shop[1].count("POST /resized") == 1
    assert await phone.window.evaluate("[felt, document.body.dataset.sizes]") == [0, "1"]
    assert image.height / image.width == pytest.approx(1500 / 1280, abs=0.01)
    assert "일부만" not in camera.told


@pytest.mark.parametrize(
    "body, frame",
    [
        ("zoom:0.8", ""),
        ("zoom:1.25", ""),
        ("", "zoom:1.5"),
        ("", "transform:scale(0.8)"),
        ("transform:rotate(180deg)", ""),
        ("", "rotate:180deg"),
        ("", "transform:scaleX(-1)"),
    ],
)
async def test_a_frame_whose_place_is_unsure_is_covered_whole(camera, shop, body, frame):  # noqa: F811
    await order(camera.phone, shop[0])
    await camera.phone.call("browser_visit", url=f"{shop[0]}/zoom?{quote(json.dumps([body, frame]))}")
    await camera.take()
    assert await camera.is_hidden("#pay")
    # 숨길 것이 없는 프레임은 그대로 둔다.
    assert (await camera.patch("#map")).getextrema()[0][1] > 240


async def test_a_frame_with_a_border_and_padding_is_covered_only_where_needed(camera, shop):  # noqa: F811
    await order(camera.phone, shop[0])
    await camera.phone.call("browser_visit", url=f"{shop[0]}/zoom?{quote(json.dumps(['', '']))}")
    await camera.take()
    words = (await camera.patch("#pay")).convert("L")
    # 38, 28 부터 글이 있고, 이름은 '받는 분 ' 다음에 있다.
    assert words.crop((76, 56, 150, 90)).getextrema()[0] < 60
    assert not await camera.is_hidden("#pay") and abs(words.getpixel((225, 74)) - COVER[0]) < 5


async def test_what_is_not_text_or_not_in_the_window_is_covered(camera, shop):  # noqa: F811
    await order(camera.phone, shop[0])
    await camera.phone.call("browser_visit", url=f"{shop[0]}/again")
    image = await camera.take()
    assert image.height / image.width == pytest.approx(2400 / 1280, abs=0.01)
    for selector in ("#hint", "#one", "#broken", "#far b"):
        assert await camera.is_hidden(selector), selector
    assert not await camera.is_hidden("#plain")
    # 나눠 찍는 자리에 걸친 이름. 어느 쪽에도 검은 글자가 남지 않는다.
    assert (await camera.patch("#seam")).convert("L").getextrema()[0] > 100
    for guess in ("이서연", "이서", "주문 이서연 님", "이 서연"):
        with pytest.raises(ToolError, match="화면에서 그 글을 찾지 못했습니다"):
            await camera.take(around=guess)
    await camera.take(around="주문번호 777")


async def test_what_the_user_wrote_is_covered(camera, shop):  # noqa: F811
    phone = camera.phone  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/code")
    running, handover = await phone.ask()
    with pytest.raises(ToolError, match="사용자가 지금"):
        await camera.take()
    await phone.tap(handover, 100)
    await phone.send(handover, type="text", text=USER_ID)
    await phone.handovers.finish(handover.id, "done")
    phone.page = json.loads(await running)
    await camera.take()
    assert await camera.is_hidden("#code")
    with pytest.raises(ToolError, match="직접 적은 값"):
        await camera.take(title=f"{USER_ID} 화면")
    words = await camera.patch("#echo")
    # '입력:' 은 보이고 그 뒤의 글은 가린다.
    assert words.crop((0, 0, words.width // 5, words.height)).getextrema()[0][0] < 60
    assert words.crop((words.width * 3 // 4, 4, words.width - 4, words.height - 4)).getextrema()[0][0] > 110


async def test_a_long_page_is_drawn_once_and_put_back(camera, shop):  # noqa: F811
    phone = camera.phone  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/long")
    await phone.window.evaluate("scrollTo(0, 700); document.getElementById('box').scrollTop = 300")
    state = """() => [innerWidth, innerHeight, devicePixelRatio, scrollY, document.getElementById('box').scrollTop,
        document.documentElement.outerHTML]"""
    before = await phone.window.evaluate(state)
    image = await camera.take()
    assert await phone.window.evaluate(state) == before
    assert "일부만" not in camera.told and image.height / image.width == pytest.approx(2500 / 1280, abs=0.01)

    def color(y, x=0.9):
        return image.getpixel((round(image.width * x), round(image.height * y / 2500)))

    # 머리띠는 맨 위, 막대는 맨 아래에 한 번씩만 있고, 늦게 받는 그림도 그려져 있다.
    assert color(30)[2] > 60 and color(2480)[1] > 100
    assert all(min(color(y)) > 240 for y in range(100, 2400, 50))
    assert any(color(y, 0.1)[2] < 40 < color(y, 0.1)[0] for y in range(1500, 2400, 50))


async def test_a_part_is_cut_out_without_the_header(camera, shop):  # noqa: F811
    phone = camera.phone  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/long")
    image = await camera.take(around="접수번호")
    assert image.height / image.width < 0.2 and await phone.window.evaluate("scrollY") == 0
    assert min(image.getpixel((image.width - 20, 5))) > 240
    assert image.convert("L").getextrema()[0] < 60
    with pytest.raises(ToolError, match="찾지 못했습니다"):
        await camera.take(around="없는 글")
    for wrong in ({"around": "가" * 101}, {"around": 3}, {"title": ""}, {"title": "가" * 61}):
        with pytest.raises(ToolError, match=next(iter(wrong))):
            await camera.take(**wrong)
    assert len(camera.made) == 1


async def test_a_page_that_replaced_map_is_photographed(camera, shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(test_browser_session, "page_for", lambda *request: OWN_MAP + page_for(*request))
    await camera.phone.call("browser_visit", url=f"{shop[0]}/long")
    whole = await camera.take()
    assert whole.height / whole.width == pytest.approx(2500 / 1280, abs=0.01)
    part = await camera.take(around="접수번호")
    assert part.height / part.width < 0.2


async def test_a_line_inside_one_long_element_is_found(camera, shop):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}/notes")
    image = await camera.take(around="줄 777")
    assert image.height / image.width == pytest.approx(900 / 1280, abs=0.02) and "일부만" in camera.told
    small = image.crop((0, 0, image.width // 4, image.height))
    red = [n // small.width for n, (r, g, _) in enumerate(small.getdata()) if r > 200 and g < 60]
    assert red and abs(sum(red) / len(red) / image.height - 0.5) < 0.1


async def test_a_page_that_grows_with_the_window_is_not_stretched(camera, shop):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}/hero")
    image = await camera.take()
    assert image.height / image.width == pytest.approx(2400 / 1280, abs=0.01) and "일부만" not in camera.told
    colors = [image.getpixel((image.width // 2, y)) for y in range(image.height)]
    red = [n for n, (r, g, _) in enumerate(colors) if r > 150 > g]
    assert red == list(range(len(red))) and len(red) / image.height == pytest.approx(900 / 2400, abs=0.01)


async def test_a_box_that_scrolls_inside_the_page_is_drawn_to_its_end(camera, shop):  # noqa: F811
    phone = camera.phone  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/inner")
    await phone.window.evaluate("document.getElementById('box').scrollTop = 500")
    image = await camera.take()
    assert await phone.window.evaluate("document.getElementById('box').scrollTop") == 500
    assert image.height / image.width == pytest.approx(2100 / 1280, abs=0.01) and "일부만" not in camera.told
    colors = [image.getpixel((image.width // 2, round(image.height * y / 2100))) for y in range(5, 2100, 10)]
    # 페이지의 띠와 표 머리는 맨 위에 한 번만, 끝은 맨 아래에 나온다.
    assert [n for n, (r, _, b) in enumerate(colors) if b > 60 > r] == list(range(5))
    assert [n for n, (r, g, _) in enumerate(colors) if g > 100 > r] == list(range(5, 10))
    assert [n for n, (r, g, _) in enumerate(colors) if r > 150 > g] == list(range(205, 210))


@pytest.mark.parametrize("path, cut", [("/popup", True), ("/locked", False)])
async def test_a_popup_is_drawn_once(camera, shop, path, cut):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}{path}")
    image = await camera.take()
    assert image.size == (2560, 1800) and ("일부만" in camera.told) is cut
    part = await camera.take(around="예약번호")
    assert part.convert("L").getextrema()[0] < 60 and "일부만" not in camera.told


async def test_a_header_that_hides_while_scrolling_down_does_not_stop_the_photo(camera, shop):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}/shy")
    image = await camera.take()
    assert "일부만" not in camera.told and image.height / image.width == pytest.approx(2480 / 1280, abs=0.01)
    greens = [image.getpixel((image.width * 9 // 10, round(image.height * (100 + n * 40) / 2480)))[1] for n in range(60)]
    assert all(abs(green - (255 - n * 4)) <= 2 for n, green in enumerate(greens)), greens


async def test_a_page_whose_length_changes_is_told_as_a_part(camera, shop):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}/shrinking")
    await camera.take()
    assert "길이가 바뀌어 일부만 찍었습니다" in camera.told


async def test_a_page_sends_nothing_while_it_is_photographed(camera, shop):  # noqa: F811
    phone = camera.phone  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/sends")
    image = await camera.take()
    await phone.window.wait_for_timeout(500)
    assert image.height / image.width == pytest.approx(2500 / 1280, abs=0.01)
    assert "GET /more" in shop[1] and not [line for line in shop[1] if line.startswith("POST")]
    assert phone.window.url.endswith("/sends") and "요청을 막았습니다" in camera.told
    # 다 찍은 뒤에는 보낸다.
    await phone.window.evaluate("scrollTo(0, 300)")
    await phone.window.wait_for_timeout(500)
    assert {"POST /read", "POST /seen"} <= set(shop[1])


async def test_a_page_goes_on_asking_whether_it_was_paid(camera, shop):  # noqa: F811
    phone = camera.phone  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/paying")
    for arguments in ({}, {"around": "확인하는 중"}, {}):
        asked = len(shop[1])
        await camera.take(**arguments)
        assert any(line.startswith("POST /status") for line in shop[1][asked:])
        assert await phone.window.inner_text("#state") == "확인하는 중"
        # 다시 찍어도 처음 보는 것이다. 다른 사이트로 가는 것을 끊어도 알린다.
        assert "POST /read" not in shop[1]
    assert "요청을 막았습니다" in camera.told


async def test_a_page_that_is_not_scrolled_sends_what_it_wants(camera, shop):  # noqa: F811
    phone = camera.phone  # noqa: F811
    await phone.call("browser_visit", url=f"{shop[0]}/code")
    await phone.window.evaluate("() => { setTimeout(() => fetch('/confirm', {method: 'POST'}), 200); }")
    await camera.take()
    assert "POST /confirm" in shop[1] and "막았습니다" not in camera.told


async def test_a_page_that_leaves_while_it_is_photographed_is_told(camera, shop):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}/leaves")
    with pytest.raises(ToolError, match="다른 주소로 옮겨 가"):
        await camera.take()
    assert camera.made == []


async def test_a_secret_that_stops_moving_is_photographed(camera, shop):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}/slow")
    await camera.phone.window.evaluate("go()")
    await camera.take()
    assert await camera.is_hidden("#pw")


async def test_a_photo_is_not_taken_while_a_secret_moves(camera, shop):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}/moving")
    with pytest.raises(ToolError, match="움직여"):
        await camera.take()
    assert camera.made == [] and await camera.phone.window.evaluate("innerHeight") == 900


async def test_an_answer_takes_only_so_many_photos(camera, shop, monkeypatch):  # noqa: F811
    with pytest.raises(ToolError, match="browser_visit"):
        await camera.take()
    await camera.phone.call("browser_visit", url=f"{shop[0]}/code")
    monkeypatch.setattr(browser_photo, "PHOTO_SECONDS", 0.001)
    with pytest.raises(ToolError, match="찍지 못했습니다"):
        await camera.take()
    monkeypatch.undo()
    for _ in range(s.MAX_MESSAGE_FILES):
        await camera.take()
    with pytest.raises(ToolError, match="개까지만"):
        await camera.take()


@pytest.mark.parametrize(
    "asked, answer, mark",
    [
        ("예약해 줘", "예약을 완료했습니다.", NOT_RUN),
        ("알려 줘", "내일 9시에 알림을 걸었습니다.", NOT_RUN),
        ("엑셀 파일로 만들어 줘", "엑셀 파일을 만들었어요.", NOT_MADE),
        ("화면을 캡처하고 표를 엑셀로 정리해 줘", "화면을 캡처하고 엑셀 파일을 만들었습니다.", NOT_MADE),
        ("시간표를 엑셀로 만들고 화면도 찍어 줘", "엑셀 파일을 만들었습니다. 화면도 찍었습니다.", NOT_MADE),
        ("화면에 있는 접수 번호를 엑셀로 만들어 줘", "엑셀 파일을 만들었어요.", NOT_MADE),
        ("화면을 캡처하고 표를 엑셀로 정리해 줘", "화면을 캡처하고 파일도 만들었습니다.", NOT_MADE),
        ("화면 캡처하고 내용은 텍스트 파일로 만들어 줘", "텍스트 파일을 만들었습니다.", NOT_MADE),
        ("화면을 캡처해서 파일로 보내 줘", "화면의 글을 텍스트 파일로 만들었습니다.", NOT_MADE),
        ("주문 내역을 파일로 만들어 줘", "파일을 만들었어요.", NOT_MADE),
        ("화면을 캡처해서 파일로 보내 줘", "화면을 캡처해 PDF 파일로 만들었습니다.", NOT_MADE),
        ("화면을 캡처해서 파일로 보내 줘", "화면을 캡처해 파일로 붙였습니다.", ""),
        ("화면을 캡처해서 파일로 보내 줘", "네, 파일로 만들었어요.", ""),
        ("지금 화면 캡처해서 파일로 보내 줘", "캡처해서 파일로 보내드렸어요.", ""),
        ("지금 화면 캡처해서 파일로 보내 줘", "파일로 저장했습니다.", ""),
        ("이 보고서 제출 화면을 캡처해 파일로 줘", "파일로 붙였습니다.", ""),
        ("화면 캡처해서 김대리에게 메일로 보내 줘", "네, 보냈습니다.", NOT_RUN),
        ("화면 캡처해서 김대리에게 메일로 보내 줘", "캡처해서 보내드렸습니다.", NOT_RUN),
        ("화면 캡처해서 김대리 메일로 파일 보내 줘", "파일로 보냈습니다.", NOT_RUN),
        ("화면 캡처해서 kim@example.com 으로 파일 보내 줘", "네, 보냈습니다.", NOT_RUN),
        ("화면 캡처해서 파일로 보내 주고 이 주소는 기억에 저장해 줘", "네, 저장했습니다.", NOT_RUN),
        ("화면 캡처해서 파일로 주고 할 일에도 저장해 줘", "네, 저장했습니다.", NOT_RUN),
        ("화면을 캡처하고 표를 엑셀로 정리해 줘", "화면 사진 파일을 붙였습니다. 엑셀은 만들지 못했습니다.", ""),
        ("화면을 보내 줘", "화면 사진을 보내 드렸습니다.", ""),
    ],
)
def test_a_photo_is_no_ground_for_other_claims(deepseek, shop, asked, answer, mark):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/hero"})),
            tool_reply("browser_photo", '{"title": "화면"}'),
            *[text_reply(answer)] * 6,
        ]
    )
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    accepted = chat(client, f"{shop[0]}/hero {asked}")
    wait_for_task(client, accepted["task_id"], "completed")
    where = {"conversation_id": accepted["conversation_id"]}
    messages = client.get("/api/v1/chat/messages", params=where).json()["items"]
    told = next(m for m in messages if m["role"] == "assistant")
    assert len(told["attachments"]) == 1
    if mark:
        assert mark in told["text"] and "붙은 파일" not in told["text"] and len(sent) > 3
        # 버린 뒤에는 이미 찍은 사진을 두고도 툴을 부르게 한다.
        assert sent[4]["tool_choice"] == "required"
    else:
        assert told["text"] == answer and len(sent) == 3


def test_only_the_user_gets_the_photo(deepseek, shop):  # noqa: F811
    plan = {}

    class ReadReply:
        status_code = 200

        @property
        def content(self):
            return tool_reply(plan["name"], json.dumps(plan["arguments"])).content

    client, sent = deepseek(
        [
            tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/long"})),
            tool_reply("browser_photo", '{"title": "긴 화면"}'),
            text_reply("화면을 붙였습니다"),
            ReadReply(),
            text_reply("사진은 볼 수 없습니다"),
        ]
    )
    reader = client.app.state.runtime.browser_reader
    reader._resolver, reader._connect = public_resolver, connect_public_to_local
    accepted = chat(client, f"{shop[0]}/long 화면을 사진으로 보여 줘")
    wait_for_task(client, accepted["task_id"], "completed")
    where = {"conversation_id": accepted["conversation_id"]}
    messages = client.get("/api/v1/chat/messages", params=where).json()["items"]
    answer = next(m for m in messages if m["role"] == "assistant")
    photo = answer["attachments"][0]
    assert answer["text"] == "화면을 붙였습니다" and photo["kind"] == "image"
    data = client.get(f"/api/v1/files/{photo['id']}").content
    assert Image.open(io.BytesIO(data)).size == (photo["width"], photo["height"])

    plan.update(name="read_file", arguments={"file_id": photo["id"]})
    accepted = chat(client, "방금 사진에 뭐라고 적혀 있어?", accepted["conversation_id"])
    wait_for_task(client, accepted["task_id"], "completed")
    result = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][-1]
    assert "사용자에게만 보이는 사진" in result
    assert "image_url" not in json.dumps(sent) and "base64" not in json.dumps(sent)
    # 이 사진을 그림 모델에 보내거나 글자를 얹지도 못한다.
    tools = client.app.state.runtime.tools

    async def write():
        made_files.set([])
        await tools.get("write_on_image").handler({"file_id": photo["id"], "text": "안녕"})

    with pytest.raises(ToolError, match="사용자에게만 보이는 사진이라 글자를"):
        client.portal.call(write)
    with pytest.raises(ToolError, match="사용자에게만 보이는 사진이라 고칠"):
        client.portal.call(photo_of, client.app.state.runtime.store, photo["id"])

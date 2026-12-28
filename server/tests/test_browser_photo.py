"""웹 화면 사진(browser_photo): 실제 Chromium 과 로컬 시험 사이트로 찍은 그림의 화소를 본다. 외부 인터넷은 쓰지 않는다."""
from __future__ import annotations

import io
import json
import os
from urllib.parse import unquote

import pytest
from PIL import Image

from app import schemas as s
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
from .test_browser_session import shop  # noqa: F401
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
CODE = STYLE + """<main><input id="code" aria-label="칸" oninput="echo.textContent = '입력: ' + value"
style="position:absolute;top:100px;left:20px;width:380px;height:40px"><p id="echo" style="position:absolute;top:200px"></p></main>"""


def page_for(method, path, form):
    if method == "POST":
        return DONE.replace("WHO", form["who"][0]).replace("ZIP", form["zip"][0])
    if path.startswith("/pay?"):
        return f"<p style='margin:20px'>보내는 분 <b>{unquote(path[5:])}</b></p>"
    pages = {"/": FORM, "/long": LONG, "/hero": HERO, "/moving": MOVING, "/code": CODE, "/notes": NOTES}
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


async def test_a_line_inside_one_long_element_is_found(camera, shop):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}/notes")
    image = await camera.take(around="줄 777")
    assert image.height / image.width == pytest.approx(1232 / 1280, abs=0.02) and "일부만" in camera.told
    small = image.crop((0, 0, image.width // 4, image.height))
    red = [n // small.width for n, (r, g, _) in enumerate(small.getdata()) if r > 200 and g < 60]
    assert red and abs(sum(red) / len(red) / image.height - 0.5) < 0.1


async def test_a_page_that_grows_with_the_window_is_not_stretched(camera, shop):  # noqa: F811
    await camera.phone.call("browser_visit", url=f"{shop[0]}/hero")
    image = await camera.take()
    assert image.size == (2560, 1800) and "일부만" in camera.told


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

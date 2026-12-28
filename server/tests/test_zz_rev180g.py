"""#180 새 head 재검토 둘째. 커밋하지 않는다."""
import asyncio, base64, email, json, time
from email import policy
from dataclasses import replace
import pytest
from PIL import Image
from app.tools.browser_photo import _join
from app.tools.files import made_files
from app.tools.registry import ToolError
from . import test_browser_session
from .test_browser_photo import STYLE
from .test_browser_handover import phone  # noqa: F401
from .test_browser_session import shop  # noqa: F401
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_google_mail import ACCOUNT, KIM, connected, google, part  # noqa: F401
from .test_runtime import wait_for_task
from .test_zz_rev180 import PAGES, page_for, buy, save
from .test_zz_rev180b import answer_of, start
from .test_zz_rev180f import camera, pages  # noqa: F401

@pytest.mark.parametrize("photo", [True, False])
@pytest.mark.parametrize("said, claim", [
    (" 화면을 캡처하고 표를 엑셀로 정리해 줘", "화면을 캡처하고 엑셀 파일을 만들었습니다."),
    (" 의 시간표를 엑셀로 만들고 화면도 찍어 줘", "엑셀 파일을 만들었습니다. 화면도 찍었습니다."),
    (" 화면에 있는 접수 번호를 엑셀로 만들어 줘", "엑셀 파일을 만들었어요."),
    (" 화면을 PDF 로 저장해 줘", "PDF 파일로 저장했습니다."),
    (" 의 접수 번호를 엑셀로 만들어 줘", "엑셀 파일을 만들었어요."),
])
def test_two_things_asked(deepseek, shop, pages, photo, said, claim):  # noqa: F811
    PAGES["/table"] = STYLE + "<main><h1>별빛 식당</h1><p>접수 번호 777</p></main>"
    replies = [tool_reply("browser_visit", json.dumps({"url": f"{shop[0]}/table"}))]
    if photo:
        replies.append(tool_reply("browser_photo", '{"title": "별빛 식당"}'))
    client, sent = deepseek([*replies, *[text_reply(claim) for _ in range(9)]])
    start(client)
    accepted = chat(client, f"{shop[0]}/table{said}")
    wait_for_task(client, accepted["task_id"], "completed")
    answer = answer_of(client, accepted)
    marked = "없음)" in answer["text"]
    print("TWO", "사진" if photo else "없음", "|", said.strip(), "|", claim, "=>", "표시함" if marked else "표시 없이 나감", "CALLS", len(sent), "FILES", [f["name"] for f in answer["attachments"]])

def test_the_real_photo_comes_back_through_mail(connected, google):  # noqa: F811
    photo = replace(_join([Image.new("RGB", (300, 200), "white")]), id="file_photo", name="주문 확인.jpg")
    runtime = connected.app.state.runtime
    connected.portal.call(runtime.store.add_file, photo)
    tool = runtime.tools.get("gmail_save_draft")
    async def go():
        made_files.set([])
        await tool.handler({"to": [f"김대리 <{KIM}>"], "subject": "화면", "body": "보냅니다", "attachments": [{"file_id": "file_photo", "name": "주문 확인.jpg"}]})
        letter = email.message_from_bytes(base64.urlsafe_b64decode(list(google.drafts.values())[-1]["raw"]), policy=policy.default)
        data = next(letter.iter_attachments()).get_content()
        google.files["a1"] = data
        google.receive("m5", ACCOUNT, "화면", part("text/plain", "보냅니다"), {**part("image/jpeg", "", name="주문 확인.jpg"), "body": {"attachmentId": "a1", "size": len(data)}}, thread="t5")
        result = await runtime.tools.get("gmail_read_attachment").handler({"message_id": "m5", "name": "주문 확인.jpg"})
        print("REALMAIL", data == photo.data, "MODEL GETS", len(result.images), "images", result.text)
    connected.portal.call(go)

REVEAL = "<script>new IntersectionObserver(e => { if (e[0].isIntersecting) { p.style.transform = 'none'; p.style.opacity = 1 } }).observe(p)</script>"
@pytest.mark.parametrize("seconds", [0.3, 0.6, 0.8, 1.5])
async def test_reveal_twice(camera, shop, pages, seconds):  # noqa: F811
    name = "서연우리서연우리"
    PAGES["POST", "/done"] = STYLE + f"<main style='height:2600px'><p id=p style='margin-top:1300px;transition:transform {seconds}s,opacity {seconds}s;transform:translateY(80px);opacity:0'>{name}</p></main>" + REVEAL
    await buy(camera.phone, shop[0], name)
    for n in (1, 2, 3):
        began = time.monotonic()
        try:
            await camera.take(); told = "찍음, 가림 " + str("가렸습니다" in camera.told); save(camera, f"g-reveal-{seconds}")
        except ToolError as exc:
            told = str(exc)[:30]
        print("REVEAL", seconds, n, told, round(time.monotonic() - began, 1), "s")

ROWS = "".join(f"<p style='margin:0;height:40px;border-bottom:1px solid #ccc'>{n}번째 줄</p>" for n in range(1, 61))
SEAMS = {
    "bars": f"<body style='margin:0'><div style='position:fixed;top:0;width:100%;height:60px;background:#fd0'>머리띠</div><div style='position:fixed;bottom:0;width:100%;height:50px;background:#0df'>막대</div><div style='padding:60px 0 50px'>{ROWS}</div>",
    "shrinks": f"<body style='margin:0'><div id=h style='position:sticky;top:0;height:120px;background:#fd0'>머리띠</div>{ROWS}<script>onscroll = () => {{ h.style.height = scrollY > 50 ? '50px' : '120px' }}</script>",
    "hides": f"<body style='margin:0'><div id=h style='position:fixed;top:0;width:100%;height:60px;background:#fd0;transition:top .3s'>머리띠</div><div style='padding-top:60px'>{ROWS}</div><script>let y = 0; onscroll = () => {{ h.style.top = scrollY > y ? '-60px' : '0'; y = scrollY }}</script>",
    "inside": f"<body style='margin:0;height:100vh;display:flex;flex-direction:column'><div style='height:60px;background:#fd0'>머리띠</div><div style='flex:1;overflow:auto'>{ROWS}</div>",
}
@pytest.mark.parametrize("case", SEAMS)
async def test_seams(camera, shop, pages, case):  # noqa: F811
    PAGES["/seam"] = SEAMS[case]
    await camera.phone.call("browser_visit", url=f"{shop[0]}/seam")
    await camera.take()
    save(camera, "g-seam-" + case)
    print("SEAM", case, camera.image.size, "일부" if "일부만" in camera.told else "다")

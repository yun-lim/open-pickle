"""그림과 사진 위에 서버가 글자를 얹는다. 글자를 그리는 브라우저는 needs_chromium 시험에서만 진짜다."""
from __future__ import annotations

import io
import json
import re

import pytest
from PIL import Image, ImageChops

from app import lettering
from app.files import FileRecord
from app.lettering import LARGEST, TALLEST, Lettering, page_with, put_text
from app.media import NOT_LINKED, TEXT_ONLY
from app.tools.about import NO_IMAGES
from app.tools.browser_worker import BrowserUnavailable, WebPageReader

from .test_about_me import about
from .test_agent import deepseek, text_reply, tool_reply  # noqa: F401
from .test_background_jobs import add_gate, jobs, offered, wait_for_job
from .test_documents import needs_chromium
from .test_files import ask, attach, jpeg, replay
from .test_images import draw, last_message, order, painter, told, wait_for_request  # noqa: F401
from .test_memory import add_page_tool
from .test_resume import restart, wait_until_running
from .test_runtime import wait_for_task, wait_until_idle
from .test_vault import KEY as VAULT_KEY
from .test_vault import PASSWORD, add, inject

TEXT = "그랜드 오픈\n5월 3일 토요일"


@pytest.fixture
def pages(monkeypatch):
    """브라우저에 그리라고 준 HTML. fail 에 오류를 넣으면 그리지 못한다."""

    class Pages(list):
        fail = None

    seen = Pages()

    async def fake(self, html, *, width, height, scale, quality):
        if seen.fail:
            raise seen.fail
        seen.append(html)
        return jpeg((width, height), color="white")

    monkeypatch.setattr(WebPageReader, "draw", fake)
    return seen


def words(page):
    return re.findall(r"<(?:h1|p)>(.*?)</", page)


def write(file_id, text=TEXT, **changes):
    return tool_reply("write_on_image", json.dumps({"file_id": file_id, "text": text, **changes}))


def say(client, sent, text, *replies, files=()):
    client.app.state.runtime.router = replay(client, [*replies, text_reply("네")], sent)
    accepted = ask(client, text, *files)
    wait_until_idle(client)
    return accepted


def finish(client, fake, number=1):
    wait_for_request(fake, number)
    fake.finish(number)
    wait_for_job(client, "completed", number)
    wait_until_idle(client)
    return last_message(client)


def record(client):
    """대화에 남은 마지막 툴 기록."""
    items = client.get("/api/v1/chat/messages", params={"conversation_id": "conv_main"}).json()["items"]
    return [m for m in items if m["role"] == "tool"][-1]


def test_a_picture_is_drawn_without_the_text_and_the_server_puts_it_on(painter, pages):  # noqa: F811
    client, sent, fake = painter([draw(text=TEXT, position="top"), text_reply("네")])
    ask(client, "빵집 오픈 배너 만들어 줘. '그랜드 오픈' 이라고 써 줘")
    message = finish(client, fake)
    prompt = fake.asked[0]["messages"][0]["content"][0]["text"]
    assert "그랜드" not in prompt and "upper third of the picture is plain" in prompt
    assert "no writing anywhere" in prompt
    assert words(pages[0]) == ["그랜드 오픈", "5월 3일 토요일"] and "flex-start" in pages[0]

    (file,) = message["attachments"]
    assert file["name"] == "오픈 배너.jpg" and (file["width"], file["height"]) == (64, 32)
    # 얹기 전 그림은 답에 보이지 않고, 모델만 툴 기록에서 안다.
    tool = record(client)
    (plain,) = tool["attachments"]
    assert plain["name"] == "오픈 배너 (글자 없음).png"
    assert f"글자를 넣기 전 그림은 {plain['id']} 이다" in tool["text"]

    # 글자만 고칠 때는 그림을 다시 그리지 않는다. 얹은 글자로 그림을 찾을 수 있다.
    say(client, sent, "날짜를 5월 4일로", write(plain["id"], "그랜드 오픈\n5월 4일 일요일"))
    assert words(pages[1]) == ["그랜드 오픈", "5월 4일 일요일"]
    (file,) = last_message(client)["attachments"]
    assert file["name"] == "오픈 배너.jpg" and len(fake.asked) == 1 and len(jobs(client)) == 1
    search = client.app.state.runtime.tools.get("file_search").handler
    assert file["id"] in client.portal.call(search, {"query": "일요일"})


def test_a_picture_with_text_is_not_written_on_or_edited_twice(painter, pages):  # noqa: F811
    client, sent, fake = painter([draw(text=TEXT), text_reply("네")])
    ask(client, "배너")
    (made,) = finish(client, fake)["attachments"]
    (plain,) = record(client)["attachments"]
    for reply in (write(made["id"]), draw(file_ids=[made["id"]])):
        say(client, sent, "그림 고쳐 줘", reply)
        assert f"글자를 넣기 전 그림 {plain['id']} 로 다시 부르세요" in told(sent)
    assert len(fake.asked) == 1 and len(pages) == 1


def test_the_picture_under_the_text_is_what_the_user_is_talking_about(painter, pages):  # noqa: F811
    client, sent, fake = painter([draw(text=TEXT), text_reply("네")])
    ask(client, "이 문서로 배너 만들어 줘", attach(client, "a.txt", b"hi"))
    finish(client, fake)
    (plain,) = record(client)["attachments"]
    # 문서를 읽은 대화지만 바로 앞의 그림을 고치는 말이라 묻지 않는다.
    assert order(client, sent, "더 밝게 해 줘", photos=[plain["id"]]) is None
    finish(client, fake, 2)


def test_text_goes_on_a_photo_without_approval_or_aws(painter, pages):  # noqa: F811
    client, sent, fake = painter([text_reply("네")])
    add_page_tool(client)
    photo = attach(client, "지우.jpg", jpeg((400, 300)))
    replies = [tool_reply("read_page"), write(photo, "생일 <b>축하</b> & 사랑\n\n  지우 ", position="center")]
    say(client, sent, "글자 넣어 줘", *replies, files=[photo])
    assert words(pages[0]) == ["생일 &lt;b&gt;축하&lt;/b&gt; &amp; 사랑", "지우"]
    (file,) = last_message(client)["attachments"]
    assert file["name"] == "지우.jpg" and (file["width"], file["height"]) == (400, 300)
    assert f"글자를 넣기 전 그림 {photo} 를 쓴다" in told(sent)
    assert not fake.headers and client.get("/api/v1/approvals").json()["items"] == []


@pytest.mark.parametrize(
    "error", [BrowserUnavailable("브라우저를 켤 수 없습니다"), RuntimeError("boom")], ids=["down", "bug"]
)
def test_a_picture_is_kept_when_the_text_cannot_be_put_on(painter, pages, error):  # noqa: F811
    client, sent, fake = painter([draw(text=TEXT), text_reply("네")])
    pages.fail = error
    ask(client, "배너")
    message = finish(client, fake)
    assert message["text"].startswith("'오픈 배너' 그림을 만들었습니다.\n\n글자를 넣지 못해")
    (file,) = message["attachments"]
    assert file["name"] == "오픈 배너.png"
    say(client, sent, "글자 다시 넣어 줘", write(file["id"]))
    assert not last_message(client)["attachments"]
    pages.fail = None
    say(client, sent, "글자 다시 넣어 줘", write(file["id"]))
    assert len(last_message(client)["attachments"]) == 1


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"text": "가" * 201}, "200자 이하"),
        ({"text": "\n".join("가나다라마바사")}, "6줄까지"),
        ({"text": ["가"]}, "200자 이하의 글"),
        ({"text": "가", "position": "left"}, "position 은 top, center, bottom"),
        ({"text": f"암호는 {PASSWORD}"}, "볼트에 있는 값은"),
    ],
)
def test_wrong_text_is_explained_before_drawing(painter, pages, changes, reason):  # noqa: F811
    client, sent, fake = painter([text_reply("네")], vault_key=VAULT_KEY)
    inject(client, add(client)["id"], "password")
    photo = attach(client, "a.jpg", jpeg())
    say(client, sent, "배너", draw(**changes), files=[photo])
    assert reason in told(sent) and not fake.headers
    say(client, sent, "배너", write(photo, **changes))
    assert reason in told(sent) and not pages


def test_only_pictures_can_be_written_on(painter, pages):  # noqa: F811
    client, sent, _ = painter([text_reply("네")])
    note = attach(client, "a.txt", b"hi")
    say(client, sent, "글자 넣어 줘", write(note), files=[note])
    assert "사진이나 그림에만" in told(sent)
    say(client, sent, "글자 넣어 줘", write("file_none"))
    assert "그런 파일이 없습니다" in told(sent)
    say(client, sent, "글자 넣어 줘", write(note, " \n "))
    assert "text 를 적어 주세요" in told(sent) and not pages


def test_a_finished_picture_is_attached_when_the_answer_goes_on(painter, pages):  # noqa: F811
    client, sent, _ = painter([text_reply("네")])
    ran, _ = add_gate(client)
    photo = attach(client, "a.jpg", jpeg())
    replies = [write(photo), tool_reply("slow"), text_reply("글자를 넣었어요")]
    client.app.state.runtime.router = replay(client, replies, sent)
    body = {"text": "글자 넣고 찾아 줘", "file_ids": [photo]}
    task_id = client.post("/api/v1/chat/messages", json=body).json()["task_id"]
    wait_until_running(ran)
    restart(client)
    wait_for_task(client, task_id, "completed")
    assert len(last_message(client)["attachments"]) == 1 and len(pages) == 1
    assert "write_on_image" not in offered(sent[-1])


def test_text_goes_on_a_photo_when_pictures_are_not_linked(deepseek, pages):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    photo = attach(client, "지우.jpg", jpeg((400, 300)))
    said = "이 사진에 생일 축하해 라고 넣어 줘"
    say(client, sent, said, write(photo, "생일 축하해"), files=[photo])
    assert "create_image" not in offered(sent[-1]) and "write_on_image" in offered(sent[-1])
    # 그리기와 고치기만 연결되지 않았다고 한다.
    assert f"{NOT_LINKED} {TEXT_ONLY}" in sent[-1]["messages"][0]["content"]
    assert words(pages[0]) == ["생일 축하해"] and len(last_message(client)["attachments"]) == 1
    assert "그림에 글자 넣기" in about(client) and NO_IMAGES in about(client)


def luminance(color):
    parts = [c / 255 for c in color]
    parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


@pytest.mark.parametrize(("style", "worst"), [("_ON_DARK", 255), ("_ON_LIGHT", 0)])
def test_the_text_stands_out_from_any_picture(style, worst):
    ink, shade = getattr(lettering, style)
    *tone, alpha = (float(n) for n in re.findall(r"[\d.]+", shade))
    behind = [worst * (1 - alpha) + c * alpha for c in tone]
    digits = ink.lstrip("#")
    digits = digits if len(digits) == 6 else "".join(c * 2 for c in digits)
    front = [int(digits[i : i + 2], 16) for i in (0, 2, 4)]
    low, high = sorted((luminance(behind), luminance(front)))
    assert (high + 0.05) / (low + 0.05) >= 4.5


def heading_size(page):
    return float(re.search(r"h1 {{? ?font-size: ([\d.]+)px", page)[1])


def test_a_heading_shrinks_a_little_to_stay_on_one_line():
    photo = jpeg((768, 1344))
    short = heading_size(page_with(photo, Lettering(("축하해",), "top"))[0])
    fitted = heading_size(page_with(photo, Lettering(("우리 결혼합니다",), "top"))[0])
    assert short == pytest.approx(768 * LARGEST)
    assert 0.7 * short < fitted < short


@needs_chromium
@pytest.mark.parametrize("size", [(1344, 768), (768, 1344), (1024, 1024), (2048, 300)])
@pytest.mark.parametrize(
    "lines",
    [
        ("그랜드 오픈", "5월 3일 토요일 오전 10시"),
        ("가" * 200,),
        ("봄맞이 가족 소풍에 여러분을 초대합니다 " * 5,),
        tuple("Wedding Invitation MMMM WWWW" for _ in range(6)),
        ("축하 🎂🎉👨‍👩‍👧‍👦",),
    ],
    ids=["short", "one long word", "long", "wide letters", "emoji"],
)
async def test_the_text_stays_in_its_place(size, lines):
    reader = WebPageReader()
    plain = Image.new("RGB", size, "#204060")
    out = io.BytesIO()
    plain.save(out, "JPEG", quality=95)
    picture = FileRecord("file_a", "a.jpg", "image/jpeg", "image", 1, images=[out.getvalue()])
    try:
        made = await put_text(
            reader.draw, picture, Lettering(lines, "bottom"), file_id="file_b", title="b"
        )
    finally:
        await reader.close()
    image = Image.open(io.BytesIO(made.data)).convert("RGB")
    assert image.size == size
    # 어두운 바탕에는 흰 글자가 나온다. 그 자리가 정한 높이와 폭을 넘지 않는다.
    left, top, right, bottom = image.convert("L").point(lambda v: 255 * (v > 200)).getbbox()
    width, height = size
    assert left >= width * 0.05 and right <= width * 0.95 and bottom <= height
    assert top >= height * (1 - TALLEST) - min(size) * LARGEST
    sky = (0, 0, width, int(height * 0.2))
    changed = ImageChops.difference(image.crop(sky), plain.crop(sky)).convert("L").getextrema()[1]
    assert changed < 12

"""폰이 영상에서 뽑은 장면을 붙여 모델이 보게 한다. 원본은 서버에 오지 않는다."""
from __future__ import annotations

import asyncio
import io
import time

import asyncpg
import pytest
from PIL import Image

from app.answer_check import PARTLY_SEEN, find_doubts
from app.files import MAX_NEW_IMAGES, MAX_SCENES, SCENES_ONLY
from app.store import new_id
from app.tools.addresses import KnownAddresses

from .conftest import TOKEN, build_client, needs_postgres
from .test_agent import deepseek, text_reply, tool_reply  # noqa: F401
from .test_files import ask, attach, jpeg, pdf, shown, upload
from .test_runtime import wait_for_task
from .test_turns import HAND_OVER, messages, running, say, talk, until  # noqa: F401


def scene(number, size=(320, 180), **options):
    """몇 번째 장면인지 밝기로 알 수 있는 사진."""
    return jpeg(size, (number * 10,) * 3, **options)


def number_of(picture):
    image = Image.open(io.BytesIO(picture))
    return round(image.getpixel((image.width // 2, image.height // 2))[0] / 10)


def upload_video(client, count=MAX_SCENES, *, name="산책.mp4", duration=None, times=None, scenes=None):
    times = [n * 2000 for n in range(count)] if times is None else times
    scenes = [scene(n) for n in range(count)] if scenes is None else scenes
    return client.post(
        "/api/v1/files/video",
        data={
            "name": name,
            "duration_ms": str(count * 2000 if duration is None else duration),
            "scenes_ms": [str(at) for at in times],
        },
        files=[("scenes", (f"{n}.jpg", data)) for n, data in enumerate(scenes)],
    )


def attach_video(client, count=MAX_SCENES, **extra):
    response = upload_video(client, count, **extra)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def read_page(client, file_id, page):
    read = client.app.state.runtime.tools.get("read_file").handler
    return client.portal.call(read, {"file_id": file_id, "page": page})


def test_the_model_sees_scenes_from_all_over_the_video_with_their_times(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("산책하는 영상입니다")])
    file_id = attach_video(client)
    ask(client, "이 영상에서 뭐가 문제야?", file_id)

    text, images = shown(sent[0]["messages"][-1])
    seen = [number_of(image) for image in images]
    assert seen == [0, 3, 6, 9, 13, 16, 19, 23]
    assert f"- {file_id}: 산책.mp4 (영상 0:48, 장면 24장)" in text
    assert "사진 1~8번째가 차례로 0:00, 0:06, 0:12, 0:18, 0:26, 0:32, 0:38, 0:46 의 장면이다" in text
    assert "보지 않은 장면이 16장 있다. read_file 의 page=2 로 더 본다" in text
    # 소리를 듣지 못한다는 것과 전체를 보지 않았다는 것을 안다.
    assert SCENES_ONLY in sent[0]["messages"][0]["content"]


def test_the_other_scenes_are_read_page_by_page(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply("네")])
    file_id = attach_video(client)
    ask(client, "봐 줘", file_id)
    seen = []
    for page in (1, 2, 3):
        result = read_page(client, file_id, page)
        assert len(result.images) == MAX_NEW_IMAGES and "소리는 들을 수 없음" in result.text
        assert ("보지 않은 장면이 더 있다" in result.text) == (page < 3)
        seen += [number_of(image) for image in result.images]
    assert sorted(seen) == list(range(MAX_SCENES))
    assert "0:02, 0:04, 0:08" in read_page(client, file_id, 2).text
    with pytest.raises(Exception, match="1부터 3까지"):
        read_page(client, file_id, 4)


def test_a_short_video_is_seen_whole(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    ask(client, "봐 줘", attach_video(client, 1), attach_video(client, 3))
    text, images = shown(sent[0]["messages"][-1])
    assert [number_of(image) for image in images] == [0, 0, 1, 2]
    assert "사진 1번째가 0:00 의 장면이다" in text and "사진 2~4번째가 차례로" in text
    assert "보지 않은 장면" not in text


@pytest.mark.parametrize(
    ("photos", "videos", "expected"),
    [(3, 1, [1, 1, 1, 5]), (4, 1, [1, 1, 1, 1, 4]), (2, 3, [1, 1, 2, 2, 2]), (1, 4, [1, 2, 2, 2, 1]), (0, 5, [2, 2, 2, 1, 1])],
)
def test_photos_and_videos_share_what_the_model_sees(deepseek, photos, videos, expected):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    ids = [attach(client, f"{n}.jpg", scene(24)) for n in range(photos)]
    ids += [attach_video(client) for _ in range(videos)]
    ask(client, "봐 줘", *ids)
    text, images = shown(sent[0]["messages"][-1])
    numbers = [number_of(image) for image in images]
    assert len(images) == sum(expected) <= MAX_NEW_IMAGES
    assert numbers[:photos] == [24] * photos and 24 not in numbers[photos:]
    # 여덟 장보다 적게 보였으면 처음 쪽부터 다시 보게 한다.
    assert text.count("page=1 로 더 본다") == videos


def test_a_scanned_document_does_not_push_out_the_video(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    scans = [attach(client, f"{n}.pdf", pdf(*[None] * 5)) for n in range(2)]
    ask(client, "봐 줘", *scans, attach_video(client))
    text, images = shown(sent[0]["messages"][-1])
    assert len(images) == MAX_NEW_IMAGES and "사진 7~8번째가 차례로 0:00, 0:46 의 장면이다" in text


def test_scenes_lose_their_location_and_shrink(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    exif = Image.Exif()
    exif[0x0112] = 6
    exif.get_ifd(0x8825)[1] = "N"
    exif[0x010F] = "SECRET-PHONE"
    photo = scene(5, (3000, 1500), exif=exif)
    assert b"SECRET-PHONE" in photo and Image.open(io.BytesIO(photo)).getexif().get_ifd(0x8825)
    file_id = attach_video(client, 2, scenes=[photo, photo])
    ask(client, "봐 줘", file_id)
    kept = client.get(f"/api/v1/files/{file_id}/scenes/1").content
    for picture in [*shown(sent[0]["messages"][-1])[1], kept]:
        image = Image.open(io.BytesIO(picture))
        assert image.size == (512, 1024) and not image.getexif() and b"SECRET" not in picture


def test_a_video_is_one_file_everywhere(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply("네")])
    made = upload_video(client, 3, duration=42_500).json()
    assert (made["kind"], made["duration_ms"], made["scenes_ms"]) == ("video", 42_500, [0, 2000, 4000])
    assert (made["width"], made["height"]) == (320, 180) and made["name"] == "산책.mp4"
    conversation = ask(client, "봐 줘", made["id"])["conversation_id"]
    url = f"/api/v1/conversations/{conversation}"
    assert client.get(f"{url}/messages").json()["items"][0]["attachments"] == [made]
    assert client.get(f"{url}/export").json()["messages"][0]["attachments"] == [made]

    listed = client.get(f"{url}/files", params={"kind": ["image", "video"]}).json()["items"]
    assert [item["file"] for item in listed] == [made]

    search = client.app.state.runtime.tools.get("file_search").handler
    assert "산책.mp4 (영상)" in client.portal.call(search, {"query": "산책"})

    scenes = [client.get(f"/api/v1/files/{made['id']}/scenes/{n}") for n in range(4)]
    assert [r.status_code for r in scenes] == [200, 200, 200, 404]
    assert [number_of(r.content) for r in scenes[:3]] == [0, 1, 2]
    original = client.get(f"/api/v1/files/{made['id']}")
    assert original.status_code == 404 and "원본은 보낸 폰에만" in original.json()["error"]["message"]

    assert client.delete(url).status_code == 204
    assert client.get(f"/api/v1/files/{made['id']}/scenes/0").status_code == 404


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"count": 0}, "1장부터 24장까지"),
        ({"times": [0]}, "1장부터 24장까지"),
        ({"times": [2000, 0]}, "시각이 맞지 않습니다"),
        ({"times": [0, 0]}, "시각이 맞지 않습니다"),
        ({"times": [-1, 0]}, "시각이 맞지 않습니다"),
        ({"times": [0, 4001]}, "시각이 맞지 않습니다"),
        ({"duration": 0}, "길이를 알 수 없습니다"),
        ({"duration": 10**12}, "길이를 알 수 없습니다"),
        ({"duration": "길다"}, "밀리초"),
        ({"times": ["", 1]}, "밀리초"),
        ({"scenes": [b"%PDF-1.7", b"x"]}, "사진(JPEG, PNG, WebP)이어야"),
        ({"scenes": [jpeg(), b"\xff\xd8\xff" + b"broken" * 50]}, "손상"),
        ({"scenes": [jpeg(), b"\xff\xd8\xff" + b"0" * 20 * 1024 * 1024]}, "20MB"),
    ],
)
def test_bad_scenes_are_refused_with_a_reason(client, change, reason):
    response = upload_video(client, **{"count": 2, **change})
    assert response.status_code == 422 and reason in response.json()["error"]["message"]


def test_too_many_scenes_and_no_token_are_refused(client):
    assert upload_video(client, MAX_SCENES + 1).status_code in (400, 422)
    client.headers.pop("Authorization")
    assert upload_video(client, 1).status_code == 401
    assert client.get("/api/v1/files/x/scenes/0").status_code == 401
    assert TOKEN not in upload_video(client, 1).text


def test_an_earlier_video_is_seen_again_only_when_it_is_read(deepseek):  # noqa: F811
    client, sent = deepseek(
        [text_reply("가게입니다"), tool_reply("read_file"), text_reply("0:06쯤 간판에 '봄날' 이라고 있습니다")]
    )
    file_id = attach_video(client)
    conversation = ask(client, "여기 어디야?", file_id)["conversation_id"]
    ask(client, "가게 이름은?", conversation_id=conversation)
    earlier, images = shown(sent[1]["messages"][1])
    assert images == [] and f"{file_id}: 산책.mp4 (영상 0:48, 장면 24장)" in earlier
    assert SCENES_ONLY in sent[1]["messages"][0]["content"]


def test_a_chat_without_a_video_says_nothing_about_scenes(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    ask(client, "봐 줘", attach(client, "a.jpg", jpeg()))
    assert SCENES_ONLY not in str(sent[0]["messages"])


WHOLE = "영상 전체를 확인했습니다. 문제는 없습니다."


def answer_to(client, text, *file_ids):
    conversation = ask(client, text, *file_ids)["conversation_id"]
    return client.get(f"/api/v1/conversations/{conversation}/messages").json()["items"][-1]["text"]


def test_seeing_a_part_is_not_told_as_seeing_all(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply(WHOLE), text_reply("고르게 뽑은 장면 8장에서는 문제가 없습니다.")])
    assert answer_to(client, "문제 있어?", attach_video(client)) == "고르게 뽑은 장면 8장에서는 문제가 없습니다."
    assert "뽑은 장면 가운데 일부만 보았다" in sent[1]["messages"][-1]["content"]


@pytest.mark.parametrize("second", [WHOLE, "확인"])
def test_the_server_says_so_when_the_model_does_not(deepseek, second):  # noqa: F811
    client, _ = deepseek([text_reply(WHOLE), text_reply(second)])
    assert answer_to(client, "문제 있어?", attach_video(client)) == f"{WHOLE}\n\n{PARTLY_SEEN}"


def test_a_video_whose_scenes_were_all_seen_is_not_doubted(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply(WHOLE)])
    ask(client, "문제 있어?", attach_video(client, MAX_NEW_IMAGES))
    assert len(sent) == 1


def test_reading_the_rest_ends_the_doubt(deepseek, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.main.new_id", lambda kind: "file_walk" if kind == "file" else new_id(kind))
    pages = [tool_reply("read_file", f'{{"file_id": "file_walk", "page": {page}}}') for page in (2, 3)]
    client, sent = deepseek([*pages, text_reply(WHOLE)])
    assert answer_to(client, "문제 있어?", attach_video(client)) == WHOLE and len(sent) == 3
    assert [number_of(image) for image in shown(sent[1]["messages"][-1])[1]] == [1, 2, 4, 5, 7, 8, 10, 11]


@pytest.mark.parametrize(
    "text",
    [
        "영상 전체를 봤습니다.",
        "영상을 처음부터 끝까지 확인했어요.",
        "**영상**을 **끝까지** 보았는데 문제가 없습니다.",
        "모든 장면을 살펴봤습니다.",
        "장면을 모두 확인한 결과 문제가 없습니다.",
        "보내 주신 영상을 다 봤어요.",
        "영상 전체를 검토했고 이상은 없습니다.",
        "전체 영상을 확인했습니다.",
        "영상을 모두 시청했습니다.",
        "네, 다 봤습니다.",
        "- 네, 끝까지 다 봤습니다.",
    ],
)
def test_words_that_claim_the_whole_video(text):
    assert find_doubts(text, True, KnownAddresses(), partly_seen=True).watched
    assert not find_doubts(text, True, KnownAddresses())


@pytest.mark.parametrize(
    "text",
    [
        "영상 전체를 보지는 못했습니다.",
        "영상 전체를 본 것은 아닙니다.",
        "영상에서 고른 장면 8장만 보았습니다.",
        "붙은 장면 8장을 모두 확인했습니다.",
        "영상 전체가 아니라 장면 몇 장만 보고 답했습니다.",
        "영상을 봤는데 다리가 흔들립니다.",
        "0:12쯤 간판이 모두 보입니다.",
        "영상 속 사람들이 모두 카메라를 보고 있습니다.",
        "전체 영상에서 장면 8장만 확인했습니다.",
        "네, 다 보지는 못했습니다.",
        "영상 전체를 보려면 장면을 더 봐야 합니다.",
        "영상에는 사람이 두 명 나옵니다. 문서는 모두 확인했습니다.",
        "전체 영상 가운데 앞부분을 확인했습니다.",
    ],
)
def test_words_that_do_not_claim_the_whole_video(text):
    assert not find_doubts(text, True, KnownAddresses(), partly_seen=True)


@pytest.mark.parametrize("letters", ["-", "─", "네 ", "다 ", "전체 영상 "])
def test_a_long_line_is_checked_quickly(letters):
    text = (letters * 16_000)[:16_000]
    began = time.perf_counter()
    find_doubts(text, True, KnownAddresses(), partly_seen=True)
    assert time.perf_counter() - began < 0.1


def test_a_video_said_during_an_answer_is_seen_by_it(talk):  # noqa: F811
    client, old, new = talk([tool_reply("slow"), text_reply(WHOLE), text_reply("장면 8장만 봤습니다")], [HAND_OVER])
    first, release = running(client)
    second = say(client, "아니 이 영상으로 봐 줘", file_ids=[attach_video(client)])
    until(lambda: new)
    release()
    wait_for_task(client, first["task_id"], "completed")
    wait_for_task(client, second["task_id"], "completed")
    said, rule = old[1]["messages"][-2:]
    assert len(shown(said)[1]) == MAX_NEW_IMAGES and SCENES_ONLY in rule["content"]
    # 이어받은 영상도 다 보지 않았으면 다 봤다고 하지 못한다.
    assert messages(client)[-1]["text"] == "장면 8장만 봤습니다" and len(old) == 3


@needs_postgres
def test_files_kept_before_videos_have_no_scenes(database_url):
    async def go_back():
        conn = await asyncpg.connect(database_url)
        await conn.execute("ALTER TABLE files DROP COLUMN duration_ms, DROP COLUMN scenes_ms")
        await conn.execute(
            "INSERT INTO files (id, name, mime, kind, size, data, pages, images, created_at) "
            "VALUES ('file_old', 'a.mp4', 'video/mp4', 'video', 1, 'x', '{}', '{}', now())"
        )
        await conn.close()

    asyncio.run(go_back())
    with build_client(store="postgres", database_url=database_url) as client:
        old = client.portal.call(client.app.state.runtime.store.get_file, "file_old").info
        assert (old.duration_ms, old.scenes_ms) == (None, [])
        assert client.get("/api/v1/files/file_old").status_code == 200
        assert upload_video(client, 2).json()["scenes_ms"] == [0, 2000]
        assert upload(client, "a.mp4", b"\0\0\0\x18ftypisom" + b"\0" * 40).status_code == 422

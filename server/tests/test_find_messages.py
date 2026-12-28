"""지난 글 찾기: 글로 찾기, 날짜로 가기, 파일 모아 보기, 찾은 자리부터 이어 읽기."""
from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from app.approvals import without_receipt as answer_without_receipt
from app.files import FileRecord
from app.finding import patterns, without_receipt
from app.store import MAIN_CONVERSATION_ID

MAIN = f"/api/v1/conversations/{MAIN_CONVERSATION_ID}"
RECEIPT = "\n\n[실행 기록]\n✅ 일정 만들기: 승인 후 실행됨\n⚠️ 메일 보내기: 승인하지 않아 하지 않음"


def write(client, *messages, conversation_id=MAIN_CONVERSATION_ID):
    """(역할, 글, 붙인 파일...)을 차례로 저장하고 id 를 돌려준다."""
    store = client.app.state.runtime.store

    async def save():
        await store.ensure_conversation(conversation_id)
        ids = []
        for role, text, *files in messages:
            for file in files:
                await store.add_file(file)
            saved = await store.add_message(
                conversation_id, role, text, file_ids=[file.id for file in files]
            )
            ids.append(saved.id)
        return ids

    return client.portal.call(save)


def search(client, text, **more):
    response = client.post(f"{MAIN}/messages/search", json={"text": text, **more})
    assert response.status_code == 200, response.text
    return response.json()


def texts(page):
    return [item["text"] for item in page["items"]]


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ("치과 예약", "내일 치과에 예약했어"),
        ("치과 예약", "예약했어? 치과 말이야"),
        ("치과에서", "치과 예약"),
        ("치과예약", "치과 예약"),
        ("치과예약", "치과에 예약해 줘"),
        ("치과 예약", "치과예약 잡아 줘"),
        ("팀회의", "팀 회의 몇 시야"),
        ("팀 회의", "팀회의 몇 시야"),
        ("새차", "드디어 새 차를 샀어"),
        ("새 차", "새차 샀어"),
        ("동생이 결혼", "동생 결혼식"),
        ("엄마한테 전화", "엄마에게 전화해"),
        ("아이폰15", "아이폰 15 가격"),
        ("IPHONE", "my iPhone"),
        ("예약을", "예약\n확인"),
        ("“치과”", "치과"),
        ("50%", "50% 할인"),
        ("c++", "I use C++"),
        ("a_b[0]\\d", "a_b[0]\\d"),
    ],
)
def test_particles_and_spacing_do_not_matter(client, asked, said):
    write(client, ("user", said), ("user", "점심 뭐 먹지"))
    assert texts(search(client, asked)) == [said]


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ("이사", "이 사람 누구야"),
        ("사과", "회사 과장님"),
        ("고양이", "고양시 킨텍스"),
        ("치과 예약", "치과 전화번호"),
        ("새 차", "주차장 새로 고침"),
        ("50%", "500 할인"),
        (".*", "아무 글"),
    ],
)
def test_other_words_are_not_found(client, asked, said):
    write(client, ("user", said))
    assert texts(search(client, asked)) == []


def test_matched_parts_are_told_as_they_are_written(client):
    write(client, ("assistant", "내일 치과에 예약, my iPhone"))
    assert search(client, "치과예약 IPHONE")["items"][0]["found"] == ["치과에 예약", "iPhone"]


def test_newest_first_and_pages_do_not_skip_or_repeat(client):
    write(client, *[("user" if n % 2 else "assistant", f"예약 {n}") for n in range(7)])
    seen, cursor, sizes = [], None, []
    while True:
        page = search(client, "예약", limit=3, cursor=cursor)
        seen += texts(page)
        sizes.append(len(page["items"]))
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == [f"예약 {n}" for n in reversed(range(7))]
    assert sizes == [3, 3, 1]
    assert search(client, "예약", limit=7)["next_cursor"] is None


def test_records_are_not_found(client):
    write(
        client,
        ("tool", "web_search: 승인 후 실행됨 예약"),
        ("system", "승인 후 실행됨"),
        ("assistant", "예약했습니다." + RECEIPT),
        ("assistant", RECEIPT.strip()),
    )
    assert texts(search(client, "예약")) == ["예약했습니다."]
    for inside in ("승인 후 실행됨", "실행 기록", "메일 보내기"):
        assert texts(search(client, inside)) == []


@pytest.mark.parametrize(
    "answer",
    [
        "예약했습니다." + RECEIPT,
        "예약했습니다.\n\n**[실행 기록]**\n✅ 지어 쓴 것",
        "  - [실행 기록]\n✅",
        RECEIPT.strip(),
        "글 속의 [실행 기록] 은 그대로",
        "예약했습니다.",
    ],
)
def test_the_record_is_cut_where_the_answer_ends(client, answer):
    assert without_receipt(answer) == answer_without_receipt(answer)
    write(client, ("assistant", answer))
    left = answer_without_receipt(answer)
    assert texts(search(client, "예약" if "예약" in answer else "그대로")) == ([left] if left else [])


def test_only_this_chat_and_nothing_deleted(client):
    write(client, ("user", "예약 하나"))
    file = FileRecord("file_x", "x.jpg", "image/jpeg", "image", 1)
    write(client, ("user", "예약 둘", file), conversation_id="conv_other")
    assert texts(search(client, "예약")) == ["예약 하나"]
    client.delete("/api/v1/conversations/conv_other")
    other = client.post("/api/v1/conversations/conv_other/messages/search", json={"text": "예약"})
    assert other.json()["items"] == []
    files = client.get("/api/v1/conversations/conv_other/files", params={"kind": "image"})
    assert files.json()["items"] == []


def test_the_search_is_checked_and_not_logged(client, caplog):
    write(client, ("user", "비밀 병원"))
    with caplog.at_level(logging.DEBUG):
        assert texts(search(client, "비밀 병원")) == ["비밀 병원"]
        too_long = client.post(f"{MAIN}/messages/search", json={"text": "비밀 병원" * 30})
    assert "비밀" not in caplog.text
    assert too_long.status_code == 422 and "비밀" not in too_long.text
    assert client.post(f"{MAIN}/messages/search", json={"text": "  "}).status_code == 422
    unknown = client.post(f"{MAIN}/messages/search", json={"text": "병원", "cursor": "msg_no"})
    assert unknown.status_code == 400


def test_a_long_search_is_still_a_small_pattern():
    assert all(len(p) < 1000 for p in patterns("가나다라마바사아자차" * 10))
    assert len(patterns("가 " * 50)) <= 8


def _file(name, kind, position=0):
    return FileRecord(f"file_{name}", name, "application/octet-stream", kind, 1, position=position)


def test_files_are_listed_by_kind_and_newest_first(client):
    first, answer, _, last = write(
        client,
        ("user", "", _file("a1", "image"), _file("a2", "image", 1), _file("a3", "pdf", 2)),
        ("assistant", "만든 영상", _file("b", "video")),
        ("tool", "중간 그림", _file("c", "image")),
        ("user", "표", _file("d1", "text"), _file("d2", "image", 1)),
    )
    client.portal.call(client.app.state.runtime.store.add_file, _file("unsent", "image"))

    def page(*kinds, **more):
        response = client.get(f"{MAIN}/files", params={"kind": kinds, **more})
        assert response.status_code == 200, response.text
        return response.json()

    def names(listed):
        return [item["file"]["name"] for item in listed["items"]]

    media = page("image", "video")
    assert names(media) == ["d2", "b", "a2", "a1"]
    assert [item["message_id"] for item in media["items"]] == [last, answer, first, first]
    assert names(page("pdf", "text")) == ["d1", "a3"]

    seen, cursor = [], None
    while True:
        listed = page("image", "video", limit=1, **({"cursor": cursor} if cursor else {}))
        seen += names(listed)
        cursor = listed["next_cursor"]
        if cursor is None:
            break
    assert seen == ["d2", "b", "a2", "a1"]
    assert client.get(f"{MAIN}/files").status_code == 422
    unknown = client.get(f"{MAIN}/files", params={"kind": "image", "cursor": "file_unsent"})
    assert unknown.status_code == 400


def _read(client, **params):
    response = client.get(f"{MAIN}/messages", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_reading_from_a_found_message_joins_up_with_now(client):
    ids = write(client, *[("user", f"글 {n}") for n in range(11)])
    page = _read(client, from_message_id=ids[4], limit=3)
    assert texts(page) == ["글 4", "글 5", "글 6"]

    newer = []
    cursor = page["newer_cursor"]
    while cursor:
        more = _read(client, from_message_id=cursor, limit=3)
        newer += texts(more)
        cursor = more["newer_cursor"]
    older = _read(client, cursor=page["next_cursor"], limit=100)
    assert texts(older) + texts(page) + newer == [f"글 {n}" for n in range(11)]
    assert _read(client, from_message_id=ids[0])["next_cursor"] is None
    # 최신 쪽부터 읽는 앞의 방식은 그대로다.
    assert _read(client, limit=3)["newer_cursor"] is None


def test_going_to_a_date(client):
    ids = write(client, *[("user", f"글 {n}") for n in range(4)])
    sent = client.portal.call(client.app.state.runtime.store.get_message, ids[2]).created_at
    page = _read(client, since=sent.isoformat())
    assert texts(page) == ["글 2", "글 3"]
    assert page["next_cursor"] == ids[2]
    assert texts(_read(client, since=(sent - timedelta(days=9)).isoformat())) == [f"글 {n}" for n in range(4)]
    nothing = _read(client, since=(sent + timedelta(days=1)).isoformat())
    assert nothing == {"items": [], "next_cursor": None, "newer_cursor": None}
    assert client.get(f"{MAIN}/messages", params={"since": "2026-12-01T00:00:00"}).status_code == 422


def test_only_one_place_to_read_from(client):
    ids = write(client, ("user", "글"))
    other = write(client, ("user", "다른 글"), conversation_id="conv_other")
    for params in (
        {"cursor": ids[0], "from_message_id": ids[0]},
        {"from_message_id": "msg_no"},
        {"from_message_id": other[0]},
    ):
        assert client.get(f"{MAIN}/messages", params=params).status_code == 400

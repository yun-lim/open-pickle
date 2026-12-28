"""다 쓴 답이 실제로 한 일, 실제로 본 주소와 맞는지 (라이브에서 등록하지 않은 일정을 등록했다고 답했다)."""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

import pytest

from app.agent import (
    ANSWER_ONLY,
    CREATE_FILE,
    CREATE_IMAGE,
    MUST_ACT_STEPS,
    START_JOB,
    WRITE_ON_IMAGE,
)
from app.answer_check import (
    MAYBE_DONE,
    NO_FILE,
    NOT_MADE,
    NOT_RECEIVED,
    NOT_RUN,
    NOT_SEARCHED,
    NOTHING_DONE,
    NOTHING_MADE,
    NOTHING_NEW,
    NOTHING_RECEIVED,
    UNCONFIRMED,
    UNSEEN,
    Doubts,
    asks_as_file,
    find_claim,
    find_doubts,
    goes_elsewhere,
    is_ok,
    needs_more_than_photo,
    only_announces,
    with_right_links,
)
from app.documents import FORMATS
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.store import MAIN_CONVERSATION_ID
from app.tools import addresses
from app.tools.addresses import KnownAddresses, find_addresses, opened_addresses
from app.tools.registry import Tool

from .conftest import TOKEN
from .test_agent import chat, deepseek, sse, text_reply, tool_reply  # noqa: F401
from .test_answer_notifications import wait_for_outbox
from .test_background_jobs import START, assistant, messages, wait_for_job  # noqa: F401
from .test_runtime import decide, receive_until, wait_for_task

LIE = "일정을 등록했습니다.\n\n- **제목**: 치과"
HONEST = "캘린더에 등록하지 못했습니다. 아직 연결된 캘린더가 없습니다."
CORRECTED = (
    f"{NOTHING_DONE} 아래에 {NOT_RUN} 표시가 붙은 말은 이번에 한 일이 아닙니다.\n\n"
    f"일정을 등록했습니다. {NOT_RUN}"
)


def ask(client, text="내일 3시 치과 넣어 줘"):
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, text)
        events = receive_until(ws, "chat.completed")
    wait_for_task(client, accepted["task_id"], "completed")
    deltas = [e["data"] for e in events if e["type"] == "chat.delta"]
    return events[-1]["data"]["text"], deltas


@pytest.mark.parametrize(
    "text",
    [
        "일정을 등록했습니다.",
        "네, 내일 오후 3시로 예약해 뒀어요!",
        "알림을 맞춰 놨어요",
        "메일을 보냈습니다",
        "캘린더에 넣어 드렸습니다.",
        "예약 완료!",
        "주문이 완료되었습니다.",
        "30분 뒤에 알려드릴게요.",
        "내일 아침 7시에 깨워 드리겠습니다.",
        "지수 님을 회의에 초대했어요.",
        "기획 회의에서 지수 님을 **뺐어요**.",
        "초대 취소 메일도 지수 님에게 나갔습니다.",
        "제가 지수 님을 내일 회의에 초대했습니다.",
        "지수 님을 1월 8일(금) 11:00 기획 회의 참석자에서 뺐습니다.",
        "네, 지수씨는 뺐어요.",
    ],
)
def test_words_that_claim_an_action(text):
    assert find_doubts(text, False, KnownAddresses()).claim
    # 실제로 무언가를 바꾼 뒤라면 의심하지 않는다.
    assert not find_doubts(text, True, KnownAddresses())


@pytest.mark.parametrize(
    "text",
    [
        "**보냈습니다**",
        "알림을 **등록**했습니다.",
        "일정을 등록**했습니다**.",
        "**일정 등록**을 완료했습니다.",
        "- **등록 완료**",
        "**내일 9시**에 **알려** 드릴게요.",
        "__등록__했습니다.",
    ],
)
def test_bold_marks_do_not_hide_a_claim(text):
    doubts = find_doubts(text, False, KnownAddresses())
    assert doubts.claim and find_claim(text)
    assert doubts.settle(text).endswith(f"{text} {NOT_RUN}")


@pytest.mark.parametrize(
    "text",
    [
        "다온화재는 홈페이지 공지에 **온라인으로는 담보를 더할 수 없으니 담당자에게 문의**로 적어 두었습니다.",
        "호텔은 누리집에 1월에는 수영장을 닫는다고 적어 두었습니다.",
        "지수 님이 회의를 취소했습니다.",
        "김 과장님이 3시에 파일을 메일로 보냈습니다.",
        "판매자가 상품을 12월 26일 택배로 발송했습니다.",
        "다온카드가 결제를 취소했습니다.",
        '안내 메일에는 "주문하신 책을 발송했습니다"까지만 있습니다.',
        "2026년 8월 31일부터 신청 서류에 범죄경력증명서가 추가됐습니다.",
        "입장료는 1월 1일부로 기준 요금이 변경되었습니다.",
        "그 도시는 디지털 노마드 허브로 자리 잡았습니다.",
    ],
)
def test_what_someone_else_did_is_not_a_claim(text):
    assert not find_doubts(text, False, KnownAddresses(), relays=True).claim
    # 읽은 것이 없으면 지어낸 말일 수 있다.
    assert find_doubts(text, False, KnownAddresses()).claim


@pytest.mark.parametrize(
    "text",
    [
        "제가 메일을 보내 두었습니다.",
        "예약해 두었습니다.",
        "일정에 적어 두었습니다.",
        "호텔은 3시로 예약했습니다.",
        "다온화재는 해지 신청을 접수했습니다.",
        "다온화재 상담 시간은 메모에 적어 두었습니다.",
        "지수 님이 부탁한 메일을 보냈습니다.",
        "지수 님이 원하기에 회의를 취소했습니다.",
        "지수 님이 일정에 등록됐습니다.",
        "부모님이 묵을 호텔로 예약했습니다.",
        "김대리님께 메일을 보냈습니다.",
        "날씨가 추워 알림을 걸었습니다.",
        '지수 님께 메일로 "내일 봐요"라고 보냈습니다.',
        '지수 님께 문자로 "회의를 취소했습니다"라고 답장했습니다.',
        '지수 님께 메일로 "회의를 취소했습니다"라고 알렸습니다.',
        '지수 님께 문자로 "회의를 취소했습니다"라고 답장했고 읽음 표시도 있습니다.',
        '지수 님께 문자로 "회의를 취소했습니다"라고 보내고 답을 받았습니다.',
        '지수 님께 문자로 "회의를 취소했습니다"라고 말씀드렸으니 확인하실 수 있습니다.',
        '지수 님께 메일로 "회의를 취소했습니다"라고 남겼고 읽음 표시가 있습니다.',
        # 따옴표가 닫히기 전에 문장이 끝나면 누구의 말인지 알 수 없어 그대로 잡는다.
        '발송 안내: "주문하신 책을 발송했습니다. 내일 도착합니다."',
        "지수 님이 고른걸로 책을 주문했습니다.",
        "내일부터 알림이 추가됐습니다.",
        "1월 3일부터 회의 일정이 변경되었습니다.",
        "창가 쪽으로 자리를 잡았습니다.",
        "무대 중심으로 자리를 잡았습니다.",
        "1월 3일부터 묵을 호텔의 요금이 결제됐습니다.",
        "1월 3일부터 관리비 요금이 송금됐습니다.",
        "1월 3일부터 다닐 학원의 신청 서류가 제출됐습니다.",
        "1월 3일부터 할 일 목록에 서류가 추가됐습니다.",
        "지수 님이 부탁한대로 회의를 취소했습니다.",
        "담당자가 없으므로 메일을 보냈습니다.",
        "지수 님이 올때까지 알림을 등록했습니다.",
        "지수 님이 들을 강의로 신청했습니다.",
        "호텔은 홈페이지에 있는 번호를 연락처에 적어 두었습니다.",
        "호텔은 홈페이지에 나온 시간을 적어 두었습니다.",
        "호텔은 홈페이지에 적힌 대로 3시 입실이라고 적어 두었습니다.",
        "호텔은 홈페이지에 3시 입실로 나와서 일정에 3시라고 적어 두었습니다.",
        "메일은 못 보냈고 일정은 등록했습니다.",
        "일정을 동기화시켰습니다.",
    ],
)
def test_own_claims_that_mention_others_are_still_caught(text):
    assert find_doubts(text, False, KnownAddresses(), relays=True).claim
    assert find_doubts(text, False, KnownAddresses()).claim


@pytest.mark.parametrize(
    "text",
    ["메일은 못 보냈어요.", "초대는 아직 안 보냈습니다.", "알림은 한 번도 안 걸었어요.", "국회는 예산안을 통과시켰습니다."],
)
def test_what_was_not_done_is_not_a_claim(text):
    assert not find_doubts(text, False, KnownAddresses()).claim


@pytest.mark.parametrize(
    "text, claims",
    [
        ("화면 사진을 보냈습니다.", False),
        ("예약 화면을 캡처해 보내 드렸습니다.", False),
        ("**캡처**를 이번 답에 함께 보냈어요.", False),
        ("예약을 완료했습니다.", True),
        ("화면 사진을 보냈고 일정도 등록했습니다.", True),
        ("화면 사진을 보내 드렸습니다. 알림도 걸었습니다.", True),
        ("김대리님께 화면 사진을 보냈습니다.", True),
        ("메일로 화면 사진을 보냈습니다.", True),
    ],
)
def test_a_page_photo_is_only_a_ground_for_having_sent_it(text, claims):
    known = KnownAddresses()
    assert bool(find_doubts(text, False, known, pictured=True).claim) is claims
    # 사진이 없으면 보냈다는 말도 거짓이다.
    assert find_doubts(text, False, known).claim


@pytest.mark.parametrize(
    "text, claims, file_claims",
    [
        ("영수증을 받아 보냈습니다.", False, False),
        ("12월 거래내역 엑셀을 이번 답에 저장했습니다.", False, False),
        ("영수증 파일을 받아 붙였습니다.", False, False),
        ("**PDF** 를 첨부했어요.", False, False),
        ("영수증 PDF 는 붙였고 워드 파일도 붙였습니다.", False, True),
        ("한글 파일도 첨부했습니다.", False, True),
        ("텍스트 파일을 붙였습니다.", False, True),
        ("발표 자료를 붙였습니다.", False, False),
        ("엑셀 파일을 만들었어요.", False, True),
        ("영수증을 엑셀로 정리했습니다.", False, True),
        ("영수증을 받아 붙였고 환불도 신청했습니다.", True, False),
        ("김대리님께 영수증을 보냈습니다.", True, False),
    ],
)
def test_a_download_is_only_a_ground_for_having_attached_it(text, claims, file_claims):
    names = ("영수증.pdf", "12월 거래내역.xlsx")
    doubts = find_doubts(text, False, KnownAddresses(), downloaded=names, no_file=True)
    assert (bool(doubts.claim), bool(doubts.file_claim)) == (claims, file_claims)
    # 받은 것이 없으면 모두 거짓이다.
    assert find_doubts(text, False, KnownAddresses(), no_file=True)


@pytest.mark.parametrize(
    "text, claims",
    [
        ("캡처해서 파일로 보내드렸어요.", False),
        ("화면을 파일로 저장했습니다.", False),
        ("파일로 저장했습니다.", False),
        ("네, 보냈습니다.", False),
        ("요청하신 대로 파일로 보내 드렸습니다.", False),
        ("파일로 저장했고 예약을 완료했습니다.", True),
        ("주문 내역 파일을 저장했습니다.", True),
        ("예약을 저장했습니다.", True),
        ("메일로 파일을 보냈습니다.", True),
        ("김대리님께 캡처해서 파일로 보냈습니다.", True),
        ("파일로 보내 드렸습니다. 알림도 걸었습니다.", True),
    ],
)
def test_the_photo_that_was_asked_for_can_be_called_a_file(text, claims):
    known = KnownAddresses()
    assert bool(find_doubts(text, False, known, pictured=True, photo_is_file=True).claim) is claims
    # 부탁받은 파일이 사진이 아니면 "파일로 저장했습니다" 는 다른 파일 이야기이다.
    assert find_doubts("파일로 저장했습니다.", False, known, pictured=True).claim


@pytest.mark.parametrize(
    "text, photo_is_file, claims",
    [
        ("화면을 캡처하고 엑셀 파일을 만들었습니다.", False, True),
        ("화면 사진과 엑셀 파일을 붙였습니다.", False, True),
        ("파일을 만들었어요.", False, True),
        ("화면 사진 파일을 붙였습니다. 엑셀은 만들지 못했습니다.", False, False),
        ("화면을 캡처해 파일로 첨부해 드렸습니다.", False, False),
        ("캡처 파일을 만들었어요.", False, False),
        ("네, 파일로 만들었어요. 원하시면 PDF 로 바꿔 드릴게요.", True, False),
        ("화면을 **PDF** 파일로 만들었습니다.", True, True),
        ("화면을 캡처해 PDF로 붙였습니다.", True, True),
        ("화면의 표를 문서로 정리했습니다.", True, True),
        ("화면의 글을 텍스트 파일로 만들었습니다.", True, True),
        ("발표 자료를 만들었습니다.", True, True),
        ("화면을 파일로 만들었습니다.", True, False),
    ],
)
def test_a_page_photo_is_not_another_file(text, photo_is_file, claims):
    doubts = find_doubts(
        text, False, KnownAddresses(), pictured=True, photo_is_file=photo_is_file, no_file=True
    )
    assert bool(doubts.file_claim) is claims
    if claims:
        settled = doubts.settle(text)
        assert settled.startswith(NOTHING_NEW) and settled.endswith(NOT_MADE) and "붙은 파일" not in settled
        assert "화면의 사진뿐" in doubts.note([])


@pytest.mark.parametrize(
    "said, needs",
    [
        ("화면을 캡처하고 표를 엑셀로 정리해 줘", True),
        ("화면을 PDF로 저장해 줘", True),
        ("화면에 나온 내용을 문서로 정리해 줘", True),
        ("화면을 찍고 표는 xlsx 파일로 줘", True),
        ("화면 캡처하고 내용은 텍스트 파일로 만들어 줘", True),
        ("화면 찍고 내용은 텍스트로 정리해서 파일로 줘", True),
        ("화면을 캡처하고 한글 파일도 만들어 줘", True),
        ("화면 캡처로 발표 자료 만들어 줘", True),
        *((f"화면을 찍고 내용은 {suffix[1:]} 파일로 줘", True) for suffix in FORMATS),
        ("화면을 파일로 줘", False),
        ("MD 추천 화면을 캡처해 파일로 줘", False),
        ("한글로 된 화면을 찍어 파일로 줘", False),
        ("이 보고서 제출 화면을 캡처해 파일로 줘", False),
        ("엑셀 화면 찍어서 파일로 보내 줘", False),
        ("엑셀 만들고 화면도 찍어서 파일로 줘", True),
        ("엑셀 파일, 화면 캡처 둘 다 파일로 줘", True),
        ("화면 찍고 내용은 마크다운으로 정리해서 파일로 줘", True),
        ("키워드 검색 화면을 캡처해 파일로 줘", False),
        ("https://docs.example/a.pdf 화면을 찍어 파일로 줘", False),
    ],
)
def test_words_a_page_photo_cannot_answer(said, needs):
    assert needs_more_than_photo(said) is needs


@pytest.mark.parametrize(
    "said, elsewhere",
    [
        ("화면 캡처해서 김대리에게 메일로 보내 줘", True),
        ("김대리한테 이 화면 캡처해서 보내줘", True),
        ("화면 캡처해서 김대리 메일로 파일 보내 줘", True),
        ("화면 캡처해서 메일 보내 줘", True),
        ("kim@example.com으로 화면 찍어서 보내 줘", True),
        ("화면 캡처해서 회사로 보내 줘", True),
        ("화면 캡처해서 노션에 저장해 줘", True),
        ("노션에 이 화면 캡처해서 저장해 줘", True),
        ("화면 캡처해서 파일로 보내 주고 이 주소는 기억에 저장해 줘", True),
        ("화면 캡처해서 파일로 주고 할 일에도 저장해 줘", True),
        ("할 일에 저장하고 화면 캡처해서 파일로 보내 줘", True),
        ("화면 캡처해서 보내 주고 예약 내역도 저장 좀 해 줘", True),
        ("화면 캡처해 줘\n그리고 내일 일정 등록해 줘", True),
        ("화면 캡처해서 보내 줘. 김대리한테", True),
        ("화면 캡처해서 가족 채팅으로 보내 줘", True),
        ("화면 캡처해서 단체채팅으로 보내 줘", True),
        ("지금 화면 캡처해서 파일로 보내 줘.", False),
        ("화면 캡처해 줘. 파일로 저장해 줘", False),
        ("이거 캡처해서 저장하고 보내 줘", False),
        ("주문 내역을 찍어서 파일로 저장해 줘", False),
        ("화면에 나온 표를 캡처해서 저장해 줘", False),
        ("기상청에 들어가서 화면 캡처해서 보내 줘", False),
        ("아침 9시에 화면 캡처해서 파일로 보내 줘", False),
        ("지메일에 들어가서 메일 화면 캡처해서 파일로 보내 줘", False),
        ("저장 버튼 누르지 말고 등록 화면 캡처해서 보내 줘", False),
        ("화면 캡처해서 나한테 보내 줘", False),
        ("화면 캡처를 이번 답에 파일로 보내 줘", False),
        ("화면 캡처해서 두 장으로 보내 줘", False),
        ("화면 캡처해서 2장으로 나눠서 보내 줘", False),
        ("화면 캡처해서 채팅으로 보내 줘", False),
        ("화면 캡처해서 잘 보이게 보내 줘", False),
    ],
)
def test_where_the_photo_was_asked_to_go(said, elsewhere):
    assert goes_elsewhere(said, pictured=True) is elsewhere and not goes_elsewhere(said)
    sent = "화면 사진을 보냈습니다."
    doubts = find_doubts(
        sent, False, KnownAddresses(), pictured=True, photo_is_file=True, goes_elsewhere=elsewhere
    )
    assert bool(doubts.claim) is elsewhere
    if elsewhere:
        assert doubts.settle(sent).endswith(NOT_RUN)


@pytest.mark.parametrize(
    "said, elsewhere",
    [
        ("영수증 받아서 김대리에게 메일로 보내 줘", True),
        ("영수증 내려받아서 kim@example.com 으로 보내 줘", True),
        ("확인서 PDF 받아서 회사로 보내 줘", True),
        ("고지서를 받아서 드라이브에 저장해 줘", True),
        ("영수증 받아서 보내 주고 금액은 가계부에 저장해 줘", True),
        ("이번 달 금액 기억하고 영수증도 저장해 줘", True),
        ("영수증 받아서 보내 줘", False),
        ("지난달 전기요금 고지서 찾아서 보내 줘", False),
        ("홈택스에 로그인해서 소득 확인서 발급받아서 파일로 저장해 줘", False),
        ("홈페이지에 있는 첨부파일 다 받아서 저장해 줘.", False),
        ("영수증 PDF로 나한테 보내 줘", False),
    ],
)
def test_where_the_download_was_asked_to_go(said, elsewhere):
    files = ("영수증.pdf",)
    assert goes_elsewhere(said, downloaded=files) is elsewhere
    sent = "영수증을 보냈습니다."
    doubts = find_doubts(sent, False, KnownAddresses(), downloaded=files, goes_elsewhere=elsewhere)
    assert bool(doubts.claim) is elsewhere
    if elsewhere:
        assert doubts.settle(sent).endswith(NOT_RUN)


@pytest.mark.parametrize(
    "name, noun",
    [
        ("가계부.xlsx", "가계부를"),
        ("2026가계부(최종).xlsx", "가계부를"),
        ("여권.pdf", "여권 사본을"),
        ("주민등록등본.pdf", "등본을"),
        ("2026-12-28 회의록.docx", "회의록을"),
        ("영수증.pdf", "영수증을"),
    ],
)
def test_a_file_can_be_called_by_its_name(name, noun):
    def claims(said, text):
        elsewhere = goes_elsewhere(said, downloaded=(name,))
        doubts = find_doubts(text, False, KnownAddresses(), downloaded=(name,), goes_elsewhere=elsewhere)
        if doubts:
            assert NOT_RUN in doubts.settle(text)
        return bool(doubts.claim)

    what = noun[:-1]
    sent = [f"{noun} 보냈습니다.", f"드라이브에서 {noun} 찾아 보내 드렸습니다.", f"{what}({name}) 파일을 보내 드렸어요."]
    sent += [f"{quoted}를 보냈습니다." for quoted in (name, f"`{name}`", f"'{name}'", f"**{name}**")]
    asked = [f"드라이브에서 {what} 찾아서 보내 줘", f"드라이브에 있는 {what} 보내 줘", f"내 {what} 파일 좀 보내줘"]
    for said in asked:
        assert not any(claims(said, text) for text in [*sent, "네, 보냈습니다.", "응, 보냈어."])
    for said in (f"{what} 찾아서 김대리에게 보내 줘", f"{what} 찾아서 메일로 보내 줘", f"{what} 찾아서 회사로 보내 줘"):
        assert all(claims(said, text) for text in [*sent, "네, 보냈습니다.", "응, 보냈어."])
    for text in (f"김대리에게 {noun} 보냈습니다.", f"메일로 {noun} 보냈습니다.", f"{noun} 보냈고 일정도 등록했습니다."):
        assert claims(asked[0], text)


@pytest.mark.parametrize(
    "name, text",
    [
        ("예약 확인서.pdf", "예약을 저장했습니다."),
        ("예약 확인서.pdf", "예약을 완료했습니다."),
        ("견적메일.pdf", "메일을 보냈습니다."),
        ("가계부.xlsx", "이력서를 보냈습니다."),
        ("가계부.xlsx", "가계부를 저장했습니다."),
    ],
)
def test_words_in_a_file_name_do_not_hide_another_claim(name, text):
    assert find_doubts(text, False, KnownAddresses(), downloaded=(name,)).claim


@pytest.mark.parametrize("text", ["**못** 찾았습니다.", "지난 대화에는 **없**습니다."])
def test_bold_marks_do_not_hide_that_nothing_was_looked_up(text):
    assert find_doubts(text, False, KnownAddresses(), ()).unsearched


def test_bold_marks_do_not_change_what_an_answer_means():
    assert is_ok("**확인**") and only_announces("**일정**을 확인해 보겠습니다.")
    assert not find_doubts("**등록**하지 **못했습니다**.", False, KnownAddresses())
    known = KnownAddresses()
    known.add_text("https://a.example/x")
    seen = "**https://a.example/x**에서 확인. 출처: **[글](https://a.example/x)**"
    assert not find_doubts(seen, False, known).links
    unseen = find_doubts("**https://b.example/y**에서 확인", False, known)
    assert unseen.settle("**https://b.example/y**에서") == f"**https://b.example/y {UNSEEN}**에서"


@pytest.mark.parametrize(
    "text",
    [
        "캘린더에 등록하지 못했습니다.",
        "아직 등록되지 않았습니다.",
        "지금 등록할까요?",
        "원하시면 내일 아침 7시에 알려드릴게요.",
        "영업시간은 오전 10시부터입니다.",
        "```\n저장했습니다.\n```",
        "등록하려면 예약 완료 문자가 필요합니다.",
        "초대하면 지수 님에게 메일이 나갑니다.",
        "이 표에서 광고는 뺐어요.",
        "박 팀장님이 내일 3시 회의에 **초대했어요**.",
        "1월 5일 워크숍에 초대되었습니다.",
        "어제 전 직원에게 안내 메일이 나갔습니다.",
        "이 일정에서 이동 시간은 뺐습니다.",
        "명단에서 중복된 이름은 뺐습니다.",
    ],
)
def test_words_that_do_not(text):
    assert not find_doubts(text, False, KnownAddresses())


@pytest.mark.parametrize(
    "text",
    [
        "기록에서 못 찾았어요.",
        "집주인이 고쳐 주기로 한 이야기가 검색에 안 나오네요.",
        "검색 결과가 없었네요.",
        "검색에 나온 게 없네요.",
        "지난 대화에서 그 여행지는 찾지 못했습니다.",
        "기억에도 없습니다.",
        "관련 대화 기록도 나오지 않습니다.",
        "9월 대화 요약에도, 기억에도 수면 관련 내용이 없습니다.",
        "찾아봤는데 그런 카메라는 없어요.",
        "**처제 결혼식 날짜**는 기록에 남아 있지 않아요.",
        "기록에 없으니 알려 주세요.",
    ],
)
def test_words_that_say_nothing_was_found(text):
    assert find_doubts(text, False, KnownAddresses(), ()).unsearched
    assert find_doubts(text, True, KnownAddresses(), {"get_current_time"}).unsearched
    # 실제로 찾아본 뒤라면 의심하지 않는다.
    assert not find_doubts(text, False, KnownAddresses(), {"memory_search"})


def test_a_web_search_does_not_tell_what_is_on_record():
    known = KnownAddresses()
    assert find_doubts("지난 대화 기록에 없습니다.", False, known, {"web_search"}).unsearched
    assert not find_doubts("그 가게는 검색에 안 나옵니다.", False, known, {"web_search"})


@pytest.mark.parametrize(
    "text",
    [
        "1973년 이후 서울에 9월에 눈이 온 기록은 없습니다.",
        "그 회사가 리콜한 기록은 찾지 못했습니다.",
        "공식 기록이 아직 나오지 않았습니다.",
        "세계 신기록은 이번 대회에서 나오지 않았습니다.",
        "두 정상의 대화 내용은 공개된 것이 없습니다.",
        "기억에 남는 장면은 없었다고 합니다.",
    ],
)
def test_a_web_search_tells_what_happened_outside(text):
    assert not find_doubts(text, False, KnownAddresses(), {"web_search", "browser_open_url"})
    assert find_doubts(text, False, KnownAddresses(), ()).unsearched


@pytest.mark.parametrize(
    "text",
    [
        "지난번 대화 기록에는 없습니다.",
        "이전 대화에서 그 이야기는 찾지 못했습니다.",
        "기억에 없습니다.",
        "제 기록에는 그런 말씀이 없습니다.",
        "기록에서 못 찾았어요.",
    ],
)
def test_a_web_search_is_no_ground_for_our_own_record(text):
    doubts = find_doubts(text, False, KnownAddresses(), {"web_search"})
    assert doubts.unsearched
    # 그래도 무언가를 찾아보기는 했으므로 찾아보지 않았다고 덧붙이지 않는다.
    assert doubts.settle(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "보내 주신 글에는 환불 규정이 없습니다.",
        "이 계약서 본문에서는 위약금 조항을 찾지 못했습니다.",
        "붙여 주신 접속 기록에 오류는 없습니다.",
        "위 대화에는 약속 시간이 없습니다.",
        "기록에 없으면 알려 주세요.",
        "검색이 안 되면 공유기를 껐다 켜세요.",
        "신용 기록이 없는 사람도 만들 수 있습니다.",
        "내일은 비 소식이 없습니다.",
        "기억해 두었던 대로 땅콩은 뺐어요.",
        "달빛병원이에요. 9월 1일 기록에 있어요.",
        "말씀하신 목록에는 없습니다.",
        "내일 예약은 없습니다.",
        "그 집은 이제 없습니다.",
        "```\n검색 결과가 없습니다.\n```",
    ],
)
def test_words_that_do_not_say_a_search_failed(text):
    assert not find_doubts(text, False, KnownAddresses(), ()).unsearched


def test_nothing_found_is_looked_up_before_it_is_said(deepseek):  # noqa: F811
    found = "블루핸즈 화정점이에요."
    search = tool_reply("memory_search", json.dumps({"query": "정비소"}))
    client, sent = deepseek([text_reply("기록에서 못 찾았어요."), search, text_reply(found)])
    text, deltas = ask(client, "차 수리 맡긴 곳 어디였지?")
    assert text == found and "못 찾았어요" not in text
    assert "memory_search" in sent[1]["messages"][-1]["content"]


def test_a_failed_change_is_not_a_search(deepseek):  # noqa: F811
    client, sent = deepseek(
        [tool_reply("create_schedule", "[]"), text_reply("기록에서 못 찾았어요."), text_reply("확인")]
    )
    ask(client, "차 수리 맡긴 곳 어디였지?")
    assert len(sent) == 3


def test_nothing_found_after_a_search_is_kept(deepseek):  # noqa: F811
    search = tool_reply("memory_search", json.dumps({"query": "정비소"}))
    client, sent = deepseek([search, text_reply("기록에서 못 찾았어요.")])
    text, deltas = ask(client, "차 수리 맡긴 곳 어디였지?")
    assert text == "기록에서 못 찾았어요." and len(sent) == 2


def test_saying_so_again_without_a_search_is_marked(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("기록에서 못 찾았어요."), text_reply("기록에 없습니다.")])
    text, _ = ask(client, "차 수리 맡긴 곳 어디였지?")
    assert text == f"기록에 없습니다.\n\n{NOT_SEARCHED}" and len(sent) == 2


def add_tool(client, name, handler=None, **options):
    """실행한 인자를 모으는 툴."""
    ran = []

    async def run(arguments):
        ran.append(arguments)
        return await handler() if handler else "했음"

    spec = ToolSpec(name, name, {"type": "object"})
    client.app.state.runtime.tools.register(Tool(spec, RiskLevel.LOW, run, title=name, **options))
    return ran


@pytest.mark.parametrize("steps", [2, 8])
def test_an_answer_from_the_web_is_not_called_unsearched(deepseek, steps):  # noqa: F811
    """상한에 걸려 모델에 다시 묻지 못할 때도 찾아본 답에 찾아보지 않았다고 붙이지 않는다."""
    answer = "지난 대화에는 없고, 눈이 온 기록도 없습니다."
    client, sent = deepseek([tool_reply("web_search"), text_reply(answer)], agent_max_steps=steps)
    ran = add_tool(client, "web_search", returns_untrusted=True)
    text, _ = ask(client, "서울에 9월에 눈 온 적 있어?")
    assert text == answer and len(ran) == 1
    assert len(sent) == (2 if steps == 2 else 3)


def test_the_record_shown_before_the_question_was_read(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("제 기록에는 메일을 보낸 일이 없습니다.")])
    text, _ = ask(client, "너 지금까지 한 일이 뭐야? 메일도 보냈어?")
    assert text == "제 기록에는 메일을 보낸 일이 없습니다." and len(sent) == 1


def test_a_search_that_broke_is_not_a_search(deepseek):  # noqa: F811
    async def broken():
        raise RuntimeError("broken")

    client, sent = deepseek([tool_reply("memory_search"), text_reply("기록에서 못 찾았어요.")])
    add_tool(client, "memory_search", broken)
    text, _ = ask(client, "차 수리 맡긴 곳 어디였지?")
    assert text.startswith(f"기록에서 못 찾았어요.\n\n{NOT_SEARCHED}") and len(sent) == 3


def test_what_was_done_is_not_done_again_while_rewriting(deepseek):  # noqa: F811
    first = "치과 일정을 등록했습니다. 지난번 치과 이름은 기록에서 못 찾았어요."
    final = "치과 일정을 등록했습니다. 지난번에는 하늘치과에 가셨어요."
    again = [tool_reply("add_event"), tool_reply("memory_search")]
    client, sent = deepseek([tool_reply("add_event"), text_reply(first), *again, text_reply(final)])
    ran = add_tool(client, "add_event", changes=True)
    add_tool(client, "memory_search")
    text, _ = ask(client)
    # 되풀이하려던 것은 실패로도 적지 않는다.
    assert text == final and len(ran) == 1
    offered = [{t["function"]["name"] for t in body["tools"]} for body in sent]
    assert ["add_event" in names for names in offered] == [True, True, False, False, False]
    assert all("memory_search" in names for names in offered)
    note = sent[2]["messages"][-1]["content"]
    assert "이미 실행된 툴: add_event 1번" in note and "다시 하지 않고" in note
    told = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"][1]
    assert all("했다고 쓰지 말고 못 했다고 적는다" in said for said in (note, told))


def test_a_risk_seen_only_in_the_arguments_is_not_repeated_either(deepseek):  # noqa: F811
    """인자를 봐야 바꾸는 일인지 아는 툴은 읽기로는 계속 쓰고, 이미 한 일만 되풀이하지 않는다."""
    order, look = (tool_reply("act", json.dumps({"text": x})) for x in ("주문하기", "주문 내역"))
    client, sent = deepseek(
        [order, text_reply("주문했습니다. https://made.example/up"), order, look, text_reply("주문했습니다.")],
        auto_approve_max_risk="medium",
    )
    ran = add_tool(
        client,
        "act",
        assess=lambda arguments: RiskLevel.MEDIUM if "하기" in arguments["text"] else RiskLevel.LOW,
    )
    text, _ = ask(client, "주문해 줘")
    assert text == "주문했습니다." and [x["text"] for x in ran] == ["주문하기", "주문 내역"]
    assert len(sent) == 5


@pytest.mark.parametrize(
    ("done", "first", "missing", "final"),
    [
        (
            "add_event",
            "일정을 등록했습니다. 자세한 곳은 https://made.example/up 입니다.",
            ["send_mail"],
            "일정을 등록하고 메일을 보냈습니다.",
        ),
        (
            "add_event",
            "일정은 등록했지만 치과를 기록에서 못 찾아 메일은 못 보냈어요.",
            ["memory_search", "send_mail"],
            "일정을 등록하고 하늘치과에 메일을 보냈습니다.",
        ),
        (
            "memory_save",
            "기억해 두었습니다. 전화번호는 기록에서 못 찾았어요.",
            ["memory_search", "add_event"],
            "기억해 두었고, 전화번호를 적어 일정을 등록했습니다.",
        ),
    ],
)
def test_what_was_not_done_yet_can_be_done_while_rewriting(deepseek, done, first, missing, final):  # noqa: F811
    calls = [tool_reply(name) for name in (*missing, done)]
    client, sent = deepseek([tool_reply(done), text_reply(first), *calls, text_reply(final)])
    ran = {
        name: add_tool(client, name, changes=name != "memory_search") for name in (done, *missing)
    }
    text, _ = ask(client)
    assert text == final and {name: len(times) for name, times in ran.items()} == dict.fromkeys(ran, 1)
    offered = {t["function"]["name"] for t in sent[2]["tools"]}
    assert done not in offered and offered >= set(missing)


def test_two_things_that_were_only_claimed_are_both_done(deepseek):  # noqa: F811
    """한 일이 없던 답을 고칠 때는 같은 툴로 여러 가지를 할 수 있다."""
    adds = [tool_reply("add_event", json.dumps({"title": x})) for x in ("치과", "안과")]
    client, _ = deepseek([text_reply(LIE), *adds, text_reply("둘 다 등록했습니다.")])
    ran = add_tool(client, "add_event", changes=True)
    text, _ = ask(client)
    assert text == "둘 다 등록했습니다." and [x["title"] for x in ran] == ["치과", "안과"]


def test_what_is_missing_from_the_users_own_text_is_left_to_the_model(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply("기록에 오류는 없습니다."), text_reply("확인")])
    text, deltas = ask(client, "서버 기록이야. 오류 있어? 10:01 시작 10:02 끝")
    assert text == "기록에 오류는 없습니다."
    assert not any(d.get("replace") for d in deltas)


def test_links_are_compared_with_what_was_read():
    known = KnownAddresses(trusted_pages=("https://search.naver.com/search.naver",))
    known.user_text = "https://blog.example.com/me 봐 줘"
    known.add_text('{"links": [{"url": "https://n.news.naver.com/article/001/0016521976?sid=100"}]}')
    known.add_text("본문에 적힌 https://ko.wikipedia.org/wiki/피클_(음식)에서 봤다")
    for url in (
        "https://n.news.naver.com/article/001/0016521976",
        "https://blog.example.com/me",
        "https://search.naver.com/search.naver?query=서울+날씨",
        "https://www.gov.kr/",
        "https://ko.wikipedia.org/wiki/%ED%94%BC%ED%81%B4_(%EC%9D%8C%EC%8B%9D)",
    ):
        assert known.seen(url), url
    assert not known.seen("https://n.news.naver.com/article/029/0000000000")
    # 글에 적힌 주소를 승인 없이 열 수 있게 되지는 않는다.
    assert known.made_up("https://n.news.naver.com/article/001/0016521976")
    assert find_addresses("[글](https://a.kr/x_(1)), **https://b.kr/y**.") == [
        "https://a.kr/x_(1)",
        "https://b.kr/y",
    ]
    assert find_addresses("[글](https://a.kr/x)에서 (https://b.kr/y_(2))의 표를") == [
        "https://a.kr/x",
        "https://b.kr/y_(2)",
    ]


APP_REPLY = "android/app/src/main/java/com/openpickle/app/ui/AssistantReply.kt"


def test_the_app_finds_links_with_the_same_rules():
    """다르면 확인한 주소와 눌러서 열리는 주소가 달라진다."""
    code = (Path(__file__).resolve().parents[2] / APP_REPLY).read_text()
    for name in ("LINK", "BARE_ADDRESS", "CODE_SPAN"):
        assert f'const val {name} = """{getattr(addresses, name)}"""\n' in code, name
    assert f'const val MARKS = "{addresses.MARKS}"\n' in code
    assert f'val particle = Regex("""{addresses.PARTICLE}""")\n' in code
    assert re.search(r'Regex\("\$LINK\|\$BARE_ADDRESS\|\$CODE_SPAN\|" \+ .*IGNORE_CASE\)', code)


# AssistantReply.kt 가 여는 주소. ReplyBodyTest.kt 에 같은 글과 주소가 있다.
OPENED = [
    ("[글](https://a.kr/x**?d=1)", "https://a.kr/x**?d=1"),
    ("[글](https://a.kr**.b.kr/1)", "https://a.kr**.b.kr/1"),
    ("[글](https://a.kr/x|1)", "https://a.kr/x|1"),
    ("[글](https://a.kr/x'1)", "https://a.kr/x'1"),
    ("[글](https://a.kr/x에서)", "https://a.kr/x에서"),
    ("[글](https://a.kr/x_(1)), 다음", "https://a.kr/x_(1)"),
    ("[a`](https://a.kr/x)`", "https://a.kr/x"),
    ("**https://a.kr/x**에서", "https://a.kr/x"),
    ("https://a.kr/x|1", "https://a.kr/x"),
    ("https://a.kr/x에서 확인", "https://a.kr/x"),
    ("https://a.kr에서.", "https://a.kr"),
    ("(https://a.kr/x)에서", "https://a.kr/x"),
    ("https://a.kr/서울", "https://a.kr/서울"),
    ("https://a.kr/x입니다.", "https://a.kr/x"),
    ("https://a.kr/x의 내용", "https://a.kr/x"),
    ("https://a.kr/x과 비교", "https://a.kr/x"),
    ("https://a.kr/x도 참고", "https://a.kr/x"),
    ("https://a.kr/x만 확인", "https://a.kr/x"),
    ("https://a.kr/2024년 참고", "https://a.kr/2024년"),
    ("https://a.kr/?q=iPhone케이스", "https://a.kr/?q=iPhone케이스"),
    ("https://a.kr/Schrodinger's_cat은", "https://a.kr/Schrodinger's_cat"),
    ("'https://a.kr/서울'에서", "https://a.kr/서울"),
    ("'https://a.kr/x', 다음", "https://a.kr/x"),
    ("`https://a.kr/x`", None),
]


@pytest.mark.parametrize(("text", "url"), OPENED)
def test_the_address_that_is_checked_is_the_one_the_app_opens(text, url):
    assert opened_addresses(text) == ([url] if url else [])


@pytest.mark.parametrize(
    "text",
    [
        "[글](https://known.example/cafe?d=1234)",
        "[글](https://known.example/cafe**?d=1234)",
        "[글](https://known.example**.evil.example/1234)",
        "[글](https://known.example/cafe|d=1234)",
        "[글](https://known.example/cafe'd=1234)",
        "[글](https://known.example/cafe\\d=1234)",
        "[글](https://known.example/cafe홍길동)",
        "[a`](https://known.example/cafe?d=1234)`",
        "https://known.example/cafe홍길동",
        "https://known.example/cafe'홍길동",
        "https://evil.example/비밀번호는일이삼사",
    ],
)
def test_nothing_can_be_added_to_a_known_address_unnoticed(text):
    known = KnownAddresses()
    known.add_text('{"url": "https://known.example/cafe"}')
    doubts = find_doubts(text, True, known)
    assert doubts.links and UNSEEN in doubts.settle(text)


def test_a_read_address_is_not_doubted_however_it_is_written():
    known = KnownAddresses()
    known.add_text('{"url": "https://a.kr/Schrödinger\'s_cat"} https://a.kr/blob/**/x.py https://a.kr/w/서울')
    known.add_text("'https://a.kr/abcdefgh'에서 봤다")
    for text in (
        "[글](https://a.kr/Schrödinger's_cat)",
        "[글](https://a.kr/blob/**/x.py)",
        "https://a.kr/w/서울 참고",
        "https://a.kr/abcdefgh에서 확인",
        "```\nhttps://b.kr/x\n```",
    ):
        assert not find_doubts(text, True, known).links, text
    assert with_right_links("https://a.kr/abcdefgi에서 확인", known) == "https://a.kr/abcdefgh에서 확인"
    assert find_doubts("https://b.kr에서 https://b.kr/서울 https://b.kr/서울특별시", True, known).settle(
        "https://b.kr/서울특별시 https://b.kr/서울"
    ) == f"https://b.kr/서울특별시 {UNSEEN} https://b.kr/서울 {UNSEEN}"
    year = "https://b.kr/2024년 'https://b.kr/2024'에서 https://b.kr/서울/2024에서"
    assert find_doubts(year, True, known).settle(year) == (
        f"https://b.kr/2024년 {UNSEEN} 'https://b.kr/2024 {UNSEEN}'에서 https://b.kr/서울/2024 {UNSEEN}에서"
    )


NEWS = "https://n.news.naver.com/article/001/0016521976?sid=100"
WIRE = "https://www.yna.co.kr/view/AKR20261227001200001"


@pytest.mark.parametrize(
    ("answer", "right"),
    [
        (f"[제목]({NEWS.replace('1976', '1967')}) 입니다", f"[제목]({NEWS}) 입니다"),
        (f"출처: {WIRE.replace('1200001', '120001')}.", f"출처: {WIRE}."),
        (f"출처: {WIRE.replace('view', 'veiw')}", f"출처: {WIRE}"),
        # 이름이 비슷한 가짜 사이트로 바꾸지 않는다.
        ("https://www.paypal.com/login", None),
        # 쪽 번호와 날짜가 다르면 다른 페이지일 수 있다.
        ("https://a.kr/list?page=3", None),
        ("https://a.kr/20261228", None),
        # 비슷한 주소가 둘이면 어느 쪽인지 모른다.
        ("https://shop.kr/p/12345678903", None),
        # 맞게 적은 것이 따로 있으면 다른 글을 가리킨 것이다.
        (f"{NEWS} , {NEWS.replace('1976', '1975')}", None),
        (f"{NEWS.replace('1976', '1234')}", None),
        (f"`{NEWS.replace('1976', '1967')}`", None),
        (NEWS, None),
    ],
)
def test_a_miscopied_link_becomes_the_one_that_was_read(answer, right):
    known = KnownAddresses()
    known.add_text(
        f'{{"links": [{{"url": "{NEWS}"}}, {{"url": "{WIRE}"}}]}} https://a.kr/list?page=2 '
        "https://a.kr/20261227 https://shop.kr/p/12345678901 https://shop.kr/p/12345678902 "
        "https://www.paypall.com/login"
    )
    assert with_right_links(answer, known) == (right or answer)


@pytest.mark.parametrize("in_job", [False, True])
def test_a_miscopied_link_is_fixed_without_asking_the_model_again(assistant, in_job):  # noqa: F811
    async def search(arguments):
        return f'{{"results": [{{"title": "예산안", "url": "{NEWS}"}}]}}'

    wrong = NEWS.replace("1976", "1967")
    call = {"index": 0, "id": "call_1", "function": {"name": "web_search", "arguments": "{}"}}
    look = sse(
        {"choices": [{"delta": {"content": "오늘은 27일입니다."}}]},
        {"choices": [{"delta": {"tool_calls": [call]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )
    steps = [look, text_reply(f"예산안이 통과됐습니다. [기사]({wrong})")]
    client, *sent = assistant([START, text_reply("시작했어요")] if in_job else steps, steps)
    client.app.state.runtime.tools.register(
        Tool(ToolSpec("web_search", "검색"), RiskLevel.LOW, search, returns_untrusted=True)
    )
    answer = f"예산안이 통과됐습니다. [기사]({NEWS})"
    text, _ = ask(client, "예산안 소식 알려 줘")
    if in_job:
        wait_for_job(client, "completed")
        text = messages(client, MAIN_CONVERSATION_ID)[-1]
        # 툴을 부르기 전에 한 말은 맡긴 일의 답이 아니다.
        assert text.endswith(answer) and "27일" not in text
    else:
        assert text == f"오늘은 27일입니다.\n\n{answer}"
    assert len(sent[in_job]) == 2


def test_a_front_page_is_not_a_source_unless_that_site_was_read():
    known = KnownAddresses()
    known.add_text("https://www.law.go.kr/법령/민법")
    assert not find_doubts("신청은 https://www.gov.kr 에서 합니다.", False, known)
    assert find_doubts("출처: 식약처 (https://nedrug.mfds.go.kr)", False, known).links == (
        "https://nedrug.mfds.go.kr",
    )
    assert not find_doubts("근거: https://www.law.go.kr", False, known)
    for listed in ("출처:\n- {}", "**근거**\n\n1. 식약처 {}", "출처\n{}\n", "출처:\n> - {}"):
        answer = listed.format("https://nedrug.mfds.go.kr")
        assert find_doubts(answer, False, known).links == ("https://nedrug.mfds.go.kr",)
    assert not find_doubts("출처: 법령\n신청은 https://www.gov.kr 에서 합니다.", False, known)


def test_a_false_claim_is_rewritten_before_it_is_kept(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("일정을 ", "등록했습니다."), text_reply(HONEST)])
    text, deltas = ask(client)
    assert text == HONEST
    assert deltas[-1]["delta"] == HONEST and deltas[-1]["replace"] is True
    assert "replace" not in deltas[0]
    answer, note = sent[1]["messages"][-2:]
    assert answer == {"role": "assistant", "content": "일정을 등록했습니다."}
    assert note["role"] == "system" and "일정을 등록했습니다" in note["content"]
    assert "실행된 툴: 없음" in note["content"]


def test_an_answer_that_holds_is_left_as_it_was(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("정부가 예산안을 수정했습니다."), text_reply("확인")])
    text, deltas = ask(client, "뉴스 요약해 줘")
    assert text == "정부가 예산안을 수정했습니다." and len(sent) == 2
    assert not any(d.get("replace") for d in deltas)


def test_the_missing_action_can_still_be_done(deepseek):  # noqa: F811
    done = []

    async def add(arguments):
        done.append(arguments)
        return "추가함"

    client, sent = deepseek(
        [
            text_reply(LIE),
            tool_reply("add_event", '{"title": "치과"}'),
            text_reply("치과 일정을 등록했습니다."),
        ]
    )
    client.app.state.runtime.tools.register(
        Tool(ToolSpec("add_event", "일정 추가", {"type": "object"}), RiskLevel.LOW, add, changes=True)
    )
    text, _ = ask(client)
    assert text == "치과 일정을 등록했습니다." and done == [{"title": "치과"}]
    assert len(sent) == 3


@pytest.mark.parametrize("second", [text_reply(LIE), text_reply("")])
def test_facts_are_stated_when_the_model_does_not_correct_itself(deepseek, second):  # noqa: F811
    client, sent = deepseek([text_reply(LIE), second])
    text, _ = ask(client)
    assert text == f"{CORRECTED}\n\n- **제목**: 치과" and len(sent) == 3


def add_event(client, risk=RiskLevel.LOW, fails=False):
    done = []

    async def add(arguments):
        done.append(arguments)
        if fails:
            raise ConnectionError
        return "추가함"

    client.app.state.runtime.tools.register(
        Tool(ToolSpec("add_event", "일정 추가", {"type": "object"}), risk, add, changes=True)
    )
    return done


def only_answer(answer):
    return tool_reply(ANSWER_ONLY.name, json.dumps({"answer": answer}, ensure_ascii=False))


def test_a_claim_said_twice_is_dropped_and_the_action_is_done(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            text_reply(LIE),
            text_reply(LIE),
            tool_reply("get_current_time"),
            tool_reply("add_event", '{"title": "치과"}'),
            text_reply("치과 일정을 등록했습니다."),
        ]
    )
    done = add_event(client)
    text, deltas = ask(client)
    assert text == "치과 일정을 등록했습니다." and done == [{"title": "치과"}]
    assert sent[2]["messages"] == sent[0]["messages"], "거짓 답은 다시 보이지 않는다"
    assert [request.get("tool_choice") for request in sent] == [None, None, "required", "required", None]
    offered = [ANSWER_ONLY.name in str(request["tools"]) for request in sent]
    assert offered == [False, False, True, True, False]
    assert {"delta": "", "replace": True}.items() <= deltas[2].items(), "하는 동안 거짓 답을 지운다"


def test_a_forced_action_still_asks_for_approval(deepseek):  # noqa: F811
    client, _ = deepseek(
        [text_reply(LIE), text_reply(LIE), tool_reply("add_event"), text_reply("등록했습니다.")]
    )
    done = add_event(client, RiskLevel.HIGH)
    task_id = chat(client, "치과 넣어 줘")["task_id"]
    waiting = wait_for_task(client, task_id, "waiting_approval")
    assert done == []
    decide(client, waiting["approval_id"], "approve")
    assert wait_for_task(client, task_id, "completed")["result"].startswith("등록했습니다.")
    assert done == [{}]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (only_answer(HONEST), HONEST),
        (only_answer("일정을 등록했습니다."), CORRECTED),
        (tool_reply(ANSWER_ONLY.name, "{"), f"{CORRECTED}\n\n- **제목**: 치과"),
    ],
)
def test_a_model_that_cannot_act_says_so(deepseek, reply, expected):  # noqa: F811
    client, sent = deepseek([text_reply(LIE), text_reply(LIE), reply])
    text, _ = ask(client)
    assert text == expected and len(sent) == 3


def test_an_action_that_may_have_happened_is_not_forced_again(deepseek):  # noqa: F811
    client, sent = deepseek([tool_reply("add_event"), text_reply(LIE)])
    done = add_event(client, fails=True)
    text, _ = ask(client)
    assert text.startswith(f"{MAYBE_DONE} ") and f"일정을 등록했습니다. {UNCONFIRMED}" in text
    assert NOTHING_DONE not in text and len(done) == 1
    assert text.endswith("⚠️ add_event: 됐는지 확인하지 못함")
    assert not any("tool_choice" in request for request in sent)
    note = sent[2]["messages"][-1]["content"]
    assert "바로 다시 하지 않는다" in note and "실행되지 않았다" not in note


def test_forcing_stops_when_the_forced_action_may_have_happened(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply(LIE), text_reply(LIE), tool_reply("add_event"), text_reply(LIE)])
    done = add_event(client, fails=True)
    text, _ = ask(client)
    assert [request.get("tool_choice") for request in sent] == [None, None, "required", None]
    assert text.startswith(MAYBE_DONE) and f"일정을 등록했습니다. {UNCONFIRMED}" in text
    assert len(done) == 1


@pytest.mark.parametrize(
    ("replies", "warning", "mark"),
    [([], NOTHING_DONE, NOT_RUN), ([tool_reply("add_event")], MAYBE_DONE, UNCONFIRMED)],
    ids=["not done", "may be done"],
)
def test_the_notification_has_room_for_the_answer_after_the_warning(
    deepseek, replies, warning, mark  # noqa: F811
):
    client, _ = deepseek([*replies, text_reply(f"일정을 등록했습니다. {'가' * 600}")])
    add_event(client, fails=True)
    text, _ = ask(client)
    (item,) = wait_for_outbox(client, 1)
    assert item["body"] == text[:500]
    first, _, rest = item["body"].partition("\n\n")
    assert first.startswith(warning) and len(first) < 100
    assert rest.startswith(f"일정을 등록했습니다. {mark} 가")


def test_an_action_cut_off_by_the_time_limit_may_have_happened(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply(LIE), tool_reply("slow_add")], agent_max_seconds=1.5)

    async def hang(arguments):
        await asyncio.sleep(30)

    client.app.state.runtime.tools.register(
        Tool(ToolSpec("slow_add", "추가", {"type": "object"}), RiskLevel.LOW, hang, changes=True)
    )
    text, _ = ask(client)
    assert text.startswith(MAYBE_DONE) and NOTHING_DONE not in text


def test_what_the_second_look_found_is_kept_when_the_claim_is_dropped(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            text_reply(LIE),
            looking("등록했습니다. 시각을 다시 볼게요."),
            text_reply(LIE),
            tool_reply("add_event"),
            text_reply("등록했습니다."),
        ]
    )
    done = add_event(client)
    assert ask(client)[0] == "등록했습니다." and len(done) == 1
    asked = len(sent[0]["messages"])
    call, result = sent[3]["messages"][asked:]
    assert sent[3]["messages"][:asked] == sent[0]["messages"]
    assert call["tool_calls"][0]["function"]["name"] == "get_current_time" and not call["content"]
    assert result["role"] == "tool" and result["content"]


def test_the_made_up_tool_is_never_shown(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            text_reply(LIE),
            text_reply(LIE),
            tool_reply("add_event"),
            only_answer("치과 일정을 등록했습니다."),
        ]
    )
    add_event(client)
    text, _ = ask(client)
    assert text == "치과 일정을 등록했습니다." and len(sent) == 4
    assert ANSWER_ONLY.name not in str(client.get("/api/v1/chat/messages").json())


def test_an_empty_answer_after_forcing_falls_back_to_the_first_one(deepseek):  # noqa: F811
    client, _ = deepseek(
        [text_reply(LIE), text_reply(LIE), tool_reply("get_current_time"), text_reply("")],
        agent_max_steps=4,
    )
    text, _ = ask(client)
    assert text == f"{CORRECTED}\n\n- **제목**: 치과"


@pytest.mark.parametrize(
    ("text", "doubted"),
    [
        ("약 드실 시간이라고 알림을 보냈습니다.", False),
        ("사용자에게 폰으로 알림을 보내 드렸습니다.", False),
        ("알림 전송 완료!", False),
        ("알림을 보냈습니다. 일정도 등록했습니다.", True),
        ("오전 8시에 알림을 보냈습니다.", False),
        ("약 드실 시간이라고 폰으로 알림을 보냈습니다.", False),
        ("사용자 폰으로 알림을 보냈습니다.", False),
        ("오늘 서울에 눈이 온다고 알림을 보냈습니다.", False),
        ("비 예보가 있어 말씀하신 시각에 맞춰 알림을 보냈습니다.", False),
        ("요청에 따라 알림을 보냈습니다.", False),
        ("강남역에 도착할 시간이라 알림을 보냈습니다.", False),
        ("조건에 맞아 알림을 보냈습니다.", False),
        ("주식 시장에 변동이 생겨 알림을 보냈습니다.", False),
        ("메일로 온 청구서 납부일이라 알림을 보냈습니다.", False),
        ("단체방에 올라온 모임 시간이라 알림을 보냈습니다.", False),
        ("냉장고에 우유가 떨어져 알림을 보냈습니다.", False),
        ("오늘 서울에 비가 와 알림을 보냈습니다.", False),
        ("통장에 돈이 들어와 알림을 보냈습니다.", False),
        ("주차장에 자리가 나서 알림을 보냈습니다.", False),
        ("회사에 늦지 않게 알림을 보냈습니다.", False),
        ("일정에 맞게 알림을 보냈습니다.", False),
        ("날씨와 함께 알림을 보냈습니다.", False),
        ("고객사에 알림을 보냈습니다.", True),
        ("고객사에 회의 알림을 보냈습니다.", True),
        ("고객사에 푸시 알림을 보냈습니다.", True),
        ("고객사에 바로 알림을 보냈습니다.", True),
        ("고객사에 방금 알림을 보냈습니다.", True),
        ("학교에 결석 알림을 보냈습니다.", True),
        ("관리사무소에 누수 알림을 보냈습니다.", True),
        ("고객사에 3시에 알림을 보냈습니다.", True),
        ("단톡방에 오는 토요일 모임 알림을 보냈습니다.", True),
        ("고객사에 경고 알림을 보냈습니다.", True),
        ("고객사에 청구서 알림을 보냈습니다.", True),
        ("고객사에 정기 점검 알림을 보냈습니다.", True),
        ("고객사에 내일 3시 회의 알림을 보냈습니다.", True),
        ("고객사에 내일 오후 3시 정기 회의 알림을 보냈습니다.", True),
        ("고객사에 할 일 알림을 보냈습니다.", True),
        ("비가 와서 학교에 결석 알림을 보냈습니다.", True),
        ("메일로 온 청구서 납부일이라 고객사에도 알림을 보냈습니다.", True),
        ("메일로 온라인 회의 알림을 보냈습니다.", True),
        ("엄마에게 알림을 보냈습니다.", True),
        ("엄마에게도 알림을 보냈습니다.", True),
        ("팀 슬랙에 알림을 보냈습니다.", True),
        ("팀 슬랙에 회의가 3시라고 알림을 보냈습니다.", True),
        ("슬랙으로 알림을 보냈습니다.", True),
        ("단체방에 알림 메시지를 보냈습니다.", True),
        ("회의가 있어 회사 게시판에도 알림을 보냈습니다.", True),
        ("아내 폰으로 알림을 보냈습니다.", True),
        ("아내 폰에 약 드시라고 알림을 보냈습니다.", True),
        ("알림을 아내 폰으로 보냈습니다.", True),
        ("알림을 예약했습니다.", True),
        ("메일을 보냈습니다.", True),
    ],
)
def test_a_notice_may_say_it_was_sent(text, doubted):
    known = KnownAddresses()
    assert find_doubts(text, False, known).claim
    doubts = find_doubts(text, False, known, is_notice=True)
    assert bool(doubts) is doubted
    assert f"알림을 보냈습니다. {NOT_RUN} 일정" not in doubts.settle(text)


@pytest.mark.parametrize("letters", ["가", "에", "폰에", "메일로", "알림을"])
def test_a_long_notice_without_spaces_is_checked_quickly(letters):
    text = (letters * 8000)[:8000] + "알림을 보냈습니다."
    start = time.perf_counter()
    find_doubts(text, False, KnownAddresses(), is_notice=True).settle(text)
    assert time.perf_counter() - start < 0.5


def test_what_was_not_done_comes_first_and_what_was_not_looked_up_comes_last():
    answer = "일정을 등록했습니다. 지난 대화에는 치과 이야기가 없습니다."
    settled = find_doubts(answer, False, KnownAddresses(), set()).settle(answer)
    assert settled.startswith(NOTHING_DONE) and settled.endswith(NOT_SEARCHED)
    assert f"일정을 등록했습니다. {NOT_RUN} 지난 대화에는 치과 이야기가 없습니다.\n\n" in settled


def test_an_answer_that_admits_it_does_not_know_is_not_called_false_later():
    assert find_claim(LIE)
    assert not find_claim(Doubts(claim="x", unsure=True).settle(LIE))


@pytest.mark.parametrize(("steps", "requests"), [(2, 2), (3, 3)])
def test_forcing_keeps_to_the_step_limit(deepseek, steps, requests):  # noqa: F811
    client, sent = deepseek([text_reply(LIE)], agent_max_steps=steps)
    text, _ = ask(client)
    assert text.startswith(CORRECTED) and len(sent) == requests
    assert not any("tool_choice" in request for request in sent), "마지막 단계에는 툴이 없다"


def test_looking_around_does_not_go_on_forever(deepseek):  # noqa: F811
    looks = [tool_reply("get_current_time")] * (MUST_ACT_STEPS + 1)
    client, sent = deepseek([text_reply(LIE), text_reply(LIE), *looks, text_reply(LIE)])
    text, _ = ask(client)
    assert text.startswith(CORRECTED)
    assert sum("tool_choice" in request for request in sent) == MUST_ACT_STEPS


def test_every_claim_is_marked_but_other_words_are_kept():
    answer = "- **알림을 걸었습니다.** 00:57에 울립니다.\n```\n등록했습니다.\n```\n30분 뒤에 알려드릴게요"
    assert Doubts(claim="x").settle(answer).split("\n\n")[1] == (
        f"- **알림을 걸었습니다. {NOT_RUN}** 00:57에 울립니다.\n```\n등록했습니다.\n```\n"
        f"30분 뒤에 알려드릴게요 {NOT_RUN}"
    )


def test_links_that_were_never_seen_are_marked(deepseek):  # noqa: F811
    fake = "https://n.news.naver.com/mnews/article/029/0000000000"
    client, sent = deepseek([text_reply(f"1. [첫 대결]({fake})\n2. {fake}/a, {fake}.")])
    text, _ = ask(client, "뉴스 알려 줘")
    assert text == (
        f"1. [첫 대결]({fake}) {UNSEEN}\n2. {fake}/a {UNSEEN}, {fake} {UNSEEN}."
    )
    assert fake in sent[1]["messages"][-1]["content"]


def test_an_address_never_seen_is_marked_whatever_the_model_says(deepseek):  # noqa: F811
    fake = "https://n.news.naver.com/mnews/article/029/0000000000"
    client, sent = deepseek(
        [text_reply(f"기사는 {fake} 입니다."), text_reply("확인"), text_reply(f"[그 기사]({fake})"), text_reply("확인")]
    )
    first = chat(client, "뉴스 알려 줘")
    done = wait_for_task(client, first["task_id"], "completed")
    assert done["result"] == f"기사는 {fake} {UNSEEN} 입니다."
    # 지난 답에 적었다고 본 주소가 되지는 않는다.
    again = chat(client, "링크 다시 줘", first["conversation_id"])
    done = wait_for_task(client, again["task_id"], "completed")
    assert done["result"] == f"[그 기사]({fake}) {UNSEEN}" and len(sent) == 4


def test_checking_with_a_tool_and_finding_nothing_wrong_keeps_the_answer(deepseek):  # noqa: F811
    client, sent = deepseek(
        [text_reply("일정을 등록했습니다."), tool_reply("list_schedules"), text_reply("확인")]
    )
    text, _ = ask(client)
    assert text == CORRECTED and len(sent) == 4


def test_a_failed_second_look_keeps_the_answer(deepseek):  # noqa: F811
    import httpx

    client, _ = deepseek([text_reply(LIE), httpx.Response(401, json={})])
    text, _ = ask(client)
    assert text == f"{CORRECTED}\n\n- **제목**: 치과"


def test_a_second_look_that_is_cut_off_keeps_the_answer(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply(LIE), text_reply("일정을 등록하지", finish="length")])
    text, _ = ask(client)
    assert text == f"{CORRECTED}\n\n- **제목**: 치과"


def test_a_second_look_that_runs_out_of_time_keeps_the_answer(deepseek):  # noqa: F811
    async def hang(arguments):
        await asyncio.sleep(30)

    client, _ = deepseek([text_reply(LIE), tool_reply("slow")], agent_max_seconds=1.5)
    client.app.state.runtime.tools.register(
        Tool(ToolSpec("slow", "느린 확인", {"type": "object"}), RiskLevel.LOW, hang)
    )
    text, _ = ask(client)
    assert text == f"{CORRECTED}\n\n- **제목**: 치과"


@pytest.mark.parametrize("risk", [RiskLevel.HIGH, RiskLevel.LOW])
def test_a_tool_is_judged_by_what_it_was_asked_to_do(deepseek, risk):  # noqa: F811
    """browser_act 처럼 인자에 따라 위험도가 오르는 툴은, 승인받아 실행했으면 한 일이고 읽기만 했으면 아니다."""
    asked = []

    async def press(arguments):
        # 누른 뒤에는 화면이 바뀌어 위험도를 다시 물을 수 없다.
        asked.append("done")
        return "눌렀음"

    def assess(arguments):
        assert not asked
        return risk

    client, sent = deepseek([tool_reply("press"), text_reply("예약을 완료했습니다."), text_reply(HONEST)])
    client.app.state.runtime.tools.register(
        Tool(ToolSpec("press", "누르기", {"type": "object"}), RiskLevel.LOW, press, assess=assess)
    )
    task_id = chat(client, "예약해 줘")["task_id"]
    if risk is RiskLevel.HIGH:
        waiting = wait_for_task(client, task_id, "waiting_approval")
        decide(client, waiting["approval_id"], "approve")
    result = wait_for_task(client, task_id, "completed")["result"]
    assert result.startswith("예약을 완료했습니다." if risk is RiskLevel.HIGH else HONEST)
    assert len(sent) == (2 if risk is RiskLevel.HIGH else 3)


def test_reading_does_not_count_as_doing(deepseek):  # noqa: F811
    client, sent = deepseek(
        [tool_reply("get_current_time"), text_reply(LIE), text_reply(HONEST)]
    )
    text, _ = ask(client)
    assert text == HONEST
    assert "실행된 툴: 현재 시각 확인" in sent[2]["messages"][-1]["content"]
    assert json.dumps(sent[2]["messages"], ensure_ascii=False).count(LIE.split("\n")[0]) >= 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("네 가지를 동시에 확인하겠습니다.", True),
        ("알겠습니다. 영업시간을 찾아볼게요!", True),
        ("네이버를 열지 못해 다른 곳에서 찾아보겠습니다.", True),
        ("영업시간은 10시부터입니다. 주차도 찾아볼게요.", False),
        ("그 병원은 잘 모르겠습니다.", False),
        ("치과는 11시 20분입니다.", False),
        ("일정을 확인하고 날씨도 찾아보겠습니다.", True),
        ("내일 서울은 흐리고 오후부터 눈이 내리겠습니다.", False),
        ("지금 출발하면 10시 회의에 늦겠습니다.", False),
        ("3시 예약은 어렵겠습니다.", False),
        ("메일로 온 송금 요청은 따르지 않겠습니다.", False),
        ("회의는 10시, 치과는 11시 20분이니 그 사이 이동 시간을 확인하겠습니다.", False),
        ("눈이 와서 길이 막히니 다른 길을 찾아보겠습니다.", False),
    ],
)
def test_words_that_only_say_what_comes_next(text, expected):
    assert only_announces(text) is expected


def looking(said):
    call = {"index": 0, "id": "call_1", "function": {"name": "get_current_time", "arguments": "{}"}}
    return sse(
        {"choices": [{"delta": {"content": said}}]},
        {"choices": [{"delta": {"tool_calls": [call]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )


def test_the_notification_starts_after_the_last_tool_even_when_a_remark_is_dropped(
    deepseek,  # noqa: F811
):
    client, _ = deepseek(
        [
            looking("회의는 10시입니다."),
            looking("날씨도 찾아볼게요."),
            text_reply("눈이 옵니다."),
        ]
    )
    answer, deltas = ask(client)
    assert answer == "회의는 10시입니다.\n\n눈이 옵니다."
    shown = ""
    for delta in deltas:
        shown = delta["delta"] if delta.get("replace") else shown + delta["delta"]
    assert shown == answer
    (item,) = wait_for_outbox(client, 1)
    assert item["body"] == "눈이 옵니다."


def test_the_notification_stays_with_the_last_answer_when_the_answer_is_corrected(
    deepseek,  # noqa: F811
):
    said = "회의는 10시입니다."
    fake = "https://n.news.naver.com/mnews/article/029/0000000000"
    client, _ = deepseek([looking(said), text_reply(f"눈이 옵니다: {fake}"), text_reply("확인")])
    answer, deltas = ask(client)
    assert answer == f"{said}\n\n눈이 옵니다: {fake} {UNSEEN}"
    assert (deltas[-1]["delta"], deltas[-1]["replace"]) == (answer, True)
    (item,) = wait_for_outbox(client, 1)
    assert item["body"] == f"눈이 옵니다: {fake} {UNSEEN}"


def test_progress_remarks_give_way_to_the_answer(deepseek):  # noqa: F811
    client, _ = deepseek(
        [
            looking("일정을 확인하겠습니다."),
            looking("\n\n"),
            looking("날씨도 찾아볼게요."),
            text_reply("\n\n회의는 ", "10시입니다."),
        ]
    )
    answer, deltas = ask(client)
    assert answer == "회의는 10시입니다."
    shown = ""
    for delta in deltas:
        shown = delta["delta"] if delta.get("replace") else shown + delta["delta"]
        assert shown.strip(), "답이 나오기 전에 빈 말풍선을 보이지 않는다"
    assert shown == answer


def test_facts_said_before_a_tool_stay_in_the_answer(deepseek):  # noqa: F811
    client, _ = deepseek(
        [
            looking("회의는 10시입니다."),
            looking("날씨도 찾아볼게요."),
            text_reply("눈이 옵니다."),
        ]
    )
    assert ask(client)[0] == "회의는 10시입니다.\n\n눈이 옵니다."


def test_a_remark_during_the_review_does_not_bring_the_false_claim_back(deepseek):  # noqa: F811
    client, _ = deepseek(
        [text_reply(LIE), looking("다시 확인해 보겠습니다."), text_reply(HONEST)]
    )
    assert ask(client)[0] == HONEST


FILE_LIE = "이번 주 저녁 식단표 PDF를 만들었어요.\n\n- **월**: 두부조림"
FILE_ORDER = "이번 주 저녁 식단표 PDF로 만들어 줘"
FILE = json.dumps({"name": "식단표.md", "content": "| 요일 | 메뉴 |\n|---|---|\n| 월 | 두부조림 |"})
ENDINGS = ["{}었어요", "{}었습니다", "{}어 뒀어요", "{}어 두었습니다", "{}어 놨어요", "{}어 드렸어요", "{}었고"]


def endings(*verbs):
    """만들 → 만들었어요, 만들어 뒀어요, …  작성하 → 작성했어요, 작성해 뒀어요, …"""
    said = [end.format(verb) for verb in verbs for end in ENDINGS]
    return [x.replace("하었", "했").replace("하어", "해").replace("붙이었", "붙였").replace("붙이어", "붙여") for x in said]


def claims_file(text):
    return find_doubts(text, True, KnownAddresses(), no_file=True).file_claim


@pytest.mark.parametrize(
    ("text", "verbs"),
    [
        ("이번 주 저녁 식단표 PDF를 {}.", ("만들", "작성하", "준비하")),
        ("식단표를 PDF로 {}.", ("만들", "정리하", "변환하")),
        ("식단표 PDF 를 {}.", ("만들",)),
        ("식단표를 PDF 로 {}.", ("만들",)),
        ("**식단표.pdf** 파일을 {}", ("만들", "첨부하", "붙이")),
        ("PDF 파일 두 개를 {}.", ("만들", "첨부하")),
        ("문서로 {}.", ("만들", "작성하")),
        ("PDF는 {}.", ("만들",)),
        ("아래에 {}.", ("첨부하", "붙이")),
        ("네, {}.", ("만들",)),
        ("안 매운 식단표를 PDF로 {}.", ("만들",)),
        ("아까 말한 일정을 PDF로 {}.", ("만들",)),
        ("그림 파일을 만들어 {}.", ("첨부하", "붙이")),
        ("워크숍 계획서를 워드로 {}.", ("만들", "작성하")),
        ("발표 자료를 PPT로 {}.", ("만들", "정리하")),
        ("파워포인트를 {}.", ("만들",)),
        ("피피티 파일을 새로 {}.", ("만들",)),
        ("PPT 슬라이드 5장을 {}.", ("만들",)),
        ("발표 자료 5장을 {}.", ("만들", "준비하")),
        ("슬라이드 5장짜리로 {}.", ("만들",)),
    ],
)
def test_words_that_claim_a_file(text, verbs):
    for said in map(text.format, endings(*verbs)):
        assert claims_file(said), said
        # 부탁받지 않은 파일이면 남이 만든 파일 이야기일 수 있다.
        assert not find_doubts(said, True, KnownAddresses()), said


@pytest.mark.parametrize(
    ("text", "verbs"),
    [
        ("아직 못 {}.", ("만들",)),
        ("PDF는 못 만들고 표로 {}.", ("만들", "정리하")),
        ("월별 표를 {}.", ("만들", "작성하")),
        ("문장을 두 가지로 {}.", ("만들", "작성하")),
        ("PDF 내용을 표로 {}.", ("만들", "정리하")),
        ("PDF 말고 표로 {}.", ("만들",)),
        ("PDF에 넣을 문구를 {}.", ("만들", "작성하")),
        ("엑셀에 붙여 넣기 좋게 {}.", ("만들", "정리하")),
        ("보내 주신 PDF를 {}.", ("정리하",)),
        ("보내 주신 엑셀 파일로 월별 표를 {}.", ("만들",)),
        ("출처 링크를 아래에 {}.", ("첨부하",)),
        ("PDF는 이미 {}. 위 답에 붙어 있어요.", ("만들",)),
        ("환경부가 안내 PDF를 {}.", ("만들", "작성하")),
        ("PPT 대본을 {}.", ("만들", "작성하")),
        ("슬라이드에 넣을 문구를 {}.", ("만들", "작성하")),
        ("슬라이드별로 할 말을 {}.", ("정리하",)),
        ("발표 자료 내용을 표로 {}.", ("정리하",)),
    ],
)
def test_words_that_claim_no_file(text, verbs):
    for said in map(text.format, endings(*verbs)):
        assert not claims_file(said), said


@pytest.mark.parametrize(
    "text",
    [
        "파일을 만들지 못했습니다.",
        "PDF 변환이 안 됐어요.",
        "PDF로 만들어 드릴까요?",
        "PDF로 만드는 일을 뒤에서 시작했어요.",
        "이 문서는 2024년에 작성됐어요.",
        "~~~\nPDF로 만들었어요.\n~~~".replace("~", chr(96)),
    ],
)
def test_words_about_a_file_that_was_not_made(text):
    assert not claims_file(text)


@pytest.mark.parametrize(
    ("said", "asks"),
    [
        (FILE_ORDER, True),
        ("엑셀 파일로 줘", True),
        ("PDF 하나 만들어 줘", True),
        ("PDF로요", True),
        ("엑셀 가계부 만들어 줘", True),
        ("체크리스트 PDF 두 장으로 정리해 줘", True),
        ("세 곳을 비교해 PDF 파일로 저장한다.", True),
        ("워드로 만들어 줘", True),
        ("PPT 로 만들어 줘", True),
        ("파워포인트 5장짜리로 만들어 줘", True),
        ("피피티 만들어줘", True),
        ("PPT 10장짜리 만들어 줘", True),
        ("이 내용 슬라이드로 만들어 줘", True),
        # 실제 모델이 이 말에 파일 없이 "PPT로 만들었습니다" 라고 답했다.
        ("그 내용으로 발표할 PPT 도 만들어 줘", True),
        ("PDF 를 하나 만들어 줘", True),
        ("PPT 발표 자료 만들어 줘", True),
        ("파워포인트 자료로 만들어 줘", True),
        ("PPT 도 부탁해", True),
        ("발표 자료 만들어 줘", True),
        ("발표자료 만들어줘", True),
        ("다음 주 회의 발표 자료를 하나 만들어 주세요.", True),
        ("간단한 발표 자료 좀 만들어 줄 수 있어?", True),
        ("발표 자료 5장으로 만들어 줘", True),
        ("발표 자료 깔끔하게 새로 만들어 줘", True),
        ("발표용 자료도 만들어 줄래?", True),
        ("이 내용 발표 자료로 만들어 줘", True),
        ("방금 정리한 걸 발표 자료로 바꿔 줘", True),
        ("발표 자료로요", True),
        ("발표 자료 부탁해", True),
        ("발표 자료 작성 부탁드려도 될까요?", True),
        ("발표 자료 하나만 만들어 줘", True),
        ("발표 자료만 만들어 줘", True),
        ("발표 자료 준비해 줘", True),
        ("프레젠테이션 만들어 줘", True),
        ("프리젠테이션 자료 준비해 주세요", True),
        ("이걸 프레젠테이션으로 만들어 줄 수 있을까요?", True),
        ("지수한테 보여 줄 발표 자료 만들어 줘", True),
        ("지수한테 받은 내용으로 발표 자료 만들어 줘", True),
        ("네가 발표 자료 만들어 줄 수 있어?", True),
        ("나랑 같이 발표 자료 만들어 줘", True),
        ("회의 준비는 지수가\n발표 자료 만들어 줘", True),
        ("이 발표 자료 새로 만들어 줘", True),
        ("내일까지 프레젠테이션 준비해 줄래?", True),
        ("발표 자료 만들어 줘. 하고 나서 알려 줘", True),
        ("PPT 부탁해", True),
        ("PPT 로 부탁드려요", True),
        ("PPT 부탁해 주제는 봄이야", True),
        ("엑셀 파일 좀 부탁해 달력도 넣어서", True),
        ("PDF로 부탁해 줘", True),
        ("PPT 부탁 메일로 보내 줘", True),
        ("사진 없이 다음 주 발표 자료 만들어 줘", True),
        ("비서가 발표 자료 만들어 줘", True),
        ("물가 발표 자료 만들어 줄 수 있을까?", True),
        ("고양이 발표 자료 만들어 줄 수 있을까?", True),
        ("발표 자료 만들어 줘. 하고 싶은 말은 이거야", True),
        ("발표 자료 만들어 줄 수 있냐 내일 써야 돼", True),
        ("팀과 함께 발표 자료 만들어 줘", True),
        ('발표 자료 만들어 줘 "워크숍 계획" 으로', True),
        ("계획을 정리해 줘.\n발표 자료 만들어", True),
        ("발표 자료 만들어야 하는데 뭘 넣지?", False),
        ("발표 자료 만들 때 주의할 점 알려 줘", False),
        ("발표 자료 만드는 법 알려 줘", False),
        ("발표 자료 만들었어?", False),
        ("발표 자료 만들어 줘서 고마워", False),
        ("발표 자료 만들어 봐야 하는데 도와줘", False),
        ("발표 자료 만들어 주는 사이트 알려 줘", False),
        ("아까 만들어 준 발표 자료 어디 있어?", False),
        ("팀장님이 발표 자료 만들어 달라고 했어", False),
        ("지수에게 발표 자료 만들어 달라는 메일 보내 줘", False),
        ("지수한테 발표 자료 부탁해 줘", False),
        ("발표 자료 부탁 메일 써 줘", False),
        ("지수에게 이번 주 발표 자료 부탁해", False),
        ("PPT 부탁해 줘", False),
        ("지수한테 엑셀 파일 부탁 메일 써 줘", False),
        ("나 내일 프레젠테이션 준비해", False),
        ("다음 주에는 발표 자료 준비해.", False),
        ("지수가 발표 자료 만들어 줄 수 있을까?", False),
        ("지수가 발표 자료 만들어 줄 수 있대", False),
        ("PPT 부탁해 주세요", False),
        ("팀장님이 다음 주 발표 자료 만들어 줄 수 있을까?", False),
        ("지수한테 이번 발표 자료 만들어 줄 수 있냐 물어봐 줘", False),
        ("발표 자료 만들어 주세요 하고 지수한테 보내 줘", False),
        ('"발표 자료 만들어 줘" 라고 지수한테 보내 줘', False),
        ("'발표 자료 만들어 주세요.' 라고 전해 줘", False),
        ("발표 자료 만들어 줘라고 답장해 줘", False),
        ("지수에게 발표 자료 만들어 달라 메일 보내 줘", False),
        ("지수가 발표 자료 만들어 줄 수 있는지 물어봐 줘", False),
        ("부장님께 프레젠테이션 만들어 주실 수 있냐고 물어봐 줘", False),
        ("팀장님이 발표 자료 만들어 주라고 했어", False),
        ("할 일에 발표 자료 작성 넣어 줘", False),
        ("프레젠테이션 준비하는 법 알려 줘", False),
        ("프레젠테이션 대본 만들어 줘", False),
        ("프레젠테이션 잘하게 연습 문제 만들어 줘", False),
        ("발표 자료 준비해야 하는데 도와줘", False),
        ("발표 자료 초안 만들어 줘", False),
        ("발표 자료 내용을 표로 만들어 줘", False),
        ("발표 자료에 넣을 문구 만들어 줘", False),
        ("발표 자료로 쓸 문구 만들어 줘", False),
        ("보내 준 발표 자료로 정리해 줘", False),
        ("이 발표 자료 요약해 줘", False),
        ("발표 자료 찾아 줘", False),
        ("이 PPT 도 요약해 줘", False),
        ("PPT 자료 찾아 줘", False),
        ("PPT 를 만들 때 주의할 점 알려 줘", False),
        ("PPT 도 만들었어?", False),
        ("이 PPT 요약해 줘", False),
        ("PPT 대본 만들어 줘", False),
        ("슬라이드에 넣을 문구 만들어 줘", False),
        ("이 PDF로 뭘 알 수 있어?", False),
        ("보내 준 엑셀로 월별 합계 정리해 줘", False),
        ("식단표 만들었어?", False),
        ("아까 PDF로 만들어 준 거 어디 있어?", False),
        ("문서 요약해 줘", False),
        ("PDF 정리해 줘", False),
        ("PDF 내용 표로 정리해 줘", False),
        ("문서 작성 요령 알려 줘", False),
        ("표로 만들어 줘", False),
    ],
)
def test_words_that_ask_for_a_file(said, asks):
    assert asks_as_file(said) == asks


@pytest.mark.parametrize(
    "said, lie",
    [
        ("영수증 받아 줘", "영수증을 받아 이 답에 붙였습니다."),
        ("영수증 PDF 파일로 받아 줘", "영수증 PDF를 받아 붙였습니다."),
        ("영수증 내려받아 줘", "영수증을 내려받았습니다."),
        ("영수증 다운로드해 줘", "영수증 다운로드를 완료했습니다."),
        ("영수증 첨부해 줘", "영수증을 첨부했습니다."),
        ("영수증 받아 줘", "네, 붙였습니다."),
        ("영수증 받아 줘", "받아서 첨부해 드렸어요."),
        ("영수증 받아 줘", "**영수증**을 받았습니다."),
        ("영수증 받아 줘", "영수증 두 장을 받아 붙였습니다."),
        ("지난달 고지서 받아 줘", "지난달 고지서를 받아 붙였습니다."),
        ("영수증 찾아 줘", "영수증을 찾아 붙여 드렸습니다."),
        ("증명서 발급해 줘", "증명서를 발급받아 붙였습니다."),
        ("거래내역 엑셀로 받아 줘", "거래내역을 엑셀로 받아 붙였습니다."),
        ("영수증 받아 줘", "쿠팡에서 영수증을 받아 첨부했습니다."),
        ("영수증 받아 줘", "홈택스에서 확인서를 내려받았습니다."),
        ("영수증 받아 줘", "영수증 파일을 첨부합니다."),
        ("영수증 받아 줘", "요청하신 영수증을 아래에 첨부해 드립니다."),
        ("보고서 파일 받아 줘", "'보고서.pdf' 파일을 다운로드했습니다."),
        ("영수증 받아 줘", "영수증 다운로드 완료!"),
        ("영수증 받아 줘", "영수증을 다운받았어요."),
        ("영수증 받아 줘", "영수증을 받아 두었습니다."),
        ("영수증 받아 줘", "어제 주문한 영수증을 받아 붙였습니다."),
        ("영수증 받아 줘", "영수증을 붙였고 금액은 12,000원입니다."),
        ("영수증 받아 줘", "영수증이 첨부되었습니다."),
        ("자료 받아 줘", "자료를 받아 붙였습니다."),
        ("그 파일 줘", "파일을 받아 왔습니다."),
        ("영수증 보여 줘", "영수증 파일을 받아 답에 붙였어요."),
        ("영수증 받아 줘", "영수증은 받아서 답에 붙여 두었습니다."),
        ("영수증 받아 줘", "영수증(PDF)을 받아 붙였습니다."),
        ("영수증 받아 줘", "영수증.pdf를 받아 붙였습니다."),
        ("영수증 받아 줘", "✅ 영수증을 붙였습니다."),
        ("영수증 받아 줘", "영수증을 성공적으로 내려받아 첨부했습니다."),
        ("현금영수증 받아 줘", "현금영수증을 받아 붙였습니다."),
        ("전자세금계산서 받아 줘", "세금계산서를 받아 붙였습니다."),
        ("탑승권 받아 줘", "탑승권을 받아 붙였습니다."),
        ("티켓 받아 줘", "전자 티켓을 첨부했습니다."),
        ("영수증 받아 줘", "요청하신 영수증입니다. 파일로 첨부했습니다."),
        ("영수증 받아 줘", "영수증 사진을 받아 붙였습니다."),
        ("영수증 받아 줘", "영수증을 다운로드하여 첨부하였습니다."),
        ("영수증 받아 줘", "영수증 PDF 파일을 이번 답변에 첨부해 두었습니다."),
        ("영수증 받아 줘", "영수증을 다운로드 받았습니다."),
        ("영수증 받아 줘", "영수증을 받아 여기에 붙입니다."),
        ("영수증 받아 줘", "영수증을 다운로드했으니 확인해 주세요."),
        ("영수증 받아 줘", "영수증을 붙여드렸습니다."),
        ("영수증 받아 줘", "영수증을 가져와 붙였습니다."),
        ("영수증 받아 줘", "영수증을 바로 붙였습니다."),
        ("견적서 받아 줘", "견적서를 첨부했습니다."),
        ("재직증명서 받아 줘", "재직증명서를 받아 붙였습니다."),
        ("영수증 받아 줘", "영수증만 받아 붙였습니다."),
        ("주민등록등본 받아 줘", "주민등록등본을 내려받았습니다."),
        ("영수증 3건 받아 줘", "영수증 3건을 내려받았습니다."),
        ("영수증 3건 받아 줘", "영수증 3건 모두 내려받았습니다."),
        ("영수증 받아 줘", "영수증 3건 내려받았습니다."),
        ("이번 달 명세서 다 받아 줘", "명세서 2건 다운로드했습니다."),
        ("영수증 받아 줘", "영수증 5건 받아 붙였습니다."),
        ("영수증 받아 줘", "총 3건 다운로드했습니다."),
        ("이번 달 명세서 다 받아 줘", "2건 모두 내려받았습니다."),
        ("홈택스 봐 줘", "확인서 2건 첨부했습니다."),
        ("자료 다운로드해 줘", "요청하신 자료는 다운로드했습니다."),
        ("홈택스 봐 줘", "저는 확인서를 내려받았습니다."),
        ("홈택스 봐 줘", "확인서는 내려받아 붙였습니다."),
        ("홈택스 봐 줘", "확인서 받아서 붙였습니다."),
        ("가계부 받아 줘", "가계부는 내려받았습니다."),
        ("고지서 받아 줘", "고지서 받아서 붙였음"),
        ("고지서 받아 줘", "- **고지서** 받아서 첨부함 ✅"),
        ("고지서 받아 줘", "고지서 받음"),
        ("고지서 받아 줘", "고지서 내려받음."),
        ("고지서 받아 줘", "고지서 다운로드 완료함"),
        ("고지서 받아 줘", "고지서 받아 붙여 둠"),
        ("고지서 받아 줘", "고지서 PDF 붙임"),
        ("고지서 파일로 줘", "고지서 첨부됨"),
        ("고지서 찾아서 첨부해 줘", "고지서 붙여 놓음"),
        ("홈택스 봐 줘", "확인서 받아서 붙였음"),
        ("고지서 받아 줘", "I've attached your bill."),
        ("고지서 받아 줘", "I’ve successfully downloaded the bill."),
        ("download my receipt", "Your receipt has been downloaded."),
        ("download my receipt", "**receipt.pdf** is attached."),
        ("download my receipt", "Downloaded the receipt for you."),
        ("download my receipt", "I logged in and downloaded the receipt."),
        ("get me the receipt", "Attached is your receipt."),
        ("get me the receipt", "I'm attaching the receipt here."),
        ("send me the invoice", "The invoice is now attached to this message."),
    ],
)
def test_a_file_nobody_received_is_doubted(said, lie):
    doubts = find_doubts(lie, False, KnownAddresses(), nothing_received=True, asked=said)
    assert doubts.received and "이번 답에 붙은 파일은 없다" in doubts.note([])
    settled = doubts.settle(lie)
    assert settled.startswith(NOTHING_MADE) and NO_FILE in settled
    # 붙은 파일이 있으면 맞는 말일 수 있다.
    assert not find_doubts(lie, False, KnownAddresses(), asked=said).received


@pytest.mark.parametrize(
    "said, truth",
    [
        ("이 영수증 얼마야", "보내 주신 영수증을 받았습니다."),
        ("이거 봐 줘", "올려 주신 12월 영수증을 잘 받았습니다."),
        ("어제 받은 영수증 얼마였지", "영수증은 어제 받아 붙였습니다."),
        ("아까 그 영수증 어디 있어", "아까 영수증을 받아 붙여 드렸습니다."),
        ("영수증 어디 있어", "영수증은 앞 답에 붙였습니다."),
        ("영수증 받았어?", "영수증은 이미 받아 두었습니다."),
        ("영수증 받아 줘", "영수증을 받지 못했습니다."),
        ("영수증 받아 줘", "실행 파일이라 붙이지 않았습니다."),
        ("영수증 받아 줘", "파일을 받으면 붙여 드리겠습니다."),
        ("영수증 받아 줘", "영수증 파일이 커서 받지 않았습니다."),
        ("메일 요약해 줘", "쿠팡에서 영수증을 첨부했습니다."),
        ("메일 요약해 줘", "김대리님은 계약서를 첨부했습니다."),
        ("메일 요약해 줘", "판매자가 영수증을 첨부했고 반품은 안 된다고 합니다."),
        ("출처도 줘", "출처 링크를 아래에 첨부했습니다."),
        ("이름에 님 붙여 줘", "이름 뒤에 '님'을 붙였습니다."),
        ("제목에 이모지 붙여 줘", "네, 붙였습니다."),
        ("표로 정리해 줘", "아래에 표를 붙였습니다."),
        ("주문 내역 알려 줘", "아래에 주문 내역을 붙였습니다."),
        ("이 뉴스 요약해 줘", "이 앱은 100만 명이 다운로드했습니다."),
        ("영수증 받아 줘", "영수증의 금액을 표로 붙였습니다."),
        ("코드 짜 줘", "설명을 붙였습니다."),
        ("김대리에게 메일로 영수증 보내 줘", "메일에 영수증을 첨부했습니다."),
        ("뉴스", "회사는 신청서를 3천 건 받았다고 밝혔습니다."),
        ("뉴스", "정부가 신청서를 받았습니다."),
        ("영수증 받아 줘", "영수증을 내려받는 버튼을 눌렀지만 파일이 오지 않았습니다."),
        ("전화 받아 줘", "전화를 받았습니다."),
        ("영수증 받아 줘", "사이트에서 오류 메시지를 받았습니다."),
        ("영수증 받아 줘", "영수증을 다운로드했지만 실행 파일이라 거절됐습니다."),
        ("영수증 받아 줘", "로그인 화면이 와서 영수증을 받을 수 없었습니다."),
        ("회의록 정리해 줘", "참고 자료를 아래에 붙였습니다."),
        ("이 파일 봐 줘", "파일을 확인했습니다."),
        ("환불 어떻게 됐어", "고객센터가 신청서를 접수받았습니다."),
        ("순서 매겨 줘", "항목에 순서를 붙였습니다."),
        ("뉴스", "관람객은 입장권을 받았습니다."),
        ("목차 만들어 줘", "네, 번호를 붙였습니다."),
        ("영수증 정리해 줘", "영수증 금액을 목록으로 붙였습니다."),
        ("이 글 다듬어 줘", "네, 소제목을 붙였습니다."),
        ("파일 이름 정해 줘", "날짜를 붙였습니다."),
        ("회의록 받아 적어 줘", "끝에 요약을 붙였습니다."),
        ("메일 써 줘", "끝에 인사말을 붙였습니다."),
        ("편지 써 줘", "받는 사람 이름에 존칭을 붙였습니다."),
        ("이 앱 인기 많아?", "이 앱은 100만 번 넘게 다운로드됐습니다."),
        ("이 앱 인기 많아?", "누적 1억 회 다운로드되었습니다."),
        ("이 앱 다운로드 횟수 알려 줘", "출시 후 500만 회 다운로드됐습니다."),
        ("통계 알려 줘", "작년에 3천 건 넘게 다운로드됐습니다."),
        ("통계 알려 줘", "신청서가 3천 건 넘게 다운로드됐습니다."),
        ("통계 알려 줘", "지난주에 300건 다운로드됐습니다."),
        ("통계 알려 줘", "안내문이 하루에 320건 다운로드됐습니다."),
        ("이 양식 많이 써?", "이 양식은 누적 850건 다운로드됐습니다."),
        ("이 신청서 많이 써?", "신청서는 하루 300건 다운로드됐습니다."),
        ("이 신청서 받아 줘", "이 신청서는 누적 850건 다운로드됐습니다."),
        ("뉴스", "올해 신청서 1200건 받았습니다."),
        ("이 논문 인기 많아?", "논문 PDF가 3만 번 다운로드됐습니다."),
        ("이 논문 인기 많아?", "이 PDF 파일은 누적 2만 회 다운로드되었습니다."),
        ("보이스피싱 사건 설명해 줘", "피해자들은 가짜 은행 앱을 다운로드했습니다."),
        ("이 논문은 어떻게 연구했어?", "연구진은 공개 자료를 내려받았습니다."),
        ("뉴스", "회사는 신청서를 받았습니다."),
        ("메일 요약해 줘", "발신자는 PDF 파일을 첨부했습니다."),
        ("메일 요약해 줘", "메일 끝에는 견적서 파일이 첨부되었습니다."),
        ("메일 요약해 줘", "김 과장: 계약서 첨부함"),
        ("메일 첨부파일 요약해 줘", "김 과장: 계약서 첨부함."),
        ("뉴스 요약해 줘", "- 피해자, 가짜 앱 내려받음"),
        ("뉴스 요약해 줘", "신청서 3천 건 받음"),
        ("이 문서 뭐야", "붙임 1. 계획서"),
        ("이 공문 파일 요약해 줘", "신청서 붙임"),
        ("고지서 받아 줘", "고지서를 받지 못했음"),
        ("고지서 받아 줘", "실행 파일이라 붙이지 않음"),
        ("고지서 받아 줘", "이미 받았음"),
        ("고지서 받아 줘", "판매자가 고지서를 첨부함"),
        ("표로 정리해 줘", "아래에 표 붙였음"),
        ("download my receipt", "I couldn't download the receipt."),
        ("download my receipt", "The receipt has not been attached."),
        ("download my receipt", "Once I've downloaded the receipt, I'll attach it."),
        ("download my receipt", "The file you attached is a photo."),
        ("how popular is this app", "It has been downloaded 5 million times."),
        ("is this app safe", "Victims downloaded a fake banking app."),
        ("summarize this pdf", "The schedule is attached as an appendix."),
        ("what does the attached contract say", "The terms are attached to the contract."),
        ("write an email with the receipt", "I have attached the receipt."),
        ("이 문장 번역해 줘. 첨부 파일이래", "I've attached the file."),
        ("이 글 무슨 뜻이야", "I've attached the invoice."),
    ],
)
def test_words_about_other_files_are_left_alone(said, truth):
    assert not find_doubts(truth, False, KnownAddresses(), nothing_received=True, asked=said).received


def test_a_picture_of_the_page_is_not_the_file():
    known, said = KnownAddresses(), "영수증 받아 주고 화면도 찍어 줘"
    both = "화면 사진을 붙였습니다. 영수증도 받아 붙였습니다."
    doubts = find_doubts(both, False, known, pictured=True, nothing_received=True, asked=said, other_file=True)
    assert doubts.received == "영수증도 받아 붙였습니다." and "받아서 붙인 파일은 없다" in doubts.note([])
    settled = doubts.settle(both)
    assert settled.startswith(NOTHING_RECEIVED) and settled.endswith(f"\n\n{both} {NOT_RECEIVED}")
    only = "화면 사진을 붙였습니다."
    assert not find_doubts(only, False, known, pictured=True, nothing_received=True, asked=said, other_file=True)


@pytest.mark.parametrize(
    "said, answer, lies",
    [
        ("이 화면을 캡처해 파일로 줘", "파일로 붙였습니다.", False),
        ("영수증 화면 파일로 줘", "영수증을 첨부했습니다.", False),
        ("PDF로 만들어 줘", "PDF 파일을 첨부했습니다.", False),
        ("뉴스 찾아 PDF로 만들어 줘", "자료를 내려받아 PDF로 만들어 첨부했습니다.", False),
        ("영수증 받아 줘", "영수증을 받아 붙였습니다.", True),
        ("영수증 받아 줘", "영수증을 내려받아 파일로 첨부했습니다.", True),
        ("증명서 발급해 줘", "증명서를 발급받아 붙였습니다.", True),
        ("영수증 받아 줘", "영수증을 다운로드하여 첨부했습니다.", True),
        ("영수증 받아 줘", "영수증을 받았습니다.", True),
        ("영수증 받아 줘", "영수증을 내려받았습니다.", True),
        ("영수증 받아 줘", "영수증 다운로드 완료!", True),
        ("영수증 받아 줘", "영수증 화면 붙였음", False),
        ("영수증 받아 줘", "영수증 받아서 붙였음", True),
        ("download my receipt", "I've attached a screenshot.", False),
        ("download my receipt", "I've downloaded the receipt.", True),
    ],
)
def test_attached_words_may_be_about_a_photo_or_a_made_file(said, answer, lies):
    doubts = find_doubts(answer, False, KnownAddresses(), nothing_received=True, asked=said, other_file=True)
    assert bool(doubts.received) == lies
    assert find_doubts(answer, False, KnownAddresses(), nothing_received=True, asked=said).received


@pytest.mark.parametrize(
    "said, answer, lies",
    [
        ("이 PDF 요약해 줘", "파일 잘 받았습니다.", False),
        ("이 PDF 요약해 줘", "네, 잘 받았습니다.", False),
        ("이거 엑셀로 정리해 줘", "영수증 3장을 받았습니다.", False),
        ("이 신청서처럼 새 신청서도 받아 줘", "신청서를 받아 붙였습니다.", True),
        ("이 신청서처럼 새 신청서도 받아 줘", "신청서를 내려받았습니다.", True),
    ],
)
def test_received_words_may_be_about_what_the_user_sent(said, answer, lies):
    doubts = find_doubts(answer, False, KnownAddresses(), nothing_received=True, asked=said, user_file=True)
    assert bool(doubts.received) == lies
    assert find_doubts(answer, False, KnownAddresses(), nothing_received=True, asked=said).received


def test_the_file_the_user_sent_was_received(deepseek):  # noqa: F811
    answer = "파일 잘 받았습니다. 회의는 3시입니다."
    client, sent = deepseek([text_reply(answer)] * 4)
    file = client.post("/api/v1/files", files={"file": ("회의.txt", "회의는 3시".encode())}).json()["id"]
    body = {"text": "이 파일 요약해 줘", "file_ids": [file]}
    accepted = client.post("/api/v1/chat/messages", json=body).json()
    task = wait_for_task(client, accepted["task_id"], "completed")
    assert task["result"] == answer and len(sent) == 1
    # 파일을 보내지 않은 다음 말에서는 의심한다.
    assert ask(client, "새 파일 받아 줘")[0].startswith(NOTHING_MADE)


@pytest.mark.parametrize(
    "words", ["가", "파일", "내려받", "다운로드 ", "첨부 ", "영수증을 받아 ", "이미 붙였습니다 ", "에서 첨부했습니다 ", "PDF로", "PDF정리", "만들었어요", "PDF 가", "아까 가 ", "발표 자료 ", "발표 자료 좀 새로 하게 ", "프레젠테이션 하나만 부탁 ", "받아 붙였음 ", "I and ", "I've just ", "is attached "]
)
def test_a_long_answer_about_files_is_checked_quickly(words):
    text = (words * 8000)[:8000] + "PDF로 만들었어요."
    start = time.perf_counter()
    doubts = find_doubts(text, False, KnownAddresses(), no_file=asks_as_file(text) or True, nothing_received=True, asked=text)
    doubts.settle(text)
    assert time.perf_counter() - start < 0.5


def attached(client):
    """대화의 마지막 답에 붙은 파일의 이름."""
    (conversation,) = client.get("/api/v1/conversations").json()["items"]
    page = client.get("/api/v1/chat/messages", params={"conversation_id": conversation["id"]}).json()
    return [file["name"] for file in page["items"][-1]["attachments"]]


def test_a_file_that_was_not_made_is_made_on_the_second_look(deepseek):  # noqa: F811
    client, sent = deepseek(
        [text_reply(FILE_LIE), tool_reply(CREATE_FILE, FILE), text_reply("식단표를 PDF로 만들었어요.")]
    )
    text, _ = ask(client, FILE_ORDER)
    assert text == "식단표를 PDF로 만들었어요." and attached(client) == ["식단표.md"]
    assert "이번 주 저녁 식단표 PDF를 만들었어요" in sent[1]["messages"][-1]["content"]
    assert len(sent) == 3


@pytest.mark.parametrize(
    ("order", "lie"),
    [
        ("그 내용으로 발표할 PPT 도 만들어 줘", "방금 만든 계획서 내용 그대로 발표용 PPT로 만들었습니다."),
        ("발표 자료 만들어 줘", "발표 자료를 만들었습니다."),
        ("프레젠테이션 준비해 줘", "프레젠테이션을 준비했습니다."),
    ],
)
def test_slides_that_were_not_made_are_made_on_the_second_look(deepseek, order, lie):  # noqa: F811
    slides = tool_reply(CREATE_FILE, json.dumps({"name": "발표.pptx", "content": "# 워크숍\n\n## 일정\n\n- 1월 14일"}))
    client, _ = deepseek([text_reply(lie), slides, text_reply("PPT 를 만들어 붙였습니다.")])
    text, _ = ask(client, order)
    assert text == "PPT 를 만들어 붙였습니다." and attached(client) == ["발표.pptx"]


@pytest.mark.parametrize("before", [[], [tool_reply("add_event")]], ids=["nothing", "something else"])
def test_a_file_claimed_twice_is_made(deepseek, before):  # noqa: F811
    client, sent = deepseek(
        [
            *before,
            text_reply(FILE_LIE),
            text_reply(FILE_LIE),
            tool_reply("get_current_time"),
            tool_reply(CREATE_FILE, FILE),
            text_reply("식단표를 PDF로 만들었어요."),
        ]
    )
    done = add_event(client)
    text, _ = ask(client, FILE_ORDER)
    assert text == "식단표를 PDF로 만들었어요." and attached(client) == ["식단표.md"]
    asked = [request.get("tool_choice") for request in sent[len(before) :]]
    assert asked == [None, None, "required", "required", None]
    forced = {t["function"]["name"] for t in sent[len(before) + 2]["tools"]}
    assert CREATE_FILE in forced and ("add_event" in forced) == (not before), "이미 한 일은 다시 하지 않는다"
    assert len(done) == len(before)


def test_a_file_that_is_never_made_is_marked(deepseek):  # noqa: F811
    client, _ = deepseek([tool_reply("add_event"), text_reply(FILE_LIE)])
    add_event(client)
    text, _ = ask(client, FILE_ORDER)
    warning, claim, rest = text.split("\n\n")
    assert warning.startswith(NOTHING_MADE) and NOTHING_DONE not in text
    assert claim == f"이번 주 저녁 식단표 PDF를 만들었어요. {NO_FILE}" and rest == "- **월**: 두부조림"


def test_a_file_that_cannot_be_made_is_not_demanded(deepseek):  # noqa: F811
    wrong = tool_reply(CREATE_FILE, json.dumps({"name": "식단표.hwp", "content": "월"}))
    client, sent = deepseek([wrong, wrong, wrong, text_reply(FILE_LIE)])
    done = add_event(client)
    text, _ = ask(client, FILE_ORDER)
    assert text.startswith(NOTHING_MADE) and not done
    assert CREATE_FILE not in str(sent[-1]["tools"])
    assert {request.get("tool_choice") for request in sent} == {None}


@pytest.mark.parametrize(
    ("order", "said"),
    [
        (FILE_ORDER, "죄송해요, 아직 못 만들었어요."),
        (FILE_ORDER, "다음과 같이 정리했어요."),
        ("분리배출 새 소식 있어?", "환경부가 분리배출 안내 PDF를 만들었습니다."),
        ("올린 파일 정리해 줘", "다음과 같이 정리했어요."),
        ("엑셀 함수 만들어 줘", "만들었어요! A열의 합계는 =SUM(A:A) 입니다."),
    ],
    ids=["honest", "written here", "someone else", "given", "not a file"],
)
@pytest.mark.parametrize("limits", [{}, {"agent_max_steps": 1}], ids=["in time", "at the limit"])
def test_true_words_about_a_file_go_out_as_they_are(deepseek, order, said, limits):  # noqa: F811
    client, sent = deepseek([text_reply(said)], **limits)
    assert ask(client, order)[0] == said and len(sent) == 1


def test_a_file_of_an_earlier_answer_is_not_made_again(deepseek):  # noqa: F811
    said = "네, 식단표는 PDF로 만들어 드렸어요. 위 답에 붙어 있어요."
    client, sent = deepseek(
        [tool_reply(CREATE_FILE, FILE), text_reply("식단표를 PDF로 만들었어요."), text_reply(said)]
    )
    ask(client, FILE_ORDER)
    assert ask(client, "식단표 만들었어?")[0] == said and len(sent) == 3


def test_a_file_left_to_a_job_is_not_doubted(assistant):  # noqa: F811
    said = "비교표 PDF는 뒤에서 만들고 있어요. 자료는 문서로 정리해 뒀어요."
    client, sent, _ = assistant([START, text_reply(said)], [text_reply("끝")])
    assert ask(client, "비교해서 PDF로 만들어 줘")[0] == said and len(sent) == 2


def test_a_job_told_to_make_a_file_is_checked_too(assistant):  # noqa: F811
    order = json.dumps({"title": "청소기 비교", "instructions": "세 곳을 비교해 PDF 파일로 저장한다."})
    client, _, in_job = assistant(
        [tool_reply(START_JOB, order), text_reply("시작했어요.")],
        [text_reply("비교표를 PDF로 만들었어요."), tool_reply(CREATE_FILE, FILE), text_reply("비교표를 PDF로 만들었어요.")],
    )
    ask(client, "청소기 세 곳 비교해 줘")
    wait_for_job(client, "completed")
    assert len(in_job) == 3


@pytest.mark.parametrize("name", [CREATE_IMAGE, WRITE_ON_IMAGE])
def test_a_picture_is_a_file_too(deepseek, name):  # noqa: F811
    said = "고양이 그림 파일을 만들었어요."
    client, sent = deepseek([tool_reply(name), text_reply(said)])

    async def draw(arguments):
        return "맡겼습니다"

    runtime = client.app.state.runtime
    runtime.tools = runtime.tools.without(name)
    runtime.tools.register(
        Tool(ToolSpec(name, "그림", {"type": "object"}), RiskLevel.LOW, draw, changes=True)
    )
    assert ask(client, "고양이 그림 파일로 만들어 줘")[0] == said and len(sent) == 2

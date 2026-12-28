"""모델이 PDF, 엑셀 같은 파일을 만들어 답에 붙인다 (#59)."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import time

import pypdfium2
import pytest
from openpyxl import load_workbook

from app.documents import make_file
from app.files import FileRejected
from app.tools.browser_worker import WebPageReader

from .conftest import TOKEN
from .test_agent import deepseek, sse, text_reply, tool_reply  # noqa: F401
from .test_files import ask, replay
from .test_runtime import receive_until
from .test_vault import KEY, PASSWORD, add, inject

needs_chromium = pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)

TABLE = '항목,금액,전화\n월세,"1,200,000",01012345678\n커피,4500,=1+1\n'


def create(name, content):
    return tool_reply("create_file", json.dumps({"name": name, "content": content}))


def answers(client, conversation_id):
    url = f"/api/v1/conversations/{conversation_id}/messages"
    return [m for m in client.get(url).json()["items"] if m["role"] == "assistant"]


async def no_pdf(html):
    raise AssertionError("PDF 를 만들지 않아야 한다")


def test_a_spreadsheet_comes_attached_to_the_answer(deepseek):  # noqa: F811
    client, sent = deepseek([create("../1월 가계부.xlsx", TABLE), text_reply("표로 정리했습니다")])
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = ask(client, "엑셀로 줘")
        completed = receive_until(ws, "chat.completed")[-1]["data"]
    (answer,) = answers(client, accepted["conversation_id"])
    (file,) = answer["attachments"]
    assert completed["attachments"] == [file]
    assert file["name"] == "1월 가계부.xlsx" and file["mime"].endswith("spreadsheetml.sheet")
    assert file["id"] in sent[1]["messages"][-1]["content"]

    data = client.get(f"/api/v1/files/{file['id']}").content
    assert len(data) == file["size"]
    sheet = load_workbook(io.BytesIO(data)).active
    assert [[cell.value for cell in row] for row in sheet] == [
        ["항목", "금액", "전화"],
        ["월세", 1_200_000, "01012345678"],
        ["커피", 4500, "=1+1"],
    ]
    # 수식처럼 보이는 글은 실행되지 않는 글자로 남는다.
    assert sheet["C3"].data_type == "s" and sheet["B2"].number_format == "#,##0"
    assert sheet["A1"].font.bold and sheet.freeze_panes == "A2"


def test_the_model_can_revise_a_file_it_made(deepseek):  # noqa: F811
    client, sent = deepseek([create("할 일.md", "# 할 일\n\n- 장보기\n"), text_reply("만들었습니다")])
    conversation = ask(client, "할 일 파일로 줘")["conversation_id"]
    (file,) = answers(client, conversation)[0]["attachments"]

    call = tool_reply("read_file", json.dumps({"file_id": file["id"]}))
    client.app.state.runtime.router = replay(client, [call, text_reply("네")], sent)
    ask(client, "청소도 넣어 줘", conversation_id=conversation)
    # 앞서 만든 파일의 id 가 이력에 남아 있어 다시 읽을 수 있다.
    assert file["id"] in json.dumps(sent[-2]["messages"], ensure_ascii=False)
    assert "# 할 일\n\n- 장보기" in sent[-1]["messages"][-1]["content"]


def test_wrong_requests_tell_the_model_why(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            create("a.csv", "항목,금액\n월세,1,200,000\n"),
            create("a.hwp", "글"),
            text_reply("만들지 못했습니다"),
        ]
    )
    accepted = ask(client, "표로 줘")
    assert "2번째 줄은 4칸" in sent[1]["messages"][-1]["content"]
    assert ".pdf, .docx, .pptx, .xlsx, .csv, .md, .txt" in sent[2]["messages"][-1]["content"]
    assert answers(client, accepted["conversation_id"])[0]["attachments"] == []


def test_one_answer_carries_five_files_at_most(deepseek):  # noqa: F811
    client, sent = deepseek([create("a.txt", "글"), text_reply("끝")])
    calls = [
        {
            "index": n,
            "id": f"call_{n}",
            "function": {
                "name": "create_file",
                "arguments": json.dumps({"name": f"{n}.txt", "content": "글"}),
            },
        }
        for n in range(6)
    ]
    many = sse(
        {"choices": [{"delta": {"tool_calls": calls}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
    )
    client.app.state.runtime.router = replay(client, [many, text_reply("끝")], sent)
    accepted = ask(client, "여섯 개 줘")
    names = [f["name"] for f in answers(client, accepted["conversation_id"])[0]["attachments"]]
    assert sorted(names) == [f"{n}.txt" for n in range(5)]
    assert "5개까지" in sent[-1]["messages"][-1]["content"]


def test_vault_values_do_not_go_into_files(deepseek):  # noqa: F811
    client, sent = deepseek([create("a.txt", f"암호 {PASSWORD}"), text_reply("네")], vault_key=KEY)
    inject(client, add(client)["id"], "password")
    accepted = ask(client, "암호 적어 줘")
    assert "볼트에 있는 값" in sent[1]["messages"][-1]["content"]
    assert answers(client, accepted["conversation_id"])[0]["attachments"] == []


async def test_excel_opens_korean_csv(monkeypatch):
    file = await make_file("file_1", "a.csv", '이름,메모\n민디,"가, 나"\n\n', no_pdf)
    assert file.data == '\ufeff이름,메모\r\n민디,"가, 나"\r\n'.encode()
    assert (file.mime, file.kind) == ("text/csv", "text")


@pytest.mark.parametrize(
    "cell",
    [
        "=1+1",
        "+1+1",
        "@SUM(1)",
        "-1+1",
        "-cmd|' /C calc'!A0",
        '=HYPERLINK("http://evil.test","click")',
        " =1+1",
        "\t=1+1",
        "\u3000=1+1",
        "\x07=1+1",
        "\ufeff=1+1",
        "\uff1d1+1",
        "\t글",
        "+82-10-1234-5678",
        "-5,000+A1",
        "-1원+A1",
    ],
)
async def test_csv_cells_never_run_as_formulas(cell):
    out = io.StringIO()
    csv.writer(out).writerows([["항목", "메모"], ["월세", cell]])
    file = await make_file("file_1", "a.csv", out.getvalue(), no_pdf)
    rows = list(csv.reader(io.StringIO(file.data.decode("utf-8-sig"), newline="")))
    assert rows == [["항목", "메모"], ["월세", "'" + cell.replace("\x07", "")]]


@pytest.mark.parametrize("cell", ["-5,000", "-5,000원", "+3.5%", "-", "-2℃", "a@b.com", "1-2", "'=1"])
async def test_harmless_csv_cells_stay_the_same(cell):
    file = await make_file("file_1", "a.csv", f'항목\n"{cell}"\n', no_pdf)
    assert list(csv.reader(io.StringIO(file.data.decode("utf-8-sig")))) == [["항목"], [cell]]


async def test_odd_tables():
    with pytest.raises(FileRejected, match="csv 를 읽을 수 없습니다"):
        await make_file("file_1", "a.xlsx", '항목\n"열린 따옴표', no_pdf)
    file = await make_file("file_1", "a.xlsx", "항목\n벨\x07소리", no_pdf)
    assert load_workbook(io.BytesIO(file.data)).active["A2"].value == "벨소리"


async def test_korean_bold_and_checkboxes_are_typeset():
    pages = []

    async def keep(html):
        pages.append(html)
        return b"%PDF-"

    content = "**금 36만원(3개월분)**을 냈다. `**그대로**`\n\n- [ ] 두부\n- [x] 우유\n- 2 ** 3 ** 4\n"
    await make_file("file_1", "a.pdf", content, keep)
    body = pages[0].partition("</style>")[2]
    assert "<strong>금 36만원(3개월분)</strong>을" in body
    assert "<code>**그대로**</code>" in body and "2 ** 3 ** 4" in body
    assert body.count('class="box"') == 1 and body.count('class="box done"') == 1
    assert "[ ]" not in body


async def test_bold_links_and_code_before_a_particle_are_typeset():
    body = await typeset("**[튼튼짐](https://a.example)**에서 **`코드`**는 `**그대로**`")
    assert body.count("<strong>") == 2 and "</a></strong>에서" in body and "</code></strong>는" in body
    assert body.count("**") == 2 and "<code>**그대로**</code>" in body


async def test_many_links_with_stars_are_typeset_quickly():
    start = time.perf_counter()
    await typeset("[x](http://a**) " * 4000)
    assert time.perf_counter() - start < 3


async def typeset(content):
    """PDF 로 만들기 전의 본문. 끊지 않을 곳은 [ ], 끊어도 되는 주소는 { } 로 보인다."""
    pages = []

    async def keep(html):
        pages.append(html)
        return b"%PDF-"

    await make_file("file_1", "a.pdf", content, keep)
    body = pages[0].partition("</style>")[2].removesuffix("</html>").strip()
    body = re.sub(r'<span class="whole">(.*?)</span>', r"[\1]", body)
    return re.sub(r'<span class="long">(.*?)</span>', r"{\1}", body)


@pytest.mark.parametrize(
    "whole",
    [
        "09:00~10:30",
        "09:00 ~ 10:30",
        "오후 3시 30분",
        "2027년 2월 1일",
        "12월 26~31일",
        "2027. 1. 5.",
        "2026-12-28",
        "12/28",
        "120,000 원",
        "5만 원",
        "2,800~3,500엔",
        "1588-3301",
        "064-735-3355",
        "010 1234 5678",
        "+82-10-1234-5678",
    ],
)
async def test_dates_times_amounts_and_phone_numbers_stay_on_one_line(whole):
    assert await typeset(f"가 {whole} 나") == f"<p>가 [{whole}] 나</p>"


async def test_only_long_addresses_may_break_inside():
    url = "https://www.kaiyukan.com/info/hours/2027-01-12"
    assert await typeset(f"공식 {url} 참고") == f"<p>공식 {{{url}}} 참고</p>"
    # 링크의 주소와 코드는 건드리지 않는다.
    assert await typeset(f"[1588-3301]({url})") == f'<p><a href="{url}">[1588-3301]</a></p>'
    assert await typeset("`09:00~10:30`") == "<p><code>09:00~10:30</code></p>"


JAPANESE_ADDRESS = "大阪府大阪市浪速区難波中二丁目10番70号なんばパークスタワー地下一階南入口"


async def test_long_text_without_spaces_may_break_but_not_inside_a_time():
    assert len(JAPANESE_ADDRESS) == 38
    assert await typeset(f"곳 {JAPANESE_ADDRESS} 앞") == f"<p>곳 {{{JAPANESE_ADDRESS}}} 앞</p>"
    assert await typeset("가" * 20) == f"<p>{'가' * 20}</p>"
    assert await typeset("가" * 21) == f"<p>{{{'가' * 21}}}</p>"
    joined = "주말과공휴일에는09:00~10:30에만들어갈수있습니다"
    assert await typeset(joined) == f"<p>{{{joined.replace('09:00~10:30', '[09:00~10:30]')}}}</p>"


@pytest.mark.parametrize("text", ["１", "1", "가", "가1", "１~", "٣"])
@pytest.mark.parametrize("before", ["", "가"])
async def test_a_long_run_of_one_kind_of_letter_is_typeset_quickly(before, text):
    content = before + text * (100_000 // len(text) - 1)
    started = time.perf_counter()
    await typeset(content)
    assert time.perf_counter() - started < 3


async def test_a_short_row_name_stays_on_one_line():
    body = await typeset("| 항목 | 값 |\n| --- | --- |\n| 셔틀 승차장 | 앞 |\n| 공항에서 시내까지 가는 길 | 뒤 |\n")
    assert '<td class="whole">셔틀 승차장</td>' in body and "<td>공항에서 시내까지 가는 길</td>" in body


def table(*rows):
    lines = [f"| {' | '.join(row)} |" for row in rows]
    return "\n".join([lines[0], "|" + " --- |" * len(rows[0]), *lines[1:]])


async def printed(content):
    """(쪽이 가로인지, 쪽마다 줄로 나눈 글). 글자가 쪽 밖으로 나가지 않았는지도 본다."""
    reader = WebPageReader()
    try:
        file = await make_file("file_1", "표.pdf", content, reader.print_pdf)
    finally:
        await reader.close()
    pdf = pypdfium2.PdfDocument(file.data)
    width, height = pdf[0].get_size()
    texts = [page.get_textpage() for page in pdf]
    assert all(text.get_charbox(i)[2] < width for text in texts for i in range(text.count_chars()))
    return width > height, [text.get_text_range() for text in texts]


FACILITIES = table(
    ["시설", "개장·운영", "요금", "휴관", "출처"],
    [
        "가이유칸",
        "날짜별 변동 (예: 12월 26~31일 8:30~20:30)",
        "변동 가격제. 성인 2,800~3,500엔, 7~15세 1,650엔, 3~6세 800엔(표시 요금)",
        "공식 휴관일 안내는 1월 13·14일. 2월 휴관일 미확인",
        "가이유칸 공식 https://www.kaiyukan.com/info/ticket/kaiyukan/",
    ],
    ["오사카성 천수각", "9:00~18:00", "대학·고교생(학생증) 600엔", "12월 28일~1월 1일", "오사카성천수각 공식"],
)
RENTALS = table(
    ["항목", "롯데렌터카 제주오토하우스", "제주렌트카(주) 본사", "제주현대렌트카"] + ["렌터카하우스 3-2구역"] * 4,
    ["공항 내 카운터", "2번 게이트 데스크", "공항 데스크 운영", "없음"] + ["안내데스크 개설 보도"] * 4,
    ["셔틀 승차장", "1구역 4번", "1구역 5라인", "3구역 6번"] + ["1구역 2승차장"] * 4,
    ["셔틀 운행", "06:00~22:40", "약 07:40~21:55(후기 기준)", "8~10분"] + ["15~20분 간격"] * 4,
    ["대표 전화", "064-751-8000", "1588-3301 (064-735-3355)", "064-742-0087"] + ["064-901-8008"] * 4,
)


@needs_chromium
@pytest.mark.parametrize(
    ("content", "sideways", "words"),
    [
        (
            table(["시간", "일정"], ["09:00~10:30", "오사카성 천수각을 보고 공원을 걷는다. " * 8]),
            False,
            ["09:00~10:30"],
        ),
        # 띄어쓰기 없는 긴 글은 나누고, 옆 칸의 시각은 그대로 둔다.
        *[
            (
                table(["장소", "주소", "시간"], ["난바 파크스", text, "09:00~10:30"]),
                False,
                ["난바 파크스", "09:00~10:30"],
            )
            for text in (JAPANESE_ADDRESS, "띄어쓰기없이붙여쓴안내문" * 7)
        ],
        # 글자를 줄이면 세로 쪽에 들어간다.
        (FACILITIES, False, ["가이유칸", "오사카성 천수각", "12월 26~31일", "8:30~20:30", "2,800~3,500엔", "1월 13·14일"]),
        (
            RENTALS,
            True,
            ["공항 내 카운터", "셔틀 승차장", "제주오토하우스", "제주렌트카(주)", "제주현대렌트카"]
            + ["07:40~21:55", "3-2구역", "1588-3301", "064-735-3355"],
        ),
    ],
)
async def test_words_in_narrow_cells_are_not_split(content, sideways, words):
    landscape, pages = await printed(content)
    assert landscape is sideways
    assert [word for word in words if word not in pages[0]] == []


@needs_chromium
async def test_a_table_too_wide_for_any_page_is_not_cut_off():
    names = [f"아주길고띄어쓰기없는제목{n}" for n in "가나다라마바사아자차카타파하"]
    landscape, pages = await printed(table(names, names))
    # 칸 안에서 낱말이 나뉘어도 마지막 칸까지 남는다.
    assert landscape and "".join(pages).count("하") == 2


@needs_chromium
async def test_pdf_keeps_korean_text_and_loads_nothing():
    reader = WebPageReader()
    content = (
        "# 환불 요청서\n\n받는 분: **고객센터**\n\n| 항목 | 금액 |\n| --- | --- |\n| 숙소 | 120,000원 |\n\n"
        '<script>document.title="x"</script>\n\n![그림](http://127.0.0.1:9/a.png)\n\n'
        + "\n\n".join(f"{n}번째 문단입니다." for n in range(120))
    )
    try:
        file = await make_file("file_1", "환불 요청서.pdf", content, reader.print_pdf)
    finally:
        await reader.close()
    pdf = pypdfium2.PdfDocument(file.data)
    pages = [page.get_textpage().get_text_range() for page in pdf]
    text = "".join("".join(pages).split())
    assert len(pages) > 1 and f"2/{len(pages)}" in "".join(pages[1].split())
    assert "환불요청서" in text and "**" not in text and "|" not in text
    assert '<script>document.title="x"</script>' in text and "119번째문단입니다." in text
    # 고칠 때는 조판하기 전 글을 읽는다.
    assert (file.mime, file.kind) == ("application/pdf", "pdf")
    assert "| 숙소 | 120,000원 |" in "".join(file.pages)

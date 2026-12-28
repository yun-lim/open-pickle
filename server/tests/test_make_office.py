"""워드와 파워포인트 파일을 만들어 답에 붙인다. 만든 파일은 python-docx, python-pptx 와 서버의 읽기 코드로 다시 연다."""
from __future__ import annotations

import io
import json
import re
import time

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from pptx import Presentation
from pptx.util import Pt

from app import documents
from app.documents import MAX_COLUMNS, _html, _shown, make_file
from app.files import FileRejected, read_upload
from app.office_writer import SLIDES_MAX

from .test_agent import deepseek, text_reply  # noqa: F401
from .test_documents import answers, create, no_pdf
from .test_files import ask

REPORT = """# 워크숍 계획서

담당은 **김민수(기획팀)**이고 [누리집](https://www.example.com/a?b=1&c=2)에 있습니다.
다음 줄입니다.

## 예산

| 항목 | 금액(원) |
| --- | ---: |
| 항공권 | 3,072,000 |
| **합계** | **7,392,000** |

1. 숙소를 예약합니다
   - 차액은 하루 40,000원
     - 카드만
2. 버스를 빌립니다

   식사비는 업체가 냅니다

- [x] 끝낸 일
- [ ] 남은 일

1. 신분증
2. 우비

> 비가 오면 바꿉니다

---

```
코드  1
    들여 쓴 줄
```
"""


async def made(name, content):
    return await make_file("file_1", name, content, no_pdf)


async def word(content):
    return Document(io.BytesIO((await made("a.docx", content)).data))


async def slides(content):
    return list(Presentation(io.BytesIO((await made("a.pptx", content)).data)).slides)


def texts(slide):
    """제목부터 차례로, 표는 칸마다."""
    found = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            found += [p.text for p in shape.text_frame.paragraphs if p.text]
        elif shape.has_table:
            found += [cell.text for row in shape.table.rows for cell in row.cells]
    return found


def number_of(paragraph):
    found = paragraph._p.pPr.numPr
    return None if found is None else (found.numId.val, found.ilvl.val)


@pytest.mark.parametrize(
    ("name", "said", "told"),
    [("계획서.docx", "워드로 만들어 줘", ".docx"), ("발표.pptx", "PPT 로 만들어 줘", ".pptx (슬라이드 3장)")],
)
def test_office_files_come_attached_to_the_answer(deepseek, name, said, told):  # noqa: F811
    content = "# 계획\n\n## 할 일\n\n- 예약\n\n## 예산\n\n모두 30만 원"
    client, sent = deepseek([create(name, content), text_reply("담았습니다")])
    (answer,) = answers(client, ask(client, said)["conversation_id"])
    (file,) = answer["attachments"]
    assert file["name"] == name and "officedocument" in file["mime"] and file["kind"] == "text"
    result = sent[1]["messages"][-1]["content"]
    assert told in result
    assert "사용자가 준 파일을 고친 것이면" in result and "쪽 배치는 옮겨지지 않았다고 답에 적는다" in result
    data = client.get(f"/api/v1/files/{file['id']}").content
    assert data[:2] == b"PK" and len(data) == file["size"]


def test_the_model_is_told_what_it_cannot_do(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    ask(client, "안녕")
    (tool,) = [t["function"] for t in sent[0]["tools"] if t["function"]["name"] == "create_file"]
    assert "한글(hwp, hwpx) 파일은 만들지 못하니" in tool["description"]
    assert "원래의 글꼴, 색, 그림, 링크, 머리말, 쪽 배치는 지키지 못한다" in tool["description"]
    assert "'## 제목' 마다 한 장" in json.dumps(tool["parameters"], ensure_ascii=False)


async def test_word_uses_its_own_headings_lists_and_tables():
    document = await word(REPORT)
    said = {p.text: p for p in document.paragraphs}
    assert [p.text for p in document.paragraphs if p.style.name == "Heading 1"] == ["워크숍 계획서"]
    assert [p.text for p in document.paragraphs if p.style.name == "Heading 2"] == ["예산"]
    first = document.paragraphs[1]
    assert first.text == "담당은 김민수(기획팀)이고 누리집에 있습니다.\n다음 줄입니다."
    assert [run.text for run in first.runs if run.bold] == ["김민수(기획팀)"]
    assert first.hyperlinks[0].address == "https://www.example.com/a?b=1&c=2"

    hotel, bus, card, passport = (number_of(said[t]) for t in ("숙소를 예약합니다", "버스를 빌립니다", "신분증", "우비"))
    # 같은 목록은 이어 세고, 다른 목록은 1 부터 다시 센다.
    assert hotel == bus and card == passport and hotel[0] != card[0]
    assert number_of(said["카드만"])[1] == 2 and number_of(said["식사비는 업체가 냅니다"]) is None
    assert {"☑\t끝낸 일", "☐\t남은 일", "코드  1\n    들여 쓴 줄"} <= said.keys()
    assert not any(re.match(r"\d\.|[•*#|-]", text) for text in said)

    (table,) = document.tables
    assert [[cell.text for cell in row.cells] for row in table.rows] == [
        ["항목", "금액(원)"], ["항공권", "3,072,000"], ["합계", "7,392,000"],
    ]
    assert table.rows[1].cells[1].paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.RIGHT
    assert len(table._tbl.findall(f".//{qn('w:tblHeader')}")) == 1


async def test_word_pages_are_a4_with_korean_font_and_page_numbers():
    document = await word(REPORT)
    (section,) = document.sections
    assert (round(section.page_width.cm, 1), round(section.page_height.cm, 1)) == (21.0, 29.7)
    orders = [e.text.strip() for e in section.footer._element.iter(qn("w:instrText"))]
    assert orders == ["PAGE", "NUMPAGES"]
    fonts = {e.get(qn("w:eastAsia")) for e in document.styles.element.iter(qn("w:rFonts"))}
    assert fonts == {"맑은 고딕"}


async def test_a_wide_word_table_is_made_smaller_or_turned():
    def table(columns, word_):
        rows = [[word_] * columns, ["---"] * columns, [word_] * columns]
        return "\n".join(f"| {' | '.join(row)} |" for row in rows)

    plain, small, turned = [await word(table(*look)) for look in ((4, "담당자"), (8, "담당부서명"), (12, "담당부서명"))]
    sizes = [d.tables[0].rows[0].cells[0].paragraphs[0].runs[0].font.size.pt for d in (plain, small, turned)]
    assert sizes[0] == 10 and sizes[1] < 10
    assert [d.sections[0].page_width > d.sections[0].page_height for d in (plain, small, turned)] == [False, False, True]
    for document in (plain, small, turned):
        section = document.sections[0]
        room = section.page_width - section.left_margin - section.right_margin
        assert abs(sum(column.width for column in document.tables[0].columns) - room) < Pt(1)


async def test_slides_have_a_cover_titles_notes_and_their_own_lists():
    deck = await slides(
        "# 워크숍\n\n기획팀\n\n## 할 일\n\n1. 예약\n   - 숙소\n2. 버스\n\n- [ ] 우비\n\n메모: 천천히 말한다\n\n"
        "## 예산\n\n모두 **30만 원**\n\n| 항목 | 금액 |\n| --- | ---: |\n| 숙박 | 20만 |\n\n앞당겨 예약\n\n# 감사합니다\n"
    )
    assert [texts(slide) for slide in deck] == [
        ["워크숍", "기획팀"],
        ["할 일", "예약", "숙소", "버스", "우비", "2"],
        ["예산", "모두 30만 원", "항목", "금액", "숙박", "20만", "앞당겨 예약", "3"],
        ["감사합니다"],
    ]
    assert [slide.shapes.title.text for slide in deck] == ["워크숍", "할 일", "예산", "감사합니다"]
    assert deck[1].notes_slide.notes_text_frame.text == "천천히 말한다"
    marks = re.findall(r'<a:bu(?:AutoNum|Char) [^>]*?(?:type|char)="([^"]+)"', deck[1].part.blob.decode())
    assert marks == ["arabicPeriod", "◦", "arabicPeriod", "☐"]


LONG = {
    "목록": "\n".join(f"{n}. {n}번째 할 일은 담당자가 일정과 예산을 확인한 뒤 문서로 남기는 것입니다" for n in range(1, 41)),
    "문단": " ".join(f"{n}번째 문장은 다음 장으로 이어져도 빠지지 않습니다." for n in range(1, 120)),
    "빈칸 없는 글": "".join(f"가나다{n:04}" for n in range(700)),
    "낱말": "".join(f"가나다{n:04}" for n in range(300)) + " 끝",
    "줄바꿈": "\n".join(f"{n}번째 줄" for n in range(1, 60)),
    "코드": "```\n" + "\n".join(f"    {n}번째 코드" for n in range(1, 90)) + "\n```",
    "표": "| 번호 | 메모 |\n| ---: | --- |\n" + "\n".join(f"| {n} | {'조금 긴 설명입니다. ' * (n % 9)} |" for n in range(1, 60)),
    "제목과 표": "### 작은 제목\n\n" * 9 + "| 번호 | 메모 |\n| ---: | --- |\n" + "\n".join(f"| {n} | 값 {n} |" for n in range(1, 40)),
}


@pytest.mark.parametrize("kind", LONG)
async def test_long_slides_are_split_without_losing_or_repeating_words(kind):
    deck = await slides(f"## 긴 {kind}\n\n{LONG[kind]}\n")
    assert len(deck) > 1
    assert [s.shapes.title.text for s in deck] == [f"긴 {kind} ({n}/{len(deck)})" for n in range(1, len(deck) + 1)]
    said = []
    for slide in deck:
        for shape in slide.shapes:
            # 쪽 번호와 제목 말고는 모두 제목 아래와 쪽 번호 위에 있다.
            if shape.has_table or (shape.has_text_frame and shape.name.startswith(("Content", "TextBox"))):
                assert shape.top >= Pt(100) and shape.top + shape.height <= Pt(490)
            if shape.has_table:
                cells = [[cell.text for cell in row.cells] for row in shape.table.rows]
                assert cells[0] == ["번호", "메모"]
                said += [text for row in cells[1:] for text in row]
            elif shape.has_text_frame and shape.name.startswith(("Content", "TextBox")):
                said += [p.text for p in shape.text_frame.paragraphs]
    wanted = re.sub(r"`{3}|^(\d+\. |### |\| 번호.*|\| ---.*)|\|", "", LONG[kind], flags=re.MULTILINE)
    assert re.sub(r"\s", "", "".join(said)) == re.sub(r"\s", "", wanted)


async def test_parts_of_a_split_table_keep_the_same_columns():
    # 긴 설명은 첫 장에만 있다.
    rows = "\n".join(f"| {n} | {'긴 설명입니다. ' * 9 if n < 3 else '짧음'} | 값 {n} |" for n in range(1, 60))
    deck = await slides(f"## 표\n\n| 번호 | 메모 | 값 |\n| ---: | --- | --- |\n{rows}\n")
    widths = [[c.width for c in shape.table.columns] for slide in deck for shape in slide.shapes if shape.has_table]
    assert len(widths) == len(deck) > 2 and all(one == widths[0] for one in widths)


async def test_a_list_goes_on_counting_on_the_next_slide():
    deck = await slides(f"## 목록\n\n{LONG['목록']}\n")
    starts = []
    for slide in deck:
        for p in slide.placeholders[1].text_frame.paragraphs:
            (mark,) = p._p.pPr.findall("{http://schemas.openxmlformats.org/drawingml/2006/main}buAutoNum")
            starts.append((p.text.split("번째")[0], mark.get("startAt")))
    first = [start for text, start in starts if start is None]
    # 첫 장은 파워포인트가 1 부터 세고, 이어지는 장은 줄마다 번호를 적는다.
    assert 0 < len(first) < len(starts) and all(start == text for text, start in starts[len(first) :])


@pytest.mark.parametrize(
    ("name", "content", "why"),
    [
        ("a.pptx", "## 표\n\n|" + " 담당부서명 |" * 30 + "\n|" + " --- |" * 30 + "\n", "표의 칸이 너무 많아"),
        ("a.pptx", "## 표\n\n| 가 | 나 |\n| --- | --- |\n| " + "긴 설명입니다. " * 900 + "| 나 |\n", "표의 한 줄이 슬라이드 한 장보다"),
        ("a.pptx", "## " + "아주 긴 제목 " * 60 + "\n\n- 가\n", "슬라이드 제목이 너무 깁니다"),
        ("a.pptx", "## 가\n\n" * (SLIDES_MAX + 1), f"{SLIDES_MAX}장을 넘습니다"),
        ("a.pptx", "# \n\n---\n", "넣을 글이 없습니다"),
        ("a.docx", " \n", "넣을 글이 없습니다"),
    ],
)
async def test_what_cannot_be_made_well_is_refused_with_the_reason(name, content, why):
    with pytest.raises(FileRejected, match=re.escape(why)):
        await made(name, content)


@pytest.mark.parametrize(
    ("content", "wanted"),
    [
        ("가\x00\x0b나 😀", "가나 😀"),
        # 굵은 글씨가 링크에 걸치면 태그가 엇갈린다.
        ("[a**b](https://a.com)c**", "a**bc**"),
        ("**[가(나)](https://b.com)**를", "가(나)를"),
        ("2 < 3 & 4 > 1 <b>\"따옴표\"</b>", '2 < 3 & 4 > 1 <b>"따옴표"</b>'),
        ("- \n- 가", "가"),
    ],
)
async def test_odd_text_still_makes_a_file(content, wanted):
    assert wanted in [p.text for p in (await word(content)).paragraphs]
    (slide,) = await slides(f"## 제목\n\n{content}")
    assert wanted in texts(slide)


async def test_a_long_line_with_a_space_first_is_split_and_ends():
    (first, *rest) = await slides("## 코드\n\n```\n " + "a" * 9000 + "\n```\n")
    assert sum(text.count("a") for slide in (first, *rest) for text in texts(slide)) == 9000


DECK = """# 워크숍

기획팀

## 할 일

1. 예약
2. 버스

- [x] 끝낸 일
- [ ] 남은 일

메모: 천천히 말한다

## 예산

모두 30만 원

| 항목 | 금액 |
| --- | --- |
| 숙박 | 20만 |
| 식사 | 10만 |

앞당겨 예약
"""


async def test_slides_copied_from_what_was_read_look_the_same():
    """실제 모델은 받은 PPT 를 고칠 때 read_file 로 읽은 글을 그대로 옮겨 적었다. 표가 "| 항목 | 금액 |" 이라는 글자로 나왔다."""
    first = await made("발표.pptx", DECK)
    read = "\n".join((await read_upload("file_2", "발표.pptx", first.data)).pages)
    assert "| 항목 | 금액 |\n| 숙박 | 20만 |" in read and "1. 예약\n2. 버스\n- ☑ 끝낸 일\n- ☐ 남은 일\n메모:\n천천히 말한다" in read
    copied = re.sub(r"\[슬라이드 \d\]\n# (?!워크숍)", "## ", read).replace("[슬라이드 1]\n", "")
    before, after = await slides(DECK), await slides(copied)
    assert [texts(slide) for slide in after] == [texts(slide) for slide in before]
    assert after[1].notes_slide.notes_text_frame.text == "천천히 말한다"
    assert not after[2].has_notes_slide and any(shape.has_table for shape in after[2].shapes)
    assert re.findall(r'<a:bu(?:AutoNum type|Char char)="([^"]+)"', after[1].part.blob.decode()) == ["arabicPeriod"] * 2 + ["☑", "☐"]


@pytest.mark.parametrize("line", ["|" + "-" * 90_000 + "x|", "| " * 45_000 + "x", "|" * 90_000, "| 가 " * 20_000 + "|"])
def test_odd_long_lines_are_typeset_quickly(line):
    start = time.perf_counter()
    try:
        _html(f"| 가 |\n{line}\n{line}\n")
    except FileRejected as refused:
        assert f"표는 {MAX_COLUMNS}칸" in str(refused)
    # 표를 찾는 것만이 아니라 조판을 모두 잰다. 18만 자를 한 번 훑는 데 0.6초쯤 걸린다.
    assert time.perf_counter() - start < 3


@pytest.mark.parametrize(
    ("note", "shown", "said"),
    [
        ("메모: 천천히\n크게 말한다\n\n- 셋", ["둘", "셋"], "천천히\n크게 말한다"),
        ("메모:\n천천히\n- 셋\n\n넷", ["둘"], "천천히\n셋\n넷"),
        ("메모:\n\n| 가 | 나 |\n| 1 | 2 |", ["둘"], "가 | 나\n1 | 2"),
        ("회의 메모: 셋", ["둘\v회의 메모: 셋"], None),
    ],
)
async def test_notes_written_under_a_list(note, shown, said):
    (slide,) = await slides(f"## 하나\n\n- 둘\n{note}\n")
    assert [p.text for p in slide.placeholders[1].text_frame.paragraphs] == shown
    assert (slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else None) == said


@pytest.mark.parametrize(
    ("content", "tables", "wanted"),
    [
        ("합계\n| 가 | 나 |\n| 1 | 2 |\n다음 글", [[["가", "나"], ["1", "2"]]], "다음 글"),
        ("| 가 | 나 |\n|---|---|\n| 1 | 2 |", [[["가", "나"], ["1", "2"]]], ""),
        ("| 가 \\| 다 | 나 |\n| 1 | 2 |", [[["가 | 다", "나"], ["1", "2"]]], ""),
        ("|x| 는 절댓값\n\n|x|", [], "|x|"),
        ("```\n| 가 | 나 |\n| 1 | 2 |\n```", [], "| 가 | 나 |\n| 1 | 2 |"),
    ],
)
async def test_tables_without_a_rule_are_tables(content, tables, wanted):
    document = await word(content)
    assert [[[cell.text for cell in row.cells] for row in table.rows] for table in document.tables] == tables
    assert wanted in [p.text for p in document.paragraphs]
    assert _html(content).count("<table") == len(tables), "PDF 도 같다"


async def shown(content):
    """받은 사람이 볼 글을 줄마다. 저절로 붙는 번호와 점도 적는다."""
    seen = []
    for name in ("a.docx", "a.pptx"):
        pages = (await read_upload("file_2", name, (await made(name, f"## 제목\n\n{content}\n")).data)).pages
        lines = "\n".join(pages).replace("\t", " ").split("\n")
        seen.append([line.strip() for line in lines if line.strip() and "# 제목" not in line and "[슬라이드" not in line])
    return seen


@pytest.mark.parametrize(
    ("content", "wanted"),
    [
        # 빈 줄 없이 쓴 목록에서는 코드나 가로줄 뒤의 글이 <p> 없이 온다.
        (
            "1. 설치한다\n   ```\n   pip install x\n   ```\n   끝나면 **100번** 포트를 연다\n2. 켠다",
            ["1. 설치한다", "pip install x", "끝나면 100번 포트를 연다", "2. 켠다"],
        ),
        ("- 하나\n  ***\n  둘", ["- 하나", "둘"]),
        ("2027. 1. 5. 계약\n2027. 1. 9. 끝\n\n2027. 2. 1. 잔금", ["2027. 1. 5. 계약", "2027. 1. 9. 끝", "2027. 2. 1. 잔금"]),
        ("1. 2027. 2. 1. 잔금\n2. 1. 5.(화) 회의", ["1. 2027. 2. 1. 잔금", "2. 1. 5.(화) 회의"]),
        ("2027. 상반기\n2028. 하반기\n\n01. 하나", ["2027. 상반기", "2028. 하반기", "01. 하나"]),
        ("1. 하나\n3. 셋\n7. 일곱\n8. 여덟\n8. 또\n9. 아홉", ["1. 하나", "3. 셋", "7. 일곱", "8. 여덟", "8. 또", "9. 아홉"]),
        ("1. 하나\n1. 둘\n1. 셋", ["1. 하나", "2. 둘", "3. 셋"]),
        ("1. 하나\n2. 둘\n1) 셋\n2) 넷", ["1. 하나", "2. 둘", "1) 셋", "2) 넷"]),
        ("0. 준비\n1. 시작\n2. 끝", ["0. 준비", "1. 시작", "2. 끝"]),
        ("40000. 준비\n40001. 시작", ["40000. 준비", "40001. 시작"]),
        ("1.\n2.\n3. 셋", ["1.", "2.", "3. 셋"]),
        ("1. [x] 계약\n2. [ ] 잔금", ["1. ☑ 계약", "2. ☐ 잔금"]),
        ("10*20*30cm", ["10*20*30cm"]),
        ("[1]: https://a.com/1", ["[1]: https://a.com/1"]),
        ("- 메모: 우유 사기", ["- 메모: 우유 사기"]),
        ("가&#12;나", ["가나"]),
    ],
)
async def test_words_and_numbers_come_out_as_written(content, wanted):
    word_lines, slide_lines = await shown(content)
    assert word_lines == wanted and slide_lines == wanted
    # PDF 의 네모는 글자가 아니라 그림이고, "1)" 은 브라우저가 적는다.
    paper = re.sub(r"\s", "", _shown(_html(content)))
    assert paper == re.sub(r"^- |[☑☐]|\s", "", re.sub(r"^(\d)\)", r"\1.", "\n".join(wanted), flags=re.M), flags=re.M)


@pytest.mark.parametrize(
    ("content", "rows"),
    [
        ("| 품목 | 값 |\n| 우유 | 3,000 | 할인 500 |", [["품목", "값", ""], ["우유", "3,000", "할인 500"]]),
        ("| 견적 |\n| 우유 | 2 | 3,000 |", [["견적", "", ""], ["우유", "2", "3,000"]]),
        ("| 품목 | 값 |\n| --- | ---: |\n| 우유 | 3,000 | 할인 |\n| 빵 | 900", [["품목", "값", ""], ["우유", "3,000", "할인"], ["빵", "900", ""]]),
        ("- 표\n  | 가 | 나 |\n  | 1 | 2 | 3 |", [["가", "나", ""], ["1", "2", "3"]]),
        ("| 가 | 나 |\n|---|---|\n| 1 | 2 ||", [["가", "나"], ["1", "2"]]),
        ("가 | 나\n--- | ---\n1 | 2 | 3", [["가", "나", ""], ["1", "2", "3"]]),
    ],
)
async def test_cells_beyond_the_first_row_are_kept(content, rows):
    (table,) = (await word(content)).tables
    assert [[cell.text for cell in row.cells] for row in table.rows] == rows
    (slide,) = await slides(f"## 제목\n\n{content}")
    (table,) = [shape.table for shape in slide.shapes if shape.has_table]
    assert [[cell.text for cell in row.cells] for row in table.rows] == rows
    cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", _html(content))
    assert cells == [cell for row in rows for cell in row], "PDF 도 같다"


async def test_a_table_too_big_to_make_is_refused():
    row = "|" + " 가 |" * MAX_COLUMNS + "\n"
    assert len((await word(row * 2)).tables[0].columns) == MAX_COLUMNS
    for content in ("|" + " 가 |" * (MAX_COLUMNS + 1) + "\n|" + " 가 |\n", row + "| 가 |\n" * 400):
        with pytest.raises(FileRejected, match="엑셀"):
            await made("a.docx", content)


async def test_slide_numbers_stay_in_the_range_the_format_allows():
    (slide,) = await slides("## 가\n\n0. 준비\n1. 시작\n\n가\n\n999. 큰 수\n40000. 더 큰 수")
    starts = [int(start) for start in re.findall(r'startAt="(\d+)"', slide.part.blob.decode())]
    assert starts == [1, 999]


async def test_boxes_after_a_number_are_drawn_in_a_font_that_has_them():
    # 글꼴을 정하지 않으면 색이 든 그림 글자로 보이는 곳이 있다.
    paragraph = (await word("1. [x] 계약")).paragraphs[0]
    assert [(run.text, run.font.name) for run in paragraph.runs] == [("☑ ", "Segoe UI Symbol"), ("계약", None)]
    (slide,) = await slides("## 가\n\n1. [ ] 잔금")
    (box, said) = slide.placeholders[1].text_frame.paragraphs[0].runs
    assert (box.text, said.text) == ("☐ ", "잔금") and said.font.name is None
    found = re.findall(r'<a:(latin|ea|buFont) typeface="([^"]+)"', slide.part.blob.decode())
    assert found == [("buFont", "맑은 고딕"), ("latin", "Segoe UI Symbol"), ("ea", "Segoe UI Symbol")]


async def test_only_web_mail_and_phone_addresses_become_links():
    good = ["https://a.com/x", "HTTP://b.com", "mailto:a@b.com", "tel:010-0000-0000"]
    bad = ["//evil.example/x", "smb://evil/x", "file:///c:/x", "search-ms:query=x", "보고서.docx", "https:/\\evil/x"]
    content = "\n\n".join(f"[글]({url})" for url in good + bad) + "\n\n<smb://evil/y>"
    paragraphs = (await word(content)).paragraphs
    assert [p.hyperlinks[0].address.lower() for p in paragraphs[: len(good)]] == [url.lower() for url in good]
    # 링크가 되지 않은 것은 주소까지 보인다.
    assert [p.text for p in paragraphs[len(good) :]] == [f"[글]({url})" for url in bad] + ["<smb://evil/y>"]
    assert not any(p.hyperlinks for p in paragraphs[len(good) :])
    (slide,) = await slides(f"## 제목\n\n{content}")
    assert len([rel for rel in slide.part.rels.values() if rel.is_external]) == len(good)
    assert len(re.findall("<a href", _html(content))) == len(good)


async def test_items_indented_by_two_go_under_their_number():
    """받은 파일을 읽은 글은 한 단계마다 두 칸을 들여 쓴다. 마크다운은 "1. " 아래를 세 칸부터 안으로 본다."""
    content = "1. 하나\n2. 둘\n  - 아래\n    - 더 아래\n    ```\n    코드\n    ```\n3. 셋\n  1. 셋의 하나\n10. 열\n  - 열 아래"
    levels = {"하나": 0, "둘": 0, "아래": 1, "더 아래": 2, "코드": None, "셋": 0, "셋의 하나": 1, "열": 0, "열 아래": 1}
    paragraphs = (await word(content)).paragraphs
    assert {p.text: (number_of(p) or (0, None))[1] for p in paragraphs} == levels
    (slide,) = await slides(f"## 제목\n\n{content}")
    found = {p.text: p.level for p in slide.placeholders[1].text_frame.paragraphs}
    assert found == levels | {"코드": 2}


async def test_a_slide_with_only_a_title_is_as_big_as_the_cover():
    deck = await slides("# 표지\n\n## 할 일\n\n- 가\n\n## 감사합니다\n\n메모: 인사한다")
    assert [slide.slide_layout.name for slide in deck] == ["Title Slide", "Title and Content", "Title Slide"]
    assert texts(deck[2]) == ["감사합니다"] and deck[2].notes_slide.notes_text_frame.text == "인사한다"
    assert deck[2].shapes.title.text_frame.paragraphs[0].runs[0].font.size == Pt(40)


async def test_many_lists_that_start_over_are_made_quickly():
    """이어지지 않는 번호마다 번호 매기기를 새로 만든다. 3,000줄에 1분이 넘게 걸렸다."""
    numbers = [i % 9 + 2 for i in range(3000)]
    start = time.perf_counter()
    document = await word("\n\n글\n\n".join(f"{n}. 항목" for n in numbers))
    assert time.perf_counter() - start < 20
    lists = document.part.numbering_part.element
    starts = {num.numId: num.lvlOverride_lst[0].startOverride.val for num in lists.num_lst if num.lvlOverride_lst}
    items = [p._p.pPr.numPr.numId.val for p in document.paragraphs if p.text == "항목"]
    assert [starts[item] for item in items] == numbers and len(set(items)) == 3000


@pytest.mark.parametrize("name", ["a.docx", "a.pptx", "a.pdf"])
async def test_a_file_that_lost_a_word_or_a_number_is_not_given(monkeypatch, name):
    content = "# 견적\n\n1. 우유 두 갑\n2. 합계 3,000원"

    async def print_pdf(page):
        return b"%PDF"

    assert (await make_file("file_1", name, content, print_pdf)).data
    for lost, wanted in (("우유 ", "우유"), ("3,000", "3")):
        real = documents._rendered
        with monkeypatch.context() as patch:
            patch.setattr(documents, "_rendered", lambda text: real(text).replace(lost, ""))
            with pytest.raises(FileRejected, match=f"빠지는 글이 있어 만들지 않았습니다: '{wanted}'") as refused:
                await make_file("file_1", name, content, print_pdf)
        assert next(line for line in content.split("\n") if lost in line) in str(refused.value)


@pytest.mark.parametrize(
    "content",
    [
        "[글](https://a.com/b_(c)?d=1 '설명')을 보고 <https://a.com/%EA%B0%80>을 본다. <a@b.com>로 보낸다",
        "[위키](https://ko.wikipedia.org/wiki/A_(B_(C2)))와 [글](<https://a.com/a b2> '설명')",
        "```python\nx = '&eacute; &#49;'\n```\n\n&eacute;",
        "`K \\`가` 나 `다` 라",
        "> 1. [X] 하나\n>    - [ ] 둘\n\n1. 가\n1. 나\n\n메모: 다",
        "**굵**은 *기울*임 a\\_b C:\\temp 1~3일 ~~지움~~",
        "제목 #1\n===\n\n### 꼬리 ###\n\n가  \n나\\\n다",
        "가\n\n메모: 나\n\n메모: 다",
        "가" * 9000 + " 끝 7",
        "```\n" + "123456789 " * 1200 + "\n```",
        # 읽은 글을 그대로 옮기면 쪽의 표시도 따라온다.
        "[슬라이드 1]\n\n가\n\n[슬라이드 2]\n\n나",
    ],
)
async def test_files_that_lost_nothing_are_given(content):
    for name in ("a.docx", "a.pptx"):
        await made(name, f"## 제목\n\n{content}\n")
    documents._refuse_lost(content, _shown(_html(content)))


@pytest.mark.parametrize(
    "fence",
    ['python title="a.py"', "bash {1,3}", "ts file=add-valid-todo.spec.ts", "파이썬", '파이썬 title="a.py"'],
)
async def test_what_follows_a_code_language_is_not_a_lost_word(fence):
    for block in (f"~~~{fence}\nx = 1\n~~~", f"- 가\n\n  ```{fence}\n  x = 1\n  ```"):
        content = f"앞\n\n{block}\n\n뒤"
        for name in ("a.docx", "a.pptx"):
            await made(name, content)
        documents._refuse_lost(content, _shown(_html(content)))


@pytest.mark.parametrize("fence", ["합계는 3,000원 입니다", "total is 3000", "파이썬 3000", "3,000원"])
def test_words_written_on_a_code_fence_are_not_dropped(fence):
    content = f"```{fence}\nx = 1\n```"
    with pytest.raises(FileRejected, match="빠지는 글이 있어 만들지 않았습니다"):
        documents._refuse_lost(content, _shown(_html(content)))


@pytest.mark.parametrize("fence", [" " * 90_000 + "a b", "\t" * 90_000 + "a b", "a" + " b=c" * 22_000 + " !", "가" * 90_000 + " !"])
def test_a_long_code_fence_is_compared_quickly(fence):
    start = time.perf_counter()
    with pytest.raises(FileRejected):
        documents._refuse_lost(f"```{fence}\nx\n```", "x")
    assert time.perf_counter() - start < 3


async def test_the_files_can_be_read_back():
    file = await made("계획서.docx", REPORT)
    read = "\n".join((await read_upload("file_2", "계획서.docx", file.data)).pages)
    for text in ("# 워크숍 계획서", "| 항공권 | 3,072,000 |", "1. 숙소를 예약합니다", "2. 버스를 빌립니다", "2. 우비"):
        assert text in read
    # 고쳐 달라고 할 때는 만들 때 쓴 글을 그대로 읽는다.
    assert "\n".join(file.pages).strip() == REPORT.strip()


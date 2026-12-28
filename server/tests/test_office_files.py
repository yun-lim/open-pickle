"""워드, 엑셀, 파워포인트, 한글 파일을 올리면 모델이 글, 표, 시트, 쪽을 읽는다."""
from __future__ import annotations

import asyncio
import io
import struct
import zipfile
import zlib
from datetime import date, datetime

import pytest
from openpyxl import Workbook

from app import files
from app.files import FileRejected, label, read_upload

from .test_agent import deepseek, text_reply  # noqa: F401
from .test_files import ask, attach, pdf, shown

RELATIONSHIPS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML_TYPE = "application/vnd.openxmlformats-officedocument."
WORD_TYPE = f"{XML_TYPE}wordprocessingml.document.main+xml"
SLIDES_TYPE = f"{XML_TYPE}presentationml.presentation.main+xml"


def zipped(parts, compression=zipfile.ZIP_DEFLATED):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return out.getvalue()


def links(*targets, mode=""):
    """(종류, 가리키는 곳)들. id 는 r1 부터."""
    return "<Relationships>" + "".join(
        f'<Relationship Id="r{n}" Type="{RELATIONSHIPS}/{kind}" Target="{target}"{mode}/>'
        for n, (kind, target) in enumerate(targets, start=1)
    ) + "</Relationships>"


def office(main, type_, content, **parts):
    return {
        "[Content_Types].xml": f'<Types><Override PartName="/{main}" ContentType="{type_}"/></Types>',
        "_rels/.rels": links(("officeDocument", main)),
        main: content,
        **parts,
    }


def word(body, type_=WORD_TYPE, **parts):
    content = f'<w:document xmlns:w="w" xmlns:r="{RELATIONSHIPS}"><w:body>{body}</w:body></w:document>'
    return zipped(office("word/document.xml", type_, content, **parts))


def p(text, style=""):
    return f"<w:p><w:pPr>{style}</w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>"


def ole(streams):
    """옛 오피스와 .hwp 가 쓰는 파일. 작은 것을 따로 모으지 않아도 되게 4,096바이트까지 채운다."""
    names = list(dict.fromkeys(part for path in streams for part in path.split("/")[:-1]))
    entries = [("Root Entry", 5, b"")] + [(name, 1, b"") for name in names]
    entries += [(path.split("/")[-1], 2, data.ljust(4096, b"\0")) for path, data in streams.items()]
    parents = [None] + [0] * len(names) + [
        names.index(path.split("/")[0]) + 1 if "/" in path else 0 for path in streams
    ]
    end, free = 0xFFFFFFFE, 0xFFFFFFFF
    body, table, starts = b"", [], []
    for _, _, data in entries:
        size = -(-len(data) // 512)
        starts.append(len(table) if size else end)
        table += [*range(len(table) + 1, len(table) + size), end] if size else []
        body += data.ljust(size * 512, b"\0")
    listing = b""
    for number, (name, kind, data) in enumerate(entries):
        same = [n for n in range(number + 1, len(entries)) if parents[n] == parents[number]]
        inside = [n for n in range(len(entries)) if parents[n] == number]
        raw = name.encode("utf-16-le")
        listing += raw.ljust(64, b"\0") + struct.pack(
            "<HBBIII36xIQ", len(raw) + 2, kind, 1, free, same[0] if number and same else free,
            inside[0] if inside else free, starts[number], len(data),
        )
    first = len(table)
    size = -(-len(listing) // 512)
    table += [*range(first + 1, first + size), end]
    body += listing.ljust(size * 512, b"\0")
    fats = next(n for n in range(1, 110) if n * 128 >= len(table) + n)
    where = [len(table) + n for n in range(fats)]
    table += [0xFFFFFFFD] * fats
    body += struct.pack(f"<{fats * 128}I", *table, *[free] * (fats * 128 - len(table)))
    head = struct.pack(
        "<8s16x5H6x9I", files.OLE, 0x3E, 3, 0xFFFE, 9, 6, 0, fats, first, 0, 4096, end, 0, end, 0
    )
    return head + struct.pack("<109I", *where, *[free] * (109 - fats)) + body


def record(tag, level, data):
    size = min(len(data), 0xFFF)
    long = struct.pack("<I", len(data)) if size == 0xFFF else b""
    return struct.pack("<I", tag | level << 10 | size << 20) + long + data


def hwp_paragraph(text, shape=0, level=0):
    raw = text.encode("utf-16-le") if isinstance(text, str) else text
    return record(66, level, struct.pack("<IIH12x", len(raw) // 2, 0, shape)) + record(67, level + 1, raw)


def hwp(section, flags=1, info=b""):
    def packed(data):
        opener = zlib.compressobj(wbits=-15)
        return opener.compress(data) + opener.flush() if flags & 1 else data

    head = b"HWP Document File".ljust(32, b"\0") + struct.pack("<II", 0x05000300, flags)
    return ole({"FileHeader": head, "DocInfo": packed(info), "BodyText/Section0": packed(section)})


def hwpx(section, header="<h/>", **parts):
    return zipped({
        "mimetype": "application/hwp+zip",
        "Contents/header.xml": header,
        "Contents/section0.xml": f"<sec>{section}</sec>",
        **parts,
    })


def pages(name, data):
    file = asyncio.run(read_upload("file_1", name, data))
    assert file.kind == "text" and file.data == data
    return file.pages


def refusal(name, data):
    with pytest.raises(FileRejected) as refused:
        asyncio.run(read_upload("file_1", name, data))
    return str(refused.value)


# --- 형식마다 ---


def test_word_keeps_headings_numbers_and_tables():
    numbering = (
        '<w:numbering xmlns:w="w"><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
        '<w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>'
        '<w:num w:numId="7"><w:abstractNumId w:val="0"/></w:num></w:numbering>'
    )
    styles = (
        '<w:styles xmlns:w="w"><w:style w:styleId="a1"><w:name w:val="heading 1"/></w:style></w:styles>'
    )
    notes = (
        '<w:footnotes xmlns:w="w"><w:footnote w:type="separator" w:id="0">' + p("줄") + "</w:footnote>"
        '<w:footnote w:id="2">' + p("세금 포함") + "</w:footnote></w:footnotes>"
    )
    item = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="7"/></w:numPr>'
    body = (
        p("견적서", '<w:pStyle w:val="a1"/>') + p("납기 확인", item) + p("대금 지급", item)
        + "<w:tbl><w:tr><w:tc><w:p/></w:tc>"
        '<w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>' + p("상반기") + "</w:tc></w:tr>"
        '<w:tr><w:tc><w:tcPr><w:vMerge w:val="restart"/></w:tcPr>' + p("매출") + "</w:tc>"
        "<w:tc>" + p("1월") + "</w:tc><w:tc>" + p("120") + "</w:tc></w:tr>"
        "<w:tr><w:tc><w:tcPr><w:vMerge/></w:tcPr><w:p/></w:tc>"
        "<w:tc>" + p("2월") + "</w:tc><w:tc>" + p("90") + "</w:tc></w:tr></w:tbl>"
        '<w:p><w:r><w:t>합계 210</w:t><w:footnoteReference w:id="2"/></w:r>'
        '<w:del><w:r><w:delText>옛 합계 999</w:delText></w:r></w:del><w:ins><w:r><w:t> 확정</w:t></w:r></w:ins></w:p>'
    )
    data = word(body, **{
        "word/_rels/document.xml.rels": links(
            ("styles", "styles.xml"), ("numbering", "numbering.xml"), ("footnotes", "footnotes.xml")
        ),
        "word/styles.xml": styles, "word/numbering.xml": numbering, "word/footnotes.xml": notes,
    })
    assert pages("견적서.docx", data) == [
        "(〃 는 위나 왼쪽과 합친 칸)\n# 견적서\n1. 납기 확인\n2. 대금 지급\n"
        "|  | 상반기 | 〃 |\n| 매출 | 1월 | 120 |\n| 〃 | 2월 | 90 |\n\n합계 210(주: 세금 포함) 확정"
    ]


def test_excel_shows_sheets_dates_and_saved_results():
    book = Workbook()
    sheet = book.active
    sheet.title = "1월 지출"
    sheet.append(["날짜", "품목", "금액", "비율"])
    sheet.append([date(2027, 1, 3), "커피", 4500, 0.25])
    sheet.append([datetime(2027, 1, 4, 18, 30), "저녁", 13500.5, 0.75])
    sheet.append([None, "합계", "=SUM(C2:C3)"])
    sheet["D2"].number_format = sheet["D3"].number_format = "0%"
    book.create_sheet("메모").append(["1월", "=1+1"])
    book["메모"].sheet_state = "hidden"
    out = io.BytesIO()
    book.save(out)
    # openpyxl 은 수식의 결과를 적지 않는다. 엑셀이 저장한 파일처럼 한 칸에만 적는다.
    with zipfile.ZipFile(out) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    part = "xl/worksheets/sheet1.xml"
    parts[part] = parts[part].replace(b"</f><v></v>", b"</f><v>18000.5</v>").replace(b"</f><v />", b"</f><v>18000.5</v>")
    assert pages("지출.xlsx", zipped(parts)) == [
        "(시트 2개: 1월 지출(1쪽), 메모(2쪽))\n[시트: 1월 지출]\n행 | A | B | C | D\n1 | 날짜 | 품목 | 금액 | 비율\n"
        "2 | 2027-01-03 | 커피 | 4500 | 25%\n3 | 2027-01-04 18:30 | 저녁 | 13500.5 | 75%\n4 |  | 합계 | 18000.5",
        "[시트: 메모 (숨긴 시트)]\n행 | A | B\n1 | 1월 | =1+1 (계산한 값이 파일에 없음)",
    ]


def test_a_long_sheet_is_split_with_its_header_and_says_where_it_stopped():
    book = Workbook(write_only=True)
    sheet = book.create_sheet("거래")
    sheet.append(["번호", "내용"])
    for number in range(8_000):
        sheet.append([number, "가" * 50])
    out = io.BytesIO()
    book.save(out)
    read = pages("거래.xlsx", out.getvalue())
    assert all(page.startswith("[시트: 거래] (이어서)\n행 | A | B\n1 | 번호 | 내용\n") for page in read[1:])
    assert max(map(len, read)) < 4_300
    last = int(read[-1].splitlines()[-2].partition(" ")[0])
    assert 4_000 < last < 8_000
    assert read[0].startswith(f"(글이 많아 다 읽지 못했다. 시트 '거래' 은 {last:,}행까지만 읽었다)")
    assert read[-1].endswith(f"(여기까지만 읽었다. {last:,}행 뒤는 읽지 않았다)")


def test_slides_come_in_order_with_their_notes():
    def shape(text, role):
        return (
            f'<p:sp><p:nvSpPr><p:nvPr><p:ph type="{role}"/></p:nvPr></p:nvSpPr>'
            f"<p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>"
        )

    def slide(*shapes, root="sld"):
        return (
            f'<p:{root} xmlns:p="p" xmlns:a="a"><p:cSld><p:spTree>{"".join(shapes)}</p:spTree></p:cSld></p:{root}>'
        )

    show = (
        f'<p:presentation xmlns:p="p" xmlns:r="{RELATIONSHIPS}"><p:sldIdLst><p:sldId id="256" r:id="r2"/>'
        '<p:sldId id="257" r:id="r1"/></p:sldIdLst></p:presentation>'
    )
    data = zipped(office("ppt/presentation.xml", SLIDES_TYPE, show, **{
        "ppt/_rels/presentation.xml.rels": links(("slide", "slides/slide1.xml"), ("slide", "slides/slide2.xml")),
        "ppt/slides/slide1.xml": slide(shape("일정", "title"), shape("3월 출시", "body"), shape("2", "sldNum")),
        "ppt/slides/slide2.xml": slide(shape("사업 계획", "ctrTitle")),
        "ppt/slides/_rels/slide1.xml.rels": links(("notesSlide", "../notesSlides/notesSlide1.xml")),
        "ppt/notesSlides/notesSlide1.xml": slide(shape("날짜를 강조한다", "body"), root="notes"),
    }))
    assert pages("계획.pptx", data) == [
        "[슬라이드 1]\n# 사업 계획", "[슬라이드 2]\n# 일정\n3월 출시\n메모:\n날짜를 강조한다"
    ]


NOTICE = ["(〃 는 위나 왼쪽과 합친 칸)\n# 1. 목적\n지원 사업을 알립니다.\n| 구분 | 〃 | 금액 |\n| 운영비 | 인건비 | 300 |\n| 〃 | 임차료 | 50 |"]
NOTICE_CELLS = [
    (0, 0, 1, 2, "구분"), (0, 2, 1, 1, "금액"),
    (1, 0, 2, 1, "운영비"), (1, 1, 1, 1, "인건비"), (1, 2, 1, 1, "300"),
    (2, 1, 1, 1, "임차료"), (2, 2, 1, 1, "50"),
]


def hwpx_notice():
    def cell(row, column, down, right, text):
        return (
            f"<tc><subList><p><run><t>{text}</t></run></p></subList>"
            f'<cellAddr rowAddr="{row}" colAddr="{column}"/><cellSpan rowSpan="{down}" colSpan="{right}"/></tc>'
        )

    header = (
        '<h><paraPr id="0"/><paraPr id="1"><heading type="OUTLINE" idRef="0" level="0"/></paraPr>'
        '<numbering id="1"><paraHead level="1" numFormat="DIGIT" start="1">^1.</paraHead></numbering></h>'
    )
    table = "<tbl>" + "".join(f"<tr>{cell(*one)}</tr>" for one in NOTICE_CELLS) + "</tbl>"
    return hwpx(
        '<p paraPrIDRef="1"><run><secPr outlineShapeIDRef="1"/><t>목적</t></run></p>'
        '<p paraPrIDRef="0"><run><t>지원 사업을 알립니다.</t></run></p>'
        f'<p paraPrIDRef="0"><run>{table}</run></p>',
        header,
    )


def hwp_notice(flags=1):
    first = "^1.".encode("utf-16-le")
    numbering = struct.pack("<IHHI", 0, 0, 0, 0) + struct.pack("<H", 3) + first
    numbering += struct.pack("<IHHIH", 0, 0, 0, 0, 0) * 6 + struct.pack("<H7I", 0, *[1] * 7)
    info = record(23, 0, numbering)
    info += record(25, 0, bytes(54)) + record(25, 0, struct.pack("<I", 1 << 23).ljust(54, b"\0"))
    table = record(71, 1, b" lbt".ljust(46, b"\0")) + record(77, 2, bytes(22))
    for row, column, down, right, text in NOTICE_CELLS:
        table += record(72, 2, bytes(8) + struct.pack("<4H", column, row, right, down)) + hwp_paragraph(text, level=2)
    anchor = struct.pack("<H12xH", 11, 11)
    return hwp(
        hwp_paragraph("목적", shape=1) + hwp_paragraph("지원 사업을 알립니다.") + hwp_paragraph(anchor) + table,
        flags, info,
    )


@pytest.mark.parametrize(
    ("name", "data"),
    [("공고.hwpx", hwpx_notice()), ("공고.hwp", hwp_notice()), ("압축 안 함.hwp", hwp_notice(flags=0))],
)
def test_both_hangul_formats_read_the_same(name, data):
    assert pages(name, data) == NOTICE


def test_a_document_that_carries_a_pdf_is_still_a_document():
    parts = office("word/document.xml", WORD_TYPE, '<w:document xmlns:w="w"><w:body>' + p("본문") + "</w:body></w:document>")
    assert pages("a.docx", zipped({"a.pdf": pdf("inside"), **parts}, zipfile.ZIP_STORED)) == ["본문"]


# --- 읽지 못하는 파일 ---

ENTITY = '<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><w:document xmlns:w="w"><w:body>&x;</w:body></w:document>'


@pytest.mark.parametrize(
    ("name", "data", "message"),
    [
        ("a.docx", ole({"EncryptedPackage": b"x"}), "암호가 걸린"),
        ("a.hwp", hwp(b"", flags=3), "암호가 걸린"),
        ("a.hwpx", hwpx("", **{"META-INF/manifest.xml": "<m><encryption-data/></m>"}), "암호가 걸린"),
        ("a.hwp", hwp(b"", flags=5), "배포용"),
        ("a.hwp", b"HWP Document File V3.00 \x1a\x01\x02\x03\x04\x05", "한글 97 이전"),
        ("a.doc", ole({"WordDocument": b"x"}), "옛 워드 형식(.doc)은 읽지 못합니다. 파일을 열고 '다른 이름으로 저장'에서 .docx"),
        ("a.xls", ole({"Workbook": b"x"}), "옛 엑셀 형식(.xls)"),
        ("a.ppt", ole({"PowerPoint Document": b"x"}), "옛 파워포인트 형식(.ppt)"),
        ("a.docx", b"PK\x03\x04\x00\x00", "손상"),
        ("a.hwp", files.OLE + b"broken", "손상"),
        ("a.xlsx", b"\x00\x01secured by company\x00", "문서 보안"),
        ("a.msg", ole({"__properties": b"x"}), "한글(hwp, hwpx)"),
        ("a.zip", zipped({"a.txt": "a"}), "한글(hwp, hwpx)"),
        # 엔티티로 서버의 파일을 읽거나 글을 부풀리지 못한다.
        ("a.docx", zipped(office("word/document.xml", WORD_TYPE, ENTITY)), "손상"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_documents_that_cannot_be_read_say_why(name, data, message):
    assert message in refusal(name, data)


@pytest.mark.parametrize(
    ("name", "make"),
    [
        ("글.docx", lambda: word(" " * 160_000_000)),
        ("글.hwp", lambda: hwp(bytes(160_000_000))),
        ("파일 수.docx", lambda: word("", **{f"x{n}": "" for n in range(10_000)})),
        ("표.hwpx", lambda: hwpx(
            '<p><run><tbl><tr><tc><cellSpan rowSpan="99999" colSpan="99999"/></tc></tr></tbl></run></p>'
        )),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_small_files_that_grow_huge_are_refused(name, make):
    assert "너무 커서" in refusal(name, make())


def test_macros_and_outside_links_are_left_alone():
    outside = links(("attachedTemplate", "http://127.0.0.1:9/evil.dotm"), mode=' TargetMode="External"')
    data = word(p("본문"), "application/vnd.ms-word.document.macroEnabled.main+xml", **{
        "word/_rels/document.xml.rels": outside, "word/vbaProject.bin": b"macro",
    })
    file = asyncio.run(read_upload("file_1", "a.docm", data))
    assert file.pages == ["본문"] and label(file) == "워드"
    assert file.mime == "application/vnd.ms-word.document.macroEnabled.12"


# --- 채팅 ---


def test_a_document_in_chat_is_read_and_comes_back_as_it_was(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("운영비는 350입니다")])
    data = hwp_notice()
    file_id = attach(client, "공고.hwp", data)
    accepted = ask(client, "운영비가 얼마야?", file_id)
    text = shown(sent[0]["messages"][-1])[0]
    assert f"- {file_id}: 공고.hwp (한글)" in text and NOTICE[0] in text

    items = client.get(f"/api/v1/conversations/{accepted['conversation_id']}/messages").json()["items"]
    info = items[0]["attachments"][0]
    # 이 종류를 모르는 옛 앱과 옛 서버도 글로 다룬다.
    assert (info["kind"], info["mime"]) == ("text", "application/x-hwp")
    response = client.get(f"/api/v1/files/{file_id}")
    assert response.content == data and response.headers["content-type"] == "application/x-hwp"

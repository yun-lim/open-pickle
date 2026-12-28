"""워드, 엑셀, 파워포인트, 한글 파일을 올리면 모델이 글, 표, 시트, 쪽을 읽는다."""
from __future__ import annotations

import asyncio
import io
import re
import struct
import zipfile
import zlib
from datetime import date, datetime

import pytest
from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont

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
    # 진짜 파일처럼 목록을 앞에 두어, 뒤가 잘려도 이름과 크기는 읽힌다.
    listed = -(-len(entries) // 4)
    sizes = [-(-len(data) // 512) for _, _, data in entries]
    fats = next(n for n in range(1, 110) if n * 128 >= n + listed + sum(sizes))
    table = [0xFFFFFFFD] * fats
    starts = []
    for size in (listed, *sizes):
        starts.append(len(table) if size else end)
        table += [*range(len(table) + 1, len(table) + size), end] if size else []
    listing = b""
    for number, (name, kind, data) in enumerate(entries):
        same = [n for n in range(number + 1, len(entries)) if parents[n] == parents[number]]
        inside = [n for n in range(len(entries)) if parents[n] == number]
        raw = name.encode("utf-16-le")
        listing += raw.ljust(64, b"\0") + struct.pack(
            "<HBBIII36xIQ", len(raw) + 2, kind, 1, free, same[0] if number and same else free,
            inside[0] if inside else free, starts[number + 1], len(data),
        )
    head = struct.pack(
        "<8s16x5H6x9I", files.OLE, 0x3E, 3, 0xFFFE, 9, 6, 0, fats, starts[0], 0, 4096, end, 0, end, 0
    ) + struct.pack("<109I", *range(fats), *[free] * (109 - fats))
    chains = struct.pack(f"<{fats * 128}I", *table, *[free] * (fats * 128 - len(table)))
    body = b"".join(data.ljust(size * 512, b"\0") for size, (_, _, data) in zip(sizes, entries, strict=True))
    return head + chains + listing.ljust(listed * 512, b"\0") + body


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
    parts["xl/workbook.xml"] = parts["xl/workbook.xml"].replace(b'fullCalcOnLoad="1"', b"")
    part = "xl/worksheets/sheet1.xml"
    parts[part] = parts[part].replace(b"</f><v></v>", b"</f><v>18000.5</v>").replace(b"</f><v />", b"</f><v>18000.5</v>")
    assert pages("지출.xlsx", zipped(parts)) == [
        "(시트 2개: 1월 지출(1쪽), 메모(2쪽))\n[시트: 1월 지출]\n행 | A | B | C | D\n1 | 날짜 | 품목 | 금액 | 비율\n"
        "2 | 2027-01-03 | 커피 | 4500 | 25%\n3 | 2027-01-04 18:30 | 저녁 | 13500.5 | 75%\n4 |  | 합계 | 18000.5",
        "[시트: 메모 (숨긴 시트)]\n행 | A | B\n1 | 1월 | =1+1 (계산한 값이 파일에 없음)",
    ]


def sheet_rows(rows, setup=lambda sheet: None):
    """(값, 표시 형식)들을 한 줄에 하나씩 적은 엑셀에서 읽은 줄들. 앞의 시트 이름과 칸 이름은 뺀다."""
    book = Workbook()
    for number, (value, code) in enumerate(rows, start=1):
        cell = book.active.cell(number, 1, value)
        if code:
            cell.number_format = code
    setup(book.active)
    out = io.BytesIO()
    book.save(out)
    return "\n".join(pages("a.xlsx", out.getvalue())).splitlines()


NUMBERS = [
    (1012345678, "0##-####-####", "010-1234-5678"),
    (1012345678, "[<=9999999]####-####;(0##) ####-####", "(010) 1234-5678"),
    (5551234, "[<=9999999]####-####;(0##) ####-####", "555-1234"),
    (1012345678, "0##########", "01012345678"),
    (1012345678, '000"-"0000"-"0000', "010-1234-5678"),
    (9012311234567, "000000\\-0000000", "901231-1234567"),
    (42, "00000", "00042"),
    (1234567, "#,##0,", "1234.567(실제 값 1234567)"),
    (1234567, '#,##0,"천원"', "1234.567천원(실제 값 1234567)"),
    (-2500000, "#,##0,,;△#,##0,,", "-2.5(실제 값 -2500000)"),
    (1234.5, '"$"#,##0.00', "$1234.5"),
    (4500, "[$₩-412]#,##0", "₩4500"),
    (-4500, '#,##0"원";[Red](#,##0"원")', "-4500원"),
    (25, '0"%"', "25%"),
    (0.125, "0.0%", "12.5%"),
    (0.1 + 0.2, "0.00", "0.3"),
    (0, '_-* #,##0_-;-* #,##0_-;_-* "-"_-;_-@_-', "0"),
    (0, '_-* #,##0_-;-* #,##0_-;_-* "-"??_-;_-@_-', "0"),
    (0, '_-"₩"* #,##0_-;-"₩"* #,##0_-;_-"₩"* "-"??_-;_-@_-', "₩0"),
    (-3, '0"(예정)"', "-3(예정)"),
    (1, '"예";"예";"아니오"', "예(1)"),
    (0, '"예";"예";"아니오"', "아니오(0)"),
    (-3, '"상승";"하락";"보합"', "하락(-3)"),
    (5, 'G/표준"원"', "5원"),
    (46384, "aaa", "2026-12-28"),
    (46384, "aaaa", "2026-12-28"),
    (1, "h:mm", "24:00"),
    (1.5, "[h]:mm", "36:00"),
]


def test_excel_numbers_mean_what_the_sheet_shows():
    read = sheet_rows([(value, code) for value, code, _ in NUMBERS])[2:]
    assert read == [f"{n} | {shown}" for n, (_, _, shown) in enumerate(NUMBERS, start=1)]


def saved(row, *changes):
    """한 줄짜리 엑셀의 시트를 다른 프로그램이 저장한 모양으로 바꿔 읽은 마지막 줄."""
    book = Workbook()
    book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    with zipfile.ZipFile(out) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    assert b'fullCalcOnLoad="1"' in parts["xl/workbook.xml"]
    part = "xl/worksheets/sheet1.xml"
    for old, new in changes:
        parts[part], found = re.subn(old, new, parts[part])
        assert found == 1
    return pages("a.xlsx", zipped(parts))[0].splitlines()[-1]


def test_a_formula_saved_before_it_was_calculated_is_marked():
    shown = saved([100, 200, "=SUM(A1:B1)"], (rb"</f><v ?/>|</f><v></v>", b"</f><v>0</v>"))
    assert shown == "1 | 100 | 200 | 0 (=SUM(A1:B1) 를 다시 계산하기 전 값)"


def test_long_numbers_keep_every_digit_the_file_has():
    shown = saved([111, 222], (b"<v>111</v>", b"<v>1234567890123456789</v>"), (b"<v>222</v>", b"<v>1.23456789012346E+18</v>"))
    assert shown == "1 | 1234567890123456789 | 1234567890123460000(앞의 열다섯 자리만 파일에 있음)"


def test_merged_and_hidden_cells_are_told():
    def setup(sheet):
        sheet["B1"], sheet["C1"], sheet["B2"], sheet["C2"] = "1월", 10, "2월", 20
        sheet["B3"], sheet["A3"] = "합계", None
        sheet.merge_cells("A1:A2")
        sheet.merge_cells("B3:C3")
        sheet.column_dimensions["C"].hidden = True

    assert sheet_rows([("영업부", ""), (None, "")], setup)[2:] == [
        "행 | A | B | C(숨긴 열)", "1 | 영업부 | 1월 | 10", "2 | 〃 | 2월 | 20", "3 |  | 합계 | 〃"
    ]


def test_columns_of_a_wide_sheet_keep_their_names():
    book = Workbook()
    book.active.append([f"값{n}" for n in range(1, 701)])
    out = io.BytesIO()
    book.save(out)
    read = pages("a.xlsx", out.getvalue())
    assert " | AX | (모두 700칸)" in read[0] and " | 값50 | AY: 값51 | " in "".join(read)
    # 긴 줄은 칸 사이에서만 나뉜다.
    assert len(read) > 2 and all(page.splitlines()[-1].startswith((" | ", "1 | ")) for page in read[1:])


def test_what_lies_over_the_cells_is_told():
    def boxed(book):
        out = io.BytesIO()
        book.save(out)
        with zipfile.ZipFile(out) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        parts["xl/worksheets/_rels/sheet1.xml.rels"] = links(
            ("drawing", "../drawings/drawing1.xml"), ("ctrlProp", "../ctrlProps/ctrlProp1.xml")
        )
        parts["xl/drawings/drawing1.xml"] = (
            '<x:wsDr xmlns:x="x" xmlns:a="a"><x:twoCellAnchor><x:sp><x:txBody><a:p><a:r><a:t>2027년 견적서</a:t></a:r></a:p>'
            "</x:txBody></x:sp></x:twoCellAnchor><x:oneCellAnchor><x:pic/></x:oneCellAnchor><x:absoluteAnchor>"
            "<x:graphicFrame><a:chart/></x:graphicFrame></x:absoluteAnchor></x:wsDr>"
        )
        return "\n".join(pages("견적.xlsx", zipped(parts)))

    over = "(칸 밖에 얹은 글과 그림)\n2027년 견적서\n(그림)\n(차트)\n(확인란과 목록 단추에서 고른 값은 읽지 못함)"
    book = Workbook()
    assert boxed(book) == f"[시트: Sheet]\n(칸에 적은 글은 없음)\n{over}"
    book.active.append(["합계", 300])
    assert boxed(book) == f"[시트: Sheet]\n행 | A | B\n1 | 합계 | 300\n{over}"


def test_slide_numbers_and_check_marks_that_are_not_letters_are_read():
    def line(text, mark="", level=0):
        return f'<a:p><a:pPr lvl="{level}">{mark}</a:pPr><a:r><a:t>{text}</a:t></a:r></a:p>'

    def auto(kind="arabicPeriod", start=""):
        return f'<a:buAutoNum type="{kind}"{start}/>'

    check = '<a:buFont typeface="Wingdings"/><a:buChar char="\u00fe"/>'
    said = "".join([
        line("예약", auto()), line("결제", auto()), line("카드", auto("alphaLcParenR"), 1), line("현금", auto("alphaLcParenR"), 1),
        line("", auto()), line("출발", auto()), line("점심", auto("circleNumDbPlain")), line("설명"), line("처음부터", auto()),
        line("이어서", auto(start=' startAt="7"')), line("묶음", auto("romanUcParenBoth")), line("점", '<a:buChar char="•"/>'),
        line("끝낸 일", check), line("남은 일", '<a:buChar char="☐"/>', 1), line("없음", "<a:buNone/>"),
    ])
    show = (
        f'<p:presentation xmlns:p="p" xmlns:r="{RELATIONSHIPS}"><p:sldIdLst><p:sldId id="256" r:id="r1"/>'
        "</p:sldIdLst></p:presentation>"
    )
    slide = f'<p:sld xmlns:p="p" xmlns:a="a"><p:cSld><p:spTree><p:sp><p:txBody>{said}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
    data = zipped(office("ppt/presentation.xml", SLIDES_TYPE, show, **{
        "ppt/_rels/presentation.xml.rels": links(("slide", "slides/slide1.xml")), "ppt/slides/slide1.xml": slide,
    }))
    assert pages("순서.pptx", data)[0].splitlines()[1:] == [
        "1. 예약", "2. 결제", "  a) 카드", "  b) 현금", "3. 출발", "① 점심", "설명", "1. 처음부터", "7. 이어서", "(I) 묶음", "- 점",
        "- ☑ 끝낸 일", "  - ☐ 남은 일", "없음",
    ]


def test_text_in_hidden_shapes_is_told_apart():
    def box(text, hidden="", role=""):
        holder = f'<x:nvPr><x:ph type="{role}"/></x:nvPr>' if role else ""
        lines = "<a:br/>".join(f"<a:r><a:t>{line}</a:t></a:r>" for line in text.split("|"))
        return (
            f'<x:sp><x:nvSpPr><x:cNvPr id="2" name="a"{hidden}/>{holder}</x:nvSpPr>'
            f"<x:txBody><a:p>{lines}</a:p></x:txBody></x:sp>"
        )

    off, on = ' hidden="1"', ' hidden="0"'
    table = "<a:tbl><a:tr><a:tc><a:txBody><a:p><a:r><a:t>옛 값</a:t></a:r></a:p></a:txBody></a:tc></a:tr></a:tbl>"
    group = f'<x:grpSp><x:nvGrpSpPr><x:cNvPr id="3" name="b"{off}/></x:nvGrpSpPr>{box("묶음")}{box("안", off)}</x:grpSp>'
    shapes = (
        f'{box("새 합계 300")}{box("옛 합계 999|세금 빼고", off)}{box("보임", on)}{group}<x:pic/>'
        f'<x:graphicFrame><x:nvGraphicFramePr><x:cNvPr id="4" name="c"{off}/></x:nvGraphicFramePr>{table}</x:graphicFrame>'
    )
    said = "새 합계 300\n(숨긴 글) 옛 합계 999\n(숨긴 글) 세금 빼고\n보임\n(숨긴 글) 묶음\n(숨긴 글) 안\n(그림)\n(숨긴 글)\n옛 값"

    out = io.BytesIO()
    Workbook().save(out)
    with zipfile.ZipFile(out) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    parts["xl/worksheets/_rels/sheet1.xml.rels"] = links(("drawing", "../drawings/drawing1.xml"))
    parts["xl/drawings/drawing1.xml"] = (
        f'<x:wsDr xmlns:x="x" xmlns:a="a"><x:twoCellAnchor><x:from/>{shapes}</x:twoCellAnchor></x:wsDr>'
    )
    assert pages("견적.xlsx", zipped(parts))[0].endswith(f"(칸 밖에 얹은 글과 그림)\n{said}")

    show = (
        f'<p:presentation xmlns:p="p" xmlns:r="{RELATIONSHIPS}"><p:sldIdLst><p:sldId id="256" r:id="r1"/>'
        "</p:sldIdLst></p:presentation>"
    )
    slide = (
        f'<x:sld xmlns:x="x" xmlns:a="a"><x:cSld><x:spTree>{box("옛 제목", off, "title")}{shapes}</x:spTree></x:cSld></x:sld>'
    )
    data = zipped(office("ppt/presentation.xml", SLIDES_TYPE, show, **{
        "ppt/_rels/presentation.xml.rels": links(("slide", "slides/slide1.xml")), "ppt/slides/slide1.xml": slide,
    }))
    assert pages("계획.pptx", data) == [f"[슬라이드 1]\n(숨긴 글) 옛 제목\n{said}"]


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


def test_a_workbook_cut_in_the_middle_says_the_row_it_really_reached():
    book = Workbook(write_only=True)
    for name in "가나다라마":
        sheet = book.create_sheet(name)
        sheet.append([f"{column}번째 항목의 이름" for column in range(40)])
        for number in range(3_500):
            sheet.append([number, name * 100])
    out = io.BytesIO()
    book.save(out)
    read = pages("거래.xlsx", out.getvalue())
    assert sum(map(len, read)) <= 1_000_000 and "약" not in read[0].splitlines()[0]
    told = dict(re.findall(r"시트 '(.)' 은 (읽지 않았다|[\d,]+행)", read[0].splitlines()[0]))
    listed = re.findall(r"(.)\((\d+)쪽\)", read[0].splitlines()[1])
    assert [name for name, _ in listed] == list("가나다") and told["라"] == told["마"] == "읽지 않았다"
    for (name, first), after in zip(listed, [*(int(page) for _, page in listed[1:]), len(read) + 1]):
        assert f"[시트: {name}]" in read[int(first) - 1]
        rows = re.findall(r"^(\d+) \| ", read[after - 2], re.M)
        assert f"{int(rows[-1]):,}행" == told[name]


def word_text(body, **parts):
    return pages("a.docx", word(body, **parts))[0]


def test_word_equations_and_check_marks_keep_their_meaning():
    def run(inside):
        return f"<w:r>{inside}</w:r>"

    def m(name, inside):
        return f"<w:{name}>{inside}</w:{name}>"

    def letters(text):
        return m("r", m("t", text))

    half = m("f", m("num", letters("1")) + m("den", letters("2")))
    power = m("sSup", m("e", letters("10")) + m("sup", letters("6")))
    root = m("rad", m("deg", "") + m("e", letters("x")))
    assert word_text(f"<w:p>{run('<w:t>비율 </w:t>')}{m('oMath', half)}{run('<w:t> 규모 </w:t>')}{m('oMath', power)}</w:p>") == (
        "비율 (수식: (1/2)) 규모 (수식: 10^(6))"
    )
    assert word_text(f"<w:p>{m('oMath', root)}{m('oMath', letters('y'))}</w:p>") == "(수식: √(x))y"
    carbon = m("sPre", m("sub", letters("6")) + m("sup", letters("14")) + m("e", letters("C")))
    assert word_text(f"<w:p>{m('oMath', carbon)}</w:p>") == "(수식: _(6)^(14)C)"

    font = '<w:rPr><w:rFonts w:ascii="Wingdings"/></w:rPr>'
    for yes, no in (
        ('<w:sym w:font="Wingdings" w:char="F0FE"/>', '<w:sym w:font="Wingdings" w:char="F0A8"/>'),
        ("<w:t>\uf0fe</w:t>", "<w:t>\uf06f</w:t>"),
        (f"{font}<w:t>\u00fe</w:t>", f"{font}<w:t>o</w:t>"),
        ('<w:sym w:font="Wingdings 2" w:char="F052"/>', '<w:sym w:font="Wingdings 2" w:char="F0A3"/>'),
        ("<w:fldChar><w:ffData><w:checkBox><w:checked/></w:checkBox></w:ffData></w:fldChar>",
         '<w:fldChar><w:ffData><w:checkBox><w:default w:val="0"/></w:checkBox></w:ffData></w:fldChar>'),
    ):
        said = f"<w:p>{run(yes)}{run('<w:t> 동의 </w:t>')}{run(no)}{run('<w:t> 동의 안 함</w:t>')}</w:p>"
        assert word_text(said) == "☑ 동의 ☐ 동의 안 함"
    at_least = run('<w:sym w:font="Symbol" w:char="F0B3"/>')
    assert word_text(f"<w:p>{run('<w:t>나이 </w:t>')}{at_least}{run('<w:t> 19</w:t>')}</w:p>") == "나이 ≥ 19"


RAISED = [
    # 앞의 글, 첨자, 뒤의 글, 읽은 글
    ("10", "6", "원", "10^(6)원"),
    ("1,234", "1)", "억원", "1,234[1)]억원"),
    ("1,234", "주1)", "억원", "1,234[주1)]억원"),
    ("기업", "1)", " 300", "기업1) 300"),
    ("", "1)", "2,300", "[1)]2,300"),
    ("46", "*", "개", "46*개"),
    ("면적 5m", "2", "", "면적 5m^(2)"),
    ("10", "-6", "5", "10^(-6)5"),
]
LOWERED = [("H", "2", "O", "H2O"), ("log", "2", "8", "log_(2)8"), ("10", "2", "진수", "10_(2)진수")]


def in_word(text, place):
    look = {"up": "superscript", "down": "subscript"}.get(place, "baseline")
    return f'<w:r><w:rPr><w:vertAlign w:val="{look}"/></w:rPr><w:t>{text}</w:t></w:r>'


def in_slide(text, place):
    look = {"up": ' baseline="30000"', "down": ' baseline="-25000"'}.get(place, ' baseline="0"')
    return f"<a:r><a:rPr{look}/><a:t>{text}</a:t></a:r>"


def in_hwpx(text, place):
    return f'<run charPrIDRef="{["", "up", "down"].index(place)}"><t>{text}</t></run>'


def hwp_scripts(rows):
    info = b"".join(record(21, 0, bytes(46) + struct.pack("<I", bits << 15).ljust(26, b"\0")) for bits in (0, 1, 2))
    section = b""
    for row in rows:
        at, spans, raw = 0, b"", ""
        for text, place in row:
            spans += struct.pack("<II", at, ["", "up", "down"].index(place))
            at, raw = at + len(text), raw + text
        section += hwp_paragraph(raw) + record(68, 1, spans)
    return hwp(section, info=info)


def test_raised_and_lowered_text_does_not_join_the_number_beside_it():
    rows = [[(a, ""), (b, place), (c, "")] for place, all_ in (("up", RAISED), ("down", LOWERED)) for a, b, c, _ in all_]
    # 한 첨자가 둘로 나뉘어 적히기도 한다.
    rows.append([("10", ""), ("1", "up"), ("2", "up"), ("원", "")])
    wanted = [row[-1] for row in RAISED + LOWERED] + ["10^(12)원"]

    def runs(write):
        return ["".join(write(text, place) for text, place in row if text) for row in rows]

    document = "".join(f"<w:p>{row}</w:p>" for row in runs(in_word))
    assert word_text(document).splitlines() == wanted

    slide = "".join(f"<a:p>{row}</a:p>" for row in runs(in_slide))
    show = f'<p:presentation xmlns:p="p" xmlns:r="{RELATIONSHIPS}"><p:sldId r:id="r1"/></p:presentation>'
    assert pages("a.pptx", zipped(office("ppt/presentation.xml", SLIDES_TYPE, show, **{
        "ppt/_rels/presentation.xml.rels": links(("slide", "slides/slide1.xml")),
        "ppt/slides/slide1.xml": (
            '<p:sld xmlns:p="p" xmlns:a="a"><p:cSld><p:spTree><p:sp><p:txBody>'
            f"{slide}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
        ),
    })))[0].splitlines()[1:] == wanted

    header = '<h><charPr id="0"/><charPr id="1"><supscript/></charPr><charPr id="2"><subscript/></charPr></h>'
    new = pages("a.hwpx", hwpx("".join(f"<p>{row}</p>" for row in runs(in_hwpx)), header))
    assert new[0].splitlines() == wanted
    assert pages("a.hwp", hwp_scripts(rows))[0].splitlines() == wanted

    font = {"up": InlineFont(vertAlign="superscript"), "down": InlineFont(vertAlign="subscript"), "": InlineFont()}
    cells = [(CellRichText(*(TextBlock(font[place], text) for text, place in row if text)), "") for row in rows]
    assert [line.partition(" | ")[2] for line in sheet_rows(cells)[2:]] == wanted


def test_word_keeps_chosen_entries_and_old_word_art():
    def chosen(picked):
        entries = '<w:listEntry w:val="서울"/><w:listEntry w:val="부산"/>'
        return word_text(f"<w:p><w:r><w:fldChar><w:ffData><w:ddList>{picked}{entries}</w:ddList></w:ffData></w:fldChar></w:r></w:p>")

    assert chosen('<w:result w:val="1"/><w:default w:val="0"/>') == "[부산]"
    assert chosen('<w:default w:val="1"/>') == "[부산]"
    assert chosen("") == "[서울]"
    art = '<w:p><w:r><w:pict><v:shape xmlns:v="v"><v:textpath string="사업 공고"/></v:shape></w:pict></w:r></w:p>'
    assert word_text(art) == "사업 공고"


def test_word_counts_empty_numbered_paragraphs_and_tells_of_charts():
    numbering = (
        '<w:numbering xmlns:w="w"><w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0">'
        '<w:numFmt w:val="decimal"/><w:lvlText w:val="제%1조"/></w:lvl></w:abstractNum>'
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'
    )
    item = '<w:numPr><w:numId w:val="1"/></w:numPr>'
    chart = '<w:p><w:r><w:drawing><w:chart r:id="r9"/></w:drawing></w:r></w:p>'
    art = '<w:p><w:r><w:drawing><w:relIds r:dm="r2"/></w:drawing></w:r></w:p>'
    model = '<d:dataModel xmlns:d="d" xmlns:a="a"><d:pt><d:t><a:p><a:r><a:t>기획</a:t></a:r></a:p></d:t></d:pt></d:dataModel>'
    assert word_text(p("목적", item) + p("", item) + p("정의", item) + chart + art, **{
        "word/_rels/document.xml.rels": links(("numbering", "numbering.xml"), ("diagramData", "data1.xml")),
        "word/numbering.xml": numbering, "word/data1.xml": model,
    }) == "제1조 목적\n제2조\n제3조 정의\n(차트)\n\n(스마트아트)\n- 기획"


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

    check = (
        '<p:sp><p:txBody><a:p><a:r><a:rPr><a:sym typeface="Wingdings"/></a:rPr><a:t>\u00fe</a:t></a:r>'
        "<a:r><a:t> 승인</a:t></a:r></a:p></p:txBody></p:sp>"
    )
    show = (
        f'<p:presentation xmlns:p="p" xmlns:r="{RELATIONSHIPS}"><p:sldIdLst><p:sldId id="256" r:id="r2"/>'
        '<p:sldId id="257" r:id="r1"/></p:sldIdLst></p:presentation>'
    )
    data = zipped(office("ppt/presentation.xml", SLIDES_TYPE, show, **{
        "ppt/_rels/presentation.xml.rels": links(("slide", "slides/slide1.xml"), ("slide", "slides/slide2.xml")),
        "ppt/slides/slide1.xml": slide(shape("일정", "title"), shape("3월 출시", "body"), check, shape("2", "sldNum")),
        "ppt/slides/slide2.xml": slide(
            shape("사업 계획", "ctrTitle"), "<p:graphicFrame><p:oleObj/></p:graphicFrame>",
            "<p:pic><p:nvPicPr><p:nvPr><a:videoFile/></p:nvPr></p:nvPicPr></p:pic>",
        ),
        "ppt/slides/_rels/slide1.xml.rels": links(("notesSlide", "../notesSlides/notesSlide1.xml")),
        "ppt/notesSlides/notesSlide1.xml": slide(shape("날짜를 강조한다", "body"), root="notes"),
    }))
    assert pages("계획.pptx", data) == [
        "[슬라이드 1]\n# 사업 계획\n(차트나 끼워 넣은 개체)\n(영상)", "[슬라이드 2]\n# 일정\n3월 출시\n☑ 승인\n메모:\n날짜를 강조한다"
    ]


NOTICE = ["(〃 는 위나 왼쪽과 합친 칸)\n# 1. 목적\n지원 사업을 알립니다.\n표 1 지원 규모 (단위: 백만원)\n| 구분 | 〃 | 금액 |\n| 운영비 | 인건비 | 300 |\n| 〃 | 임차료 | 50 |"]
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
    caption = (
        '<caption><subList><p><run><t>표 </t><ctrl><autoNum num="1" numType="TABLE"/></ctrl>'
        "<t> 지원 규모 (단위: 백만원)</t></run></p></subList></caption>"
    )
    table = f"<tbl>{caption}" + "".join(f"<tr>{cell(*one)}</tr>" for one in NOTICE_CELLS) + "</tbl>"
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
    title = "표 ".encode("utf-16-le") + struct.pack("<H12xH", 18, 18) + " 지원 규모 (단위: 백만원)".encode("utf-16-le")
    table = record(71, 1, b" lbt".ljust(46, b"\0")) + record(72, 2, bytes(22)) + hwp_paragraph(title, level=2)
    table += record(71, 3, b"onta" + struct.pack("<IH6x", 4, 1)) + record(77, 2, bytes(22))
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


def hwp_form(kind, said):
    said = f"CommonSet:set:36:Name:wstring:4:Edit Editable:bool:1  {said} "
    form = kind * 2 + struct.pack("<IH", len(said), len(said)) + said.encode("utf-16-le")
    return hwp_paragraph(struct.pack("<H12xH", 11, 11)) + record(71, 1, b"mrof".ljust(46, b"\0")) + record(91, 2, form)


def test_form_boxes_say_what_is_chosen_or_that_it_is_unknown():
    unread, undecided = "(양식 칸을 읽지 못함)", "(골랐는지 정해지지 않은 칸)"
    old = [
        (b"tbc+", "ButtonSet:set:43:Caption:wstring:2:동의 Value:int:1 TriState:bool:0", "☑ 동의"),
        (b"tbc+", "ButtonSet:set:43:Caption:wstring:11:Value:int:1 Value:int:0", "☐ Value:int:1"),
        (b"tbr+", "Caption:wstring:2:여자 RadioGroupName:wstring:0: Value:int:0", "☐ 여자"),
        (b"tbc+", "Caption:wstring:2:기타 Value:int:2 TriState:bool:1", f"{undecided} 기타"),
        (b"boc+", "ComboBoxSet:set:40:ListBoxRows:int:4 Text:wstring:2:서울 EditEnable:bool:1", "[서울]"),
        (b"tde+", "EditSet:set:35:Text:wstring:0: MultiLine:bool:0", "[빈칸]"),
        (b"tbp+", "ButtonSet:set:24:Caption:wstring:2:제출", "[제출]"),
        (b"tbc+", "Caption:wstring:2:동의", unread),
        (b"tde+", "", unread),
        (b"tde+", "Text:wstring:-9:", "[빈칸]"),
        (b"wen+", "Text:wstring:2:새것", unread),
    ]
    bare = hwp_paragraph(struct.pack("<H12xH", 11, 11)) + record(71, 1, b"mrof".ljust(46, b"\0"))
    read = pages("신청서.hwp", hwp(b"".join(hwp_form(kind, said) for kind, said, _ in old) + bare))
    assert "".join(read).split("\n") == [shown for *_, shown in old] + [unread]

    new = [
        ('<checkBtn caption="동의" value="CHECKED"/>', "☑ 동의"),
        ('<radioBtn caption="여자" value="UNCHECKED"/>', "☐ 여자"),
        ('<checkBtn caption="기타" value="INDETERMINATE"/>', f"{undecided} 기타"),
        ('<comboBox selectedValue="02"><listItem displayText="서울" value="02"/></comboBox>', "[서울]"),
        ('<comboBox selectedValue="직접 쓴 값"/>', "[직접 쓴 값]"),
        ("<edit><text>홍길동</text></edit>", "[홍길동]"),
        ("<edit><text/></edit>", "[빈칸]"),
        ('<btn caption="제출"/>', "[제출]"),
        ("<scrollBar/>", unread),
    ]
    read = pages("신청서.hwpx", hwpx("".join(f"<p><run>{form}</run></p>" for form, _ in new)))
    assert "".join(read).split("\n") == [shown for _, shown in new]


def test_hangul_word_art_is_read_and_charts_and_videos_are_told():
    marked = ["2027 사업 공고\n지원 안내", "(차트나 끼워 넣은 개체)", "(영상)"]

    def drawn(tag, data):
        inside = record(76, 2, bytes(196)) + record(tag, 3, data)
        return hwp_paragraph(struct.pack("<H12xH", 11, 11)) + record(71, 1, b" osg".ljust(46, b"\0")) + inside

    art = bytes(32) + struct.pack("<H", 16) + "2027 사업 공고\n지원 안내".encode("utf-16-le")
    old = pages("공고.hwp", hwp(drawn(90, art) + drawn(84, bytes(30)) + drawn(98, bytes(8))))
    assert old == ["\n".join(marked)]

    chart = "<switch><case><chart/></case><default><ole/></default></switch>"
    forms = ('<textart text="2027 사업 공고␍␊지원 안내"/>', "<ole/>", "<video/>", chart)
    new = pages("공고.hwpx", hwpx("".join(f"<p><run>{one}</run></p>" for one in forms)))
    assert new == ["\n".join([*marked, "(차트)"])]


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
        ("a.docx", zipped(office("word/document.xml", WORD_TYPE, f"<!--{'x' * 70_000}-->{ENTITY}")), "손상"),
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


LETTERS = "가나다 " * 750_000


@pytest.mark.parametrize(
    ("name", "make"),
    [
        ("문단.docx", lambda: word(p(LETTERS))),
        ("문단.hwpx", lambda: hwpx(f"<p><run><t>{LETTERS}</t></run></p>")),
        ("문단.hwp", lambda: hwp(hwp_paragraph(LETTERS))),
        ("문단.pptx", lambda: zipped(office("ppt/presentation.xml", SLIDES_TYPE, (
            f'<p xmlns:r="{RELATIONSHIPS}"><sldId r:id="r1"/></p>'
        ), **{
            "ppt/_rels/presentation.xml.rels": links(("slide", "slide1.xml")),
            "ppt/slide1.xml": f"<sld><cSld><spTree><sp><txBody><p><r><t>{LETTERS}</t></r></p></txBody></sp></spTree></cSld></sld>",
        }))),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_one_endless_paragraph_is_cut_and_told(name, make):
    read = pages(name, make())
    assert 990_000 < sum(map(len, read)) < 1_001_000
    assert re.match(r"\(글이 많아 앞의 약 1,000,000자만 읽었다. 뒤의 약 [12],\d{3},\d{3}자는 읽지 않았다\)", read[0])
    assert "여기까지만 읽었다" in read[-1]


def test_endless_cells_and_sheet_names_are_cut():
    book = Workbook()
    book.active.append(["가" * 32_767] * 40)
    out = io.BytesIO()
    book.save(out)
    with zipfile.ZipFile(out) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    parts["xl/workbook.xml"] = parts["xl/workbook.xml"].replace(b'name="Sheet"', b'name="' + b"n" * 500_000 + b'"')
    read = pages("a.xlsx", zipped(parts))
    assert sum(map(len, read)) < 400_000 and f"[시트: {'n' * 100}]" in read[0]
    assert "1행의 앞부분까지만 읽었다" in read[0] and "1행의 앞부분까지만" not in read[1]


def test_the_server_takes_only_so_much_from_the_worker(monkeypatch, tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text("import sys\nwhile True: sys.stdout.write('x' * 65536)")
    monkeypatch.setattr(files, "WORKER", worker)
    monkeypatch.setattr(files, "WORKER_OUTPUT_MAX_BYTES", 1_000_000)
    assert "너무 많아" in refusal("a.docx", word(p("본문")))


def test_a_worker_stopped_while_it_still_sends_does_not_hold_the_server(monkeypatch, tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text("import sys\nwhile True: sys.stdout.write('x' * 65536)")

    async def give_up(process, data):
        await asyncio.sleep(0.5)  # 받는 쪽이 꽉 차 더 받지 않을 때까지
        raise FileRejected("너무 많아")

    monkeypatch.setattr(files, "WORKER", worker)
    monkeypatch.setattr(files, "_talk", give_up)
    with pytest.raises(FileRejected):
        asyncio.run(asyncio.wait_for(files._run_worker("office", b""), 10))


def test_a_hangul_file_that_did_not_arrive_whole_is_refused():
    long = b"".join(hwp_paragraph(f"{n}번째 문단 {n * 7919 % 10007}") for n in range(3_000))
    whole = hwp(long)
    assert "2999번째" in pages("a.hwp", whole)[-1]
    # 문단의 길이가 남은 글보다 길게 적힌 파일
    broken = long + struct.pack("<I", 67 | 1 << 10 | 500 << 20) + "잘린 글".encode("utf-16-le")
    for data in (whole[: len(whole) * 95 // 100], whole[: len(whole) // 2], hwp(broken)):
        assert "끝까지 오지 않았거나 망가져" in refusal("a.hwp", data)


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

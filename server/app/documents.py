"""모델이 쓴 글을 내려받을 파일로 만든다: PDF, 워드, 파워포인트, 엑셀, CSV, 마크다운, 텍스트 (#59)."""
from __future__ import annotations

import asyncio
import csv
import io
import re
from collections.abc import Awaitable, Callable
from html import escape
from pathlib import Path
from xml.etree.ElementTree import ParseError

from markdown_it import MarkdownIt
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .files import TEXT_MIMES, FileRecord, FileRejected, clean_name, split_text
from .office_writer import slide_file, text_width, word_file

FORMATS = (".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".md", ".txt")
MIMES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

# 엑셀에서 숫자로 넣을 칸. 0 으로 시작하는 전화번호와 15자리가 넘는 계좌번호는 글자로 둔다.
_NUMBER = re.compile(r"-?(0|[1-9]\d{0,14}|[1-9]\d{0,2}(,\d{3}){1,4})(\.\d{1,6})?")
COLUMN_MAX_WIDTH = 50

# CSV 에는 글자라는 표시가 없어, 이렇게 시작하는 칸을 엑셀이 수식으로 실행한다.
_FORMULA = re.compile(r"[\s\ufeff]*[=+\-@\uff1d\uff0b\uff0d\uff20]|[\t\r]")
# 빈칸 표시 "-" 와 "-5,000원", "+3.5%" 에는 실행할 것이 없다.
_SIGNED_AMOUNT = re.compile(r"-|[+-][0-9][0-9,]*(\.[0-9]+)?(%|℃|[가-힣]{1,3})?")

# 글에 섞인 HTML 은 글자로 보여 주고, 그림은 밖에서 받아 와야 하므로 뺀다.
_MARKDOWN = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable("table").disable("image")

# 마크다운 규칙은 "**금액(3개월)**을" 처럼 괄호 바로 뒤에 한글이 오면 굵은 글씨로 보지 않는다.
_LEFT_BOLD = re.compile(
    r"(<pre\b.*?</pre>)|\*\*(?=\S)((?:<code>[^<]*</code>|</?a\b[^>*]*>|[^*<])+?)(?<=\S)\*\*|<code>[^<]*</code>",
    re.DOTALL,
)
_FENCE = re.compile(r" {0,3}(`{3}|~{3})")
_TABLE_ROW = re.compile(r" {0,3}\|.*\|[ \t]*")
_TABLE_RULE = re.compile(r"[ |:-]*-[ |:-]*")
_TABLE_LINE = re.compile(r"(?<!\\)\|")
# XML 에 적을 수 없는 글자
_NOT_XML = re.compile("[^\t\n\r -\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_CHECKBOX = re.compile(r"<li>(\s*<p>)?\[([ xX])\] ")

# 태그와 코드는 그대로 두고 그 사이의 글만 고친다.
_MARKUP = re.compile(r"(<(pre|code)\b.*?</\2>|<[^>]+>)", re.DOTALL)
# 칸보다 긴 웹 주소와, 한글·가나·한자까지 붙여 쓴 긴 글만 가운데서 끊을 수 있다.
_ADDRESS = r"[!-;=?-~]{21,}"
_LONG = r"(?P<long>[!-;=?-~가-힣\u3001-\u30ff\u3400-\u9fff\uff01-\uffef]{21,})"
# 줄 끝에서 나뉘면 잘못 읽는 날짜, 시각, 전화번호, 범위, 금액. 가운뎃점과 물결표는 줄 앞에 오지 않게 앞말에 붙인다.
_WHOLE = "|".join(
    [
        r"(?:\d{4}년 ?)?\d{1,2}월(?: ?\d{1,2}(?:[~·-]\d{1,2})?일)?",
        r"\d{4}\. ?\d{1,2}\. ?\d{1,2}\.?",
        r"(?:(?:오전|오후) ?)?\d{1,2}시(?: ?\d{1,2}분)?",
        r"\(?0\d{1,2}\)?[ -]?\d{3,4}[ -]\d{4}",
        r"\+?\d[\d,.]*(?:(?: ?[~–-] ?|[:/·])\d[\d,.]*){1,6}(?: ?[만천억]?(?:원|엔|달러|유로))?",
        r"\d[\d,.]* ?[만천억]? (?:원|엔|달러|유로)",
        r"[가-힣A-Za-z\d)](?=[·~])",
        # "(난바)까지" 의 괄호 뒤
        r"\)[가-힣]",
    ]
)
# \d 가 전각 숫자까지 받으면 그것만 길게 이어진 글에서 길이의 제곱으로 느려진다.
_UNBROKEN = re.compile(rf"{_LONG}|(?:{_WHOLE})[·~]?", re.ASCII)
_INSIDE_LONG = re.compile(rf"(?P<address>{_ADDRESS})|(?:{_WHOLE})[·~]?", re.ASCII)
# 표의 첫 칸은 줄의 이름이다. 짧으면 한 줄에 둔다.
_ROW_NAME = re.compile(r"(<tr>\s*<t[hd])((?: style=\"[^\"]*\")?>)([^<\n]+)(?=</t[hd]>)")
ROW_NAME_MAX_WIDTH = 16

# 앞의 것부터 쓴다. 배포한 브라우저에는 NanumGothic 이 있다 (Dockerfile).
FONTS = '"NanumGothic", "Noto Sans CJK KR", "Noto Sans KR", sans-serif'
_PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8"><title>{title}</title><style>
body {{ font: 11pt/1.65 {fonts}; color: #111;
  margin: 0; word-break: keep-all; overflow-wrap: anywhere }}
h1 {{ font-size: 19pt; line-height: 1.3; margin: 20pt 0 12pt }}
h2 {{ font-size: 14pt; margin: 18pt 0 6pt }}
h3 {{ font-size: 12pt; margin: 14pt 0 4pt }}
h1, h2, h3 {{ break-after: avoid }}
body > :first-child {{ margin-top: 0 }}
hr {{ border: 0; border-top: .6pt solid #bbb; margin: 14pt 0 }}
p, ul, ol, table, blockquote, pre {{ margin: 0 0 9pt }}
ul, ol {{ padding-left: 18pt }}
table {{ border-collapse: collapse; width: 100% }}
tr {{ break-inside: avoid }}
th, td {{ border: .6pt solid #bbb; padding: 5pt 7pt; text-align: left; vertical-align: top;
  overflow-wrap: break-word }}
.whole {{ white-space: nowrap }}
.long {{ overflow-wrap: anywhere }}
td:has(> .long) {{ min-width: 9em }}
.small {{ font-size: 9pt; line-height: 1.5 }}
.small th, .small td {{ padding: 4pt 5pt }}
.tight th, .tight td {{ overflow-wrap: anywhere }}
.tight .whole {{ white-space: normal }}
th {{ background: #f3f3f3 }}
blockquote {{ border-left: 2pt solid #bbb; padding-left: 9pt; color: #444 }}
pre {{ background: #f6f6f6; padding: 8pt; white-space: pre-wrap }}
a {{ color: inherit }}
li.check {{ list-style: none; margin-left: -14pt }}
.box {{ display: inline-block; width: 8pt; height: 8pt; border: .9pt solid #333; margin-right: 6pt }}
.box.done {{ background: #333 }}
</style>{body}</html>"""


async def make_file(
    file_id: str, name: str, content: str, print_pdf: Callable[[str], Awaitable[bytes]]
) -> FileRecord:
    """이름의 확장자에 맞는 파일을 만든다. PDF 는 마크다운을 조판한다."""
    name = clean_name(name)
    suffix = Path(name).suffix.lower()
    if suffix not in FORMATS:
        raise FileRejected(f"name 은 {', '.join(FORMATS)} 중 하나로 끝나야 합니다")
    if suffix == ".pdf":
        page = _PAGE.format(title=escape(Path(name).stem), fonts=FONTS, body=_html(content))
        data = await print_pdf(page)
    elif suffix in (".docx", ".pptx"):
        make = word_file if suffix == ".docx" else slide_file
        data = await asyncio.to_thread(_office, make, content, Path(name).stem)
    elif suffix in (".xlsx", ".csv"):
        rows = _rows(content)
        content = _csv(rows)
        # 엑셀은 이 표시가 있어야 CSV 의 한글을 바르게 연다.
        data = (
            _workbook(rows)
            if suffix == ".xlsx"
            else _csv([[_as_text(value) for value in row] for row in rows]).encode("utf-8-sig")
        )
    else:
        data = content.encode()
    return FileRecord(
        id=file_id,
        name=name,
        mime=MIMES.get(suffix) or TEXT_MIMES.get(suffix, "text/plain"),
        kind="pdf" if suffix == ".pdf" else "text",
        size=len(data),
        data=data,
        # 조판하기 전 글로 남겨, 고쳐 달라고 할 때 제목과 표를 그대로 다시 쓴다.
        pages=split_text(content),
    )


def _office(make: Callable[[str, str], bytes], content: str, title: str) -> bytes:
    content = _NOT_XML.sub("", content)
    try:
        return make(_marked(content), title)
    except ParseError:
        # "[a**b](주소)c**" 처럼 굵은 글씨가 링크에 걸치면 태그가 엇갈린다.
        return make(_MARKDOWN.render(_ruled(content)), title)


def _marked(content: str) -> str:
    html = _MARKDOWN.render(_ruled(content))
    return _LEFT_BOLD.sub(lambda m: f"<strong>{m[2]}</strong>" if m[2] else m[0], html)


def _ruled(content: str) -> str:
    """구분줄이 없는 표에 구분줄을 넣는다. 받은 파일의 표는 구분줄 없이 읽히고, 모델이 그대로 옮겨 적기도 한다."""
    lines = content.split("\n")
    out: list[str] = []
    fence, in_table = "", False
    for number, line in enumerate(lines):
        if mark := _FENCE.match(line):
            fence = "" if fence == mark[1] else fence or mark[1]
        row = not fence and _TABLE_ROW.fullmatch(line) is not None
        if in_table and not row and line.strip():
            out.append("")  # 붙여 쓴 다음 글이 표의 한 줄이 되지 않게 한다.
        out.append(line)
        after = lines[number + 1] if number + 1 < len(lines) else ""
        if row and not in_table and _TABLE_ROW.fullmatch(after) and not _TABLE_RULE.fullmatch(after):
            out.append("|" + " --- |" * (len(_TABLE_LINE.findall(line)) - 1))
        in_table = row
    return "\n".join(out)


def _html(content: str) -> str:
    body = _marked(content)
    body = _CHECKBOX.sub(
        lambda m: f'<li class="check">{m[1] or ""}'
        f'<span class="box{"" if m[2] == " " else " done"}"></span>',
        body,
    )
    body = _ROW_NAME.sub(
        lambda m: f'{m[1]} class="whole"{m[2]}{m[3]}' if text_width(m[3]) <= ROW_NAME_MAX_WIDTH else m[0],
        body,
    )
    parts = _MARKUP.split(body)
    # 묶음이 둘이라 글, 태그, 태그 이름이 차례로 온다.
    parts[::3] = [_UNBROKEN.sub(_keep, text) for text in parts[::3]]
    del parts[2::3]
    return "".join(parts)


def _keep(found: re.Match[str]) -> str:
    if not found["long"]:
        return f'<span class="whole">{found[0]}</span>'
    # 긴 글에 붙여 쓴 날짜와 시각은 그 안에서도 끊지 않는다.
    text = _INSIDE_LONG.sub(
        lambda m: m[0] if m["address"] else f'<span class="whole">{m[0]}</span>', found[0]
    )
    return f'<span class="long">{text}</span>'


def _rows(content: str) -> list[list[str]]:
    """칸이 밀린 표를 만들지 않도록, 줄마다 칸 수가 같은지 확인한다."""
    try:
        rows = [row for row in csv.reader(io.StringIO(content.strip()), strict=True) if row]
    except csv.Error as exc:
        raise FileRejected(f"csv 를 읽을 수 없습니다: {exc}") from None
    for number, row in enumerate(rows, start=1):
        if len(row) != len(rows[0]):
            raise FileRejected(
                f"첫 줄은 {len(rows[0])}칸인데 {number}번째 줄은 {len(row)}칸입니다. "
                "1,000 처럼 쉼표가 든 칸은 큰따옴표로 감싸거나 쉼표를 빼 주세요"
            )
    return rows


def _csv(rows: list[list[str]]) -> str:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue()


def _as_text(value: str) -> str:
    """엑셀이 수식으로 읽을 칸은 앞에 ' 를 붙여 글자로 둔다."""
    value = ILLEGAL_CHARACTERS_RE.sub("", value)
    if _FORMULA.match(value) and not _SIGNED_AMOUNT.fullmatch(value.strip()):
        return f"'{value}"
    return value


def _workbook(rows: list[list[str]]) -> bytes:
    """첫 줄이 제목인 시트 하나. 수식은 받지 않고 글자로 넣는다."""
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Sheet1")
    sheet.freeze_panes = "A2"
    for index, column in enumerate(zip(*rows, strict=True), start=1):
        width = max(text_width(line) for value in column for line in value.split("\n"))
        sheet.column_dimensions[get_column_letter(index)].width = min(width + 3, COLUMN_MAX_WIDTH)
    for number, row in enumerate(rows):
        cells = []
        for value in row:
            cell = WriteOnlyCell(sheet)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if number == 0:
                cell.font = Font(bold=True)
                cell.fill = PatternFill("solid", fgColor="F3F3F3")
            if number and _NUMBER.fullmatch(value.strip()):
                plain = value.strip().replace(",", "")
                cell.value = float(plain) if "." in plain else int(plain)
                if "," in value:
                    cell.number_format = "#,##0.######" if "." in plain else "#,##0"
            else:
                cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()

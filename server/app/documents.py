"""모델이 쓴 글을 내려받을 파일로 만든다: PDF, 워드, 파워포인트, 엑셀, CSV, 마크다운, 텍스트 (#59)."""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from html import escape, unescape
from itertools import zip_longest
from pathlib import Path
from xml.etree.ElementTree import ParseError

from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock
from markdown_it.rules_core import StateCore
from markdown_it.rules_inline import StateInline
from markdown_it.token import Token
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .files import TEXT_MIMES, FileRecord, FileRejected, clean_name, read_upload, split_text
from .office_writer import slide_file, text_width, word_file

logger = logging.getLogger("open_pickle.documents")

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

# 글에 섞인 HTML 은 글자로 보여 주고, 그림은 밖에서 받아 와야 하므로 뺀다. "[1]: https://…" 로 쓴 출처는 글자로 둔다.
_MARKDOWN = (
    MarkdownIt("commonmark", {"html": False, "breaks": True}).enable("table").disable(["image", "reference"])
)
# 눌렀을 때 웹, 메일, 전화만 열리게 한다. "//서버/폴더" 나 "smb:" 는 남의 서버에 접속하고, 상대 주소는 받은 사람에게 없는
# 파일이다. 링크로 만들지 않은 것은 주소까지 글자로 보인다.
_LINK = re.compile(r"https?://[^\s/\\]|mailto:|tel:", re.IGNORECASE)
_MARKDOWN.validateLink = lambda url: _LINK.match(url) is not None


def _times(state: StateInline, silent: bool) -> bool:
    """10*20*30cm 의 별표는 기울임이 아니라 곱하기다."""
    around = state.src[max(state.pos - 1, 0) : state.pos + 2]
    if len(around) != 3 or around[1] != "*" or not (around[0] + around[2]).isdigit():
        return False
    if not silent:
        state.pending += "*"
    state.pos += 1
    return True


_RULE = re.compile(r"(?:[|:]|-(?![ \t]))[|:\- \t]*")
_CELL_END = re.compile(r"(?<!\\)\|")
# 워드가 받는 칸 수와, 만드는 데 10초쯤 걸리는 크기
MAX_COLUMNS, MAX_CELLS = 63, 20_000


def _cells(line: str) -> list[str]:
    cells = [cell.strip().replace("\\|", "|") for cell in _CELL_END.split(line)]
    return cells[not cells[0] : len(cells) - (len(cells) > 1 and not cells[-1])]


def _table(state: StateBlock, start: int, end: int, silent: bool) -> bool:
    """표. 마크다운은 머리줄보다 많은 칸을 말없이 버리지만, 여기서는 가장 긴 줄에 맞춘다. 받은 파일의 표는 구분줄 없이 읽히고
    모델이 그대로 옮겨 적기도 해서, 구분줄이 없어도 표로 본다."""

    def row(number: int) -> str:
        if number >= end or state.sCount[number] < state.blkIndent or state.is_code_block(number):
            return ""
        return state.src[state.bMarks[number] + state.tShift[number] : state.eMarks[number]].strip()

    head, second = row(start), row(start + 1)
    if "|" not in head or "|" not in second:
        return False
    ruled = "-" in second and _RULE.fullmatch(second) is not None
    if not ruled and not all(len(line) > 1 and line[0] == line[-1] == "|" for line in (head, second)):
        return False
    if silent:
        return True
    rows, number = [_cells(head)] if ruled else [_cells(head), _cells(second)], start + 2
    ends = state.md.block.ruler.getRules("blockquote")
    while "|" in (line := row(number)) and (line[0] == "|" or not any(rule(state, number, end, True) for rule in ends)):
        rows.append(_cells(line))
        number += 1
    width = max(len(rows[0]), *(max((n for n, cell in enumerate(cells, start=1) if cell), default=0) for cells in rows))
    state.env["cells"] = state.env.get("cells", 0) + width * len(rows)
    if width > MAX_COLUMNS or state.env["cells"] > MAX_CELLS:
        raise FileRejected(
            f"표는 {MAX_COLUMNS}칸, 모두 {MAX_CELLS:,}칸까지 넣을 수 있습니다. 표를 나누거나 엑셀(xlsx)로 만들어 주세요"
        )
    sides = [{":-": "left", "-:": "right", "::": "center"}.get(rule[0] + rule[-1]) for rule in _cells(second) if rule] if ruled else []

    state.push("table_open", "table", 1)
    for at, cells in enumerate(rows):
        part, cell = ("tbody", "td") if at else ("thead", "th")
        if at < 2:
            state.push(f"{part}_open", part, 1)
        state.push("tr_open", "tr", 1)
        for text, side in zip_longest(cells[:width] + [""] * (width - len(cells)), sides[:width]):
            opened = state.push(f"{cell}_open", cell, 1)
            if side:
                opened.attrs = {"style": f"text-align:{side}"}
            inside = state.push("inline", "", 0)
            inside.content, inside.children = text, []
            state.push(f"{cell}_close", cell, -1)
        state.push("tr_close", "tr", -1)
        if at in (0, len(rows) - 1):
            state.push(f"{part}_close", part, -1)
    state.push("table_close", "table", -1)
    state.line = number
    return True


def _numbers(state: StateCore) -> None:
    """목록에 쓴 번호를 그대로 적는다. 마크다운은 첫 번호만 보고 하나씩 더해, 1, 3, 7 이 1, 2, 3 이 된다."""
    lists: list[list[Token]] = []
    for token in state.tokens:
        if token.type == "ordered_list_open":
            lists.append([])
            if token.markup == ")":
                token.attrs["class"] = "paren"
        elif token.type == "list_item_open" and token.info:
            lists[-1].append(token)
        elif token.type == "ordered_list_close":
            items = lists.pop()
            numbers = [int(item.info) for item in items]
            # 모두 1 로 적은 것은 세어 달라는 뜻이다.
            for item, number in zip(items, range(1, len(items) + 1) if set(numbers) == {1} else numbers, strict=True):
                item.attrs = {"class": "numbered", "value": number}


_MARKDOWN.inline.ruler.before("emphasis", "times", _times)
_MARKDOWN.block.ruler.at("table", _table, {"alt": ["paragraph"]})
_MARKDOWN.core.ruler.push("numbers", _numbers)

# 마크다운 규칙은 "**금액(3개월)**을" 처럼 괄호 바로 뒤에 한글이 오면 굵은 글씨로 보지 않는다.
_LEFT_BOLD = re.compile(
    r"(<pre\b.*?</pre>)|\*\*(?=\S)((?:<code>[^<]*</code>|</?a\b[^>*]*>|[^*<])+?)(?<=\S)\*\*|<code>[^<]*</code>",
    re.DOTALL,
)
# 목록이나 인용 안에 있어도 줄의 앞이다.
_BEFORE = r"(?:[ >]|[-*+] |\d{1,9}[.)] )*?"
_FENCE = re.compile(rf"{_BEFORE}(`{{3,}}|~{{3,}})[^`]*$")
_ITEM = re.compile(r"(?:[-*+]|(\d{1,9})[.)]) {1,4}(?=\S)")
# "2027. 1. 5. 계약" 이나 "1. 5.(화)" 의 앞에 오는 숫자
_DATE = r"\d{1,3}(?=\. +\d{1,2}\.(?!\d))"
# 줄의 앞에 있어도 목록의 번호가 아닌 숫자: 날짜, 연도, "01." 처럼 그대로 적을 수 없는 번호
_NOT_NUMBER = re.compile(rf"^({_BEFORE}(?:{_DATE}|\d{{4,9}}|0\d{{1,8}}))(?=[.)](?:[ \t]|$))", re.MULTILINE)
# XML 에 적을 수 없는 글자
_NOT_XML = re.compile("[^\t\n\r -\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
CHECK = ' class="check"'
_CHECKBOX = re.compile(r"<li( class=\"numbered\"[^>]*)?>(\s*<p>)?\[([ xX])\] ")

# --- 빠진 글이 없는지 견주기 ---

_WORD = re.compile(r"[^\W_]+|[%₩$€£¥℃°]+")
_MARKS = str.maketrans("", "", "*_`~\\[]")
# 파일에 글자로 나오지 않는 것: 코드의 언어 이름과 설정(```python title="a.py"), 링크의 주소, 네모로 바뀌는 "[x]", 저절로 세는 "1.", 발표자 메모의 표시
_LANGUAGE = re.compile(
    rf"^({_BEFORE}(?:`{{3,}}|~{{3,}}))[ \t]*"
    r"(?:(?:[\w+#.-]+|[가-힣]+)(?:[ \t]+(?:\{[^}\n]*\}|[\w-]+=(?:\"[^\"\n]*\"|\S+)))*[ \t]*)?$",
    re.MULTILINE | re.ASCII,
)
_ADDRESS_PART = re.compile(
    r"(?<=\])\(\s*(?:<(?:https?|mailto|tel):[^<>\n]*>|(?:https?|mailto|tel):(?:[^()\s]|\((?:[^()\s]|\([^()\s]*\))*\))*)"
    r"(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?\s*\)", re.IGNORECASE
)
_AUTOLINK = re.compile(r"<((?:https?|mailto|tel):[^<>\s]*|[^<>@\s:]+@[^<>\s]+)>", re.IGNORECASE)
_CHECKED = re.compile(r"(?<=\s)\[[xX]\](?=\s)")
_FIRST = re.compile(rf"^({_BEFORE})(?:(?!{_DATE})1[.)](?=[ \t]|$)|메모:)", re.MULTILINE)
_INLINE = re.compile(r"</?(?:a|strong|em|code|span)\b[^>]*>")
_NUMBERED = re.compile(r'<li class="numbered" value="(\d+)">')
# 이보다 긴 낱말만 슬라이드나 쪽이 바뀔 때 가운데서 나뉜다.
LONG_WORD_CHARS = 500
LOST_WORDS_MAX = 200


def _counted(text: str) -> Counter[str]:
    return Counter(_WORD.findall(text))


def _refuse_lost(content: str, made: str) -> None:
    """쓴 글의 낱말과 숫자가 만든 파일에 모두 있는지 본다. 마크다운의 모든 꼴을 미리 알 수는 없어서, 빠진 것이 있으면
    그럴듯한 파일을 주는 대신 거절한다."""
    source = _ADDRESS_PART.sub("", _LANGUAGE.sub(r"\1", _NOT_XML.sub("", content)))
    source = _AUTOLINK.sub(lambda m: _MARKDOWN.normalizeLinkText(m[1]), source)
    source = unescape(_FIRST.sub(r"\1", _CHECKED.sub("", source))).translate(_MARKS)
    # 코드 안의 "&eacute;" 는 쓴 그대로, 밖의 것은 "é" 로 나온다.
    seen = [made.translate(_MARKS), unescape(made).translate(_MARKS)]
    lost = _counted(source) - (_counted(seen[0]) | _counted(seen[1]))
    if not lost:
        return
    letters = Counter(made)
    for word in list(lost)[:LOST_WORDS_MAX]:
        # 숫자가 없는 낱말은 옆의 낱말에 붙었을 뿐 그대로 있을 수 있다.
        joined = not any(map(str.isdigit, word)) and max(text.count(word) for text in seen) >= source.count(word)
        if joined or (len(word) > LONG_WORD_CHARS and not Counter(word) - letters):
            del lost[word]
    if not lost:
        return
    logger.warning("made file lost words: count=%s", lost.total())
    where = [line.strip() for line in content.split("\n") if not lost.keys().isdisjoint(_counted(unescape(line).translate(_MARKS)))][:3]
    said = ", ".join(f"'{word[:40]}'" for word in list(lost)[:5])
    raise FileRejected(
        f"파일로 만들면 빠지는 글이 있어 만들지 않았습니다: {said}. 이 줄을 문단이나 단순한 목록으로 다시 적어 주세요: "
        + " / ".join(line[:80] for line in where)
    )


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
@counter-style paren {{ system: extends decimal; suffix: ") " }}
ol {{ list-style: decimal }}
ol.paren {{ list-style: paren }}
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
li.numbered .box {{ margin-left: 2pt }}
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
        body = await asyncio.to_thread(_html, content)
        await asyncio.to_thread(_refuse_lost, content, _shown(body))
        data = await print_pdf(_PAGE.format(title=escape(Path(name).stem), fonts=FONTS, body=body))
    elif suffix in (".docx", ".pptx"):
        make = word_file if suffix == ".docx" else slide_file
        data = await asyncio.to_thread(_office, make, content, Path(name).stem)
        # 다시 열어, 받은 사람이 볼 번호까지 견준다. 슬라이드의 첫 줄은 읽을 때 붙인 "[슬라이드 1]" 이다.
        pages = (await read_upload(file_id, name, data)).pages
        shown = [page.partition("\n")[2] for page in pages] if suffix == ".pptx" else pages
        await asyncio.to_thread(_refuse_lost, content, "\n".join(shown))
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
        made=True,
    )


def _office(make: Callable[[str, str], bytes], content: str, title: str) -> bytes:
    html = _rendered(content)
    try:
        return make(_marked(html), title)
    except ParseError:
        # "[a**b](주소)c**" 처럼 굵은 글씨가 링크에 걸치면 태그가 엇갈린다.
        return make(html, title)


def _rendered(content: str) -> str:
    # 목록의 번호가 아닌 숫자는 문서에 올 수 없는 글자를 붙여 가려 두었다가 뺀다. "&#12;" 도 그런 글자가 된다.
    content = _NOT_NUMBER.sub("\\1\x01", _NOT_XML.sub("", content))
    return _NOT_XML.sub("", _MARKDOWN.render(_nested(content)))


def _marked(html: str) -> str:
    return _LEFT_BOLD.sub(lambda m: f"<strong>{m[2]}</strong>" if m[2] else m[0], html)


def _nested(content: str) -> str:
    """번호 아래에 두 칸 들여 쓴 항목을 그 번호 안에 넣는다. 마크다운은 "1. " 의 폭인 세 칸부터 안으로 보지만, 받은 파일을
    읽은 글도 모델이 쓴 글도 두 칸일 때가 많다."""
    lines = content.split("\n")
    # 열려 있는 항목마다 (번호나 점의 자리, 글의 자리, 뒤로 민 칸, 번호인지)
    items: list[tuple[int, int, int, bool]] = []
    fence, push = "", 0
    for at, line in enumerate(lines):
        inside = line.lstrip(" ")
        if not inside:
            continue
        if not fence:
            indent = len(line) - len(inside)
            while items and items[-1][0] >= indent:
                items.pop()
            mark, start, push, numbered = items[-1] if items else (0, 0, 0, False)
            if found := _ITEM.match(inside):
                if numbered and mark + 2 <= indent < start:
                    push += start - indent
                items.append((indent, indent + found.end(), push, found[1] is not None))
            if opened := _FENCE.match(line):
                fence = opened[1]
        elif inside.startswith(fence) and not inside.strip(f"{fence[0]} \t\r"):
            fence = ""
        lines[at] = " " * push + line
    return "\n".join(lines)


def _html(content: str) -> str:
    body = _CHECKBOX.sub(
        lambda m: f"<li{m[1] or CHECK}>{m[2] or ''}"
        f'<span class="box{"" if m[3] == " " else " done"}"></span>',
        _marked(_rendered(content)),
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


def _shown(html: str) -> str:
    """조판한 글에서 사람이 볼 글자."""
    text = _INLINE.sub("", _NUMBERED.sub(r"\n\1. ", html))
    return unescape(re.sub(r"<[^>]+>", "\n", text))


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

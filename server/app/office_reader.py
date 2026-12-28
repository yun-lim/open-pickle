"""워드, 엑셀, 파워포인트, 한글 파일에서 글을 뽑는다. file_worker.py 의 격리된 프로세스 안에서만 부른다.

서버 코드를 불러오지 않는다. 파일 안의 매크로, 수식, 바깥 링크는 실행하거나 열지 않고, 압축은 정한 크기까지만 푼다.
제목, 목록 번호, 표의 칸과 줄을 살려 쪽으로 나눈다. 엑셀은 시트마다, 파워포인트는 쪽마다 새 쪽을 시작한다.
"""
from __future__ import annotations

import io
import operator
import posixpath
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from xml.parsers import expat

# 한 쪽에 담는 글. files.TEXT_PAGE_CHARS 와 같다.
PAGE_CHARS = 4_000
# 이보다 긴 파일은 여기까지 읽고 어디까지인지 적는다. 원본 자료 시트 하나가 나머지 시트의 자리까지 쓰지 못하게 한다.
MAX_CHARS = 1_000_000
MAX_SHEET_CHARS = 300_000
# 엑셀이 한 칸에 받는 글자 수
MAX_CELL_CHARS = 32_767

# 압축을 푼 크기와 파일 수
MAX_ENTRIES = 10_000
MAX_PART_BYTES = 150_000_000
MAX_UNZIPPED_BYTES = 300_000_000
# 합친 칸을 펼친 표의 칸 수
MAX_GRID_CELLS = 200_000

XML_FORMAT = "application/vnd.openxmlformats-officedocument."
WORD, EXCEL, SLIDES = "word", "excel", "slides"
KINDS = {"wordprocessingml": WORD, "ms-word": WORD, "spreadsheetml": EXCEL, "ms-excel": EXCEL,
         "presentationml": SLIDES, "ms-powerpoint": SLIDES}
MIMES = {
    WORD: f"{XML_FORMAT}wordprocessingml.document",
    EXCEL: f"{XML_FORMAT}spreadsheetml.sheet",
    SLIDES: f"{XML_FORMAT}presentationml.presentation",
}
MACRO_MIMES = {
    WORD: "application/vnd.ms-word.document.macroEnabled.12",
    EXCEL: "application/vnd.ms-excel.sheet.macroEnabled.12",
    SLIDES: "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
}
HWP_MIME, HWPX_MIME = "application/x-hwp", "application/hwp+zip"

LOCKED = "암호가 걸린 파일입니다. 암호를 푼 뒤 다시 올려 주세요"
TOO_BIG = "파일을 풀면 너무 커서 읽지 못합니다. 나눠서 올려 주세요"
CUT_SHORT = "파일이 끝까지 오지 않았거나 망가져 읽지 못했습니다. 다시 받아 올려 주세요"
OLD_FORMATS = {
    "WordDocument": ("application/msword", "워드", ".doc", ".docx"),
    "Workbook": ("application/vnd.ms-excel", "엑셀", ".xls", ".xlsx"),
    "Book": ("application/vnd.ms-excel", "엑셀", ".xls", ".xlsx"),
    "PowerPoint Document": ("application/vnd.ms-powerpoint", "파워포인트", ".ppt", ".pptx"),
}
BINARY_EXCEL_MIME = "application/vnd.ms-excel.sheet.binary.macroEnabled.12"
# 암호를 건 워드, 엑셀, 파워포인트. 암호를 풀기 전에는 셋 가운데 무엇인지 알 수 없다.
LOCKED_OFFICE_MIME = "application/x-ole-storage"
SAVE_AS = (
    "{0} 형식({1})은 읽지 못합니다. 파일을 열고 '다른 이름으로 저장'에서 {2} 나 PDF 로 저장한 뒤 다시 올려 주세요"
)
FOR_READING_ONLY = "배포용으로 저장한 한글 파일은 읽지 못합니다. 원래 파일이나 PDF 로 올려 주세요"

SAME = "〃"
PICTURE, CHART, OBJECT, VIDEO = "(그림)", "(차트)", "(차트나 끼워 넣은 개체)", "(영상)"
HIDDEN = "(숨긴 글)"
# 한글 문서의 개체. 이름은 .hwpx, 숫자는 .hwp 의 기록 종류다.
_OBJECT_MARKS = {"pic": PICTURE, "chart": CHART, "ole": OBJECT, "video": VIDEO, 85: PICTURE, 84: OBJECT, 98: VIDEO}
UNREAD_FORM, UNDECIDED = "(양식 칸을 읽지 못함)", "(골랐는지 정해지지 않은 칸)"
_CHECKS = {"1": "☑", "0": "☐", "CHECKED": "☑", "UNCHECKED": "☐"}


class Unreadable(Exception):
    """사용자에게 그대로 보여 줄 이유. 비어 있으면 이 파일이 읽을 수 있는 형식이 아니다.

    mime 은 여기서만 읽지 못할 뿐 사용자는 열 수 있는 문서일 때 적는다.
    """

    def __init__(self, reason: str = "", mime: str = "") -> None:
        super().__init__(reason)
        self.mime = mime


def read(data: bytes) -> dict[str, Any]:
    try:
        mime, pages = _read_zip(data) if data.startswith(b"PK") else _read_ole(data)
    except Unreadable as exc:
        return {"error": str(exc), "mime": exc.mime}
    except MemoryError:
        return {"error": TOO_BIG}
    pages = _capped([_OWN_GLYPH.sub(_glyph, page) for page in pages] or [""])
    if any(SAME in page for page in pages):
        pages[0] = f"({SAME} 는 위나 왼쪽과 합친 칸)\n{pages[0]}"
    return {"mime": mime, "pages": pages, "images": []}


# --- 그림 글꼴 ---

# 체크 표시, 부등호, 그리스 글자는 바뀌거나 빠지면 뜻이 달라진다. 나머지는 글머리표로 본다.
SYMBOL_FONTS = {
    "wingdings": dict(zip(
        b"\xfe\xfd\xa8\x6f\x71\x72\xfc\xfb\x6e\x6c\xa1\xe0\xf0", "☑☒☐☐☐☐✓✗■●○→⇨", strict=True
    )),
    "wingdings 2": dict(zip(b"\x52\x51\x53\x54\xa3\x50\x4f", "☑☒☒☒☐✓✗", strict=True)),
    "webdings": dict(zip(b"\x61\x72\x63", "✓✗☐", strict=True)),
    "symbol": dict(zip(
        b"\xa3\xb3\xb1\xb4\xb8\xb9\xbb\xa5\xb0\xa2\xb2\xae\xde\xd7\xb7\x2d"
        b"\x61\x62\x67\x64\x65\x71\x6c\x6d\x70\x72\x73\x74\x66\x77\x44\x53\x57",
        "≤≥±×÷≠≈∞°′″→⇒⋅•−αβγδεθλμπρστφωΔΣΩ", strict=True,
    )),
}
# 한컴 글꼴에만 있는 글자: 네모 안의 1~9 와 겹낫표
_HANCOM = {0xF02B1 + n: f"[{n + 1}]" for n in range(9)} | {0xF0854: "『", 0xF0855: "』"}
_OWN_GLYPH = re.compile("[\ue000-\uf8ff\U000f0000-\U000ffffd]")


def _glyph(found: re.Match[str]) -> str:
    """글꼴이 적혀 있지 않은 그림 글자. 가장 흔한 Wingdings 로 본다."""
    code = ord(found[0])
    return _HANCOM.get(code) or SYMBOL_FONTS["wingdings"].get(code - 0xF000, "•")


def _symbols(text: str, font: str) -> str:
    """그림 글꼴로 쓴 글을 보이는 모양의 글자로 바꾼다. "þ" 라고 적혀 있어도 화면에는 ☑ 로 보인다."""
    table = SYMBOL_FONTS.get(font.lower())
    if table is None:
        return text

    def seen(letter: str) -> str:
        code = ord(letter) - 0xF000 if 0xF000 <= ord(letter) <= 0xF0FF else ord(letter)
        if not 0x20 < code <= 0xFF:
            return letter
        return table.get(code) or (chr(code) if table is SYMBOL_FONTS["symbol"] and code < 0x40 else "•")

    return "".join(map(seen, text))


# --- 쪽 나누기 ---


def _capped(pages: list[str]) -> list[str]:
    """형식과 상관없이 모두 합쳐 MAX_CHARS 까지만 서버로 보낸다."""
    left = MAX_CHARS
    for number, page in enumerate(pages):
        if len(page) > left:
            lost = sum(map(len, pages[number:])) - left
            kept = [*pages[:number], f"{page[:left]}\n(글이 많아 여기까지만 읽었다. 뒤의 약 {lost:,}자는 읽지 않았다)"]
            kept[0] = f"(글이 많아 앞의 약 {MAX_CHARS:,}자만 읽었다. 뒤의 약 {lost:,}자는 읽지 않았다)\n{kept[0]}"
            return kept
        left -= len(page)
    return pages


def _pieces(line: str) -> Iterator[str]:
    """한 쪽보다 긴 줄을 되도록 칸이나 낱말 사이에서 나눈다."""
    at = 0
    while len(line) - at > PAGE_CHARS:
        ends = (line.rfind(mark, at + PAGE_CHARS // 2, at + PAGE_CHARS) for mark in (" | ", " "))
        end = next((end for end in ends if end > 0), at + PAGE_CHARS)
        yield line[at:end]
        at = end
    yield line[at:]


def _paged(title: str, lines: Iterable[str], head: Iterable[str] = ()) -> list[str]:
    """줄을 되도록 끊지 않고 쪽으로 나눈다. 이어지는 쪽에는 제목과 head(표의 머리줄)를 다시 적는다."""
    pages: list[str] = []
    part: list[str] = [title] if title else []
    size, empty = sum(map(len, part)), True
    for line in lines:
        for piece in _pieces(line):
            if not empty and size + len(piece) > PAGE_CHARS:
                pages.append("\n".join(part))
                part = [f"{title} (이어서)", *head] if title else []
                size = sum(map(len, part))
            part.append(piece)
            size, empty = size + len(piece) + 1, False
    if not empty or title:
        pages.append("\n".join(part))
    return pages


def _document(lines: list[str]) -> list[str]:
    """쪽이 따로 없는 문서. 빈 줄은 하나만 남긴다."""
    kept: list[str] = []
    for line in lines:
        if line or (kept and kept[-1]):
            kept.append(line)
    return _paged("", "\n".join(kept).strip("\n").split("\n"))


# --- 첨자 ---

# 앞뒤 글에 따라 적는 법이 달라, 문단을 다 모을 때까지 문서에 올 수 없는 글자로 감싸 둔다.
_SCRIPTS = {"superscript": "\x0e{}\x0f", "supscript": "\x0e{}\x0f", "subscript": "\x10{}\x11"}
_SCRIPT = re.compile("([\x0e\x10])([^\x0e-\x11]*)[\x0f\x11]")
# "1)", "주1)", "(1)"
_NOTE_MARK = re.compile(r"(?:\(?[^()]*\))+")


def _script(text: str, place: str) -> str:
    return _SCRIPTS.get(place, "{}").format(text) if text else ""


def _joined(parts: Iterable[str]) -> str:
    """글을 잇는다. "10⁶" 이 "106" 이, "1,234¹⁾" 이 "1,2341)" 이 되지 않게 첨자를 숫자와 떼어 적는다."""
    said = "".join(parts).replace("\x0f\x0e", "").replace("\x11\x10", "")

    def written(found: re.Match[str]) -> str:
        text = found[2].strip()
        before = said[max(0, found.start() - 1) : found.start()].isdecimal()
        after = said[found.end() : found.end() + 1].isdecimal()
        shown = text
        if found[1] == "\x10":
            # H₂O 는 H2O 로 두고, log₂8 처럼 숫자끼리 붙을 때만 나눈다.
            if (before and text[:1].isdecimal()) or (after and text[-1:].isdecimal()):
                shown = f"_({text})"
        elif _NOTE_MARK.fullmatch(text):
            shown = f"[{text}]" if before or after else text
        elif any(letter.isdecimal() or letter.isalpha() for letter in text):
            shown = f"^({text})"
        return found[2].replace(text, shown, 1)

    return _SCRIPT.sub(written, said)


# --- 표 ---


@dataclass
class Table:
    # 칸마다 그 안의 글과 표. 옆이나 위와 합친 칸의 나머지 자리는 None.
    rows: list[list[list[Any] | None]]

    @property
    def only(self) -> list[Any] | None:
        """칸이 하나뿐인 표의 내용. 한글 문서에서 테두리나 배치로 쓴다."""
        cells = [cell for row in self.rows for cell in row]
        return cells[0] if len(cells) == 1 else None


def _grid(cells: Iterable[tuple[int, int, int, int, list[Any]]]) -> Table:
    """(줄, 칸, 합친 줄 수, 합친 칸 수, 내용)을 표로 펼친다."""
    placed: dict[int, dict[int, list[Any] | None]] = defaultdict(dict)
    left = MAX_GRID_CELLS
    for row, column, down, right, content in cells:
        left -= max(down, 1) * max(right, 1)
        if left < 0:
            raise Unreadable(TOO_BIG)
        for r in range(row, row + max(down, 1)):
            for c in range(column, column + max(right, 1)):
                placed[r].setdefault(c, None)
        placed[row][column] = content
    left = MAX_GRID_CELLS
    rows = []
    for r in sorted(placed):
        width = max(placed[r]) + 1
        left -= width
        if left < 0:
            raise Unreadable(TOO_BIG)
        rows.append([placed[r].get(c, []) for c in range(width)])
    return Table(rows)


def _lines(blocks: Iterable[Any]) -> list[str]:
    out: list[str] = []
    for block in blocks:
        if isinstance(block, str):
            out += [line.rstrip() for line in block.split("\n")]
        elif block.only is not None:
            out += _lines(block.only)
        else:
            inner: list[Table] = []
            out += [f"| {' | '.join(_cell(cell, inner) for cell in row)} |" for row in block.rows]
            for number, table in enumerate(inner, start=1):
                out += [f"(표 안의 표 {number})", *_lines([table])]
            out.append("")
    return out


def _cell(content: list[Any] | None, inner: list[Table]) -> str:
    if content is None:
        return SAME
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts += [" ".join(line.split()) for line in block.split("\n")]
        elif block.only is not None:
            parts.append(_cell(block.only, inner))
        else:
            inner.append(block)
            parts.append(f"(표 안의 표 {len(inner)})")
    return " / ".join(filter(None, parts))


# --- 자동 번호 ---

_ONES = ("", "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix")
_TENS = ("", "x", "xx", "xxx", "xl", "l", "lx", "lxx", "lxxx", "xc")


def _pick(letters: str) -> Callable[[int], str]:
    return lambda n: letters[n - 1] if 0 < n <= len(letters) else str(n)


def _roman(n: int) -> str:
    return _TENS[n // 10] + _ONES[n % 10] if 0 < n < 100 else str(n)


_LATIN = "abcdefghijklmnopqrstuvwxyz"
_CIRCLED = _pick("①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳")
_SYLLABLE = _pick("가나다라마바사아자차카타파하")
_JAMO = _pick("ㄱㄴㄷㄹㅁㅂㅅㅇㅈㅊㅋㅌㅍㅎ")
_CIRCLED_SYLLABLE = _pick("㉮㉯㉰㉱㉲㉳㉴㉵㉶㉷㉸㉹㉺㉻")
_HANJA = _pick("一二三四五六七八九十")
_KOREAN = _pick("일이삼사오육칠팔구십")
# 워드와 hwpx 가 적는 이름, 그리고 hwp 의 코드
NUMBER_FORMATS: dict[str, Callable[[int], str]] = {
    "upperRoman": lambda n: _roman(n).upper(), "lowerRoman": _roman,
    "upperLetter": _pick(_LATIN.upper()), "lowerLetter": _pick(_LATIN),
    "decimalEnclosedCircle": _CIRCLED, "ganada": _SYLLABLE, "chosung": _JAMO,
    "decimalZero": lambda n: f"{n:02}", "koreanDigital": _KOREAN, "koreanCounting": _KOREAN,
    "ideographDigital": _HANJA, "chineseCounting": _HANJA, "japaneseCounting": _HANJA,
    "ROMAN_CAPITAL": lambda n: _roman(n).upper(), "ROMAN_SMALL": _roman,
    "LATIN_CAPITAL": _pick(_LATIN.upper()), "LATIN_SMALL": _pick(_LATIN),
    "CIRCLED_DIGIT": _CIRCLED, "HANGUL_SYLLABLE": _SYLLABLE, "HANGUL_JAMO": _JAMO,
    "CIRCLED_HANGUL_SYLLABLE": _CIRCLED_SYLLABLE, "HANGUL_PHONETIC": _KOREAN, "IDEOGRAPH": _HANJA,
}
HWP_NUMBER_FORMATS = {
    1: "CIRCLED_DIGIT", 2: "ROMAN_CAPITAL", 3: "ROMAN_SMALL", 4: "LATIN_CAPITAL", 5: "LATIN_SMALL",
    8: "HANGUL_SYLLABLE", 9: "CIRCLED_HANGUL_SYLLABLE", 10: "HANGUL_JAMO", 12: "HANGUL_PHONETIC",
    13: "IDEOGRAPH",
}


@dataclass
class Level:
    # "%1." 이나 "^1." 처럼 단계의 번호가 들어갈 자리를 표시한 글
    text: str = ""
    format: str = "decimal"
    start: int = 1


class Numbers:
    """문단 앞에 저절로 붙는 번호. 파일에는 글자로 적혀 있지 않아 순서대로 센다."""

    def __init__(self) -> None:
        self._counts: dict[Any, dict[int, int]] = defaultdict(dict)

    def next(self, key: Any, levels: dict[int, Level], level: int) -> str:
        now = levels.get(level)
        if now is None:
            return ""
        counts = self._counts[key]
        counts[level] = counts.get(level, now.start - 1) + 1
        for deeper in [one for one in counts if one > level]:
            del counts[deeper]

        def number(found: re.Match[str]) -> str:
            nth = int(found[1]) - 1
            one = levels.get(nth, Level())
            return NUMBER_FORMATS.get(one.format, str)(counts.get(nth, one.start))

        return re.sub(r"[%^](\d)", number, now.text).strip()


# --- XML 과 압축 ---


def _name(element: ET.Element) -> str:
    return element.tag.rpartition("}")[2]


def _attr(element: ET.Element | None, name: str, default: str = "") -> str:
    if element is None:
        return default
    if name in element.attrib:
        return element.attrib[name]
    return next((v for k, v in element.attrib.items() if k.endswith("}" + name)), default)


def _child(element: ET.Element | None, *names: str) -> ET.Element | None:
    for name in names:
        element = next((e for e in element if _name(e) == name), None) if element is not None else None
    return element


def _children(element: ET.Element | None) -> Iterable[ET.Element]:
    return element if element is not None else ()


def _all(element: ET.Element | None, name: str) -> Iterator[ET.Element]:
    return (e for e in element.iter() if _name(e) == name) if element is not None else iter(())


class _RootFound(Exception):
    pass


def _refuse_doctype(data: bytes) -> None:
    """이 형식들은 DOCTYPE 을 쓰지 않는다. 있으면 엔티티로 글을 부풀리거나 다른 파일을 읽으려는 것이다."""

    def refuse(*_: Any) -> None:
        raise ValueError("doctype")

    def found(*_: Any) -> None:
        raise _RootFound

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = refuse
    parser.StartElementHandler = found
    try:
        for start in range(0, len(data), 65_536):
            parser.Parse(data[start : start + 65_536], False)
        # expat 은 긴 주석을 만나면 해석을 미루므로 끝을 알려야 그 뒤의 DOCTYPE 까지 본다.
        parser.Parse(b"", True)
    except _RootFound:
        return


class Package:
    """압축된 문서. 이름으로만 읽고 디스크에 풀지 않는다."""

    def __init__(self, data: bytes) -> None:
        self._zip = zipfile.ZipFile(io.BytesIO(data))
        entries = self._zip.infolist()
        if len(entries) > MAX_ENTRIES:
            raise Unreadable(TOO_BIG)
        if any(entry.flag_bits & 1 for entry in entries):
            raise Unreadable(LOCKED)
        self._entries = {entry.filename.lower().lstrip("/"): entry for entry in entries}
        self._left = MAX_UNZIPPED_BYTES

    def __contains__(self, name: str) -> bool:
        return name.lower() in self._entries

    @property
    def names(self) -> list[str]:
        return list(self._entries)

    def read(self, name: str) -> bytes | None:
        entry = self._entries.get(name.lower())
        if entry is None:
            return None
        if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError("compression")
        limit = min(self._left, MAX_PART_BYTES)
        # 적혀 있는 크기는 거짓일 수 있어 실제로 푼 것을 센다.
        with self._zip.open(entry) as part:
            data = part.read(limit + 1)
        if len(data) > limit:
            raise Unreadable(TOO_BIG)
        self._left -= len(data)
        return data

    def raw_xml(self, name: str) -> bytes | None:
        data = self.read(name)
        if data is not None:
            _refuse_doctype(data)
        return data

    def xml(self, name: str | None) -> ET.Element | None:
        data = self.raw_xml(name) if name else None
        return ET.fromstring(data) if data else None

    def links(self, part: str) -> dict[str, tuple[str, str]]:
        """이 부분이 가리키는 파일 안의 다른 부분 (id -> (종류, 이름)). 바깥 링크는 뺀다."""
        folder, _, name = part.rpartition("/")
        found = {}
        for link in _all(self.xml(posixpath.join(folder, "_rels", f"{name}.rels")), "Relationship"):
            if _attr(link, "TargetMode") == "External":
                continue
            target = posixpath.normpath(posixpath.join("/", folder, _attr(link, "Target")))
            found[_attr(link, "Id")] = _attr(link, "Type").rpartition("/")[2], target.lstrip("/")
        return found

    def linked(self, part: str, kind: str) -> str | None:
        return next((name for type_, name in self.links(part).values() if type_ == kind), None)


def _link_id(element: ET.Element) -> str:
    """r:id. p:sldId 에는 이름이 같은 다른 id 도 있다."""
    return next((v for k, v in element.attrib.items() if k.startswith("{") and k.endswith("}id")), "")


def _read_zip(data: bytes) -> tuple[str, list[str]]:
    package = Package(data)
    if "contents/section0.xml" in package or package.read("mimetype") == HWPX_MIME.encode():
        return HWPX_MIME, _read_hwpx(package)
    main = package.linked("", "officeDocument")
    if main is None:
        raise Unreadable
    if main.endswith(".bin"):
        raise Unreadable(SAVE_AS.format("엑셀 바이너리", ".xlsb", ".xlsx"), BINARY_EXCEL_MIME)
    types = {
        _attr(e, "PartName").lstrip("/").lower(): _attr(e, "ContentType")
        for e in _all(package.xml("[Content_Types].xml"), "Override")
    }
    type_ = types.get(main.lower(), "")
    kind = next((kind for name, kind in KINDS.items() if name in type_), None) or {
        "word": WORD, "xl": EXCEL, "ppt": SLIDES
    }.get(main.partition("/")[0])
    if kind is None:
        raise Unreadable
    pages = {WORD: _read_docx, EXCEL: _read_xlsx, SLIDES: _read_pptx}[kind](package, main)
    return (MACRO_MIMES if "macroEnabled" in type_ else MIMES)[kind], pages


# --- 워드 ---


@dataclass
class _Word:
    package: Package
    links: dict[str, tuple[str, str]]
    styles: dict[str, ET.Element] = field(default_factory=dict)
    # 번호 id -> (세는 단위, 단계)
    lists: dict[str, tuple[Any, dict[int, Level]]] = field(default_factory=dict)
    notes: dict[tuple[str, str], str] = field(default_factory=dict)
    numbers: Numbers = field(default_factory=Numbers)


def _read_docx(package: Package, main: str) -> list[str]:
    word = _Word(package, package.links(main))
    links = {type_: name for type_, name in word.links.values()}
    for style in _all(package.xml(links.get("styles")), "style"):
        word.styles[_attr(style, "styleId")] = style
    word.lists = _word_lists(package.xml(links.get("numbering")))
    for kind in ("footnote", "endnote"):
        for note in _all(package.xml(links.get(f"{kind}s")), kind):
            if not _attr(note, "type"):  # 구분선은 종류가 적혀 있다.
                text = " ".join(" ".join(_lines(_word_blocks(word, note))).split())
                word.notes[kind, _attr(note, "id")] = text
    body = _child(package.xml(main), "body")
    if body is None:
        raise ValueError("body")
    return _document(_lines(_word_blocks(word, body)))


def _word_lists(numbering: ET.Element | None) -> dict[str, tuple[Any, dict[int, Level]]]:
    def level(element: ET.Element) -> Level:
        style = _attr(_child(element, "numFmt"), "val", "decimal")
        text = "-" if style == "bullet" else _attr(_child(element, "lvlText"), "val")
        start = _attr(_child(element, "start"), "val", "1")
        return Level("" if style == "none" else text, style, int(start))

    shapes = {
        _attr(shape, "abstractNumId"): {
            int(_attr(one, "ilvl", "0")): level(one) for one in shape if _name(one) == "lvl"
        }
        for shape in _all(numbering, "abstractNum")
    }
    found: dict[str, tuple[Any, dict[int, Level]]] = {}
    for one in _all(numbering, "num"):
        number, shape = _attr(one, "numId"), _attr(_child(one, "abstractNumId"), "val")
        levels, key = dict(shapes.get(shape, {})), ("shape", shape)
        for override in (e for e in one if _name(e) == "lvlOverride"):
            nth = int(_attr(override, "ilvl", "0"))
            if (changed := _child(override, "lvl")) is not None:
                levels[nth] = level(changed)
            if (start := _child(override, "startOverride")) is not None:
                # 여기서부터 따로 센다.
                old, key = levels.get(nth, Level()), ("number", number)
                levels[nth] = Level(old.text, old.format, int(_attr(start, "val", "1")))
        found[number] = key, levels
    return found


def _word_style(word: _Word, paragraph: ET.Element) -> tuple[int, str, int]:
    """제목의 단계(제목이 아니면 0), 번호 id, 번호의 단계. 문단에 없으면 스타일과 그 바탕에서 찾는다."""
    own = _child(paragraph, "pPr")
    outline, number, level = "", "", ""
    style_id = _attr(_child(own, "pStyle"), "val")
    title = False
    look, seen = own, set()
    while look is not None:
        numbering = _child(look, "numPr")
        outline = outline or _attr(_child(look, "outlineLvl"), "val")
        if not number and numbering is not None:
            number = _attr(_child(numbering, "numId"), "val")
            level = _attr(_child(numbering, "ilvl"), "val")
        style = word.styles.get(style_id)
        if style is None or style_id in seen:
            break
        seen.add(style_id)
        name = _attr(_child(style, "name"), "val").lower()
        title = title or name == "title"
        if not outline and (found := re.fullmatch(r"heading (\d)", name)):
            outline = str(int(found[1]) - 1)
        style_id = _attr(_child(style, "basedOn"), "val")
        look = _child(style, "pPr")
        if look is None:
            look = ET.Element("pPr")
    heading = 1 if title else int(outline) + 1 if outline.isdigit() and int(outline) < 9 else 0
    return heading, number, int(level) if level.isdigit() else 0


def _word_blocks(word: _Word, parent: ET.Element) -> list[Any]:
    blocks: list[Any] = []
    for element in parent:
        name = _name(element)
        if name == "p":
            blocks += _word_paragraph(word, element)
        elif name == "tbl":
            blocks.append(_word_table(word, element))
        elif name in ("sdt", "sdtContent", "ins", "moveTo", "customXml", "smartTag"):
            blocks += _word_blocks(word, element)
        elif name == "AlternateContent":
            blocks += _word_blocks(word, _choice(element))
    return blocks


def _choice(element: ET.Element) -> ET.Element:
    """같은 것을 새 앱과 옛 앱에 맞게 두 번 적은 것 가운데 하나."""
    return next((e for e in element if _name(e) == "Choice"), element[0] if len(element) else element)


def _word_paragraph(word: _Word, paragraph: ET.Element) -> list[Any]:
    text: list[str] = []
    after: list[Any] = []

    def walk(parent: ET.Element, font: str = "", place: str = "") -> None:
        for element in parent:
            name = _name(element)
            if name == "t":
                text.append(_script(_symbols(element.text or "", font), place))
            elif name == "r":
                look = _child(element, "rPr")
                style = word.styles.get(_attr(_child(look, "rStyle"), "val"))
                raised = _attr(_child(look, "vertAlign"), "val") or _attr(_child(style, "rPr", "vertAlign"), "val")
                walk(element, _attr(_child(look, "rFonts"), "ascii"), raised)
            elif name == "sym":
                code = int(_attr(element, "char", "0"), 16)
                text.append(_script(_symbols(chr(code), _attr(element, "font")) if code < 0x10000 else "•", place))
            elif name == "checkBox":
                checked = _child(element, "checked")
                state = _child(element, "default") if checked is None else checked
                text.append("☑" if state is not None and _attr(state, "val", "1") in ("1", "true", "on") else "☐")
            elif name == "ddList":
                names = [_attr(entry, "val") for entry in _all(element, "listEntry")]
                picked = _child(element, "default") if _child(element, "result") is None else _child(element, "result")
                text.append(f"[{''.join(names[int(_attr(picked, 'val', '0')) :][:1]) or '빈칸'}]")
            elif name == "textpath":  # 옛 워드아트
                text.append(_attr(element, "string"))
            elif name == "oMath":
                text.append(_equation(element))
            elif name == "chart":
                text.append(CHART)
            elif name == "relIds":
                after.extend(_diagram(word.package, word.links, element))
            elif name in ("tab", "ptab"):
                text.append("\t")
            elif name in ("br", "cr"):
                text.append("\n")
            elif name == "noBreakHyphen":
                text.append("-")
            elif name in ("footnoteReference", "endnoteReference"):
                note = word.notes.get((name.removesuffix("Reference"), _attr(element, "id")))
                if note:
                    text.append(f"(주: {note})")
            elif name == "AlternateContent":
                walk(_choice(element))
            elif name == "txbxContent":
                after.extend(_word_blocks(word, element))
            elif name in ("blip", "imagedata"):
                text.append(PICTURE)
            # 지운 글, 옮기기 전 자리, 문단 모양은 읽지 않는다.
            elif name not in ("del", "moveFrom", "pPr", "rPr", "instrText", "delText"):
                walk(element)

    walk(paragraph)
    said = _joined(text).strip("\n")
    heading, number, level = _word_style(word, paragraph)
    if number in word.lists:
        key, levels = word.lists[number]
        mark = word.numbers.next(key, levels, level)
        # 글이 없는 문단에도 번호가 붙고, 다음 문단은 그 다음 번호가 된다.
        if said.strip() or mark != "-":
            said = f"{'  ' * level}{mark} {said}".rstrip()
    if heading and said.strip():
        said = f"{'#' * min(heading, 6)} {said.strip()}"
    return [said, *after]


def _diagram(package: Package, links: dict[str, tuple[str, str]], ids: ET.Element) -> list[str]:
    """스마트아트의 글. 도형이 어떻게 이어지는지는 적지 않는다."""
    model = package.xml(links.get(_attr(ids, "dm"), ("", ""))[1])
    said = ("".join(t.text or "" for t in _all(p, "t")) for point in _all(model, "pt") for p in _all(point, "p"))
    return ["(스마트아트)", *(f"- {line.strip()}" for line in said if line.strip())]


# --- 워드와 파워포인트의 수식 ---


def _equation(element: ET.Element) -> str:
    said = _math(element)
    return said if said == "".join(t.text or "" for t in _all(element, "t")) else f"(수식: {said})"


def _math(element: ET.Element | None) -> str:
    """수식을 한 줄로 적는다. 분수와 지수처럼 놓인 자리에 담긴 뜻을 글자로 남긴다."""
    if element is None:
        return ""

    def part(name: str) -> str:
        return _math(_child(element, name))

    def group(name: str) -> str:
        said = part(name)
        return said if re.fullmatch(r"\w+", said) else f"({said})"

    def mark(name: str, default: str) -> str:
        found = _child(element, f"{_name(element)}Pr", name)
        return default if found is None else _attr(found, "val")

    name = _name(element)
    low = f"_({part('sub')})" if part("sub") else ""
    high = f"^({part('sup')})" if part("sup") else ""
    if name == "t":
        return element.text or ""
    if name == "f":
        return f"({group('num')}/{group('den')})"
    if name in ("sSup", "sSub", "sSubSup"):
        return f"{group('e')}{low}{high}"
    if name == "sPre":
        return f"{low}{high}{group('e')}"
    if name == "nary":
        return f"{mark('chr', '∫')}{low}{high} {part('e')}"
    if name == "rad":
        return f"{part('deg')}√({part('e')})"
    if name in ("limLow", "limUpp"):
        return f"{part('e')}{'_' if name == 'limLow' else '^'}({part('lim')})"
    if name in ("d", "m", "mr", "eqArr"):
        inside = [_math(e) for e in element if _name(e) in ("e", "mr")]
        if name != "d":
            return (", " if name == "mr" else "; ").join(inside)
        return f"{mark('begChr', '(')}{mark('sepChr', '|').join(inside)}{mark('endChr', ')')}"
    if name in ("acc", "bar"):
        return f"{part('e')}{mark('chr', chr(0x302) if name == 'acc' else chr(0x305))}"
    return "".join(_math(e) for e in element if not _name(e).endswith("Pr"))


def _word_table(word: _Word, table: ET.Element) -> Table:
    rows: list[list[list[Any] | None]] = []

    def cells(parent: ET.Element, name: str) -> Iterator[ET.Element]:
        for element in parent:
            if _name(element) == name:
                yield element
            elif _name(element) in ("sdt", "sdtContent", "ins", "customXml"):
                yield from cells(element, name)

    left = MAX_GRID_CELLS
    for row in cells(table, "tr"):
        before = _attr(_child(row, "trPr", "gridBefore"), "val", "0")
        line: list[list[Any] | None] = [[]] * min(int(before), 100)
        for cell in cells(row, "tc"):
            style = _child(cell, "tcPr")
            merged = _child(style, "vMerge")
            goes_on = merged is not None and _attr(merged, "val", "continue") == "continue"
            wide = max(int(_attr(_child(style, "gridSpan"), "val", "1")), 1)
            left -= wide
            if left < 0:
                raise Unreadable(TOO_BIG)
            line.append(None if goes_on else _word_blocks(word, cell))
            line += [None] * (wide - 1)
        rows.append(line)
    return Table(rows)


# --- 엑셀 ---

# 파일에 모양이 적혀 있지 않은, 번호로 정해진 표시 형식. 나라마다 다르게 보이는 날짜도 여기서는 한 가지로 적는다.
_DATE, _TIME, _BOTH, _PASSED = "date", "time", "both", "passed"
_BUILTIN: dict[int, Any] = {22: _BOTH, 46: _PASSED} | {
    number: kind
    for kind, numbers in {
        _DATE: (*range(14, 18), *range(27, 32), 36, *range(50, 59)),
        _TIME: (*range(18, 22), *range(32, 36), 45, 47),
    }.items()
    for number in numbers
}
_LITERAL = re.compile(r'"[^"]*"|\\.|[_*].')
_FORMAT_PART = re.compile(r'"([^"]*)"|\\(.)|[_*].|\[([^\]]*)\]|(General|G/표준)|(.)', re.S | re.I)
_CONDITION = re.compile(r"(<=|>=|<>|<|>|=)\s*(-?\d+\.?\d*)")
_MEETS: dict[str, Callable[[float, float], bool]] = {
    "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "=": operator.eq, "<>": operator.ne,
}
GAP = 10
# 이 뒤의 칸은 머리줄에 이름을 적지 않고 값마다 앞에 적는다.
NAMED_COLUMNS = 50


@dataclass
class NumberShape:
    """숫자의 표시 형식 한 부분. 반올림은 하지 않고 단위, 번호의 앞자리 0 과 줄표만 붙인다."""
    # 이 부분을 쓰는 조건. "[<=9999999]"
    when: tuple[str, float] | None = None
    before: str = ""
    after: str = ""
    # 숫자 대신 보이는 글. "예";"아니오"
    word: str = ""
    # 전화번호처럼 자리마다 채우는 모양: "0" 은 모자라면 0, "#" 은 모자라면 빈칸, 그 밖은 적힌 글자
    slots: list[str] = field(default_factory=list)
    percent: bool = False
    # 이만큼 나눠 보인다. "#,##0," 은 천 단위
    divide: int = 1


def _number_shapes(code: str) -> list[NumberShape]:
    """양수;음수;0 이나 조건마다 다른 모양. 붙일 것이 하나도 없으면 비어 있다."""
    parts: list[list[re.Match[str]]] = [[]]
    for token in _FORMAT_PART.finditer(code):
        if token[5] == ";":
            parts.append([])
        else:
            parts[-1].append(token)
    shapes = [_number_shape(tokens) for tokens in parts[:3]]
    return shapes if any(shape != NumberShape() for shape in shapes) else []


def _number_shape(tokens: list[re.Match[str]]) -> NumberShape:
    shape = NumberShape()
    # 자리("0", "#", "?", "G"), 형식의 부호(".", ",", "/", "E"), 적힌 글자
    marks: list[tuple[str, str]] = []
    for token in tokens:
        quoted, escaped, bracket, general, char = token.groups()
        if bracket is not None:
            if condition := _CONDITION.fullmatch(bracket):
                shape.when = condition[1], float(condition[2])
            elif bracket.startswith("$"):
                marks.append(("text", bracket[1:].partition("-")[0]))
        elif general:
            marks.append(("slot", "G"))
        elif char and char in "0#?":
            marks.append(("slot", char))
        elif char == "%":
            shape.percent = True
        elif char and char in ".,/Ee@":
            marks.append(("mark", char))
        else:
            marks.append(("text", quoted or escaped or char or ""))
    places = [at for at, (kind, _) in enumerate(marks) if kind == "slot"]
    if not places:
        # 값에 따라 글만 보이는 형식("예";"아니오"). 글 뒤에 값도 적는다.
        said = "".join(text for kind, text in marks if kind == "text").strip()
        if re.search(r"\w", said):
            shape.word = said
        return shape
    inside = marks[places[0] : places[-1] + 1]
    shape.before = "".join(text for kind, text in marks[: places[0]] if kind == "text").strip()
    shape.after = "".join(text for kind, text in marks[places[-1] + 1 :] if kind == "text").strip()
    for kind, char in marks[places[-1] + 1 :]:
        if (kind, char) != ("mark", ","):
            break
        shape.divide *= 1000
    if any(kind == "mark" for kind, _ in inside) or ("slot", "G") in inside or shape.percent or shape.divide > 1:
        return shape
    zero = False
    slots = []
    for kind, text in inside:
        # 0 이 한 번 나온 뒤의 # 은 0 처럼 채운다.
        zero = zero or (kind, text) == ("slot", "0")
        slots.append(("0" if zero else "#") if kind == "slot" else f"'{text}")
    # "0" 이나 "##0" 은 그냥 숫자다.
    if slots.count("0") > 1 or any(slot[0] == "'" for slot in slots):
        shape.slots = slots
    return shape


def _fill(slots: list[str], digits: str) -> str:
    """번호를 오른쪽 자리부터 채운다. 자리보다 길면 남는 것을 맨 앞에 적는다."""
    room = sum(slot in "0#" for slot in slots)
    digits = digits.rjust(room)
    first = len(digits) - room + 1
    parts = iter([digits[:first], *digits[first:]])
    return "".join(
        slot[1:] if slot[0] == "'" else next(parts).replace(" ", "0" if slot == "0" else "") for slot in slots
    )


def _number(text: str, shapes: list[NumberShape]) -> str:
    """파일에 적힌 숫자에 표시 형식의 단위와 모양을 붙인다."""
    value = float(text)
    # 긴 번호는 실수로 바꾸면 끝자리가 달라진다.
    plain = text if re.fullmatch(r"-?\d+", text) else _plain(value)
    if plain is not text and abs(value) >= 1e15:
        return f"{plain}(앞의 열다섯 자리만 파일에 있음)"
    if not shapes:
        return plain
    if any(shape.when for shape in shapes):
        shape = next((x for x in shapes if x.when is None or _MEETS[x.when[0]](value, x.when[1])), NumberShape())
    else:
        shape = shapes[1 if value < 0 and len(shapes) > 1 else 2 if value == 0 and len(shapes) > 2 else 0]
    if shape.word:
        return f"{shape.word}({plain})"
    if shape.slots and plain.isdigit():
        return f"{shape.before}{_fill(shape.slots, plain)}{shape.after}"
    before, after = shape.before, shape.after
    if value < 0 or (value == 0 and len(shapes) > 2):
        # 음수를 괄호나 세모로, 0 을 줄표로 보이는 형식도 숫자로 적는다. "(예정)" 처럼 안에 글이 있는 괄호는 둔다.
        before, after = (re.sub(r"(\([^()]+\))|[()\-+△▲▽▼−]", r"\1", side).strip() for side in (before, after))
    if shape.percent:
        shown = f"{_plain(round(value * 100, 10))}%"
    else:
        shown = plain if shape.divide == 1 else _plain(value / shape.divide)
    sign, shown = ("-", shown[1:]) if shown.startswith("-") else ("", shown)
    real = f"(실제 값 {plain})" if shape.divide > 1 else ""
    return f"{sign}{before}{shown}{after}{real}"


def _format_kind(code: str) -> str | list[NumberShape]:
    """숫자를 어떻게 보일지: 날짜나 시각의 종류, 또는 숫자의 모양."""
    shape = _LITERAL.sub("", code.split(";")[0]).lower()
    if re.search(r"\[(h+|m+|s+)\]", shape):
        return _PASSED
    shape = re.sub(r"\[[^\]]*\]|am/pm|a/p|general|g/", "", shape)
    clock = "h" in shape or "s" in shape
    # "aaa" 는 요일이다.
    day = "y" in shape or "d" in shape or "aaa" in shape or ("m" in shape and not clock)
    if day or clock:
        return _BOTH if day and clock else _DATE if day else _TIME
    return _number_shapes(code)


_BUILTIN |= dict.fromkeys((9, 10), _number_shapes("0%"))


def _plain(value: float) -> str:
    """엑셀이 지키는 열다섯 자리까지."""
    shown = format(value, ".15g")
    return format(Decimal(shown), "f") if "e+" in shown and abs(value) < 1e21 else shown


def _shown(text: str, kind: str | list[NumberShape], epoch: datetime) -> str:
    """저장된 숫자를 표시 형식에 맞게 적는다."""
    try:
        value = float(text)
        if value != value or value in (float("inf"), float("-inf")):
            return text
    except ValueError:
        return text
    if isinstance(kind, list):
        return _number(text, kind)
    # 시각만 보이는 칸의 하루 넘는 값은 날짜가 아니라 시간을 더한 것이다.
    if kind == _PASSED or (kind == _TIME and 1 <= value < 366):
        minutes, seconds = divmod(round(abs(value) * 86_400), 60)
        clock = f"{minutes // 60}:{minutes % 60:02}" + (f":{seconds:02}" if seconds else "")
        return f"-{clock}" if value < 0 else clock
    if not 0 <= value < 2_958_466:
        return _plain(value)
    # 엑셀은 없는 날인 1900-02-29 를 센다.
    early = epoch.year == 1899 and value < 60
    moment = epoch + timedelta(days=int(value) + early, seconds=round(value % 1 * 86_400))
    clock = f"{moment:%H:%M}" + (f":{moment:%S}" if moment.second else "")
    if kind == _TIME and value < 1:
        return clock
    day = f"{moment.year}-{moment:%m-%d}"
    return day if kind == _DATE or not value % 1 else f"{day} {clock}"


def _string(element: ET.Element | None) -> str:
    """글자마다 모양이 달라 나뉜 글을 잇는다. 한자 위의 읽는 법(rPh)은 뺀다."""
    if element is None:
        return ""
    return _joined(
        _script(
            _symbols(part.text or "", _attr(_child(run, "rPr", "rFont"), "val")),
            _attr(_child(run, "rPr", "vertAlign"), "val"),
        )
        for run in element
        if _name(run) in ("t", "r")
        for part in ([run] if _name(run) == "t" else run)
        if _name(part) == "t"
    )


def _column(reference: str) -> int | None:
    letters = re.match(r"[A-Z]{1,3}", reference)
    if letters is None:
        return None
    number = 0
    for letter in letters[0]:
        number = number * 26 + ord(letter) - 64
    return number - 1


def _letters(column: int) -> str:
    name = ""
    column += 1
    while column:
        column, rest = divmod(column - 1, 26)
        name = chr(65 + rest) + name
    return name


@dataclass
class _Book:
    strings: list[str]
    # 칸의 모양 번호 -> 표시 방법
    kinds: list[str | list[NumberShape]]
    # 칸의 모양 번호 -> 그림 글꼴의 이름. 보통 글꼴이면 빈 문자열
    fonts: list[str]
    epoch: datetime
    # 저장된 수식의 값이 계산하기 전 것일 수 있는지
    stale: bool


def _read_xlsx(package: Package, main: str) -> list[str]:
    links = package.links(main)
    workbook = package.xml(main)
    by_kind = {kind: name for kind, name in links.values()}
    strings: list[str] = []
    if raw := package.raw_xml(by_kind.get("sharedStrings") or ""):
        for _, element in ET.iterparse(io.BytesIO(raw)):
            if _name(element) == "si":
                strings.append(_string(element))
                element.clear()
    styles = package.xml(by_kind.get("styles"))
    codes = {_attr(e, "numFmtId"): _format_kind(_attr(e, "formatCode")) for e in _all(styles, "numFmt")}
    names = [_attr(_child(font, "name"), "val") for font in _children(_child(styles, "fonts"))]
    kinds: list[str | list[NumberShape]] = []
    fonts = []
    for style in _children(_child(styles, "cellXfs")):
        number, font = _attr(style, "numFmtId", "0"), int(_attr(style, "fontId", "0"))
        kinds.append(codes.get(number, _BUILTIN.get(int(number), [])))
        fonts.append(names[font] if font < len(names) and names[font].lower() in SYMBOL_FONTS else "")
    from_1904 = _attr(next(_all(workbook, "workbookPr"), None), "date1904") in ("1", "true")
    book = _Book(
        strings, kinds, fonts, datetime(1904, 1, 1) if from_1904 else datetime(1899, 12, 30),
        _attr(next(_all(workbook, "calcPr"), None), "fullCalcOnLoad") in ("1", "true"),
    )

    pages: list[str] = []
    index: list[str] = []
    cut: list[str] = []
    left = MAX_CHARS - 10_000  # 맨 앞에 적는 시트 목록의 몫
    for sheet in _all(workbook, "sheet"):
        kind, part = links.get(_link_id(sheet), ("", ""))
        name = " ".join(_attr(sheet, "name").split())[:100]
        if kind not in ("worksheet", "chartsheet") or part not in package:
            continue
        if left <= 0:
            cut.append(f"시트 '{name}' 은 읽지 않았다")
            continue
        title = f"[시트: {name}]"
        if _attr(sheet, "state") in ("hidden", "veryHidden"):
            title = f"[시트: {name} (숨긴 시트)]"
        lines, top, stopped = _sheet_lines(package.raw_xml(part) or b"", book, min(left, MAX_SHEET_CHARS))
        beside = _beside_cells(package, part)
        filled = bool(lines)
        if beside and not filled:
            top = "(칸에 적은 글은 없음)"
        while True:
            # 이어지는 쪽에서도 칸의 뜻을 알 수 있게 첫 줄을 다시 적는다.
            head = [top, *(line[:500] for line in lines[:1])]
            told = [f"(여기까지만 읽었다. {stopped} 뒤는 읽지 않았다)"] if stopped else []
            made = _paged(title, [top, *lines, *told, *beside], head)
            size = sum(map(len, made))
            if size <= left or not lines:
                break
            # 다시 적은 머리줄까지 세면 넘친다. 어디까지 읽었는지 맞게 적도록 뒤의 줄을 뺀다.
            lines = lines[: len(lines) * left // size]
            stopped = f"{int(lines[-1].split(' ')[0].split('(')[0]):,}행" if lines else "0행"
        if pages and (size > left or (filled and not lines)):
            cut.append(f"시트 '{name}' 은 읽지 않았다")
            continue
        if stopped:
            cut.append(f"시트 '{name}' 은 {stopped}까지만 읽었다")
        left -= size
        index.append(f"{name}({len(pages) + 1}쪽)")
        pages += made
    notes = [f"(글이 많아 다 읽지 못했다. {', '.join(cut[:20])})"] if cut else []
    if len(index) > 1:
        notes.append(f"(시트 {len(index)}개: {', '.join(index[:50])})")
    if notes and pages:
        pages[0] = "\n".join([*notes, pages[0]])
    return pages


def _beside_cells(package: Package, sheet: str) -> list[str]:
    """시트 위에 얹은 글 상자, 그림, 차트. 제목을 여기에 적은 시트가 많다."""
    links = dict(package.links(sheet).values())
    drawing = links.get("drawing", "")
    lines = [line for line in _lines(_slide_blocks(package.xml(drawing), package, package.links(drawing))) if line]
    if "ctrlProp" in links:
        lines.append("(확인란과 목록 단추에서 고른 값은 읽지 못함)")
    return ["(칸 밖에 얹은 글과 그림)", *lines] if lines else []


_MERGED = re.compile(rb'<(?:\w+:)?mergeCell\s[^>]*?ref="([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})"')


def _merged(raw: bytes) -> list[tuple[int, int, int, int]]:
    """합친 칸들 (첫 행, 끝 행, 첫 칸, 끝 칸). 행을 모두 지난 뒤에 적혀 있어 먼저 찾는다. 뒤에서부터 꺼내 쓴다."""
    found = []
    for spot in _MERGED.finditer(raw, max(raw.rfind(b"sheetData"), 0)):
        left, right = _column(spot[1].decode()) or 0, _column(spot[3].decode()) or 0
        if right - left < NAMED_COLUMNS:
            found.append((int(spot[2]), int(spot[4]), left, right))
        if len(found) > MAX_ENTRIES:
            raise Unreadable(TOO_BIG)
    return sorted(found, reverse=True)


def _sheet_lines(raw: bytes, book: _Book, limit: int) -> tuple[list[str], str, str]:
    """값이 있는 줄들, 칸의 이름을 적은 머리줄, 다 읽지 못했으면 어디까지 읽었는지."""
    lines: list[str] = []
    columns = number = size = done = 0
    stopped = ""
    hidden: list[tuple[int, int]] = []
    merged, now = _merged(raw), []
    holder: ET.Element | None = None

    def column_name(column: int) -> str:
        mark = "(숨긴 열)" if any(first <= column + 1 <= last for first, last in hidden) else ""
        return f"{_letters(column)}{mark}"

    for event, element in ET.iterparse(io.BytesIO(raw), events=("start", "end")):
        name = _name(element)
        if event == "start":
            if name == "sheetData":
                holder = element
            continue
        if name == "sheetData":
            break
        if name == "col" and _attr(element, "hidden") in ("1", "true"):
            hidden.append((int(_attr(element, "min", "0")), int(_attr(element, "max", "0"))))
        if name != "row":
            continue
        number = int(_attr(element, "r") or number + 1)
        values: dict[int, str] = {}
        column, long = -1, 0
        for cell in element:
            if _name(cell) != "c":
                continue
            found = _column(_attr(cell, "r"))
            column = column + 1 if found is None else found
            value = _cell_value(cell, book)
            if len(value) > MAX_CELL_CHARS:
                value = f"{value[:MAX_CELL_CHARS]}(칸의 글이 길어 여기까지만 읽었다)"
            if value := " ".join(value.split()):
                values[column] = value
                long += len(value)
            if long > limit:
                break
        if holder is not None:
            holder.clear()
        while merged and merged[-1][0] <= number:
            area = merged.pop()
            if area[0] == number and area[2] in values:
                now.append(area)
        now = [area for area in now if area[1] >= number]
        if not values:
            continue
        for _, _, first, last in now:
            for column in range(first, last + 1):
                values.setdefault(column, SAME)
        columns = max(columns, max(values) + 1)
        cells: list[str] = []
        last = -1
        for column in sorted(values):
            gap = column - last - 1
            cells += [""] * gap if gap <= GAP else [f"(빈 칸 {gap}개)"]
            cells.append(values[column] if column < NAMED_COLUMNS else f"{column_name(column)}: {values[column]}")
            last = column
        mark = f"{number}(숨긴 행)" if _attr(element, "hidden") in ("1", "true") else str(number)
        line = f"{mark} | {' | '.join(cells)}"
        if size + len(line) > limit:
            stopped = f"{done:,}행"
            if not lines:
                stopped = f"{number:,}행의 앞부분"
                lines.append(line[:limit])
            break
        lines.append(line)
        size, done = size + len(line), number
    names = [column_name(column) for column in range(min(columns, NAMED_COLUMNS))]
    more = [f"(모두 {columns}칸)"] if columns > NAMED_COLUMNS else []
    return lines, " | ".join(["행", *names, *more]) if lines else "(빈 시트)", stopped


def _cell_value(cell: ET.Element, book: _Book) -> str:
    stored, formula = _child(cell, "v"), _child(cell, "f")
    if formula is None:
        return _stored(cell, stored, book)
    if stored is None or (not stored.text and _attr(cell, "t") != "str"):
        return f"={formula.text or '수식'} (계산한 값이 파일에 없음)"
    if book.stale:
        return f"{_stored(cell, stored, book)} (={formula.text or '수식'} 를 다시 계산하기 전 값)"
    return _stored(cell, stored, book)


def _stored(cell: ET.Element, stored: ET.Element | None, book: _Book) -> str:
    type_, style = _attr(cell, "t", "n"), int(_attr(cell, "s", "0"))
    font = book.fonts[style] if style < len(book.fonts) else ""
    if type_ == "inlineStr":
        return _symbols(_string(_child(cell, "is")), font)
    value = (stored.text or "") if stored is not None else ""
    if not value:
        return ""
    if type_ == "s":
        return _symbols(book.strings[int(value)], font)
    if type_ == "b":
        return "TRUE" if value == "1" else "FALSE"
    if type_ != "n":
        return _symbols(value, font)
    return _shown(value, book.kinds[style] if style < len(book.kinds) else [], book.epoch)


# --- 파워포인트 ---


def _read_pptx(package: Package, main: str) -> list[str]:
    links = package.links(main)
    pages: list[str] = []
    slides = [links.get(_link_id(e), ("", ""))[1] for e in _all(package.xml(main), "sldId")]
    left = MAX_CHARS - 100  # 맨 앞에 적는 말의 몫
    for number, part in enumerate(slides, start=1):
        slide = package.xml(part)
        title = f"[슬라이드 {number}{' (숨긴 쪽)' if _attr(slide, 'show') in ('0', 'false') else ''}]"
        inside = package.links(part)
        lines = _lines(_slide_blocks(_child(slide, "cSld", "spTree"), package, inside))
        if notes := next((name for type_, name in inside.values() if type_ == "notesSlide"), None):
            said = _lines(_slide_blocks(_child(package.xml(notes), "cSld", "spTree"), package, {}, only="body"))
            if any(said):
                lines += ["메모:", *said]
        made = _paged(title, [line for line in lines if line] or ["(글이 없는 쪽)"])
        left -= sum(map(len, made))
        if pages and left < 0:
            pages[0] = f"(글이 많아 다 읽지 못했다. {len(slides)}쪽 가운데 {number - 1}쪽까지 읽었다)\n{pages[0]}"
            break
        pages += made
    return pages


# 쪽 번호, 날짜, 바닥글은 내용이 아니다.
_SLIDE_FURNITURE = ("sldNum", "dt", "ftr", "hdr")


def _slide_blocks(
    shapes: ET.Element | None, package: Package, links: dict[str, tuple[str, str]], only: str = ""
) -> list[Any]:
    blocks: list[Any] = []
    for shape in _children(shapes):
        name, before = _name(shape), len(blocks)
        hidden = len(shape) > 0 and _attr(_child(shape[0], "cNvPr"), "hidden") in ("1", "true")
        if name == "AlternateContent":
            blocks += _slide_blocks(_choice(shape), package, links, only)
        elif name in ("grpSp", "twoCellAnchor", "oneCellAnchor", "absoluteAnchor"):
            blocks += _slide_blocks(shape, package, links, only)
        elif name == "sp":
            holder = _child(shape, "nvSpPr", "nvPr", "ph")
            role = _attr(holder, "type", "body") if holder is not None else ""
            if role in _SLIDE_FURNITURE or (only and role != only):
                continue
            texts = _slide_texts(_all(_child(shape, "txBody"), "p"))
            if role in ("title", "ctrTitle") and any(texts) and not hidden:
                blocks.append(f"# {' '.join(' '.join(texts).split())}")
            else:
                blocks += texts
        elif name == "graphicFrame" and not only:
            for table in _all(shape, "tbl"):
                blocks.append(_slide_table(table))
            if next(_all(shape, "chart"), None) is not None:
                blocks.append(CHART)
            if next(_all(shape, "oleObj"), None) is not None:
                blocks.append(OBJECT)
            for ids in _all(shape, "relIds"):
                blocks += _diagram(package, links, ids)
        elif name == "pic" and not only:
            blocks.append(PICTURE if next(_all(shape, "videoFile"), None) is None else VIDEO)
        if hidden:
            blocks[before:] = _marked_hidden(blocks[before:])
    return blocks


def _marked_hidden(blocks: list[Any]) -> list[Any]:
    """화면에 보이지 않는 도형의 글을 보이는 글과 가린다."""
    marked: list[Any] = []
    for block in blocks:
        if isinstance(block, Table):
            marked += [HIDDEN, block]
        elif block in ("", PICTURE, VIDEO, CHART, OBJECT) or block.startswith(HIDDEN):
            marked.append(block)
        else:
            marked.append("\n".join(f"{HIDDEN} {line.strip()}" for line in block.split("\n") if line.strip()))
    return marked


# 파워포인트의 번호 모양에서 세는 법과 글. "alphaLcPeriod" 는 a. 이다.
_SLIDE_COUNTS = {
    "alphaLc": "lowerLetter", "alphaUc": "upperLetter", "romanLc": "lowerRoman", "romanUc": "upperRoman",
    "circleNum": "decimalEnclosedCircle",
}
_SLIDE_MARKS = {"ParenBoth": "(%1)", "ParenR": "%1)", "Period": "%1.", "Plain": "%1", "Minus": "%1 -"}
_CHECK_MARKS = "☑☐☒✓✔✗✘"


def _slide_texts(paragraphs: Iterable[ET.Element]) -> list[str]:
    """문단들의 글. 저절로 붙는 번호와 점은 글자로 적혀 있지 않아 여기서 적는다."""
    texts: list[str] = []
    counts: dict[int, tuple[str, int, int]] = {}
    for paragraph in paragraphs:
        said, look = _slide_text(paragraph), _child(paragraph, "pPr")
        if not said:
            texts.append(said)
            continue
        level, auto = int(_attr(look, "lvl", "0")), _child(look, "buAutoNum")
        counts = {one: count for one, count in counts.items() if one <= level}
        mark, before = "", counts.pop(level, None)
        if auto is not None:
            kind, start = _attr(auto, "type"), int(_attr(auto, "startAt", "1"))
            now = before[2] + 1 if before and before[:2] == (kind, start) else start
            counts[level] = kind, start, now
            count = next((name for prefix, name in _SLIDE_COUNTS.items() if kind.startswith(prefix)), "decimal")
            shape = next((text for end, text in _SLIDE_MARKS.items() if kind.endswith(end)), "%1.")
            mark = shape.replace("%1", NUMBER_FORMATS.get(count, str)(now)) + " "
        elif (dot := _child(look, "buChar")) is not None:
            shown = _symbols(_attr(dot, "char"), _attr(_child(look, "buFont"), "typeface"))
            mark = f"- {shown} " if shown and shown in _CHECK_MARKS else "- "
        inside = said.lstrip(" ")
        texts.append(said[: len(said) - len(inside)] + mark + inside)
    return texts


def _slide_text(paragraph: ET.Element) -> str:
    text = []
    for run in paragraph:
        name = _name(run)
        if name in ("r", "fld"):
            style = _child(run, "rPr")
            font = _attr(_child(style, "sym"), "typeface") or _attr(_child(style, "latin"), "typeface")
            raised = _attr(style, "baseline").rstrip("%")
            place = "" if not raised.strip("-0.") else "subscript" if raised[0] == "-" else "superscript"
            text.append(_script(_symbols(getattr(_child(run, "t"), "text", "") or "", font), place))
        elif name == "br":
            text.append("\n")
        elif name in ("AlternateContent", "m"):
            text += [_equation(e) for e in _all(_choice(run) if name != "m" else run, "oMath")]
    said = _joined(text).strip()
    level = _attr(_child(paragraph, "pPr"), "lvl", "0")
    return f"{'  ' * min(int(level), 8)}{said}" if said else ""


def _slide_table(table: ET.Element) -> Table:
    rows: list[list[list[Any] | None]] = []
    for row in (e for e in table if _name(e) == "tr"):
        line: list[list[Any] | None] = []
        for cell in (e for e in row if _name(e) == "tc"):
            merged = "1" in (_attr(cell, "hMerge"), _attr(cell, "vMerge")) or "true" in (
                _attr(cell, "hMerge"), _attr(cell, "vMerge")
            )
            line.append(None if merged else _slide_texts(_all(cell, "p")))
        rows.append(line)
    return Table(rows)


# --- 한글: hwpx 와 hwp 가 함께 쓰는 것 ---

OUTLINE, NUMBER, BULLET = "OUTLINE", "NUMBER", "BULLET"
# 개요는 제목으로도 본문의 항목으로도 쓴다. 이 단계까지만 제목으로 적는다.
HEADING_LEVELS = 3


@dataclass
class _Hangul:
    # 문단 모양 번호 -> (번호의 종류, 번호 id, 단계)
    heads: dict[int, tuple[str, int, int]] = field(default_factory=dict)
    lists: dict[int, dict[int, Level]] = field(default_factory=dict)
    # 위첨자나 아래첨자인 글자 모양의 번호 -> _SCRIPTS 의 이름
    scripts: dict[int, str] = field(default_factory=dict)
    # 이 구역의 개요가 쓰는 번호 id
    outline: int = 1
    numbers: Numbers = field(default_factory=Numbers)

    def paragraph(self, blocks: list[Any], shape: int) -> list[Any]:
        """문단의 글 앞에 저절로 붙는 번호를 적는다."""
        first = next((i for i, x in enumerate(blocks) if isinstance(x, str) and x.strip()), None)
        kind, number, level = self.heads.get(shape, ("", 0, 0))
        if first is None or not kind:
            return blocks
        said = blocks[first].strip()
        if kind == BULLET:
            said = f"{'  ' * level}- {said}"
        else:
            key = (kind, self.outline if kind == OUTLINE else number)
            said = f"{self.numbers.next(key, self.lists.get(key[1], {}), level)} {said}".strip()
            if kind == OUTLINE and level < HEADING_LEVELS:
                said = f"{'#' * (level + 1)} {said}"
        return [*blocks[:first], said, *blocks[first + 1 :]]


# --- 한글 (.hwpx) ---


def _read_hwpx(package: Package) -> list[str]:
    manifest = package.read("META-INF/manifest.xml") or b""
    if b"encryption-data" in manifest:
        raise Unreadable(LOCKED, HWPX_MIME)
    header = package.xml("contents/header.xml")
    hangul = _Hangul()
    for shape in _all(header, "paraPr"):
        if (head := next(_all(shape, "heading"), None)) is not None and _attr(head, "type") != "NONE":
            hangul.heads[int(_attr(shape, "id"))] = (
                _attr(head, "type"), int(_attr(head, "idRef", "0")), int(_attr(head, "level", "0"))
            )
    for one in _all(header, "numbering"):
        hangul.lists[int(_attr(one, "id"))] = {
            int(_attr(level, "level", "1")) - 1: Level(
                level.text or "", _attr(level, "numFormat"), int(_attr(level, "start", "1"))
            )
            for level in _all(one, "paraHead")
        }
    for shape in _all(header, "charPr"):
        if place := next((name for one in shape if (name := _name(one)) in _SCRIPTS), None):
            hangul.scripts[int(_attr(shape, "id"))] = place
    sections = sorted(
        (int(found[1]), name)
        for name in package.names
        if (found := re.fullmatch(r"contents/section(\d+)\.xml", name))
    )
    blocks: list[Any] = []
    for _, name in sections:
        blocks += _Hwpx(hangul).paragraphs(package.xml(name))
    return _document(_lines(blocks))


class _Hwpx:
    # 글 안에서 다른 문단들을 담는 것. 머리말, 꼬리말, 숨은 설명은 읽지 않는다.
    NOTES = ("footNote", "endNote")
    IGNORED = ("header", "footer", "hiddenComment", "secPr", "colPr", "fieldBegin", "fieldEnd", "linesegarray")

    def __init__(self, hangul: _Hangul) -> None:
        self.hangul = hangul
        # 변경 내용 추적에서 지운 글을 지나는 중인지
        self.deleted = False

    def paragraphs(self, parent: ET.Element | None) -> list[Any]:
        blocks: list[Any] = []
        for paragraph in parent if parent is not None else ():
            if _name(paragraph) == "p":
                blocks += self.paragraph(paragraph)
        return blocks

    def paragraph(self, paragraph: ET.Element) -> list[Any]:
        text: list[str] = []
        blocks: list[Any] = []
        after: list[Any] = []

        def add(said: str | None) -> None:
            if said and not self.deleted:
                text.append(said)

        def walk(parent: ET.Element, place: str = "") -> None:
            for element in parent:
                name = _name(element)
                if name == "run":
                    walk(element, self.hangul.scripts.get(int(_attr(element, "charPrIDRef", "0")), ""))
                elif name == "t":
                    add(_script(element.text or "", place))
                    for mark in element:
                        kind = _name(mark)
                        if kind in ("deleteBegin", "deleteEnd"):
                            self.deleted = kind == "deleteBegin"
                        add({"tab": "\t", "lineBreak": "\n", "nbSpace": " ", "fwSpace": " ", "hyphen": "-"}.get(kind))
                        add(_script(mark.tail or "", place))
                elif name == "secPr":
                    self.hangul.outline = int(_attr(element, "outlineShapeIDRef", "1"))
                elif name == "tbl":
                    blocks.append(_joined(text))
                    text.clear()
                    blocks.extend(self.caption(element))
                    blocks.append(self.table(element))
                elif name in self.NOTES:
                    if note := " ".join(" ".join(_lines(self.inner(element))).split()):
                        add(f"(주: {note})")
                elif name == "equation":
                    add(f"(수식: {getattr(_child(element, 'script'), 'text', '') or ''})")
                    after.extend(self.caption(element))
                elif name == "autoNum":
                    if _attr(element, "numType") in ("TABLE", "PICTURE", "EQUATION"):
                        add(_attr(element, "num"))
                elif name == "compose":
                    add(_attr(element, "composeText"))
                elif name == "dutmal":
                    add(getattr(_child(element, "mainText"), "text", ""))
                    if sub := getattr(_child(element, "subText"), "text", ""):
                        add(f"({sub})")
                elif name in _OBJECT_MARKS:
                    add(_OBJECT_MARKS[name])
                    after.extend(self.caption(element))
                elif name == "textart":
                    # 한글은 글맵시의 줄바꿈을 눈에 보이는 글자로 적는다.
                    add(_attr(element, "text").replace("␍␊", "\n"))
                    after.extend(self.caption(element))
                elif name == "switch":  # 새 한글이 볼 차트와 옛 한글이 볼 개체를 나란히 둔 것
                    walk(element[:1])
                elif name in ("checkBtn", "radioBtn"):
                    add(f"{_CHECKS.get(_attr(element, 'value'), UNDECIDED)} {_attr(element, 'caption')} ")
                elif name in ("btn", "edit"):
                    add(f"[{getattr(_child(element, 'text'), 'text', '') or _attr(element, 'caption') or '빈칸'}] ")
                elif name in ("comboBox", "listBox"):
                    chosen = _attr(element, "selectedValue")
                    shown = {_attr(item, "value"): _attr(item, "displayText") for item in _all(element, "listItem")}
                    add(f"[{shown.get(chosen) or chosen or '빈칸'}] ")
                elif name == "scrollBar":
                    add(UNREAD_FORM)
                elif name == "drawText":
                    after.extend(self.inner(element))
                elif name not in self.IGNORED:
                    walk(element)

        walk(paragraph)
        blocks.append(_joined(text))
        shape = int(_attr(paragraph, "paraPrIDRef", "0"))
        blocks = self.hangul.paragraph(blocks, shape)
        return [block for block in blocks if block or len(blocks) == 1] + after

    def inner(self, element: ET.Element) -> list[Any]:
        return [b for part in element if _name(part) == "subList" for b in self.paragraphs(part)]

    def caption(self, element: ET.Element) -> list[Any]:
        """표나 그림의 제목. "(단위: 백만원)" 도 여기에 적는다."""
        return self.inner(found) if (found := _child(element, "caption")) is not None else []

    def table(self, table: ET.Element) -> Table:
        def cells() -> Iterator[tuple[int, int, int, int, list[Any]]]:
            for row in (e for e in table if _name(e) == "tr"):
                for cell in (e for e in row if _name(e) == "tc"):
                    place, span = _child(cell, "cellAddr"), _child(cell, "cellSpan")
                    yield (
                        int(_attr(place, "rowAddr", "0")), int(_attr(place, "colAddr", "0")),
                        int(_attr(span, "rowSpan", "1")), int(_attr(span, "colSpan", "1")),
                        self.inner(cell),
                    )

        return _grid(cells())


# --- 한글 (.hwp 5.x) ---

_CHAR_SHAPE, _NUMBERING, _PARA_SHAPE = 21, 23, 25
_PARA_HEADER, _PARA_TEXT, _PARA_CHAR_SHAPE, _CTRL_HEADER, _LIST_HEADER, _TABLE = 66, 67, 68, 71, 72, 77
_EQUATION, _TEXT_ART, _FORM = 88, 90, 91
# 여덟 자리를 차지하는 제어 문자. 앞의 것은 문단에 딸린 개체를 가리킨다.
_OBJECTS = frozenset((1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23))
_WIDE = _OBJECTS | frozenset((4, 5, 6, 7, 8, 9, 19, 20))
_MARKS = {9: "\t", 10: "\n", 24: "-", 30: " ", 31: " "}


@dataclass
class Record:
    tag: int
    data: bytes
    children: list[Record] = field(default_factory=list)


def _records(data: bytes) -> list[Record]:
    """기록의 단계(level)를 나무로 만든다."""
    root = Record(0, b"")
    path = [root]
    at = 0
    while at + 4 <= len(data):
        head = struct.unpack_from("<I", data, at)[0]
        at += 4
        tag, level, size = head & 0x3FF, head >> 10 & 0x3FF, head >> 20
        if size == 0xFFF:
            size = struct.unpack_from("<I", data, at)[0]
            at += 4
        if at + size > len(data):
            raise Unreadable(CUT_SHORT)
        record = Record(tag, data[at : at + size])
        at += size
        del path[min(level, len(path) - 1) + 1 :]
        path[-1].children.append(record)
        path.append(record)
    return root.children


def _read_ole(data: bytes) -> tuple[str, list[str]]:
    import olefile

    ole = olefile.OleFileIO(io.BytesIO(data))
    if ole.exists("EncryptedPackage"):
        raise Unreadable(LOCKED, LOCKED_OFFICE_MIME)
    for stream, (mime, name, *suffixes) in OLD_FORMATS.items():
        if ole.exists(stream):
            raise Unreadable(SAVE_AS.format(f"옛 {name}", *suffixes), mime)
    if not ole.exists("FileHeader"):
        raise Unreadable
    header = ole.openstream("FileHeader").read(256)
    if not header.startswith(b"HWP Document File"):
        raise Unreadable
    flags = struct.unpack_from("<I", header, 36)[0]
    if flags & 2:
        raise Unreadable(LOCKED, HWP_MIME)
    if flags & 4:
        raise Unreadable(FOR_READING_ONLY, HWP_MIME)
    left = MAX_UNZIPPED_BYTES

    def stream(name: str) -> bytes:
        nonlocal left
        raw = ole.openstream(name).read()
        if len(raw) < ole.get_size(name):
            raise Unreadable(CUT_SHORT)
        if not flags & 1:
            return raw
        limit = min(left, MAX_PART_BYTES)
        opener = zlib.decompressobj(-15)
        out = opener.decompress(raw, limit + 1)
        if len(out) > limit:
            raise Unreadable(TOO_BIG)
        if not opener.eof:
            raise Unreadable(CUT_SHORT)
        left -= len(out)
        return out

    hangul = _hwp_shapes(_records(stream("DocInfo")))
    sections = sorted(
        (int(found[1]), "/".join(path))
        for path in ole.listdir()
        if (found := re.fullmatch(r"BodyText/Section(\d+)", "/".join(path)))
    )
    if not sections:
        raise ValueError("sections")
    blocks: list[Any] = []
    for _, name in sections:
        blocks += _hwp_paragraphs(hangul, _records(stream(name)))
    return HWP_MIME, _document(_lines(blocks))


def _hwp_shapes(records: list[Record]) -> _Hangul:
    hangul = _Hangul()

    def walk(records: list[Record]) -> Iterator[Record]:
        for record in records:
            yield record
            yield from walk(record.children)

    shapes = letters = 0
    for record in walk(records):
        if record.tag == _NUMBERING:
            hangul.lists[len(hangul.lists) + 1] = _hwp_levels(record.data)
        elif record.tag == _CHAR_SHAPE:
            place = struct.unpack_from("<I", record.data, 46)[0] >> 15 & 3 if len(record.data) >= 50 else 0
            if place:
                hangul.scripts[letters] = "superscript" if place & 1 else "subscript"
            letters += 1
        elif record.tag == _PARA_SHAPE:
            style = struct.unpack_from("<I", record.data)[0]
            kind = ("", OUTLINE, NUMBER, BULLET)[style >> 23 & 3]
            if kind:
                number = struct.unpack_from("<H", record.data, 30)[0]
                hangul.heads[shapes] = kind, number, style >> 25 & 7
            shapes += 1
    return hangul


def _hwp_levels(data: bytes) -> dict[int, Level]:
    levels: dict[int, Level] = {}
    at = 0
    for number in range(7):
        if at + 14 > len(data):
            break
        style, size = struct.unpack_from("<I", data, at)[0], struct.unpack_from("<H", data, at + 12)[0]
        at += 14
        text = data[at : at + size * 2].decode("utf-16-le", "replace")
        at += size * 2
        levels[number] = Level(text, HWP_NUMBER_FORMATS.get(style >> 5 & 15, ""))
    at += 2
    for number, level in levels.items():
        if at + 4 * number + 4 <= len(data):
            level.start = struct.unpack_from("<I", data, at + 4 * number)[0]
    return levels


def _hwp_paragraphs(hangul: _Hangul, records: list[Record]) -> list[Any]:
    return [b for r in records if r.tag == _PARA_HEADER for b in _hwp_paragraph(hangul, r)]


def _hwp_paragraph(hangul: _Hangul, paragraph: Record) -> list[Any]:
    text: list[str] = []
    blocks: list[Any] = []
    after: list[Any] = []
    objects = iter([r for r in paragraph.children if r.tag == _CTRL_HEADER])

    def put(control: Record) -> None:
        name = control.data[3::-1]
        if name == b"secd" and len(control.data) >= 20:
            hangul.outline = struct.unpack_from("<H", control.data, 18)[0]
        elif name == b"tbl ":
            blocks.append(_joined(text))
            text.clear()
            # 표의 기록보다 앞에 있는 문단은 표의 제목이다. "(단위: 백만원)" 도 여기에 적는다.
            table = next((n for n, r in enumerate(control.children) if r.tag == _TABLE), 0)
            blocks.extend(_hwp_paragraphs(hangul, control.children[:table]))
            blocks.append(_hwp_table(hangul, control))
        elif name == b"atno" and len(control.data) >= 10:
            # 그림, 표, 수식의 번호. 쪽과 각주의 번호는 적지 않는다.
            if struct.unpack_from("<I", control.data, 4)[0] & 15 in (3, 4, 5):
                text.append(str(struct.unpack_from("<H", control.data, 8)[0]))
        elif name in (b"fn  ", b"en  "):
            note = " ".join(_lines(_hwp_paragraphs(hangul, control.children)))
            if note.strip():
                text.append(f"(주: {' '.join(note.split())})")
        elif name == b"eqed":
            script = next((r.data for r in control.children if r.tag == _EQUATION), b"")
            size = struct.unpack_from("<H", script, 4)[0] if len(script) >= 6 else 0
            text.append(f"(수식: {script[6 : 6 + size * 2].decode('utf-16-le', 'replace')})")
        elif name == b"tdut":  # 덧말: 본말과 그 위에 작게 쓴 말
            main, at = _hwp_text(control.data, 4)
            text.append(main)
            if small := _hwp_text(control.data, at)[0]:
                text.append(f"({small})")
        elif name == b"tcps":  # 글자 겹침
            text.append(_hwp_text(control.data, 4)[0])
        elif name == b"form":
            text.append(_hwp_form(next((r.data for r in control.children if r.tag == _FORM), b"")))
        elif name == b"gso ":
            draw(control.children)

    def draw(records: list[Record]) -> None:
        """그리기 개체 안의 글과 그림. 묶은 개체는 그 안에 개체가 또 있다."""
        for record in records:
            if record.tag == _PARA_HEADER:
                after.extend(_hwp_paragraph(hangul, record))
            elif record.tag in _OBJECT_MARKS:
                text.append(_OBJECT_MARKS[record.tag])
            elif record.tag == _TEXT_ART:
                text.append(_hwp_text(record.data, 32)[0])
            else:
                draw(record.children)

    raw = next((r.data for r in paragraph.children if r.tag == _PARA_TEXT), b"")
    marks = next((r.data for r in paragraph.children if r.tag == _PARA_CHAR_SHAPE), b"")
    shapes = [*struct.iter_unpack("<II", marks[: len(marks) // 8 * 8]), (len(raw) // 2, -1)]
    scripts = [
        (first * 2, last * 2, hangul.scripts[shape])
        for (first, shape), (last, _) in zip(shapes, shapes[1:]) if shape in hangul.scripts
    ]

    def letters(start: int, end: int) -> str:
        """raw 의 한 토막. 첨자인 곳만 나눠 읽는다."""
        said = ""
        for first, last, place in scripts:
            first, last = max(first, start), min(last, end)
            if first < last:
                said += raw[start:first].decode("utf-16-le", "replace")
                said += _script(raw[first:last].decode("utf-16-le", "replace"), place)
                start = last
        return said + raw[start:end].decode("utf-16-le", "replace")

    at = start = 0
    while at + 2 <= len(raw):
        code = raw[at] | raw[at + 1] << 8
        if code >= 32:
            at += 2
            continue
        text.append(letters(start, at))
        text.append(_MARKS.get(code, ""))
        if code in _OBJECTS and (control := next(objects, None)) is not None:
            put(control)
        at += 16 if code in _WIDE else 2
        start = at
    text.append(letters(start, at))
    blocks.append(_joined(text))
    shape = struct.unpack_from("<H", paragraph.data, 8)[0]
    blocks = hangul.paragraph(blocks, shape)
    return [block for block in blocks if block or len(blocks) == 1] + after


def _hwp_form(data: bytes) -> str:
    """양식 개체. 앞에 종류가, 뒤에 "Caption:wstring:5:선택 상자 Value:int:1" 처럼 이름과 값이 적혀 있다."""
    kind, said = data[3::-1], _hwp_text(data, 12)[0]
    words: dict[str, str] = {}
    at = 0
    while found := re.compile(r"\s*(\w+):(\w+):(-?\d+):?").match(said, at):
        name, type_, word = found.groups()
        at = found.end()
        if type_ == "wstring":
            size = max(0, int(word))
            word, at = said[at : at + size], at + size
        words.setdefault(name, word)
    if kind in (b"+cbt", b"+rbt") and "Value" in words:
        return f"{_CHECKS.get(words['Value'], UNDECIDED)} {words.get('Caption', '')} "
    if kind in (b"+cob", b"+edt", b"+pbt") and ("Text" in words or "Caption" in words):
        return f"[{words.get('Text') or words.get('Caption') or '빈칸'}] "
    return UNREAD_FORM


def _hwp_text(data: bytes, at: int) -> tuple[str, int]:
    """길이를 앞에 적은 글과 그 다음 자리."""
    size = struct.unpack_from("<H", data, at)[0] if at + 2 <= len(data) else 0
    end = at + 2 + size * 2
    return data[at + 2 : end].decode("utf-16-le", "replace"), end


def _hwp_table(hangul: _Hangul, control: Record) -> Table:
    """칸마다 LIST_HEADER 가 오고, 그 칸의 문단이 같은 단계로 이어진다."""

    def cells() -> Iterator[tuple[int, int, int, int, list[Any]]]:
        place: tuple[int, ...] | None = None
        content: list[Any] = []
        inside = False
        for record in control.children:
            if record.tag == _TABLE:
                inside = True  # 앞의 LIST_HEADER 는 표의 제목이다.
            elif record.tag == _LIST_HEADER and inside:
                if place is not None:
                    yield (place[1], place[0], place[3], place[2], content)
                place, content = struct.unpack_from("<4H", record.data, 8), []
            elif record.tag == _PARA_HEADER and place is not None:
                content += _hwp_paragraph(hangul, record)
        if place is not None:
            yield (place[1], place[0], place[3], place[2], content)

    return _grid(cells())

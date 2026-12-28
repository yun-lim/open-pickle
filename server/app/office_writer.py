"""마크다운으로 쓴 글을 워드(.docx)와 파워포인트(.pptx)로 만든다.

모델은 글만 쓰고 글꼴, 크기, 자리는 여기서 정한다. 제목, 목록, 번호, 쪽 번호는 글자로 흉내 내지 않고 그 프로그램의 기능으로
넣어, 받은 사람이 열어서 이어 고칠 수 있게 한다.
"""
from __future__ import annotations

import io
import re
import unicodedata
from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from itertools import count
from typing import Any
from xml.etree import ElementTree as ET

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as LINKS
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from docx.text.paragraph import Paragraph
from pptx import Presentation
from pptx.dml.color import RGBColor as Color
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn as pqn
from pptx.util import Pt as Points

from .files import FileRejected

# 윈도와 맥의 오피스, 한글에 있는 글꼴. 없는 곳에서는 그 프로그램이 가진 한글 글꼴로 보인다.
FONT = "맑은 고딕"
CODE_FONT = "Consolas"
BOX_FONT = "Segoe UI Symbol"
INK, SOFT_INK, LINE, SHADE = "222222", "555555", "BFBFBF", "F3F3F3"
GREEN = "2E6B57"


@dataclass(frozen=True)
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    link: str = ""
    font: str = ""


@dataclass(frozen=True)
class Block:
    # heading, text, item, quote, code, rule, table
    kind: str
    runs: tuple[Run, ...] = ()
    # 제목의 단계(1부터)나 목록의 깊이(0부터)
    level: int = 0
    # 번호 목록이면 (몇 번째 목록인지, 이 줄의 번호)
    order: tuple[int, int] | None = None
    # "1." 이 아니라 "1)" 로 센다.
    paren: bool = False
    # 목록의 점이나 번호가 차지하는 폭. 글자 크기의 몇 배인지이고 같은 목록이면 같다.
    mark: float = 1.25
    # 저절로 붙는 점이나 번호 대신 적는 것: "☑", "☐", "0."
    box: str = ""
    rows: tuple[tuple[tuple[Run, ...], ...], ...] = ()
    # 오른쪽으로 맞추는 칸
    right: tuple[bool, ...] = ()
    # 여러 장으로 나눈 표는 칸의 폭이 모두 같다. 단위는 글자 크기다.
    widths: tuple[float, ...] = ()

    @property
    def text(self) -> str:
        return "".join(run.text for run in self.runs)


_OUTSIDE = {"p", "ul", "ol", "pre", "blockquote", "table", "hr", "h1", "h2", "h3", "h4", "h5", "h6"}
# "☑ " 는 읽은 파일에서 옮겨 적은 것이다.
_BOX = re.compile(r"(?:\[([ xX])\]|([☑☐])) ")


def read_blocks(html: str) -> list[Block]:
    """markdown-it 이 만든 HTML 을 차례로 놓을 덩어리로 바꾼다."""
    found: list[Block] = []
    lists = 0

    def walk(parts: Iterable[ET.Element | tuple[Run, ...]], depth: int, kind: str) -> None:
        nonlocal lists
        for element in parts:
            if isinstance(element, tuple):
                found.append(Block(kind, element, depth))
                continue
            tag = element.tag
            if tag in ("ul", "ol"):
                lists += 1
                mine, last = lists, 0
                numbers = [int(entry.get("value", "0")) for entry in element]
                width = 0.65 + 0.6 * len(str(max(numbers, default=0)))
                look = Block("item", level=depth, mark=width, paren=element.get("class") == "paren")
                for entry, number in zip(element, numbers, strict=True):
                    item(entry, replace(look, order=(mine, number)) if tag == "ol" else look, last, kind)
                    last = number
            elif tag == "table":
                rows = [tuple(_said(cell) for cell in row) for row in element.iter("tr")]
                heads = next(element.iter("tr"))
                right = tuple("right" in cell.get("style", "") for cell in heads)
                found.append(Block("table", rows=tuple(rows), right=right))
            elif tag == "blockquote":
                walk(_parts(element), depth, "quote")
            elif tag == "pre":
                found.append(Block("code", (Run("".join(element.itertext()).rstrip("\n"), code=True),), depth))
            elif tag == "hr":
                found.append(Block("rule"))
            elif tag[0] == "h":
                found.append(Block("heading", _said(element), int(tag[1])))
            else:
                found.append(Block(kind, _said(element), depth))

    def item(entry: ET.Element, look: Block, last: int, kind: str) -> None:
        rest = list(_parts(entry))
        first = rest.pop(0) if rest and (isinstance(rest[0], tuple) or rest[0].tag == "p") else ()
        runs, box = first if isinstance(first, tuple) else _said(first), ""
        if runs and (checked := _BOX.match(runs[0].text)):
            box = "☐" if " " in (checked[1] or "") or checked[2] == "☐" else "☑"
            runs = (replace(runs[0], text=runs[0].text[checked.end() :]), *runs[1:])
            if look.order:
                runs, box = (Run(f"{box} ", font=BOX_FONT), *runs), ""
        # 파워포인트는 0 부터 세지 못하고, 같은 번호를 거듭 적으면 이어서 세고, 글이 없는 줄에는 번호를 보이지 않는다.
        if look.order and (look.order[1] in (0, last) or not runs):
            box = f"{look.order[1]}{')' if look.paren else '.'}"
        found.append(replace(look, runs=runs, box=box))
        walk(rest, look.level + 1, "quote" if kind == "quote" else "text")

    walk(_parts(ET.fromstring(f"<body>{html}</body>")), 0, "text")
    if not any(block.text or block.rows for block in found):
        raise FileRejected("content 에 파일에 넣을 글이 없습니다")
    return found


def _parts(element: ET.Element) -> Iterator[ET.Element | tuple[Run, ...]]:
    """안에 든 덩어리와, 그 사이의 글을 차례로. 빈 줄 없이 쓴 목록에서는 글이 <p> 없이 덩어리의 앞뒤에 온다."""
    text, line = element.text, []
    for child in element:
        if child.tag not in _OUTSIDE:
            line.append(child)
            continue
        if runs := _joined(_spoken(text, line, Run(""))):
            yield runs
        yield child
        text, line = child.tail, []
    if runs := _joined(_spoken(text, line, Run(""))):
        yield runs


def _said(element: ET.Element) -> tuple[Run, ...]:
    return _joined(_spoken(element.text, element, Run("")))


def _spoken(text: str | None, children: Iterable[ET.Element], look: Run) -> Iterator[Run]:
    # 줄바꿈은 모두 <br /> 로 오므로 그 뒤의 "\n" 은 글이 아니다.
    yield replace(look, text=(text or "").replace("\n", ""))
    for child in children:
        if child.tag == "br":
            yield replace(look, text="\n")
        else:
            inside = replace(
                look, bold=look.bold or child.tag == "strong", italic=look.italic or child.tag == "em",
                code=look.code or child.tag == "code", link=child.get("href") or look.link,
            )
            yield from _spoken(child.text, child, inside)
        yield replace(look, text=(child.tail or "").replace("\n", ""))


def _plain(runs: Iterable[Run]) -> str:
    return "".join(run.text for run in runs)


def _joined(runs: Iterable[Run]) -> tuple[Run, ...]:
    """모양이 같은 이웃을 잇고 앞뒤 빈칸을 뺀다."""
    kept: list[Run] = []
    for run in runs:
        if kept and replace(kept[-1], text=run.text) == run:
            kept[-1] = replace(run, text=kept[-1].text + run.text)
        elif run.text:
            kept.append(run)
    return _trimmed(kept)


def _trimmed(runs: Sequence[Run], space: str | None = None) -> tuple[Run, ...]:
    kept = list(runs)
    if kept:
        kept[0] = replace(kept[0], text=kept[0].text.lstrip(space))
        kept[-1] = replace(kept[-1], text=kept[-1].text.rstrip(space))
    return tuple(run for run in kept if run.text)


# --- 글의 폭 ---

# 글자 크기의 몇 배인지. 웹 주소처럼 이보다 긴 낱말은 가운데서 끊긴다.
WORD_MAX_WIDTH = 12.0
# 이보다 짧은 칸은 "1월 14일(목)" 처럼 되도록 한 줄에 둔다.
WHOLE_CELL_WIDTH = 12.0
CELL_MAX_WIDTH = 30.0


def text_width(text: str) -> int:
    """반각 글자 몇 개의 폭인지. 한글은 2 다."""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _ems(text: str) -> float:
    """글의 폭이 글자 크기의 몇 배인지. 맑은 고딕, 나눔고딕, 본고딕 가운데 넓은 쪽보다 조금 넉넉하다."""
    width = 0.0
    for c in text:
        if "가" <= c <= "힣":
            width += 0.95
        elif unicodedata.east_asian_width(c) in "WF":
            width += 1.02
        elif c in " .,:;()":
            width += 0.32 if c == " " else 0.4
        else:
            width += 0.62 if c.isdigit() else 0.78 if c.isupper() or c in "@%&~mw" else 0.58
    return width


def _columns(block: Block, room: float, pad: float) -> tuple[list[float], bool]:
    """칸의 폭과, 낱말이 가운데서 끊기지 않고 들어가는지. 단위는 글자 크기다."""
    columns = [
        [line for cell in column for line in "".join(run.text for run in cell).split("\n")]
        for column in zip(*block.rows, strict=True)
    ]
    for whole in (WHOLE_CELL_WIDTH, 0.0):
        least = [
            min(max(_ems(part) for line in lines for part in ([line] if _ems(line) <= whole else line.split() or [""])), WORD_MAX_WIDTH) + pad
            for lines in columns
        ]
        if (spare := room - sum(least)) >= 0:
            break
    else:
        return [width * room / sum(least) for width in least], False
    wanted = [
        max(min(max(map(_ems, lines)), CELL_MAX_WIDTH) + pad, low) for lines, low in zip(columns, least, strict=True)
    ]
    more = sum(wanted) - sum(least)
    share = min(1.0, spare / more) if more else 0.0
    widths = [low + (high - low) * share for low, high in zip(least, wanted, strict=True)]
    return [width * room / sum(widths) for width in widths], True


# --- 워드 ---


PAGE_WIDTH, PAGE_HEIGHT, MARGIN = 21.0, 29.7, 2.3
CM = 28.35  # 포인트
INDENT = 18
# 제목의 단계 -> 글자 크기, 앞뒤 간격
HEADINGS = {1: (18, 20, 8), 2: (14, 16, 5), 3: (12, 12, 4), 4: (11, 10, 3), 5: (11, 10, 3), 6: (11, 10, 3)}
CELL_PAD = 5.4
# 표가 들어갈 때까지 앞의 것부터 써 본다: (쪽을 눕히는지, 표의 글자 크기)
TABLE_LOOKS = ((False, 10.0), (False, 9.0), (True, 9.0), (True, 8.0))
BULLETS = "•◦▪"


def word_file(html: str, title: str) -> bytes:
    blocks = read_blocks(html)
    document = Document()
    tables = [block for block in blocks if block.kind == "table"]

    def room(sideways: bool) -> float:
        return ((PAGE_HEIGHT if sideways else PAGE_WIDTH) - 2 * MARGIN) * CM

    def fits(sideways: bool, size: float) -> bool:
        return all(_columns(table, room(sideways) / size, 2 * CELL_PAD / size)[1] for table in tables)

    sideways, size = next((look for look in TABLE_LOOKS if fits(*look)), TABLE_LOOKS[-1])
    _set_up_word(document, title, sideways)
    numbers = _word_lists(document)
    last = document._body._body.sectPr
    styles = {style.name: style.style_id for style in document.styles}

    def add(style: str) -> Paragraph:
        """python-docx 의 add_paragraph 는 문단마다 모든 서식을 훑어, 긴 글이면 1분 가까이 걸린다."""
        element = _w("p")
        last.addprevious(element)
        element.get_or_add_pPr().style = styles[style]
        return Paragraph(element, document._body)

    for block in blocks:
        if block.kind == "table":
            last.addprevious(_word_table(document, block, room(sideways), size))
            # 표가 잇달아 오면 워드가 하나로 붙인다.
            gap = add("Normal").paragraph_format
            gap.space_after, gap.line_spacing = Pt(0), Pt(8)
            continue
        paragraph = add(_word_style(block))
        shape = paragraph.paragraph_format
        if block.kind == "item":
            shape.left_indent, shape.first_line_indent = Pt(INDENT * (block.level + 1)), Pt(-INDENT)
            if block.box:
                sign = paragraph.add_run(block.box)
                if not block.order:
                    _use_font(sign, BOX_FONT)
                paragraph.add_run("\t")
            else:
                number = paragraph._p.get_or_add_pPr().get_or_add_numPr()
                number.get_or_add_ilvl().val = min(block.level, 8)
                number.get_or_add_numId().val = numbers(block)
        elif block.level and block.kind != "heading":
            shape.left_indent = Pt(INDENT * block.level + (12 if block.kind == "quote" else 0))
        _write_word(paragraph, block.runs)
    if document.paragraphs:
        document.paragraphs[0].paragraph_format.space_before = Pt(0)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def _word_style(block: Block) -> str:
    if block.kind == "heading":
        return f"Heading {block.level}"
    return {"item": "List Paragraph", "quote": "Quote", "code": "Code", "rule": "Rule"}.get(block.kind, "Normal")


def _w(tag: str, **attributes: Any) -> Any:
    element = OxmlElement(f"w:{tag}")
    for name, value in attributes.items():
        element.set(qn(f"w:{name}"), str(value))
    return element


def _dress(style: Any, tag: str, *inside: Any, **attributes: Any) -> None:
    """문단 모양에 테두리나 바탕색을 더한다. 워드는 정해진 차례가 아니면 파일이 망가졌다고 한다."""
    element = _w(tag, **attributes)
    element.extend(inside)
    later = ("w:shd", "w:tabs", "w:spacing", "w:ind", "w:contextualSpacing", "w:jc", "w:outlineLvl")
    style.element.get_or_add_pPr().insert_element_before(element, *later[tag == "shd" :])


def _use_font(run: Any, name: str, korean: str = "") -> None:
    fonts = run._r.get_or_add_rPr().get_or_add_rFonts()
    for script in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(qn(f"w:{script}"), korean if korean and script == "eastAsia" else name)


def _set_up_word(document: Any, title: str, sideways: bool) -> None:
    about = document.core_properties
    about.title, about.author, about.comments, about.language = title, "", "", "ko-KR"
    about.created = about.modified = datetime.now(timezone.utc).replace(tzinfo=None)
    for setting in document.settings.element.iter(qn("w:compatSetting")):
        if setting.get(qn("w:name")) == "compatibilityMode":
            setting.set(qn("w:val"), "15")  # 이보다 낮으면 워드가 "호환성 모드" 로 연다.

    section = document.sections[0]
    sides = (Cm(PAGE_HEIGHT), Cm(PAGE_WIDTH)) if sideways else (Cm(PAGE_WIDTH), Cm(PAGE_HEIGHT))
    section.page_width, section.page_height = sides
    section.orientation = WD_ORIENT.LANDSCAPE if sideways else WD_ORIENT.PORTRAIT
    section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Cm(MARGIN)

    styles = document.styles
    # 바탕 서식은 영어 글꼴만 정해 두어, 한글이 컴퓨터마다 다른 글꼴로 보인다.
    for fonts in styles.element.iter(qn("w:rFonts")):
        fonts.attrib.clear()
        for script in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(qn(f"w:{script}"), FONT)
    for language in styles.element.iter(qn("w:lang")):
        language.set(qn("w:eastAsia"), "ko-KR")
    code, rule = styles.add_style("Code", 1), styles.add_style("Rule", 1)
    code.base_style = rule.base_style = styles["Normal"]
    for name, size, before, after in (
        ("Normal", 11, 0, 7), ("List Paragraph", 11, 0, 3), ("Quote", 11, 0, 7), ("Code", 9.5, 0, 7), ("Rule", 4, 4, 10),
        *((f"Heading {level}", *look) for level, look in HEADINGS.items()),
    ):
        style = styles[name]
        style.font.size, style.font.italic = Pt(size), False
        style.font.color.rgb = RGBColor.from_string(SOFT_INK if name == "Quote" else INK)
        shape = style.paragraph_format
        shape.space_before, shape.space_after, shape.line_spacing = Pt(before), Pt(after), 1.15
        if name.startswith("Heading"):
            style.font.bold = shape.keep_with_next = True
    # 이 둘이 없으면 워드가 한글과 숫자 사이를 벌린다. "2027 년"
    spacing = styles["Normal"].element.get_or_add_pPr()
    for tag in ("autoSpaceDE", "autoSpaceDN"):
        spacing.insert_element_before(_w(tag, val=0), "w:spacing", "w:ind", "w:jc")
    # 이 모양은 이웃한 문단의 간격을 없앤다.
    for squeeze in list(styles["List Paragraph"].element.iter(qn("w:contextualSpacing"))):
        squeeze.getparent().remove(squeeze)
    _dress(styles["Quote"], "pBdr", _w("left", val="single", sz=18, space=8, color=LINE))
    styles["Quote"].paragraph_format.left_indent = Pt(12)
    _dress(styles["Code"], "shd", val="clear", color="auto", fill=SHADE)
    _dress(styles["Rule"], "pBdr", _w("bottom", val="single", sz=6, space=1, color=LINE))

    foot = section.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for part in ("PAGE", " / ", "NUMPAGES"):
        for piece in _field(part) if part.isalpha() else (None,):
            run = foot.add_run("" if piece is not None else part)
            run.font.size, run.font.color.rgb = Pt(9), RGBColor.from_string(SOFT_INK)
            if piece is not None:
                run._r.append(piece)


def _field(name: str) -> Iterator[Any]:
    """열 때마다 워드가 채우는 값. 쪽 번호와 모든 쪽의 수에 쓴다."""
    yield _w("fldChar", fldCharType="begin")
    order = _w("instrText")
    order.text = f" {name} "
    yield order
    yield _w("fldChar", fldCharType="separate")
    shown = _w("t")
    shown.text = "1"
    yield shown
    yield _w("fldChar", fldCharType="end")


def _word_lists(document: Any) -> Any:
    """목록마다 번호를 새로 세는 번호 매기기. 받은 사람이 줄을 더하면 번호도 따라 바뀐다."""
    root = document.part.numbering_part.element
    taken = [int(e.get(qn("w:abstractNumId"))) for e in root.iter(qn("w:abstractNum"))]
    bullet = max(taken, default=0) + 1
    first = next(iter(root.iter(qn("w:num"))), None)
    for shape, style, end in ((bullet, "bullet", ""), (bullet + 1, "decimal", "."), (bullet + 2, "decimal", ")")):
        whole = _w("abstractNum", abstractNumId=shape)
        whole.append(_w("multiLevelType", val="hybridMultilevel"))
        for depth in range(9):
            level = _w("lvl", ilvl=depth)
            mark = BULLETS[depth % 3] if style == "bullet" else f"%{depth + 1}{end}"
            level.extend([_w("start", val=1), _w("numFmt", val=style), _w("lvlText", val=mark), _w("lvlJc", val="left")])
            look, place = _w("pPr"), _w("ind", left=INDENT * 20 * (depth + 1), hanging=INDENT * 20)
            look.append(place)
            level.append(look)
            whole.append(level)
        first.addprevious(whole) if first is not None else root.append(whole)
    # python-docx 의 add_num 은 부를 때마다 모든 번호를 다시 훑어, 번호가 이어지지 않는 줄이 많으면 길이의 제곱으로 느려진다.
    ids = count(max((int(e.get(qn("w:numId"))) for e in root.iter(qn("w:num"))), default=0) + 1)
    after = root.find(qn("w:numIdMacAtCleanup"))
    # 목록마다 (번호 매기기의 id, 마지막 번호)
    made: dict[int, tuple[int, int]] = {}

    def number(block: Block) -> int:
        which, now = block.order or (0, 0)
        shape, last = made.get(which, (0, 0))
        if not shape or (block.order and now != last + 1):
            shape = next(ids)
            entry = _w("num", numId=shape)
            entry.append(_w("abstractNumId", val=bullet + 1 + block.paren if block.order else bullet))
            if block.order:
                level = _w("lvlOverride", ilvl=min(block.level, 8))
                level.append(_w("startOverride", val=now))
                entry.append(level)
            root.append(entry) if after is None else after.addprevious(entry)
        made[which] = shape, now
        return shape

    return number


def _write_word(paragraph: Any, runs: Sequence[Run], size: float = 0, bold: bool = False) -> None:
    for run in runs:
        written = paragraph.add_run(run.text)
        written.bold, written.italic = run.bold or bold or None, run.italic or None
        if size:
            written.font.size = Pt(size)
        if run.code:
            _use_font(written, CODE_FONT, korean=FONT)
        if run.font:
            _use_font(written, run.font)
        if run.link:
            written.font.underline = True
            link = _w("hyperlink")
            link.set(qn("r:id"), paragraph.part.relate_to(run.link, LINKS.HYPERLINK, is_external=True))
            written._r.addprevious(link)
            link.append(written._r)


def _word_table(document: Any, block: Block, room: float, size: float) -> Any:
    widths = [round(width * size * 20) for width in _columns(block, room / size, 2 * CELL_PAD / size)[0]]
    table, look, grid = _w("tbl"), _w("tblPr"), _w("tblGrid")
    lines, pads = _w("tblBorders"), _w("tblCellMar")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        lines.append(_w(side, val="single", sz=4, space=0, color=LINE))
    for side, pad in (("top", 3), ("left", CELL_PAD), ("bottom", 3), ("right", CELL_PAD)):
        pads.append(_w(side, w=round(pad * 20), type="dxa"))
    # 폭을 모두 적어 두어야 워드, 한글, 구글 문서에서 칸이 같은 자리에 놓인다.
    look.extend([_w("tblW", w=sum(widths), type="dxa"), lines, _w("tblLayout", type="fixed"), pads])
    grid.extend(_w("gridCol", w=width) for width in widths)
    table.extend([look, grid])
    for number, cells in enumerate(block.rows):
        row, rules = _w("tr"), _w("trPr")
        rules.append(_w("cantSplit"))
        if number == 0:
            rules.append(_w("tblHeader"))  # 다음 쪽으로 이어지면 다시 보인다.
        row.append(rules)
        for width, right, runs in zip(widths, block.right, cells, strict=True):
            cell, shape = _w("tc"), _w("tcPr")
            shape.append(_w("tcW", w=width, type="dxa"))
            if number == 0:
                shape.append(_w("shd", val="clear", color="auto", fill=SHADE))
            cell.extend([shape, _w("p")])
            paragraph = Paragraph(cell[-1], document._body)
            paragraph.paragraph_format.space_after = Pt(0)
            if right:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            _write_word(paragraph, runs, size, bold=number == 0)
            row.append(cell)
        table.append(row)
    return table


# --- 파워포인트 ---

SLIDE_WIDTH, SLIDE_HEIGHT = 960.0, 540.0
SIDE, TITLE_TOP, TITLE_HEIGHT = 48.0, 26.0, 56.0
BODY_TOP, BODY_HEIGHT = 102.0, 386.0
BODY_WIDTH = SLIDE_WIDTH - 2 * SIDE
COVER_TOP, COVER_HEIGHT, SUBTITLE_TOP, SUBTITLE_HEIGHT = 110.0, 170.0, 296.0, 130.0
# 글이 한 장에 들어갈 때까지 줄여 보고, 그래도 넘치면 읽기 좋은 크기로 여러 장에 나눈다.
BODY_SIZES = (24, 20, 18, 16)
SPLIT_SIZES = (18, 16, 14)
GAP = 6.0
TABLE_GAP = 10.0
SLIDE_CELL_PAD = 6.0
# 줄의 높이는 글꼴마다 달라, 글꼴에 맡기지 않고 이 값으로 정해 준다.
LINE_HEIGHT = 1.3
# 장의 끝에 적는 발표자 메모. 앞의 글과 빈 줄로 나누지 않아도 줄의 처음이면 알아본다.
_NOTE = re.compile(r"(?:^|\n)메모:")
SLIDES_MAX = 200
TOO_MANY = f"슬라이드가 {SLIDES_MAX}장을 넘습니다. 내용을 줄이거나 워드로 만들어 주세요"
# 가장 작은 글자로도 한 장에 이보다 많이 들어가지 않는다.
SLIDE_MAX_CHARS = 5_000


@dataclass
class _Slide:
    title: str
    blocks: list[Block] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # 표지나 장을 나누는 큰 제목
    cover: bool = False


def slide_file(html: str, title: str) -> bytes:
    deck = Presentation()
    about = deck.core_properties
    about.title, about.author, about.language = title, "", "ko-KR"
    about.created = about.modified = datetime.now(timezone.utc).replace(tzinfo=None)
    _set_up_slides(deck)
    plan, count = [], 0
    for slide in _outline(read_blocks(html), title):
        size, pages = (0.0, [slide.blocks]) if slide.cover else _pages(slide.blocks)
        plan.append((slide, size, pages))
        if (count := count + len(pages)) > SLIDES_MAX:
            raise FileRejected(TOO_MANY)
    for slide, size, pages in plan:
        if slide.cover:
            made = [_cover(deck, slide)]
        else:
            made = []
            for number, blocks in enumerate(pages, start=1):
                part = f" ({number}/{len(pages)})" if len(pages) > 1 else ""
                made.append(_content(deck, slide.title + part, blocks, size))
        if slide.notes:
            made[0].notes_slide.notes_text_frame.text = "\n".join(slide.notes)
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def count_slides(data: bytes) -> int:
    return len(Presentation(io.BytesIO(data)).slides)


def _outline(blocks: list[Block], title: str) -> list[_Slide]:
    slides: list[_Slide] = []
    noting = False
    for block in blocks:
        if block.kind == "heading" and block.level <= 2:
            slides.append(_Slide(block.text, cover=block.level == 1))
            noting = False
            continue
        if block.kind == "rule":
            continue
        if not slides:
            slides.append(_Slide(title))
        slide, found = slides[-1], _NOTE.search(block.text)
        if noting:
            slide.notes += [block.text] if block.text else [" | ".join(_plain(cell) for cell in row) for row in block.rows]
        elif found and (block.kind == "text" or (block.kind == "item" and found.start())):
            if found.start():
                slide.blocks.append(replace(block, runs=_trimmed(_slice(block.runs, 0, found.start()))))
            line, _, more = block.text[found.end() :].partition("\n")
            slide.notes += [said] if (said := f"{line}\n{more}".strip()) else []
            # "메모:" 만 적은 줄이면 읽은 파일을 옮겨 적은 것이고, 그 장의 끝까지 메모다.
            noting = not line.strip()
        else:
            slide.blocks.append(block)
    for slide in slides:
        # "# 제목" 아래에 짧은 글만 있으면 표지이고, 목록이나 표가 있으면 그냥 한 장이다. "## 감사합니다" 처럼 제목만 있는
        # 장도 표지처럼 크게 보인다.
        slide.cover = (slide.cover or not slide.blocks) and len(slide.blocks) <= 3 and all(
            block.kind == "text" and _lines(block.text, BODY_WIDTH / 20) <= 2 for block in slide.blocks
        )
    return slides


def _lines(text: str, room: float) -> int:
    """낱말을 나누지 않고 적으면 몇 줄인지. 한 줄보다 긴 낱말은 나뉜다. room 은 글자 크기의 몇 배인지이다."""
    count, space = 0, _ems(" ")
    for line in text.split("\n"):
        count, used = count + 1, 0.0
        for word in line.split(" "):
            width = _ems(word)
            if used and used + space + width > room:
                count, used = count + 1, 0.0
            used += width + (space if used else 0)
            if used > room:
                more = int((used - 0.01) // room)
                count, used = count + more, used - more * room
    return count


def _size(block: Block, size: float) -> float:
    if block.kind == "code":
        return size - 4
    return size - 2 if block.level and block.kind != "heading" else size


def _left(block: Block, size: float) -> float:
    """글이 시작하는 자리."""
    if block.kind == "heading":
        return 0
    inside = block.mark * _size(block, size) if block.kind == "item" else 12 if block.kind == "quote" else 0
    return block.level * 1.25 * size + inside


def _table_size(size: float) -> float:
    return min(size - 4, 16)


def _slide_columns(block: Block, size: float) -> tuple[list[float], bool]:
    own = _table_size(size)
    if block.widths:
        return list(block.widths), True
    return _columns(block, BODY_WIDTH / own, 2 * SLIDE_CELL_PAD / own)


def _row_heights(block: Block, size: float) -> list[float]:
    widths, _ = _slide_columns(block, size)
    size = _table_size(size)
    pad = 2 * SLIDE_CELL_PAD / size
    return [
        max(
            _lines("".join(run.text for run in cell), width - pad)
            for cell, width in zip(row, widths, strict=True)
        ) * size * LINE_HEIGHT + 8
        for row in block.rows
    ]


def _height(block: Block, size: float) -> float:
    if block.kind == "table":
        return sum(_row_heights(block, size)) + 2 * TABLE_GAP
    own = _size(block, size)
    return _lines(block.text, (BODY_WIDTH - _left(block, size)) / own) * own * LINE_HEIGHT + GAP


def _pages(blocks: list[Block]) -> tuple[float, list[list[Block]]]:
    tables = [block for block in blocks if block.kind == "table"]

    def whole_words(size: float) -> bool:
        return all(_slide_columns(table, size)[1] for table in tables)

    for size in BODY_SIZES:
        if whole_words(size) and sum(_height(block, size) for block in blocks) <= BODY_HEIGHT:
            return size, [blocks]
    size = next((size for size in SPLIT_SIZES if whole_words(size)), 0)
    if not size:
        raise FileRejected("표의 칸이 너무 많아 슬라이드에 들어가지 않습니다. 칸을 줄이거나 표를 나눠 주세요")
    pages: list[list[Block]] = []
    page: list[Block] = []
    left, waiting = BODY_HEIGHT, deque(blocks)
    while waiting:
        block = waiting.popleft()
        if len(block.text) <= SLIDE_MAX_CHARS and (height := _height(block, size)) <= left:
            page.append(block)
            left -= height
            continue
        if len(pages) == SLIDES_MAX:
            raise FileRejected(TOO_MANY)
        now, *later = _cut(block, size, left, first=not page)
        if now:
            page.append(now)
        waiting.extendleft(reversed(later))
        # 작은 제목만 앞 장에 남기지 않는다.
        while len(page) > 1 and page[-1].kind == "heading":
            waiting.appendleft(page.pop())
        pages.append(page)
        page, left = [], BODY_HEIGHT
    return size, [*pages, page] if page else pages


def _cut(block: Block, size: float, room: float, first: bool) -> list[Block | None]:
    """이 장에 넣을 만큼과 다음 장으로 넘길 나머지."""
    if block.kind == "table":
        return _cut_table(block, size, room, first)
    if not first:
        return [None, block]
    code = block.kind == "code"
    much = replace(block, runs=_slice(block.runs, 0, SLIDE_MAX_CHARS))

    def fits(end: int) -> bool:
        return _height(replace(much, runs=_slice(much.runs, 0, end)), size) <= room

    # 코드는 줄 사이에서, 한 줄이 한 장보다 길면 낱말 사이에서, 낱말도 길면 그 가운데서 나눈다.
    for between in (r"(?<!^)\n", r"(?<!^)\s") if code else (r"(?<!^)\s",):
        ends = [found.start() for found in re.finditer(between, much.text)]
        if ends and fits(ends[0]):
            break
    else:
        ends = list(range(1, len(much.text)))
    low, high = 0, len(ends)
    while low < high:
        middle = (low + high) // 2
        low, high = (middle + 1, high) if fits(ends[middle]) else (low, middle)
    end = ends[max(low - 1, 0)]
    if not code:
        # 되도록 문장이 끝난 곳에서 나눈다.
        sentence = max((found.end() for found in re.finditer(r"[.!?…]\s", much.text[: end + 1])), default=0)
        end = sentence if sentence > end / 2 else end
    # 이어지는 글에는 목록의 점이나 번호를 다시 붙이지 않는다.
    kind, level = ("text", block.level + 1) if block.kind == "item" else (block.kind, block.level)
    now, later = (
        _trimmed(part, "\n" if code else None)
        for part in (_slice(block.runs, 0, end), _slice(block.runs, end, len(block.text)))
    )
    return [replace(block, runs=now), replace(block, kind=kind, level=level, order=None, box="", runs=later)]


def _cut_table(block: Block, size: float, room: float, first: bool) -> list[Block | None]:
    """줄을 장마다 가득 나누고 머리줄을 되풀이한다."""
    title, *cells = block.rows
    head, *heights = _row_heights(block, size)
    head += 2 * TABLE_GAP
    if not first and head + sum(heights[:1]) > room:
        return [None, block]
    widths = tuple(_slide_columns(block, size)[0])
    parts: list[Block | None] = []
    start, used = 0, head
    for number, height in enumerate(heights):
        if number > start and used + height > room:
            parts.append(replace(block, rows=(title, *cells[start:number]), widths=widths))
            room, start, used = BODY_HEIGHT, number, head
        used += height
        if used > room:
            raise FileRejected("표의 한 줄이 슬라이드 한 장보다 깁니다. 칸의 글을 줄이거나 목록으로 적어 주세요")
    return [*parts, replace(block, rows=(title, *cells[start:]), widths=widths)]


def _slice(runs: Sequence[Run], start: int, end: int) -> tuple[Run, ...]:
    kept, at = [], 0
    for run in runs:
        if at >= end:
            break
        if at + len(run.text) > start:
            kept.append(replace(run, text=run.text[max(start - at, 0) : end - at]))
        at += len(run.text)
    return tuple(kept)


_NAMES = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
# "스타일 없음, 눈금 없음". 줄과 바탕은 칸마다 적어, 표 스타일을 모르는 프로그램에서도 같게 보인다.
PLAIN_TABLE = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"


def _set_up_slides(deck: Any) -> None:
    """바탕을 16:9, 한글 글꼴, 왼쪽 맞춤으로 바꾼다. 받은 사람이 새 슬라이드를 넣어도 같은 모양이 된다."""
    stretch = Points(SLIDE_WIDTH) / deck.slide_width
    deck.slide_width, deck.slide_height = Points(SLIDE_WIDTH), Points(SLIDE_HEIGHT)
    master, layouts = deck.slide_master, deck.slide_layouts
    for holder in (master, *layouts):
        for tag, name in (("a:off", "x"), ("a:ext", "cx")):
            for place in holder._element.iter(pqn(tag)):
                if name in place.attrib:
                    place.set(name, str(round(int(place.get(name)) * stretch)))

    theme = master.part.part_related_by(LINKS.THEME)
    fonts = f'<a:latin typeface="{FONT}"/><a:ea typeface="{FONT}"/>'
    theme._blob = (
        theme.blob.decode()
        .replace('<a:latin typeface="Calibri"/><a:ea typeface=""/>', fonts)
        .replace("4F81BD", GREEN)
        .encode()
    )
    for shape in master.placeholders:
        if shape.placeholder_format.type == PP_PLACEHOLDER.TITLE:
            _place(shape, TITLE_TOP, TITLE_HEIGHT)
            shape.text_frame.vertical_anchor = MSO_ANCHOR.BOTTOM
        elif shape.placeholder_format.type == PP_PLACEHOLDER.BODY:
            _place(shape, BODY_TOP, BODY_HEIGHT)
    styles = master._element.find(pqn("p:txStyles"))
    look = styles.find(pqn("p:titleStyle")).find(pqn("a:lvl1pPr"))
    look.set("algn", "l")
    look.find(pqn("a:defRPr")).attrib.update({"sz": "2800", "b": "1"})
    for depth, look in enumerate(styles.find(pqn("p:bodyStyle"))[:5]):
        look.attrib.update({"marL": str(Points(22 * (depth + 1))), "indent": str(-Points(22))})
        look.find(pqn("a:defRPr")).set("sz", "1800" if depth else "2000")

    for layout in (layouts[1], layouts[5]):
        layout.shapes._spTree.append(parse_xml(
            f'<p:sp {_NAMES}><p:nvSpPr><p:cNvPr id="90" name="제목 아래 줄"/><p:cNvSpPr/><p:nvPr userDrawn="1"/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{Points(SIDE)}" y="{Points(TITLE_TOP + TITLE_HEIGHT + 5)}"/>'
            f'<a:ext cx="{Points(BODY_WIDTH)}" cy="{Points(1.5)}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
            '<a:solidFill><a:schemeClr val="accent1"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr></p:sp>'
        ))
    cover = layouts[0]
    cover._element.cSld.insert(0, parse_xml(
        f'<p:bg {_NAMES}><p:bgPr><a:solidFill><a:schemeClr val="accent1"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
    ))
    for shape, top, height, size, bold in (
        (cover.placeholders[0], COVER_TOP, COVER_HEIGHT, 4000, 1), (cover.placeholders[1], SUBTITLE_TOP, SUBTITLE_HEIGHT, 2000, 0)
    ):
        _place(shape, top, height)
        body = shape._element.txBody
        body.replace(body.find(pqn("a:lstStyle")), parse_xml(
            f'<a:lstStyle {_NAMES}><a:lvl1pPr marL="0" indent="0" algn="l"><a:buNone/><a:defRPr sz="{size}" b="{bold}">'
            '<a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill></a:defRPr></a:lvl1pPr></a:lstStyle>'
        ))
    cover.placeholders[0].text_frame.vertical_anchor = MSO_ANCHOR.BOTTOM


def _place(shape: Any, top: float, height: float) -> None:
    shape.left, shape.top = Points(SIDE), Points(top)
    shape.width, shape.height = Points(BODY_WIDTH), Points(height)


def _fill(shape: Any, blocks: Sequence[Block], size: float, top: float, height: float) -> None:
    """글 상자의 자리를 정하고 글을 넣는다. 안쪽 여백은 자리에 들어 있으므로 0 이다."""
    _place(shape, top, height)
    frame = shape.text_frame
    frame.word_wrap = True
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    # 1 부터 하나씩 센 목록의 마지막 번호. 그렇지 않은 목록은 -1.
    counted: dict[int, int] = {}
    for number, block in enumerate(blocks):
        runs = block.runs
        paragraph = frame.paragraphs[0] if number == 0 else frame.add_paragraph()
        paragraph.level = min(block.level, 8) if block.kind != "heading" else 0
        paragraph.space_before = Points(GAP if number else 0)
        paragraph.line_spacing = Points(_size(block, size) * LINE_HEIGHT)
        look = paragraph._p.get_or_add_pPr()
        hang = Points(block.mark * _size(block, size)) if block.kind == "item" else 0
        look.attrib.update({"marL": str(Points(_left(block, size))), "indent": str(-hang)})
        if block.kind != "item":
            mark = "<a:buNone {}/>"
        elif block.box and block.order:
            counted[block.order[0]] = -1
            runs, mark = (Run(f"{block.box}\t"), *runs), "<a:buNone {}/>"
        elif block.box:
            look.append(parse_xml(f'<a:buFont {_NAMES} typeface="{BOX_FONT}"/>'))
            mark = f'<a:buChar {{}} char="{block.box}"/>'
        elif block.order:
            which, now = block.order
            follows = now == counted.get(which, 0) + 1
            counted[which] = now if follows else -1
            # 1 부터 세는 첫 목록은 번호를 맡겨 두어 줄을 더하면 따라 바뀐다. 앞 장에서 이어지는 목록 같은 것은 줄마다
            # 번호를 정한다. 첫 번호만 적으면 리브레오피스가 모든 줄에 그 번호를 쓴다.
            own = "" if follows and next(iter(counted)) == which else f' startAt="{now}"'
            # 정하지 않으면 번호가 첫 글자의 글꼴을 따라, 네모가 앞에 있는 줄만 다르게 보인다.
            look.append(parse_xml(f'<a:buFont {_NAMES} typeface="{FONT}"/>'))
            mark = f'<a:buAutoNum {{}} type="arabic{"ParenR" if block.paren else "Period"}"{own}/>'
        else:
            look.append(parse_xml(f'<a:buFont {_NAMES} typeface="Arial"/>'))
            mark = f'<a:buChar {{}} char="{BULLETS[block.level % 3]}"/>'
        look.append(parse_xml(mark.format(_NAMES)))
        color = {"heading": GREEN, "quote": SOFT_INK}.get(block.kind, "")
        _write_slide(paragraph, runs, _size(block, size), color, bold=block.kind == "heading")


def _write_slide(paragraph: Any, runs: Sequence[Run], size: float, color: str = "", bold: bool = False) -> None:
    for run in runs:
        for number, text in enumerate(run.text.split("\n")):
            if number:
                paragraph.add_line_break()
            if not text:
                continue
            written = paragraph.add_run()
            written.text = text
            font = written.font
            font.size, font.bold, font.italic = Points(size), run.bold or bold or None, run.italic or None
            written._r.get_or_add_rPr().set("lang", "ko-KR")
            if color:
                font.color.rgb = Color.from_string(color)
            if run.code or run.font:
                font.name = run.font or CODE_FONT
            if run.font:
                # 이것까지 적어야 한글이 든 글에서도 그 글꼴로 보인다.
                font._rPr.find(pqn("a:latin")).addnext(parse_xml(f'<a:ea {_NAMES} typeface="{run.font}"/>'))
            if run.link:
                written.hyperlink.address = run.link


def _shrunk(text: str, sizes: Sequence[int], height: float) -> int:
    for size in sizes:
        if _lines(text, BODY_WIDTH / size) * size * LINE_HEIGHT <= height:
            return size
    raise FileRejected(f"슬라이드 제목이 너무 깁니다. 짧게 줄이고 나머지는 아래에 적어 주세요: {text[:40]}…")


def _cover(deck: Any, slide: _Slide) -> Any:
    made = deck.slides.add_slide(deck.slide_layouts[0])
    title, under = made.placeholders[0], made.placeholders[1]
    size = _shrunk(slide.title, (40, 34, 28, 24), COVER_HEIGHT)
    _fill(title, [Block("text", (Run(slide.title, bold=True),))], size, COVER_TOP, COVER_HEIGHT)
    if slide.blocks:
        _fill(under, slide.blocks, 20, SUBTITLE_TOP, SUBTITLE_HEIGHT)
    else:
        _drop(under)
    return made


def _content(deck: Any, title: str, blocks: list[Block], size: float) -> Any:
    made = deck.slides.add_slide(deck.slide_layouts[1])
    look = _shrunk(title, (28, 24, 20), TITLE_HEIGHT)
    _fill(made.shapes.title, [Block("text", (Run(title, bold=True),))], look, TITLE_TOP, TITLE_HEIGHT)
    body: Any = made.placeholders[1]
    top, waiting = BODY_TOP, deque(blocks)
    while waiting:
        if waiting[0].kind == "table":
            block = waiting.popleft()
            _slide_table(made, block, size, top + TABLE_GAP)
            top += _height(block, size)
            continue
        texts = []
        while waiting and waiting[0].kind != "table":
            texts.append(waiting.popleft())
        height = sum(_height(block, size) for block in texts)
        shape = body or made.shapes.add_textbox(0, 0, 0, 0)
        body = None
        _fill(shape, texts, size, top, height if waiting else max(height, BODY_TOP + BODY_HEIGHT - top))
        top += height
    if body is not None:
        _drop(body)  # 비워 두면 "텍스트를 입력하십시오" 가 보인다.
    _number_slide(made, len(deck.slides))
    return made


def _drop(shape: Any) -> None:
    shape._element.getparent().remove(shape._element)


def _number_slide(made: Any, number: int) -> None:
    """바탕의 쪽 번호 자리를 옮겨 온다. python-pptx 는 이 자리를 만들지 않는다."""
    for holder in made.slide_layout.placeholders:
        if holder.placeholder_format.type == PP_PLACEHOLDER.SLIDE_NUMBER:
            copy = deepcopy(holder._element)
            copy.nvSpPr.cNvPr.set("id", str(max(shape.shape_id for shape in made.shapes) + 1))
            for shown in copy.iter(pqn("a:t")):
                shown.text = str(number)
            made.shapes._spTree.append(copy)


def _slide_table(made: Any, block: Block, size: float, top: float) -> None:
    heights, widths = _row_heights(block, size), _slide_columns(block, size)[0]
    size = _table_size(size)
    widths = [width * size for width in widths]
    frame = made.shapes.add_table(
        len(block.rows), len(widths), Points(SIDE), Points(top), Points(BODY_WIDTH), Points(sum(heights))
    )
    table = frame.table
    table.horz_banding = False
    table._tbl.tblPr.find(pqn("a:tableStyleId")).text = PLAIN_TABLE
    for column, width in zip(table.columns, widths, strict=True):
        column.width = Points(width)
    for number, (row, cells, height) in enumerate(zip(table.rows, block.rows, heights, strict=True)):
        row.height = Points(height)
        for cell, runs, right in zip(row.cells, cells, block.right, strict=True):
            cell.margin_left = cell.margin_right = Points(SLIDE_CELL_PAD)
            cell.margin_top = cell.margin_bottom = Points(4)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            if number == 0:
                cell.fill.solid()
                cell.fill.fore_color.rgb = Color.from_string(GREEN)
            cell._tc.get_or_add_tcPr().insert(0, parse_xml(
                f'<a:lnB {_NAMES} w="6350"><a:solidFill><a:srgbClr val="{LINE}"/></a:solidFill></a:lnB>'
            ))
            paragraph = cell.text_frame.paragraphs[0]
            paragraph.line_spacing = Points(size * LINE_HEIGHT)
            if right:
                paragraph.alignment = PP_ALIGN.RIGHT
            _write_slide(paragraph, runs, size, "FFFFFF" if number == 0 else "", bold=number == 0)

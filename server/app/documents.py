"""모델이 쓴 글을 내려받을 파일로 만든다: PDF, 마크다운, CSV, 텍스트 (#59)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from html import escape
from pathlib import Path

from markdown_it import MarkdownIt

from .files import FileRecord, FileRejected, clean_name, read_upload

FORMATS = (".pdf", ".md", ".csv", ".txt")

# 글에 섞인 HTML 은 글자로 보여 주고, 그림은 밖에서 받아 와야 하므로 뺀다.
_MARKDOWN = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable("table").disable("image")

_PAGE = """<!doctype html><html lang="ko"><meta charset="utf-8"><title>{title}</title><style>
body {{ font: 11pt/1.65 "NanumGothic", "Noto Sans CJK KR", "Noto Sans KR", sans-serif; color: #111;
  margin: 0; word-break: keep-all; overflow-wrap: anywhere }}
h1 {{ font-size: 19pt; line-height: 1.3; margin: 0 0 14pt }}
h2 {{ font-size: 14pt; margin: 18pt 0 6pt }}
h3 {{ font-size: 12pt; margin: 14pt 0 4pt }}
h1, h2, h3 {{ break-after: avoid }}
p, ul, ol, table, blockquote, pre {{ margin: 0 0 9pt }}
ul, ol {{ padding-left: 18pt }}
table {{ border-collapse: collapse; width: 100% }}
tr {{ break-inside: avoid }}
th, td {{ border: .6pt solid #bbb; padding: 5pt 7pt; text-align: left; vertical-align: top }}
th {{ background: #f3f3f3 }}
blockquote {{ border-left: 2pt solid #bbb; padding-left: 9pt; color: #444 }}
pre {{ background: #f6f6f6; padding: 8pt; white-space: pre-wrap }}
a {{ color: inherit }}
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
        page = _PAGE.format(title=escape(Path(name).stem), body=_MARKDOWN.render(content))
        data = await print_pdf(page)
    elif suffix == ".csv":
        # 엑셀은 이 표시가 있어야 한글을 바르게 연다.
        data = "\r\n".join(content.strip().splitlines()).encode("utf-8-sig")
    else:
        data = content.encode()
    return await read_upload(file_id, name, data)

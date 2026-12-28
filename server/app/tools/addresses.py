"""외부 글을 읽은 대화에서 승인 없이 열어도 되는 주소를 가린다 (#45).

웹페이지에 숨은 지시는 모델이 대화 내용을 주소에 붙여 열게 할 수 있다. 그래서 사용자가 적은 주소,
읽은 페이지에 걸려 있던 링크, 설정에 적은 검색·정보 페이지만 그냥 연다. 본문에 글로만 적힌 주소는
검색어처럼 우리가 보낸 글이 되돌아온 것일 수 있어 치지 않는다.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from os.path import commonprefix
from typing import Any
from urllib.parse import SplitResult, unquote, unquote_plus, urlsplit

_ELEMENT_LINK = re.compile(r"\[\d+\] link '.* -> (\S+)$")
_ADDRESS = re.compile(r"https?://[^\s<>\"'`|\\]+", re.IGNORECASE)
# 앱이 답의 한 줄에서 링크로 여는 곳. AssistantReply.kt 와 같아야 확인한 주소와 눌러서 열리는 주소가 같다.
LINK = r"\[([^\[\]\n]{1,240})]\((https?://[^\s()<>]+)\)"
BARE_ADDRESS = r"""https?://[^\s<>"`|\\*\[\]]+"""
CODE_SPAN = r"`([^`\n]+)`"
PARTICLES = (
    "에서(?:는|도)?|에(?:는|도)?|은|는|을|를|이|가|으?로(?:는|도)?|와|과|의|도|만|까지|부터|이?라고|입니다|이에요|예요|이고|이며"
)
PARTICLE = rf"(?:'|(?<=[A-Za-z0-9]))(?:{PARTICLES})$"
MARKS = ".,;:!?'"
_OPENED = re.compile(f"{LINK}|{BARE_ADDRESS}|{CODE_SPAN}", re.IGNORECASE)
_KOREAN_TAIL = re.compile(r"[가-힣]+$")
# 이름에 ' 가 든 주소 (…/Schrödinger's_cat). 주소를 감싼 따옴표와 가르려고 뒤에 글자가 이어질 때만 본다.
_WITH_QUOTES = re.compile(r"https?://[^\s<>\"`|\\]+", re.IGNORECASE)
_QUOTE_INSIDE = re.compile(r"'[A-Za-z0-9_]")
_PIECE = re.compile(r"[^\W_]+")
MISCOPIED_CHARS = 2
# 이보다 긴 번호는 지어내서 본 주소와 비슷해지기 어렵다.
LONG_ID_CHARS = 8


def find_addresses(text: str) -> list[str]:
    """글에 적힌 주소. 문장부호와 마크다운 괄호는 뺀다."""
    found = []
    for url in _ADDRESS.findall(text):
        url = url[: _closed_at(url)]
        while url and (url[-1] in ".,;:!?*_]}" or (url[-1] == ")" and url.count(")") > url.count("("))):
            url = url[:-1]
        found.append(url)
    return found


def opened_addresses(line: str) -> list[str]:
    """답의 한 줄에서 앱이 링크로 여는 주소."""
    return [found[2] or _bare(found[0]) for found in _OPENED.finditer(line) if not found[3]]


def _bare(url: str) -> str:
    """글에 그냥 적은 주소에서 뒤에 붙은 괄호, 문장부호, 조사를 뺀다."""
    return re.sub(PARTICLE, "", url[: _closed_at(url)].rstrip(MARKS)).rstrip(MARKS)


def _closed_at(url: str) -> int:
    """[글](주소)에서 처럼 주소를 감싼 괄호가 닫히는 곳."""
    depth = 0
    for index, char in enumerate(url):
        depth += {"(": 1, ")": -1}.get(char, 0)
        if depth < 0:
            return index
    return len(url)


def _plain(url: str) -> SplitResult:
    """%EC%84%9C 와 '서' 처럼 표기만 다른 주소를 같게 본다."""
    parts = _split(url)
    return parts._replace(
        path=unquote(parts.path), query=unquote_plus(parts.query), fragment=""
    )


def _split(url: str) -> SplitResult:
    """http/https 와 www. 차이는 무시한다. 대소문자와 #뒤는 페이지가 읽을 수 있어 그대로 둔다."""
    parts = urlsplit("//" + re.sub(r"^https?://", "", url.strip(), flags=re.IGNORECASE))
    return parts._replace(
        netloc=parts.netloc.lower().removeprefix("www."), path=parts.path.rstrip("/")
    )


def _within(a: str, b: str, edits: int) -> bool:
    """글자를 edits 번 안에 넣거나 빼거나 바꿔 a 를 b 로 만들 수 있는지."""
    same = len(commonprefix((a, b)))
    a, b = a[same:], b[same:]
    if not a or not b:
        return len(a) + len(b) <= edits
    return edits > 0 and (
        _within(a[1:], b[1:], edits - 1) or _within(a[1:], b, edits - 1) or _within(a, b[1:], edits - 1)
    )


def _miscopied(wrong: str, page: str) -> bool:
    """page 를 한두 글자 잘못 옮겼는지. 쪽 번호나 날짜가 다르면 잘못 옮긴 것이 아니라 다른 페이지일 수 있다."""
    if abs(len(wrong) - len(page)) > MISCOPIED_CHARS or not _within(wrong, page, MISCOPIED_CHARS):
        return False
    ours, theirs = _PIECE.findall(wrong), _PIECE.findall(page)
    if len(ours) != len(theirs):
        return re.sub(r"\D", "", wrong) == re.sub(r"\D", "", page)
    return not any(
        x != y
        and re.search(r"\d", x + y)
        and (min(len(x), len(y)) < LONG_ID_CHARS or re.fullmatch(r"20\d{6}", y))
        for x, y in zip(ours, theirs, strict=True)
    )


@dataclass
class KnownAddresses:
    # 끝이 / 이면 그 아래 전체, 아니면 그 페이지만. 주소의 ? 뒤는 자유롭다.
    trusted_pages: tuple[str, ...] = ()
    user_text: str = ""
    links: set[SplitResult] = field(default_factory=set)
    # 글에 적힌 것까지 본 주소 전부와 그때 적혀 있던 모양. 답의 링크가 진짜인지 볼 때만 쓰고 승인 판단에는 쓰지 않는다.
    mentioned: dict[SplitResult, str] = field(default_factory=dict)
    # 누구나 보는 페이지와 검색 결과에서 본 주소. 로그인한 창이나 사용자에게 온 주소로 연 페이지의 것은 뺀다.
    public: set[SplitResult] = field(default_factory=set)

    def add_text(self, text: str) -> None:
        """모델이 본 글에 적힌 주소를 기억한다."""
        quoted = [_bare(url) for url in _WITH_QUOTES.findall(text) if _QUOTE_INSIDE.search(url)]
        for url in [*find_addresses(text), *quoted]:
            for form in (url, _KOREAN_TAIL.sub("", url)):
                try:
                    self.mentioned.setdefault(_plain(form), form)
                except ValueError:
                    continue

    def meant(self, url: str) -> str | None:
        """한두 글자 잘못 옮긴 주소가 가리키던, 실제로 본 주소. 하나로 정해지지 않으면 None.

        사이트 이름이 다르면 찾지 않는다. 읽은 페이지가 이름을 비슷하게 꾸민 가짜 사이트일 수 있다.
        """
        try:
            wrong = _plain(url)
        except ValueError:
            return None
        near = [
            seen
            for page, seen in self.mentioned.items()
            if page.netloc == wrong.netloc and _miscopied(wrong.geturl(), page.geturl())
        ]
        return near[0] if len(near) == 1 else None

    def seen(self, url: str, *, front_page: bool = True) -> bool:
        """답에 적은 주소를 실제로 봤는지. front_page 면 사이트의 첫 화면은 보지 않았어도 된다."""
        if not self.made_up(url):
            return True
        try:
            address = _plain(url)
        except ValueError:
            return False
        if not (address.path or address.query):
            return front_page or address.netloc in {page.netloc for page in self.mentioned}
        asked = set(filter(None, address.query.split("&")))
        return any(
            (page.netloc, page.path) == (address.netloc, address.path)
            and asked <= set(page.query.split("&"))
            for page in self.mentioned
        )

    def add_result(self, content: str) -> None:
        """브라우저 툴 결과에서 연 주소와 페이지에 걸린 링크를 기억한다."""
        try:
            page = json.loads(content)
        except ValueError:
            return
        if not isinstance(page, dict):
            return
        opened = [url for url in (page.get("url"), page.get("final_url")) if isinstance(url, str)]
        # 주소에 넣어 보낸 글을 그대로 링크로 걸어 주는 페이지가 있다.
        sent = unquote(" ".join(opened))
        public = not page.get("logged_in") and not any(map(self.was_sent, opened))
        for url in [*opened, *(u for u in _links(page) if unquote(u) not in sent)]:
            try:
                self.links.add(_split(url))
                if public:
                    self.public.add(_plain(url))
            except ValueError:
                continue

    def made_up(self, url: Any) -> bool:
        """모델이 만든 주소인지."""
        try:
            address = _split(str(url))
        except ValueError:
            return True
        if not address.netloc:
            return True
        if address in self.links or self._trusted(address):
            return False
        if not (address.query or address.fragment):
            # 읽은 링크에서 ? 뒤를 뺀 주소나 그 사이트의 첫 화면에는 새로 실어 보내는 글이 없다.
            known = {(link.netloc, path) for link in self.links for path in (link.path, "")}
            if (address.netloc, address.path) in known:
                return False
        return not self._typed(address)

    def was_sent(self, url: str) -> bool:
        """메일이나 로그인한 창처럼 사용자에게 온 글에서 본 주소이거나, 그것을 고친 주소일 수 있는지.

        그런 주소는 가진 것만으로 주문 취소나 초대 수락을 할 수 있는 열쇠일 수 있다. 모델이 ? 뒤를 떼거나 잘못 옮길 수
        있어, 그런 글에 같은 사이트의 주소가 있으면 다른 주소도 그렇게 본다.
        """
        try:
            address = _plain(url)
            if not (address.path or address.query) or self._typed(_split(url)):
                return False
        except ValueError:
            return True
        seen = {_plain(link.geturl().removeprefix("//")) for link in self.links}.union(self.mentioned)
        return address not in self.public and any(
            page.netloc == address.netloc and (page.path or page.query) and not self._typed(page)
            for page in seen - self.public
        )

    def _typed(self, address: SplitResult) -> bool:
        """사용자가 직접 적은 주소인지."""
        written = re.sub(r"https?://|www\.", " ", self.user_text, flags=re.IGNORECASE)
        bare = re.escape(address.geturl().removeprefix("//"))
        return bool(re.search(rf"(?<![a-z0-9.@-]){bare}(?![a-z0-9-])", written, re.IGNORECASE))

    def _trusted(self, address: SplitResult) -> bool:
        if re.search(r"\.\.|%2e|\\", address.path, re.IGNORECASE):
            return False
        for page in self.trusted_pages:
            trusted = _split(page)
            if address.netloc != trusted.netloc:
                continue
            if address.path == trusted.path or (
                page.endswith("/") and address.path.startswith(trusted.path + "/")
            ):
                return True
        return False


# 지금 답하는 일에서 모델이 본 주소
known_addresses: ContextVar[KnownAddresses | None] = ContextVar("known_addresses", default=None)


def _links(page: dict[str, Any]) -> Iterable[str]:
    for link in page.get("links") or []:
        if isinstance(link, dict) and isinstance(link.get("url"), str):
            yield link["url"]
    for line in page.get("elements") or []:
        found = _ELEMENT_LINK.match(line) if isinstance(line, str) else None
        if found:
            yield found[1]

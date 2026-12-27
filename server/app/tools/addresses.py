"""외부 글을 읽은 대화에서 승인 없이 열어도 되는 주소를 가린다 (#45).

웹페이지에 숨은 지시는 모델이 대화 내용을 주소에 붙여 열게 할 수 있다. 그래서 사용자가 적은 주소,
읽은 페이지에 걸려 있던 링크, 설정에 적은 검색·정보 페이지만 그냥 연다. 본문에 글로만 적힌 주소는
검색어처럼 우리가 보낸 글이 되돌아온 것일 수 있어 치지 않는다.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import SplitResult, unquote, unquote_plus, urlsplit

_ELEMENT_LINK = re.compile(r"\[\d+\] link '.* -> (\S+)$")
_ADDRESS = re.compile(r"https?://[^\s<>\"'`|\\]+", re.IGNORECASE)
_KOREAN_TAIL = re.compile(r"[가-힣]+$")


def find_addresses(text: str) -> list[str]:
    """글에 적힌 주소. 문장부호와 마크다운 괄호는 뺀다."""
    found = []
    for url in _ADDRESS.findall(text):
        url = url[: _closed_at(url)]
        while url and (url[-1] in ".,;:!?*_]}" or (url[-1] == ")" and url.count(")") > url.count("("))):
            url = url[:-1]
        found.append(url)
    return found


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


@dataclass
class KnownAddresses:
    # 끝이 / 이면 그 아래 전체, 아니면 그 페이지만. 주소의 ? 뒤는 자유롭다.
    trusted_pages: tuple[str, ...] = ()
    user_text: str = ""
    links: set[SplitResult] = field(default_factory=set)
    # 글에 적힌 것까지 본 주소 전부. 답의 링크가 진짜인지 볼 때만 쓰고 승인 판단에는 쓰지 않는다.
    mentioned: set[SplitResult] = field(default_factory=set)

    def add_text(self, text: str) -> None:
        """모델이 본 글에 적힌 주소를 기억한다."""
        for url in find_addresses(text):
            for form in (url, _KOREAN_TAIL.sub("", url)):
                try:
                    self.mentioned.add(_plain(form))
                except ValueError:
                    continue

    def seen(self, url: str, *, front_page: bool = True) -> bool:
        """답에 적은 주소를 실제로 봤는지. front_page 면 사이트의 첫 화면은 보지 않았어도 된다."""
        if not self.made_up(url):
            return True
        for form in (url, _KOREAN_TAIL.sub("", url)):
            try:
                address = _plain(form)
            except ValueError:
                return False
            if not (address.path or address.query):
                return front_page or address.netloc in {page.netloc for page in self.mentioned}
            asked = set(filter(None, address.query.split("&")))
            for page in self.mentioned:
                if (page.netloc, page.path) == (address.netloc, address.path):
                    if asked <= set(page.query.split("&")):
                        return True
        return False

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
        for url in [*opened, *(u for u in _links(page) if unquote(u) not in sent)]:
            try:
                self.links.add(_split(url))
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
        written = re.sub(r"https?://|www\.", " ", self.user_text, flags=re.IGNORECASE)
        bare = re.escape(address.geturl().removeprefix("//"))
        return not re.search(rf"(?<![a-z0-9.@-]){bare}(?![a-z0-9-])", written, re.IGNORECASE)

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


def _links(page: dict[str, Any]) -> Iterable[str]:
    for link in page.get("links") or []:
        if isinstance(link, dict) and isinstance(link.get("url"), str):
            yield link["url"]
    for line in page.get("elements") or []:
        found = _ELEMENT_LINK.match(line) if isinstance(line, str) else None
        if found:
            yield found[1]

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
from urllib.parse import SplitResult, unquote, urlsplit

_ELEMENT_LINK = re.compile(r"\[\d+\] link '.* -> (\S+)$")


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

"""사이트의 주인을 가르는 도메인과, 비슷하게 꾸민 주소.

로그인을 저장할 사이트는 모델이나 페이지의 글이 아니라 지금 열린 페이지의 주소로만 정한다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from functools import cache

import idna
from publicsuffixlist import PublicSuffixList

from ..schemas import HOST_PATTERN
from .addresses import _within

# 이보다 짧은 이름은 다른 사이트의 이름에도 흔히 들어 있다.
MIN_NAME_CHARS = 4
_ALIKE = (("rn", "m"), ("vv", "w"), ("0", "o"), ("1", "l"), ("i", "l"), ("-", ""))


@cache
def _suffixes() -> PublicSuffixList:
    return PublicSuffixList()


def registrable(host: str) -> str | None:
    """한 주인이 등록한 도메인. nid.naver.com 이면 naver.com, me.github.io 이면 me.github.io 이다."""
    if not HOST_PATTERN.fullmatch(host):
        return None
    return _suffixes().privatesuffix(host)


def caution(host: str, site: str, known: Iterable[str]) -> str | None:
    """주소를 다시 봐야 하는 까닭. known 은 사용자가 로그인을 저장해 둔 도메인이다."""
    if any(label.startswith("xn--") for label in host.split(".")):
        return f"영문이 아닌 글자가 든 주소입니다{_readable(host)}. 비슷하게 꾸민 사이트가 아닌지 확인하세요"
    for domain in sorted({registrable(d) or d for d in known} - {site}):
        if _alike(host, site, domain):
            return f"저장해 둔 {domain} 과 이름이 비슷하지만 다른 사이트입니다"
    return None


def _readable(host: str) -> str:
    try:
        return f" ({idna.decode(host)})"
    except idna.IDNAError:
        return ""


def _alike(host: str, site: str, domain: str) -> bool:
    if f"{domain}." in f"{host}.":
        return True
    ours, theirs = _plain_name(domain), _plain_name(site)
    if len(ours) < MIN_NAME_CHARS:
        return False
    return ours in theirs or _within(ours, theirs, 1)


def _plain_name(domain: str) -> str:
    """도메인의 이름 부분에서 눈으로 가르기 어려운 글자를 같게 만든다."""
    name = re.sub(r"\..*", "", domain)
    for shown, meant in _ALIKE:
        name = name.replace(shown, meant)
    return name

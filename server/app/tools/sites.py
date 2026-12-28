"""사이트의 주인을 가르는 도메인과, 비슷하게 꾸민 주소.

로그인을 저장할 사이트는 모델이나 페이지의 글이 아니라 지금 열린 페이지의 주소로만 정한다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from functools import cache
from urllib.parse import urlsplit

from publicsuffixlist import PublicSuffixList

from ..schemas import HOST_PATTERN
from .addresses import _within

# 가입하면 누구나 하위 도메인을 받는데 공개 목록에는 없는 곳. 가게 하나의 로그인을 옆 가게에 넣지 않게 한다.
SHARED_HOSTS = (
    "cafe24.com", "creatorlink.net", "firstmall.kr", "godomall.com", "imweb.me", "kro.kr", "modoo.at",
    "mycafe24.com", "n-e.kr", "ncloudstore.com", "o-r.kr", "p-e.kr", "r-e.kr", "sixshop.com", "tistory.com",
)
# 저장한 적이 없어도 비슷한 이름을 알아볼, 흔히 흉내 내는 곳
FAMOUS_SITES = (
    "apple.com", "coupang.com", "facebook.com", "google.com", "instagram.com", "kakao.com", "korail.com",
    "microsoft.com", "naver.com", "netflix.com", "payco.com", "paypal.com",
)
# 이보다 짧은 이름은 다른 사이트의 이름에도 흔히 들어 있다.
MIN_NAME_CHARS = 5
# 주소의 앞부분을 다른 사이트처럼 꾸민 것 (naver.com.login.kr, www.bank.co.kr.example.net)
_DRESSED_UP = re.compile(r"(?:^|\.)([a-z0-9-]+\.(?:com|net|org|(?:ac|co|go|ne|or)\.kr))(?=\.)")
_ALIKE = (("rn", "m"), ("vv", "w"), ("0", "o"), ("1", "l"), ("i", "l"), ("-", ""))


@cache
def _suffixes() -> PublicSuffixList:
    return PublicSuffixList()


def registrable(host: str) -> str | None:
    """한 주인이 등록한 도메인. nid.naver.com 이면 naver.com, me.github.io 이면 me.github.io 이다.

    github.io 처럼 여럿이 나눠 쓰는 주소에는 없다. 거기에 저장하면 남의 가게에도 넣을 수 있다.
    """
    if not HOST_PATTERN.fullmatch(host) or host in SHARED_HOSTS:
        return None
    for shared in SHARED_HOSTS:
        if host.endswith(f".{shared}"):
            return f"{host.removesuffix(f'.{shared}').rsplit('.', 1)[-1]}.{shared}"
    return _suffixes().privatesuffix(host)


def typed_site(text: str) -> str | None:
    """사용자가 적은 주소의 도메인. github.com 도 https://github.com/login 도 받고, 이메일은 사이트로 보지 않는다."""
    text = text.strip().lower()
    try:
        address = urlsplit(text if "://" in text else f"https://{text}")
        host = (address.hostname or "").encode("idna").decode()
    except (ValueError, UnicodeError):
        return None
    return None if "@" in address.netloc else registrable(host)


def caution(host: str, site: str, saved: Iterable[str]) -> str | None:
    """주소를 다시 봐야 하는 까닭. saved 는 사용자가 로그인을 저장해 둔 도메인이다."""
    if any(label.startswith("xn--") for label in host.split(".")):
        return f"영문이 아닌 글자가 든 주소입니다{_readable(host)}. 비슷하게 꾸민 사이트가 아닌지 확인하세요"
    if front := _DRESSED_UP.search(host.removesuffix(site)):
        return f"주소에 {front[1]} 이 있지만 이 사이트의 주인은 {site} 입니다"
    name = _plain_name(site)
    for domain in sorted({registrable(d) or d for d in (*saved, *FAMOUS_SITES)} - {site}):
        known = _plain_name(domain)
        if len(known) >= MIN_NAME_CHARS and (known in name or _within(known, name, 1)):
            return f"{domain} 과 이름이 비슷하지만 다른 사이트입니다"
    return None


def _readable(host: str) -> str:
    try:
        return f" ({host.encode().decode('idna')})"
    except UnicodeError:
        return ""


def _plain_name(domain: str) -> str:
    """도메인의 이름 부분에서 눈으로 가르기 어려운 글자를 같게 만든다."""
    name = re.sub(r"\..*", "", domain)
    for shown, meant in _ALIKE:
        name = name.replace(shown, meant)
    return name

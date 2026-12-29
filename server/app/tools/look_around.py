"""로그인하지 않은 사이트를 찾아보는 동안 누르기를 한 번만 묻는다.

버튼마다 승인을 받으면 고속버스 시간표 하나에 카드가 여덟 장 뜬다. 그래서 로그인하지 않은 창의 첫 누르기 카드를 '이 사이트에서
찾아보기'로 적고, 승인하면 그 답, 그 창, 그 사이트에서 글을 적지 않는 누르기와 고르기는 더 묻지 않는다.

버튼의 이름은 페이지가 마음대로 적으므로 이름으로 가리는 것은 언제나 샌다. 여기 있는 말은 다시 물을 것을 늘릴 뿐이고, 새더라도
다칠 것이 적게 계정도, 적은 글도, 결제 화면도 없는 창에서만 한다.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote, urlsplit

from .registry import Plain
from .sites import registrable

TITLE = "이 사이트에서 찾아보기"
EFFECTS = (
    "이번 답에서 이 사이트를 찾아보는 동안 누르기와 고르기는 더 묻지 않음",
    "결제, 예약, 신청, 동의, 삭제, 글 보내기, 로그인은 다시 물음",
)

# 버튼의 이름이나 고를 말에 있으면 다시 묻는 말. 위험한 링크의 이름(RISKY_LINK)에 더한다.
ASKS_AGAIN = re.compile(
    r"내려 ?받|다운로드|받기|지우|예약|예매|가입|등록|접수|제출|보내|전송|발송|저장|작성|게시|댓글|추천|좋아요|투표|신고|구독|팔로우|상담|문의"
    r"|로그인|인증|입금|충전|후원|기부|응모|참여|참가|전화|통화|업로드|올리기|남기기|수락|승인|거절|철회|환불|참석|계속하기|시작하기"
    r"|약관|개인 ?정보|필수|세 ?이상입니다|본인 ?확인|지원하기|요청|반품|교환|선물|납부|입찰|발급"
    r"|(?<![a-z])(?:download|book(?:ing)?|reserv\w*|register|subscribe|submit|send|post|save|vote|like|follow|report|donate"
    r"|upload|join|apply|agree|accept|call|enroll?|reply|publish|withdraw|(?:sign|log)[ _-]?(?:up|in))(?![a-z])",
    re.IGNORECASE,
)
# 무엇을 끝내는지 밝히지 않는 이름. 앞 화면의 신청을 끝내는 것일 수 있다. '선택완료' 는 고르기다.
SETTLES = re.compile(
    r"(?<![가-힣a-z])(?:예|네|(?:확 ?인|완 ?료)(?:하기|합니다|했습니다)?|진행하기|끝내기"
    r"|ok|okay|yes|done|finish|finali[sz]e|complete|proceed)(?![가-힣a-z])",
    re.IGNORECASE,
)
# 예약이나 가입을 하는 화면과 그것을 받는 곳의 주소. reservation, leaveProc, joinForm 처럼 뒤에 더 붙기도 한다.
PROMISES = re.compile(
    r"예약|신청|가입|탈퇴|접수|주문"
    r"|(?<![a-z])(?:un)?(?:reserv|booking|regist|subscri|join(?!s)|sign[ _-]?up|vot(?:e|ing)|inquir|enquir|leave|withdr|appl(?:y|ic)"
    r"|agree|donat|enrol|order|checkout)",
    re.IGNORECASE,
)
# 누구인지 적는 칸의 이름과, 누구인지 알려 주는 글. 아이디 말고 메일이나 전화번호로도 로그인한다.
WHO = re.compile(
    r"아이디|이메일|메일|휴대|핸드폰|전화|연락처|성함|성명|예약자|생년|생일|회원|로그인|주문 ?번호|예약 ?번호"
    r"|(?<![a-z])(?:e-?mail|phone|mobile|tel|login|account|member|user(?: ?(?:id|name))?|(?:first|last|full) ?name|birth\w*)"
    r"(?![a-z])",
    re.IGNORECASE,
)
WHO_TEXT = re.compile(r"[^@\s]+@[^@\s]+\.\w|(?<!\d)01[016-9][\s.-]?\d{3,4}[\s.-]?\d{4}(?!\d)")
# 결제를 받는 곳의 호스트와 경로
PAYS = re.compile(
    r"pay|checkout|inicis|(?<![a-z])kcp|nicevan|danal|mobilians|billgate|settlebank|smartro|ksnet|eximbay|portone|iamport"
    r"|stripe|adyen|ansimclick|(?<![a-z])(?:vbv|3ds)"
)
PAYS_PATH = re.compile(r"결제|(?<![a-z])(?:pay|payments?|checkout|billing)(?![a-z])", re.IGNORECASE)


def site_of(host: str) -> str:
    """같은 사이트인지 볼 이름. 여럿이 나눠 쓰는 곳은 호스트까지 같아야 한다."""
    return registrable(host) or host


def takes_payment(url: str) -> bool:
    address = urlsplit(url)
    return bool(PAYS.search((address.hostname or "").lower()) or PAYS_PATH.search(unquote(address.path)))


def promises(url: str) -> bool:
    """이 주소가 예약이나 가입을 하는 곳이라고 말하는지."""
    address = urlsplit(url)
    said = f"{address.hostname or ''}{unquote(address.path)}"
    return bool(PROMISES.search(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", said)))


def tells_who(field: str, text: str) -> bool:
    """이 칸에 이 글을 적으면 페이지가 누구인지 알게 되는지."""
    return bool(WHO.search(field) or WHO_TEXT.search(text))


def card(lines: Any) -> Plain:
    return Plain(EFFECTS, tuple(lines), TITLE)

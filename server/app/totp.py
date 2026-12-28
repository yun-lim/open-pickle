"""인증 앱 코드(RFC 6238): 볼트에 맡긴 설정 키로 그 순간의 숫자를 만든다.

키는 사이트가 인증 앱에 넣으라고 보여 주는 그대로 받는다: otpauth://totp/… 주소이거나 알파벳과 숫자로 된 키(base32).
오류의 글에는 키를 넣지 않는다.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

NOT_A_KEY = (
    "인증 앱 설정 키가 아닙니다. 사이트가 QR코드와 함께 보여 주는 키(알파벳과 숫자 2~7)나 otpauth://totp/ 로 시작하는 주소를 "
    "넣어 주세요"
)
IS_A_CODE = "인증 앱에 잠깐 나오는 숫자가 아니라, 그 숫자를 만드는 설정 키를 넣어 주세요"
TOO_SHORT = "인증 앱 설정 키가 짧습니다. 빠진 글자가 없는지 확인해 주세요"
NOT_BY_TIME = "시간마다 바뀌는 코드의 주소(otpauth://totp/)만 넣을 수 있습니다"
# 이보다 짧은 키는 옮겨 적다 빠뜨린 것이다. 흔히 쓰는 가장 짧은 키가 16자(10바이트)다.
MIN_KEY_BYTES = 10
ALGORITHMS = ("SHA1", "SHA256", "SHA512")


class BadKey(ValueError):
    """설정 키로 읽을 수 없다. 메시지는 앱에 그대로 보여 준다."""


@dataclass(frozen=True)
class Totp:
    key: bytes = field(repr=False)
    digits: int = 6
    period: int = 30
    algorithm: str = "SHA1"

    def turn(self, now: float) -> int:
        """그때의 코드가 몇 번째인지."""
        return int(now // self.period)

    def code(self, turn: int) -> str:
        digest = hmac.digest(self.key, turn.to_bytes(8), self.algorithm.lower())
        at = digest[-1] & 0x0F
        number = int.from_bytes(digest[at : at + 4]) & 0x7FFFFFFF
        return str(number % 10**self.digits).zfill(self.digits)


def read_key(text: str) -> Totp:
    """사용자가 적은 설정 키나 주소. 읽을 수 없으면 BadKey 다."""
    text = text.strip()
    if "://" not in text:
        return Totp(_key(text))
    try:
        address = urlsplit(text)
        query = {name.lower(): values[-1].strip() for name, values in parse_qs(address.query).items()}
    except ValueError:
        raise BadKey(NOT_A_KEY) from None
    if address.scheme != "otpauth":
        raise BadKey(NOT_A_KEY)
    if address.netloc.lower() != "totp":
        raise BadKey(NOT_BY_TIME)
    digits, period = query.get("digits", "6"), query.get("period", "30")
    algorithm = query.get("algorithm", "SHA1").upper().replace("-", "")
    if digits not in ("6", "7", "8") or not re.fullmatch(r"[1-9]\d{1,2}", period) or algorithm not in ALGORITHMS:
        raise BadKey(NOT_A_KEY)
    return Totp(_key(query.get("secret", "")), int(digits), int(period), algorithm)


def _key(text: str) -> bytes:
    letters = re.sub(r"[\s-]", "", text).rstrip("=").upper()
    if re.fullmatch(r"[0-9]{6,8}", letters):
        raise BadKey(IS_A_CODE)
    try:
        key = base64.b32decode(letters + "=" * (-len(letters) % 8))
    except (binascii.Error, ValueError):
        raise BadKey(NOT_A_KEY) from None
    if len(key) < MIN_KEY_BYTES:
        raise BadKey(TOO_SHORT if key else NOT_A_KEY)
    return key

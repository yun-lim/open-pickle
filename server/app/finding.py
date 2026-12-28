"""지난 글 찾기: 찾는 말을, 조사와 띄어쓰기가 달라도 맞는 정규식으로 바꾼다.

같은 식을 Python 의 re 와 PostgreSQL 에 함께 쓰므로 둘이 똑같이 읽는 문법만 쓴다.
"""
from __future__ import annotations

import re
import unicodedata

# 답 끝의 실행 기록. approvals.without_receipt 가 빼는 것과 같다.
RECEIPT = r"(^|\s*\n)[ \t*#>_`-]*\[실행 기록\].*$"

MAX_WORDS = 8
# 이보다 긴 낱말은 붙여 쓴 문장이라, 사이에 조사가 있는지까지는 보지 않는다.
MAX_COMPOUND = 10
_PUNCTUATION = ".,!?…~'\"‘’“”()[]「」"
_SYLLABLE = "[가-힣]"
_AFTER_ANY = (
    "에서는|에서도|에게서|한테서|으로는|에서|에게|에는|에도|한테|께서|부터|까지|보다|처럼|하고|이랑|으로|에|의|도"
)
_AFTER_FINAL = "은|이|을|과"
_AFTER_VOWEL = "는|가|를|와|랑|로"
# 낱말 뒤에 붙는 조사. 받침이 맞는지는 찾는 말에서 뗄 때만 본다.
PARTICLES = f"(?:{_AFTER_ANY}|{_AFTER_FINAL}|{_AFTER_VOWEL})"
# 조사처럼 끝나는 이름씨. 떼면 고양시와 어린 시절이 함께 나온다.
_WHOLE = {"고양이", "어린이"}


def _stem(word: str) -> str:
    """두 글자 넘게 남을 때만 끝의 조사를 뗀다."""
    if word in _WHOLE:
        return word
    found = re.fullmatch(rf"(.+?)({_AFTER_ANY})", word)
    if found is None:
        found = re.fullmatch(rf"(.*{_SYLLABLE})({_AFTER_FINAL}|{_AFTER_VOWEL})", word)
        if found is None:
            return word
        final = (ord(found[1][-1]) - ord("가")) % 28
        # 'ㄹ' 받침 뒤에는 '로' 가 온다.
        agrees = not final or (final == 8 and found[2] == "로")
        if (found[2] in _AFTER_VOWEL.split("|")) != agrees:
            return word
    return found[1] if len(found[1]) >= 2 and re.fullmatch(_SYLLABLE, found[1][-1]) else word


def _spread(word: str) -> str:
    """글에서 띄어 썼어도 맞는 식."""
    if len(word) == 2 and re.fullmatch(_SYLLABLE * 2, word):
        # 두 글자를 아무 데서나 띄우면 '이사' 에 '이 사람' 이 맞는다. 저마다 한 낱말일 때만 본다.
        apart = rf"(?<!{_SYLLABLE}){word[0]}\s+{word[1]}{PARTICLES}?(?!{_SYLLABLE})"
        return f"(?:{word}|{apart})"
    out = re.escape(word[0])
    for at in range(1, len(word)):
        hangul = [re.fullmatch(_SYLLABLE, c) is not None for c in word[at - 1 : at + 1]]
        if all(hangul) and 2 <= at <= len(word) - 2 and len(word) <= MAX_COMPOUND:
            out += rf"{PARTICLES}?"
        out += (r"\s*" if any(hangul) else "") + re.escape(word[at])
    return out


def without_receipt(text: str) -> str:
    return re.sub(RECEIPT, "", text, count=1, flags=re.DOTALL)


def matches(wanted: list[str], text: str) -> list[str]:
    """식마다 text 에서 처음 맞은 부분."""
    found = (re.search(pattern, text, re.IGNORECASE) for pattern in wanted)
    return list(dict.fromkeys(m.group() for m in found if m))


def patterns(text: str) -> list[str]:
    """찾는 말의 낱말마다 하나씩. 모두 맞는 글이 찾는 글이다."""
    words = unicodedata.normalize("NFC", text).lower().split()
    words = [_stem(word.strip(_PUNCTUATION) or word) for word in words[:MAX_WORDS]]
    found = []
    for at, word in enumerate(words):
        if len(word) > 1 or not re.fullmatch(_SYLLABLE, word):
            found.append(_spread(word))
            continue
        # 한 글자는 다른 낱말 속에도 흔하다. 낱말의 처음이거나, 찾는 말처럼 앞 낱말에 바로 이어질 때만 본다.
        before = f"|(?<={re.escape(words[at - 1][-1])})" if at else ""
        found.append(f"(?:(?<!{_SYLLABLE}){before}){word}")
    return list(dict.fromkeys(found))

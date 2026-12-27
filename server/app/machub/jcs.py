"""맥헙이 서명과 봉인에 쓰는 JSON: 엄격한 읽기와 정규형(RFC 8785 의 좁은 프로파일).

정수만 쓰고 소수, 중복 키, 짝 없는 서로게이트는 거부한다. 같은 글을 양쪽이 다르게 읽으면
서명한 내용과 실행한 내용이 달라질 수 있기 때문이다.
"""
from __future__ import annotations

import json
import re
from typing import Any, NoReturn

MAX_DEPTH = 64
MAX_SAFE_INTEGER = 2**53 - 1
# 이보다 긴 정수는 안전한 범위 밖이므로 int() 로 바꿔 보지 않는다.
MAX_INTEGER_CHARS = 17
KEY = re.compile(r"[a-z][a-z0-9_]{0,63}")


class JcsError(ValueError):
    """code 는 맥헙 시험 벡터(jcs-v1.json)의 오류 이름이다."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _integer(text: str) -> int:
    if text == "-0":
        raise JcsError("negative_zero")
    if len(text) > MAX_INTEGER_CHARS or abs(int(text)) > MAX_SAFE_INTEGER:
        raise JcsError("unsafe_integer")
    return int(text)


def _not_integer(_text: str) -> NoReturn:
    raise JcsError("non_integer")


def _constant(_text: str) -> NoReturn:
    raise JcsError("syntax")


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise JcsError("duplicate_key")
    return result


_decoder = json.JSONDecoder(
    object_pairs_hook=_object,
    parse_int=_integer,
    parse_float=_not_integer,
    parse_constant=_constant,
)


def _check(value: Any, depth: int = 0) -> None:
    if isinstance(value, str):
        try:
            value.encode()
        except UnicodeEncodeError:
            raise JcsError("lone_surrogate") from None
    elif isinstance(value, (dict, list)):
        if depth >= MAX_DEPTH:
            raise JcsError("depth_exceeded")
        for item in value.items() if isinstance(value, dict) else value:
            for part in item if isinstance(item, tuple) else (item,):
                _check(part, depth + 1)


def parse(text: str) -> Any:
    try:
        value = _decoder.decode(text)
    except json.JSONDecodeError:
        raise JcsError("syntax") from None
    except RecursionError:
        raise JcsError("depth_exceeded") from None
    _check(value)
    return value


def _check_canonical(value: Any) -> None:
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise JcsError("unsafe_integer")
    elif isinstance(value, list):
        for item in value:
            _check_canonical(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not KEY.fullmatch(key):
                raise JcsError("invalid_key")
            _check_canonical(item)
    else:
        raise JcsError("unsupported_type")


def canonicalize(value: Any) -> str:
    _check(value)
    _check_canonical(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

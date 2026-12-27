"""계산 툴. 모델이 암산한 금액과 날짜는 틀리기 쉬워, 식을 받아 서버가 계산한다.

식은 여기 적은 문법만 읽는다. 파이썬 코드로 실행하지 않는다.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, timedelta
from decimal import (
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    DecimalException,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    Underflow,
    localcontext,
)
from typing import Any

from ..events import utcnow
from ..router import ToolSpec
from ..schemas import RiskLevel
from .memory import DISPLAY_ZONE
from .registry import Tool, ToolError

MAX_EXPRESSIONS = 10
MAX_CHARS = 500
MAX_DIGITS = 30
MAX_DEPTH = 30
MAX_EXPONENT = 10_000
MAX_VALUE = Decimal(10) ** 30
# 답에 적는 소수점 아래 자릿수. 넘으면 반올림하고 '약' 을 붙인다. 아주 작은 값은 0 으로 보이지 않게 더 적는다.
SHOWN_PLACES = 10
MAX_PLACES = 40

_CONTEXT = Context(prec=80, traps=[DivisionByZero, InvalidOperation, Overflow, Underflow])
# 1 / 3 * 3 처럼 나누다 생긴 끝자리 차이는 없는 것으로 본다.
_TINY = Decimal(10) ** -40
_WEEKDAYS = "월화수목금토일"
_SAME_SIGNS = str.maketrans({"×": "*", "÷": "/", "−": "-", "–": "-"})
_TOKEN = re.compile(
    r"\s*(?:(?P<date>(?:19|20|21)\d\d-\d{1,2}-\d{1,2}(?![\d.]))"
    r"|(?P<number>\d{1,3}(?:,\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    r"|(?P<name>[A-Za-z]+)|(?P<sign>\*\*|[-+*/^%(),]))"
)

Value = Decimal | date


def _round(how: str) -> Callable[..., Decimal]:
    def rounded(value: Decimal, places: Decimal = Decimal(0)) -> Decimal:
        if places != int(places) or abs(places) > MAX_DIGITS:
            raise ToolError(f"반올림할 자리는 -{MAX_DIGITS}~{MAX_DIGITS} 사이의 정수로 적으세요")
        step = Decimal(1).scaleb(-int(places))
        near = value.quantize(step, ROUND_HALF_EVEN)
        return near if abs(near - value) <= abs(value) * _TINY else value.quantize(step, how)

    return rounded


_FUNCTIONS: dict[str, tuple[Callable[..., Decimal], int]] = {
    # 이름: (계산, 받을 수 있는 값의 수)
    "sum": (lambda *values: sum(values, Decimal(0)), MAX_CHARS),
    "avg": (lambda *values: sum(values, Decimal(0)) / len(values), MAX_CHARS),
    "round": (_round(ROUND_HALF_UP), 2),
    "floor": (_round(ROUND_FLOOR), 2),
    "ceil": (_round(ROUND_CEILING), 2),
}


class _Reader:
    """식 하나를 왼쪽부터 읽으며 계산한다."""

    def __init__(self, text: str, today: date) -> None:
        self.today = today
        self.tokens: list[tuple[str, str]] = []
        self.at = self.depth = self.calls = 0
        # 방금 읽은 항이 10% 처럼 퍼센트로만 적은 값인지
        self.percent = False
        end = 0
        text = text.rstrip()
        while end < len(text):
            match = _TOKEN.match(text, end)
            if match is None:
                raise ToolError(f"읽을 수 없는 글자가 있습니다: {text[end:].strip()[:10]}")
            self.tokens.append((str(match.lastgroup), match.group(match.lastgroup or 0)))
            end = match.end()

    def take(self, *signs: str) -> str:
        """다음이 signs 가운데 하나면 읽고 넘어간다."""
        kind, text = self.tokens[self.at] if self.at < len(self.tokens) else ("", "")
        if kind != "sign" or text not in signs:
            return ""
        self.at += 1
        return text

    def close(self) -> None:
        if not self.take(")"):
            raise ToolError("괄호를 닫지 않았거나 값 사이에 계산 기호가 없습니다")

    def result(self) -> Value:
        value = self.sums()
        if self.at < len(self.tokens):
            raise ToolError(f"식을 끝까지 읽지 못했습니다: '{self.tokens[self.at][1]}' 앞을 확인하세요")
        return value

    def sums(self) -> Value:
        value = self.products()
        while sign := self.take("+", "-"):
            left_percent = self.percent
            right = self.products()
            if self.percent and not left_percent and value != 1:
                # 계산기마다 뜻이 달라 짐작하지 않는다.
                raise ToolError("'값 + 10%' 는 뜻이 갈립니다. '값 * (1 + 10%)' 처럼 적으세요")
            self.percent = self.percent and left_percent
            value = _add(value, right, sign)
        return value

    def products(self) -> Value:
        value = self.signed()
        while sign := self.take("*", "/"):
            left, right = _number(value), _number(self.signed())
            value = _checked(left * right if sign == "*" else left / right)
            self.percent = False
        return value

    def signed(self) -> Value:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ToolError(f"괄호나 부호가 {MAX_DEPTH}겹을 넘습니다. 식을 나누어 적으세요")
        try:
            if sign := self.take("+", "-"):
                value = _number(self.signed())
                return -value if sign == "-" else value
            self.percent = False
            value = self.single()
            while self.take("%"):
                value, self.percent = _number(value) / 100, True
            if self.take("^", "**"):
                value = _power(_number(value), _number(self.signed()))
                self.percent = False
            return value
        finally:
            self.depth -= 1

    def single(self) -> Value:
        if self.take("("):
            value = self.sums()
            self.close()
            return value
        kind, text = self.tokens[self.at] if self.at < len(self.tokens) else ("", "")
        self.at += 1
        if kind == "date":
            try:
                return date(*map(int, text.split("-")))
            except ValueError:
                raise ToolError(f"없는 날짜입니다: {text}") from None
        if kind == "number":
            if "," in text and self.calls:
                raise ToolError("함수 안의 숫자에는 쉼표를 넣지 말고, 값 사이는 ', ' 로 띄우세요")
            if len(text.replace(",", "").replace(".", "")) > MAX_DIGITS:
                raise ToolError(f"숫자는 {MAX_DIGITS}자리까지 적을 수 있습니다")
            return Decimal(text.replace(",", ""))
        if kind == "name":
            return self.today if text.lower() == "today" else self.function(text.lower())
        raise ToolError(f"'{text}' 앞에 값이 없습니다" if text else "식이 끝나지 않았습니다")

    def function(self, name: str) -> Decimal:
        if name not in _FUNCTIONS or not self.take("("):
            raise ToolError(f"쓸 수 없는 이름입니다: {name[:20]}. 쓸 수 있는 함수: {', '.join(_FUNCTIONS)}")
        calculate, most = _FUNCTIONS[name]
        self.calls += 1
        values = [_number(self.sums())]
        while self.take(","):
            values.append(_number(self.sums()))
        self.close()
        self.calls -= 1
        self.percent = False
        if len(values) > most:
            raise ToolError(f"{name} 에는 값을 {most}개까지 적을 수 있습니다")
        return _checked(calculate(*values))


def _number(value: Value) -> Decimal:
    if isinstance(value, date):
        raise ToolError("날짜는 날짜끼리 빼거나 날수를 더하고 뺄 수만 있습니다")
    return value


def _checked(value: Decimal) -> Decimal:
    if abs(value) > MAX_VALUE:
        raise ToolError("값이 너무 커서 계산하지 않았습니다")
    return value


def _power(base: Decimal, exponent: Decimal) -> Decimal:
    if abs(exponent) > MAX_EXPONENT:
        raise ToolError(f"지수는 {MAX_EXPONENT:,}까지 쓸 수 있습니다")
    return _checked(base**exponent)


def _add(left: Value, right: Value, sign: str) -> Value:
    if isinstance(left, date) and isinstance(right, date):
        if sign == "+":
            raise ToolError("날짜끼리는 더할 수 없습니다")
        return Decimal((left - right).days)
    if isinstance(right, date):
        if sign == "-":
            raise ToolError("수에서 날짜를 뺄 수 없습니다")
        left, right = right, left
    if not isinstance(left, date):
        return _checked(left + _number(right) if sign == "+" else left - _number(right))
    days = _number(right)
    if days != int(days):
        raise ToolError("날짜에는 정수로 된 날수만 더하거나 뺄 수 있습니다")
    try:
        return left + timedelta(days=int(days) if sign == "+" else -int(days))
    except OverflowError:
        raise ToolError("날짜가 계산할 수 있는 범위를 벗어났습니다") from None


def _shown(value: Value) -> str:
    if isinstance(value, date):
        return f"{value.isoformat()} ({_WEEKDAYS[value.weekday()]}요일)"
    places = min(max(SHOWN_PLACES, SHOWN_PLACES - 1 - value.adjusted()), MAX_PLACES)
    near = value.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)
    text = f"{near:,f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    exact = abs(near - value) <= abs(value) * _TINY
    return f"{'' if exact else '약 '}{'0' if text == '-0' else text}"


def calculate(expression: str, today: date) -> str:
    """식 하나의 값을 사람이 읽을 글로 돌려준다. 계산할 수 없으면 까닭을 담은 ToolError 를 던진다."""
    if len(expression) > MAX_CHARS:
        raise ToolError(f"식은 {MAX_CHARS}자까지 적을 수 있습니다. 나누어 적으세요")
    with localcontext(_CONTEXT):
        try:
            return _shown(_Reader(expression.translate(_SAME_SIGNS), today).result())
        except DivisionByZero:
            raise ToolError("0 으로 나눌 수 없습니다") from None
        except DecimalException:
            raise ToolError("계산할 수 없는 식이거나 값이 범위를 벗어났습니다") from None


async def _calculate(arguments: dict[str, Any]) -> str:
    expressions = arguments.get("expressions")
    if (
        not isinstance(expressions, list)
        or not 1 <= len(expressions) <= MAX_EXPRESSIONS
        or not all(isinstance(e, str) and e.strip() for e in expressions)
    ):
        raise ToolError(f"expressions 에는 식을 글로 1~{MAX_EXPRESSIONS}개 적어 주세요")
    today = utcnow().astimezone(DISPLAY_ZONE).date()
    lines = []
    for expression in expressions:
        try:
            lines.append(f"{expression.strip()} = {calculate(expression, today)}")
        except ToolError as exc:
            raise ToolError(f"{expression.strip()[:60]}: {exc}") from None
    return "\n".join(lines)


def build_calculator_tool() -> Tool:
    return Tool(
        spec=ToolSpec(
            name="calculate",
            description=(
                "식을 정확히 계산한다. 돈·비율·날짜 계산은 암산하지 말고 이 툴로 먼저 계산한 뒤 답한다. "
                "필요한 식을 한 번에 모두 적는다. "
                "사칙연산(+ - * /), 거듭제곱(^), 괄호, 퍼센트(20% 는 0.2), sum(값, …), avg(값, …), "
                "round(값, 자리), floor(값, 자리), ceil(값, 자리)를 쓴다. 자리는 소수점 아래 자릿수이고, "
                "10원 단위는 -1, 100원 단위는 -2 이다. "
                "날짜는 YYYY-MM-DD 로 적고 today 는 한국의 오늘이다. '날짜 - 날짜' 는 며칠 차이인지, "
                "'날짜 + 100' 은 100일 뒤의 날짜와 요일을 돌려준다. 날짜만 적으면 요일을 알려 준다."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "expressions": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": MAX_CHARS},
                        "minItems": 1,
                        "maxItems": MAX_EXPRESSIONS,
                        "description": "계산할 식. 단위와 숫자의 쉼표는 뺀다. 예: "
                        '["59000 * (1 - 15%)", "ceil(83000 / 3, -1)", "2027-05-05 - today"]',
                    }
                },
                "required": ["expressions"],
            },
        ),
        risk=RiskLevel.LOW,
        handler=_calculate,
        title="계산",
    )

"""계산 툴. 모델이 암산한 금액과 날짜, 시각은 틀리기 쉬워, 식을 받아 서버가 계산한다.

식은 여기 적은 문법만 읽는다. 파이썬 코드로 실행하지 않는다.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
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
DAY = 24 * 60
# 시각끼리의 차이가 이만큼 크면 하루를 잘못 본 것일 수 있다. 23:50 - 00:10 은 20분 늦은 것일 수 있다.
NEARLY_A_DAY = 18 * 60

_CONTEXT = Context(prec=80, traps=[DivisionByZero, InvalidOperation, Overflow, Underflow])
# 1 / 3 * 3 처럼 나누다 생긴 끝자리 차이는 없는 것으로 본다.
_TINY = Decimal(10) ** -40
_WIDE = Context(prec=200)
_WEEKDAYS = "월화수목금토일"
_SAME_SIGNS = str.maketrans({"×": "*", "÷": "/", "−": "-", "–": "-"})
_TOKEN = re.compile(
    r"\s*(?:(?P<date>[12]\d{3}-\d{1,2}-\d{1,2}(?![\d.]))"
    r"|(?P<clock>\d{1,2}:\d\d(?![\d:.]))|(?P<unit>시간|분)"
    r"|(?P<number>\d{1,3}(?:,\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    r"|(?P<name>[A-Za-z]+)|(?P<sign>\*\*|[-+*/^%(),]))"
)


@dataclass(frozen=True)
class Minutes:
    """분으로 센 시간. clock 이면 그날 0시부터 센 시각이라, 하루를 넘으면 다음 날이다."""

    count: Decimal
    clock: bool = False
    # 시간을 더하거나 빼기 전에 식에 적은 시각
    written: Decimal = Decimal(0)


Value = Decimal | date | Minutes


def _round(how: str) -> Callable[..., Decimal]:
    def rounded(value: Decimal, places: Decimal = Decimal(0)) -> Decimal:
        if places != int(places) or abs(places) > MAX_DIGITS:
            raise ToolError(f"반올림할 자리는 -{MAX_DIGITS}~{MAX_DIGITS} 사이의 정수로 적으세요")
        step = Decimal(1).scaleb(-int(places))
        # 7.4999…9 를 7.5 로 되돌린 뒤 반올림한다.
        return value.quantize(step * _TINY, ROUND_HALF_EVEN, _WIDE).quantize(step, how)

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
        # 날짜 없이 적은 시각을 어느 날로 보았는지
        self.note = ""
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
            left, value = value, _add(value, right, sign)
            if isinstance(left, Minutes) and isinstance(right, Minutes) and left.clock and right.clock:
                value = self.gap(left, right)
        return value

    def gap(self, end: Minutes, start: Minutes) -> Minutes:
        """시각끼리의 차이. 끝 시각은 시작 시각의 식에 적은 시각이 지나고 처음 오는 때로 본다.

        식만으로는 어느 날인지 모를 수 있다. 그럴 때는 어느 날로 보았는지와 다른 날이면 얼마인지도 적는다.
        """
        count = end.count - start.count
        days = 0
        if count < 0:
            # 23:50 - (23:10 + 50분) 은 10분 늦은 것이다. 하루 이상 걸렸으면 몇째 날인지 몰라 도착한 날로 본다.
            days = int(start.count // DAY) - max(int(end.count // DAY), 0)
            if days <= 0 or start.count - start.written < DAY:
                # 23:50 - 24:10 은 24시를 넘겨 적었으니 앞 시각이 그 전날이다. 06:00 - 24:00 은 그날 아침이다.
                late = start.written >= DAY and 2 * count > -DAY
                days = int(end.written < start.written and not late)
        count += days * DAY
        note = _gap_note(count, days, crossed=end.count < DAY <= start.count)
        if note not in self.note:
            self.note += note
        return Minutes(count)

    def products(self) -> Value:
        value = self.signed()
        while sign := self.take("*", "/"):
            value = _multiply(value, self.signed(), sign)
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
            if not 1900 <= int(text[:4]) < 2200:
                raise ToolError(
                    f"날짜는 1900년부터 2199년까지 계산합니다: {text}. 뺄셈이면 '2500 - 10 - 20' 처럼 띄어 적으세요"
                )
            try:
                return date(*map(int, text.split("-")))
            except ValueError:
                raise ToolError(f"없는 날짜입니다: {text}") from None
        if kind == "number":
            if "," in text and self.calls:
                raise ToolError("함수 안의 숫자에는 쉼표를 넣지 말고, 값 사이는 ', ' 로 띄우세요")
            if len(text.replace(",", "").replace(".", "")) > MAX_DIGITS:
                raise ToolError(f"숫자는 {MAX_DIGITS}자리까지 적을 수 있습니다")
            return self.length(Decimal(text.replace(",", "")))
        if kind == "clock":
            hour, minute = map(int, text.split(":"))
            # 24:05 와 25:30 은 다음 날 00:05 와 01:30 이다.
            if minute > 59 or hour > 29:
                raise ToolError(f"없는 시각입니다: {text}")
            clock = Decimal(hour * 60 + minute)
            return Minutes(clock, clock=True, written=clock)
        if kind == "name":
            return self.today if text.lower() == "today" else self.function(text.lower())
        raise ToolError(f"'{text}' 앞에 값이 없습니다" if text else "식이 끝나지 않았습니다")

    def length(self, number: Decimal) -> Value:
        """수 뒤에 시간이나 분이 붙었으면 걸리는 시간으로 읽는다. '1시간 20분' 은 한 값이다."""
        kinds = [kind for kind, _ in self.tokens[self.at : self.at + 3]]
        if kinds[:1] != ["unit"]:
            return number
        unit = self.tokens[self.at][1]
        self.at += 1
        if unit == "분":
            return Minutes(number)
        hours = Minutes(number * 60)
        more = kinds[1:] == ["number", "unit"] and self.tokens[self.at + 1][1] == "분"
        return _add(hours, self.single(), "+") if more else hours

    def function(self, name: str) -> Decimal:
        if name not in _FUNCTIONS or not self.take("("):
            raise ToolError(f"쓸 수 없는 이름입니다: {name[:20]}. 쓸 수 있는 함수: {', '.join(_FUNCTIONS)}")
        if self.take(")"):
            raise ToolError(f"{name} 에 넣을 값이 없습니다. 괄호 안에 값을 적으세요")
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
    if isinstance(value, Minutes):
        raise ToolError("시각이나 시간은 여기에 쓸 수 없습니다. 시간은 + 로 더하고, 수로 바꾸려면 1분이나 1시간으로 나누세요")
    return value


def _checked(value: Decimal) -> Decimal:
    if abs(value) > MAX_VALUE:
        raise ToolError("값이 너무 커서 계산하지 않았습니다")
    return value


def _power(base: Decimal, exponent: Decimal) -> Decimal:
    if abs(exponent) > MAX_EXPONENT:
        raise ToolError(f"지수는 {MAX_EXPONENT:,}까지 쓸 수 있습니다")
    return _checked(base**exponent)


def _multiply(left: Value, right: Value, sign: str) -> Value:
    if any(isinstance(value, Minutes) and value.clock for value in (left, right)):
        raise ToolError("시각은 곱하거나 나눌 수 없습니다. 걸리는 시간은 '1시간 30분' 처럼 적으세요")
    if sign == "/" and isinstance(left, Minutes) and isinstance(right, Minutes):
        return _checked(left.count / right.count)
    if sign == "*" and isinstance(right, Minutes):
        left, right = right, left
    if isinstance(left, Minutes):
        return Minutes(_number(_multiply(left.count, right, sign)))
    left, right = _number(left), _number(right)
    return _checked(left * right if sign == "*" else left / right)


def _gap_note(count: Decimal, days: int, crossed: bool) -> str:
    """시각끼리의 차이에 붙일 말. 앞 시각을 며칠 뒤로 보았는지와, 다른 날이면 얼마인지."""
    # 모델이 -10분 을 10분 남은 것으로 읽은 일이 있어 늦었다는 것을 말로도 적는다.
    parts = [f"뒤 시각이 {_shown_minutes(Minutes(-count))} 늦음"] if count < 0 else []
    other = count - DAY if NEARLY_A_DAY <= count < 2 * DAY else None
    if days > 1:
        parts.append(f"앞 시각을 {days:,}일 뒤로 계산")
        other_day = "하루 앞이면"
    elif days:
        parts.append("자정을 넘긴 것으로 계산")
        other_day = "같은 날이면"
    elif count >= DAY:
        parts.append("하루 이상 벌어진 것으로 계산")
        other_day = "하루를 빼면"
    elif count >= NEARLY_A_DAY:
        parts.append("같은 날로 계산")
        other_day = "뒤 시각이 다음 날이면"
    elif count < 0 and crossed:
        parts.append("앞 시각을 출발한 날로 계산")
        other_day, other = "다음 날이면", count + DAY
    if other is not None:
        parts.append(f"{other_day} {_shown_minutes(Minutes(abs(other)))}{' 늦음' if other < 0 else ''}")
    return f" ({'. '.join(parts)})" if parts else ""


def _add_minutes(left: Value, right: Value, sign: str) -> Minutes:
    if not isinstance(left, Minutes) or not isinstance(right, Minutes):
        raise ToolError("시각과 시간에는 '35분', '1시간 20분' 처럼 단위를 적은 시간만 더하거나 뺄 수 있습니다")
    if sign == "+" and left.clock and right.clock:
        raise ToolError("시각끼리는 더할 수 없습니다. 걸리는 시간은 '1시간 30분' 처럼 적으세요")
    if sign == "-" and right.clock and not left.clock:
        raise ToolError("걸리는 시간에서 시각을 뺄 수 없습니다")
    count = left.count + right.count if sign == "+" else left.count - right.count
    # 걸리는 시간의 written 은 0 이라, 더하면 시각 쪽의 것이 남는다.
    return Minutes(_checked(count), left.clock != right.clock, left.written + right.written)


def _add(left: Value, right: Value, sign: str) -> Value:
    if isinstance(left, Minutes) or isinstance(right, Minutes):
        return _add_minutes(left, right, sign)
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


def _near(value: Decimal, places: int) -> tuple[Decimal, str]:
    """소수점 아래 places 자리로 맞춘 값과, 그러느라 값이 달라졌으면 붙일 '약'."""
    near = value.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)
    return near, "" if abs(near - value) <= abs(value) * _TINY else "약 "


def _plain(value: Decimal) -> str:
    text = f"{value:,f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _shown_minutes(value: Minutes) -> str:
    near, about = _near(value.count, 0 if value.clock else 2)
    if not value.clock:
        hours, minutes = divmod(abs(near), 60)
        parts = [f"{hours:,f}시간"] * (hours > 0) + [f"{_plain(minutes)}분"] * (minutes > 0)
        return f"{about}{'-' if near < 0 else ''}{' '.join(parts) or '0분'}"
    minutes = near % DAY
    minutes += DAY if minutes < 0 else 0
    days = (near - minutes) / DAY
    names = {0: "", 1: " (다음 날)", -1: " (전날)"}
    day = names.get(int(days), f" ({abs(days):,f}일 {'뒤' if days > 0 else '전'})")
    return f"{about}{int(minutes) // 60:02}:{int(minutes) % 60:02}{day}"


def _shown(value: Value) -> str:
    if isinstance(value, date):
        return f"{value.isoformat()} ({_WEEKDAYS[value.weekday()]}요일)"
    if isinstance(value, Minutes):
        return _shown_minutes(value)
    places = min(max(SHOWN_PLACES, SHOWN_PLACES - 1 - value.adjusted()), MAX_PLACES)
    near, about = _near(value, places)
    return about + _plain(near)


def calculate(expression: str, today: date) -> str:
    """식 하나의 값을 사람이 읽을 글로 돌려준다. 계산할 수 없으면 까닭을 담은 ToolError 를 던진다."""
    if len(expression) > MAX_CHARS:
        raise ToolError(f"식은 {MAX_CHARS}자까지 적을 수 있습니다. 나누어 적으세요")
    with localcontext(_CONTEXT):
        try:
            reader = _Reader(expression.translate(_SAME_SIGNS), today)
            return _shown(reader.result()) + reader.note
        except DivisionByZero:
            raise ToolError("0 으로 나눌 수 없습니다") from None
        except DecimalException:
            raise ToolError("계산할 수 없는 식이거나 값이 범위를 벗어났습니다") from None


# 묻지 않은 비교는 계산하지 않고 덧붙이다가 틀린다. 시스템 프롬프트에 두면 계산하지 않은 답에도 닿아 결과 끝에 둔다.
ONLY_ASKED = (
    "(묻지 않은 수나 비교(가장 큰 것, 남거나 모자라는 값, 몇 시까지면 되는지)는 답에 덧붙이지 않는다. "
    "꼭 필요하면 이 툴로 계산한 것만 적는다.)"
)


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
    return "\n".join((*lines, ONLY_ASKED))


def build_calculator_tool() -> Tool:
    return Tool(
        spec=ToolSpec(
            name="calculate",
            description=(
                "식을 정확히 계산한다. 돈·비율·날짜·시각 계산은 암산하지 말고 이 툴로 먼저 계산한 뒤 답한다. "
                "이미 아는 요일이나 한 번에 끝나는 쉬운 셈은 바로 답한다. "
                "필요한 식을 한 번에 모두 적는다. "
                "사칙연산(+ - * /), 거듭제곱(^), 괄호, 퍼센트(20% 는 0.2), sum(값, …), avg(값, …), "
                "round(값, 자리), floor(값, 자리), ceil(값, 자리)를 쓴다. 자리는 소수점 아래 자릿수이고, "
                "10원 단위는 -1, 100원 단위는 -2 이다. "
                "날짜는 YYYY-MM-DD 로 적고 today 는 한국의 오늘이다. '날짜 - 날짜' 는 며칠 차이인지, "
                "'날짜 + 100' 은 100일 뒤의 날짜와 요일을 돌려준다. 날짜만 적으면 요일을 알려 준다. "
                "시각은 24시간으로 HH:MM, 걸리는 시간은 35분이나 1시간 20분처럼 적는다. "
                "'11:00 + 35분' 은 시각을, '19:10 - 11:20' 은 걸린 시간을 돌려준다. "
                "'06:30 - 23:50' 처럼 앞 시각이 이르면 다음 날로 본다. "
                "늦는지 볼 때는 '출발 + 걸리는 시간' 으로 도착 시각을, '약속 - (출발 + 걸리는 시간)' 으로 남는 시간을 "
                "함께 계산한다. 음수면 그만큼 늦는다. "
                "걸린 시간에 시급을 곱할 때는 '(18:00 - 09:00) / 1시간 * 12000' 처럼 적는다."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "expressions": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": MAX_CHARS},
                        "minItems": 1,
                        "maxItems": MAX_EXPRESSIONS,
                        "description": "계산할 식. 돈의 단위와 숫자의 쉼표는 뺀다. 예: "
                        '["59000 * (1 - 15%)", "ceil(83000 / 3, -1)", "2027-05-05 - today", '
                        '"14:20 - 50분"]',
                    }
                },
                "required": ["expressions"],
            },
        ),
        risk=RiskLevel.LOW,
        handler=_calculate,
        title="계산",
    )

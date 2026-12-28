"""답에 적은 합계가 바로 옆에 적은 값들을 더한 것과 맞는지 본다.

모델은 "약 120만 원 (생활비 52.5만 + 원룸 81만~140만)" 처럼 제 근거보다 적은 합계를 적고, 그 합계로 순위와 결론까지 정한다.
표의 한 칸이나 한 문장 안에 합계와 '+', '×' 로 이은 돈이 함께 있을 때만 더해 본다. 맞는 말을 의심하면 답이 나빠지므로, 더하지 않는
말(별도, 할인)이 있거나 무엇의 합계인지 확실하지 않으면 보지 않는다.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from itertools import product
from math import prod

# 반올림해 적은 것으로 보는 차이
CLOSE = 0.02
# 합계의 끝자리에 맞춰 반올림한 값이면 이만큼까지 봐준다. 133.5만 을 130만 이라고 적기도 한다.
ROUNDED = 0.05
SHOWN_SUMS = 5
OFF = "⚠️ 옆에 적은 값만 더하면 합계와 다릅니다: {}"

_SCALES = {"억": 1e8, "천만": 1e7, "백만": 1e6, "십만": 1e5, "만": 1e4, "천": 1e3, "백": 1e2}
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_SCALE = r"(?:억|천만|백만|십만|만|천|백)"
_SIGNS = {"$": "달러", "₩": "원", "€": "유로", "¥": "엔", "£": "파운드", "KRW": "원", "USD": "달러", "EUR": "유로", "JPY": "엔"}
_CURRENCY = r"(?:원|달러|유로|엔|위안|바트|페소|링깃|루피아|파운드|KRW|USD|EUR|JPY)"
_MONEY = re.compile(
    rf"(?<![\d.,A-WYZa-wyz])(?P<sign>[$₩€¥£])?\s?(?P<first>{_NUMBER})(?:\s?(?P<scale>{_SCALE})(?P<rest>(?:\s?{_NUMBER}\s?{_SCALE})*"
    rf"(?:\s?{_NUMBER}(?=\s?원))?))?(?P<unit>\s?{_CURRENCY})?(?P<count>\s?%|(?<=\d)\s?[가-힣A-Za-z]+)?"
)
_PIECE = re.compile(rf"({_NUMBER})\s?({_SCALE})?")
_WORDS = re.compile(r"[\s가-힣A-Za-z]*")
_TO = re.compile(r"\s*(?:원|달러)?\s*[~∼〜–—-]\s*(?:약\s*)?")
_TIMES = re.compile(r"[×✕*]|(?<![A-Za-z])[xX](?![A-Za-z])")
_TOTAL = re.compile(r"총|합계|합산|합쳐|합치|합하|합해|더하|더해|도합|모두|전부|다\s?해서")
_ABOUT = re.compile(r"(?:약|대략|추정)\s*$")
_ROUGHLY = re.compile(r"\s*(?:정도|안팎|내외|가량|쯤|수준)")
_EQUALS = re.compile(r"[=≈≒]")
# 합계 뒤에서 값들을 늘어놓기 시작하는 말과, 값들 뒤에서 합계를 말하기 시작하는 말
_LISTS = re.compile(r"\s*(?:정도|가량|쯤|수준|안팎)?\s*(?:은|는|이|가|[:：,→]|[—–-]\s)")
_ADDS_UP = re.compile(r"\s*(?:정도|가량|쯤)?\s*(?:으로|로|이면|이라)\s*(?:약|대략)?\s*")
_BEFORE_LIST = re.compile(r"\s*(?:정도|안팎|수준|내외|가량|쯤|선)?(?:입니다|이에요|예요|이고|으로|로)?\s*")

# 더하는 것이 아니거나, 적은 값이 전부가 아니라는 말
_NOT_ADDED = re.compile(
    r"별도|할인|쿠폰|환급|환불|공제|차감|적립|캐시백|미포함|빼면|빼고|뺀|정가|보증금|지원금|보조금|이상|최소|부터|최대|까지|"
    r"인당|명당|박당|나누|나눠|나눈|절반|평균|환산|씩|각각|보다|대비|차이|예산|한도|잔액|월급|연봉|소득|남는|남습|남아|모자라|부족|초과|"
    r"틀[린렸리]|잘못|어긋|맞지 않|실제로는|적혀|써\s?있|(?:^|\s)등(?=[\s,.)]|$)|[%✗]"
)
_LEFT_OUT = re.compile(r"제외")
_INCLUDED = re.compile(r"포함")
# 이런 말이 있으면 값들에 곱하거나 나눴을 수 있는 수
_PER = (
    (re.compile(r"1인|한\s?(?:사람|명)"), range(2, 11)),
    (re.compile(r"하루|매일|1일|1박"), (*range(2, 11), 28, 29, 30, 31)),
    (re.compile(r"주당|매주"), (4, 52)),
    (re.compile(r"연간|1년|매년"), (12, 52, 365)),
)
_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.DOTALL)
_HIDDEN = re.compile(r"\]\([^)\n]*\)|https?://\S+|~~[^~\n]+~~|^[ \t]*>.*$|\"[^\"\n]*\"|“[^”\n]*”", re.MULTILINE)
_BOLD = re.compile(r"\*{2,}|__+|(?<![\d가-힣)\s])\*|\*(?![\d\s])|(?<!\S)\*(?=\S)")
_INNER = re.compile(r"[(（\[]([^()（）\[\]]*)[)）\]]")
_ENDS = re.compile(r"[.!?](?=\s|$)|;")
MAX_LABEL = 40
# 이보다 긴 칸이나 문장은 사람이 읽을 글이 아니라 보지 않는다.
MAX_PART = 1_000
SAID_MAX_CHARS = 200


@dataclass(frozen=True)
class _Amount:
    """글에 적힌 수나 범위 하나."""

    low: float
    high: float
    start: int
    end: int
    # 원, 달러. 적지 않았으면 비운다.
    currency: str = ""
    # 만, 억. 적지 않았으면 1
    scale: float = 1
    # 3박, 2인
    counts: bool = False
    # 값 앞에 적은 수. "3박 36만" 의 3
    near: tuple[float, ...] = ()

    @property
    def is_money(self) -> bool:
        return bool(self.currency) or self.scale > 1


@dataclass(frozen=True)
class WrongSum:
    """적힌 값들을 더한 것과 다른 합계."""

    # '약' 은 들어 있지 않다.
    total: str
    # 합계와 값들이 있는 곳의 글
    said: str
    right: str
    # 합계라는 것이 분명해 사용자에게 알려도 되는지
    sure: bool


@dataclass
class _Sum:
    """더하기나 곱하기로 이은 값들."""

    terms: list[list[_Amount]] = field(default_factory=lambda: [[]])

    @property
    def amounts(self) -> list[_Amount]:
        return [one for term in self.terms for one in term]

    @property
    def start(self) -> int:
        return self.terms[0][0].start

    @property
    def end(self) -> int:
        return self.terms[-1][-1].end


def _blank(text: str) -> str:
    return re.sub(r"[^\n|]", " ", text)


def _value(found: re.Match[str]) -> tuple[float, float]:
    """적힌 수와, 가장 큰 자리(만, 억)."""
    value = scale = 0.0
    for number, unit in _PIECE.findall(f"{found['first']}{found['scale'] or ''}{found['rest'] or ''}"):
        size = _SCALES.get(unit, 1.0)
        value += float(number.replace(",", "")) * size
        scale = max(scale, size)
    return value, scale


def _amounts(text: str) -> list[_Amount]:
    found: list[_Amount] = []
    for one in _MONEY.finditer(text):
        value, scale = _value(one)
        currency = _SIGNS.get(one["sign"] or "", "") or (one["unit"] or "").strip()
        currency = _SIGNS.get(currency, currency)
        counts = bool(one["count"]) and not currency and scale == 1
        end = one.end() if counts else one.end("unit") if one["unit"] else one.end("rest" if one["rest"] else "scale" if one["scale"] else "first")
        start = one.start("sign") if one["sign"] else one.start("first")
        found.append(_Amount(value, value, start, end, currency, scale, counts))
    return _with_ranges(text, found)


def _with_ranges(text: str, found: list[_Amount]) -> list[_Amount]:
    joined: list[_Amount] = []
    for one in found:
        last = joined[-1] if joined else None
        if last and last.low == last.high and _TO.fullmatch(text, last.end, one.start) and last.counts <= one.counts:
            # "81~140만" 의 81 은 81만 이다.
            for low in dict.fromkeys((last.low * one.scale if last.scale == 1 else last.low, last.low)):
                if low <= one.high:
                    joined[-1] = replace(one, low=low, start=last.start, currency=one.currency or last.currency)
                    break
            else:
                joined.append(one)
            continue
        joined.append(one)
    kept: list[_Amount] = []
    near: tuple[float, ...] = ()
    for one, after in zip(joined, [*joined[1:], None], strict=False):
        between = text[one.end : after.start] if after else ""
        if one.counts and after and after.is_money and _WORDS.fullmatch(between) and not _TIMES.search(between):
            near = (*near, one.high)
            continue
        kept.append(replace(one, near=near))
        near = ()
    return kept


def _sums(text: str, amounts: list[_Amount]) -> list[_Sum]:
    """'+' 나 '×' 로 이은 것들."""
    found: list[_Sum] = []
    linked = False
    for one, after in zip(amounts, amounts[1:], strict=False):
        gap = text[one.end : after.start]
        plus, times = gap.count("+"), len(_TIMES.findall(gap))
        # "식사 10만, B 코스면 +5만" 은 이어서 더한 것이 아니다.
        if plus + times != 1 or len(gap) > MAX_LABEL or re.search(r"[=≈≒(),]", gap):
            linked = False
            continue
        if not linked:
            found.append(_Sum([[one]]))
        linked = True
        if plus:
            found[-1].terms.append([after])
        else:
            found[-1].terms[-1].append(after)
    return found


def _added(terms: list[list[_Amount]], total: _Amount) -> tuple[float, float] | None:
    """더한 값. 무엇을 더한 것인지 알 수 없으면 None."""
    amounts = [one for term in terms for one in term]
    currencies = {one.currency for one in (*amounts, total) if one.currency}
    if len(currencies) > 1:
        return None
    low = high = 0.0
    bare = [not any(one.is_money for one in term) for term in terms]
    if any(bare) and not all(bare):
        return None
    for term in terms:
        money = [one for one in term if one.is_money] or [one for one in term if not one.counts]
        if len(money) != 1:
            return None
        size = 1.0
        if all(bare):
            # "1+1 행사" 는 더한 돈이 아니다.
            if min(one.low for one in money) < 10:
                return None
            size = total.scale if money[0].high < 10_000 else 1.0
        times = prod(one.high for one in term if one is not money[0])
        low, high = low + money[0].low * size * times, high + money[0].high * size * times
    return low, high


def _near(written: float, right: float, about: bool) -> bool:
    gap = abs(written - right)
    if gap <= CLOSE * max(written, right) or not about:
        return gap <= CLOSE * max(written, right)
    digits = f"{written:.0f}"
    place = 10 ** (len(digits) - len(digits.rstrip("0")))
    return gap <= ROUNDED * max(written, right) and int(right / place + 0.5) * place == int(written)


def _fits(total: _Amount, low: float, high: float, about: bool) -> bool:
    """합계가 더한 값과 맞는지. about 은 '약' 이라고 적었는지이다."""
    if total.low < total.high:
        if low == high:
            return total.low * (1 - CLOSE) <= low <= total.high * (1 + CLOSE)
        return _near(total.low, low, True) and _near(total.high, high, True)
    return low <= total.low <= high or _near(total.low, low, about) or _near(total.low, high, about)


def _may_fit(text: str, total: _Amount, one: _Sum, low: float, high: float) -> bool:
    """몇 명이나 며칠로 곱하거나 나눈 값일 수 있는지. "3박 12만" 은 하루 값일 수도 있다."""
    counts = {x.high for x in _amounts(text) if x.counts and x.high > 1} | {n for x in (total, *one.amounts) for n in x.near if n > 1}
    if low == high:
        counts.update(n for word, usual in _PER if word.search(text) for n in usual)
    if any(_fits(total, low * n, high * n, False) or _fits(total, low / n, high / n, False) for n in counts):
        return True
    choices = [(1.0, *term[0].near) if len(term) == 1 else (1.0,) for term in one.terms]
    for times in product(*choices) if prod(map(len, choices)) <= 64 else ():
        scaled = [[replace(x, low=x.low * n, high=x.high * n) for x in term] for term, n in zip(one.terms, times, strict=True)]
        right = _added(scaled, total)
        if right and _fits(total, *right, False):
            return True
    return False


def _is_written(text: str, total: _Amount, one: _Sum, low: float, high: float) -> bool:
    """더한 값도 적어, 합계와 다르다고 이미 알려 주는 말인지. "총 1,000달러, 약 138만 원 (600 + 400)" 은 앞의 합계이다."""
    used = {x.start for x in one.amounts}
    sizes = (1.0,) if any(x.is_money for x in one.amounts) else (1.0, total.scale)
    return any(
        x.start not in used and (x.low, x.high) == (low / size, high / size) for x in _amounts(text) for size in sizes
    )


def _written(value: float) -> str:
    text = f"{value:,.2f}"
    return text.rstrip("0").rstrip(".")


def _show(low: float, high: float, total: str, scale: float) -> str:
    """맞는 합계를 답에 적힌 모양으로."""
    unit = re.search(rf"\s?{_CURRENCY}$", total)
    sign = total[0] if total[0] in _SIGNS else ""

    def one(value: float) -> str:
        if scale < 1e4 or value < 1e4 or abs(value - round(value, -3)) > value * 0.0005:
            return sign + _written(value)
        hundred_million, rest = divmod(round(value / 1e4, 1), 1e4)
        return " ".join(
            filter(None, [f"{hundred_million:.0f}억" if hundred_million else "", f"{_written(rest)}만" if rest else ""])
        )

    return "~".join(dict.fromkeys(map(one, (low, high)))) + (unit[0] if unit else "")


def _parts(answer: str) -> Iterator[tuple[int, int, str]]:
    """표의 칸과 문장의 자리, 그 칸의 제목."""
    at = 0
    titles: list[str] = []
    for line in answer.split("\n"):
        if line.lstrip().startswith("|"):
            edges = [m.start() for m in re.finditer(r"(?<!\\)\|", line)] + [len(line)]
            cells = [(a + 1, b) for a, b in zip(edges, edges[1:], strict=False)]
            titles = titles or [line[a:b] for a, b in cells]
            for number, (a, b) in enumerate(cells):
                yield at + a, at + b, titles[number] if number < len(titles) else ""
        else:
            titles = []
            start = 0
            for end in [*(m.end() for m in _ENDS.finditer(line)), len(line)]:
                yield at + start, at + end, ""
                start = end
        at += len(line) + 1


def find_wrong_sums(answer: str) -> tuple[WrongSum, ...]:
    """적힌 값들을 더한 것과 어긋나는 합계."""
    if not re.search(r"\d", answer) or not re.search(r"[+×✕*xX]", answer):
        return ()
    shown = _CODE.sub(lambda m: _blank(m[0]), answer)
    shown = _BOLD.sub(lambda m: _blank(m[0]), _HIDDEN.sub(lambda m: _blank(m[0]), shown)).replace("＋", "+")
    found: dict[int, WrongSum] = {}
    for start, end, title in _parts(shown):
        part = shown[start:end]
        if len(part) <= MAX_PART and ("+" in part or _TIMES.search(part)):
            for total, right, sure in _wrong_in(part, title):
                said = " ".join(answer[start:end].split()).strip("*|- ")[:SAID_MAX_CHARS]
                text = answer[start + total.start : start + total.end]
                found.setdefault(start + total.start, WrongSum(text, said, _show(*right, text, total.scale), sure))
    return tuple(found[a] for a in sorted(found))


def _wrong_in(part: str, title: str) -> Iterator[tuple[_Amount, tuple[float, float], bool]]:
    """안쪽 괄호부터 보고, 본 괄호는 지운다."""
    whole = part
    while inner := _INNER.search(part):
        before = _amounts(part[: inner.start()])
        if before and _BEFORE_LIST.fullmatch(part, before[-1].end, inner.start()):
            yield from _check_list(whole, part, before[-1], inner, title)
        # "(임대 제외) 52.5만" 은 그 값의 이름이고, "52.5만(세금 제외)" 는 더할 값이 달라진다는 말이다.
        names = re.match(r"\s*약?\s*\d", part[inner.end() :])
        odd = not names and (_NOT_ADDED.search(inner[1]) or _LEFT_OUT.search(inner[1]))
        part = part[: inner.start()] + ("✗" if odd else " ") * len(inner[0]) + part[inner.end() :]
    amounts = _amounts(part)
    for one in _sums(part, amounts):
        used = {x.start for x in one.amounts}
        before = [x for x in amounts if x.end <= one.start and x.start not in used]
        after = [x for x in amounts if x.start >= one.end]
        for total, explicit in _totals(part, one, before, after, title):
            yield from _judge(whole, part, one, total, (0, len(part)), explicit, title)


def _check_list(
    whole: str, part: str, total: _Amount, inner: re.Match[str], title: str
) -> Iterator[tuple[_Amount, tuple[float, float], bool]]:
    """ "합계 (값 + 값)" """
    text = _blank(part[: inner.start(1)]) + inner[1]
    amounts = _amounts(text)
    sums = _sums(text, amounts)
    if len(sums) != 1 or len(sums[0].amounts) != len(amounts) or inner[1].lstrip().startswith("+"):
        return
    yield from _judge(whole, part, sums[0], total, inner.span(1), False, title)


def _totals(
    part: str, one: _Sum, before: list[_Amount], after: list[_Amount], title: str
) -> Iterator[tuple[_Amount, bool]]:
    """괄호 없이 적은 합계. 등호가 있거나, 합계라는 말이 있을 때만 본다."""
    if after:
        gap = part[one.end : after[0].start]
        rest = part[after[0].end :]
        starts_another = len(after) > 1 and re.match(r"[^=,.\d]*[+×]", rest)
        if not starts_another and "+" not in gap and len(gap) <= MAX_LABEL:
            if _EQUALS.search(gap) or _TOTAL.search(gap) and not re.search(r"고\s|지만|는데", gap):
                yield after[0], True
            elif _ADDS_UP.fullmatch(gap) and not re.match(r"\s*(?:안|이내|이하|미만)", rest):
                yield after[0], False
    if before:
        gap = part[before[-1].end : one.start]
        if len(gap) <= MAX_LABEL and "+" not in gap:
            named = _TOTAL.search(part[max(0, before[-1].start - 15) : before[-1].start])
            if _EQUALS.search(gap) or named and _LISTS.match(gap):
                yield before[-1], True


def _judge(
    whole: str, part: str, one: _Sum, total: _Amount, span: tuple[int, int], explicit: bool, title: str
) -> Iterator[tuple[_Amount, tuple[float, float], bool]]:
    right = _added(one.terms, total)
    money = any(x.is_money for x in (total, *one.amounts)) or re.search(_CURRENCY, title)
    about = bool(_ABOUT.search(part[: total.start]) or _ROUGHLY.match(part, total.end))
    if right is None or total.counts or not money or _fits(total, *right, about):
        return
    if _may_fit(whole, total, one, *right) or _is_written(whole, total, one, *right):
        return
    if re.search(r"[\d원만억천]\s*[-−–]\s*$", part[: one.start]):
        return  # 100만 - 30만 + 5만
    text = part
    # 값 앞의 "임대 제외", "조식 포함" 은 그 값의 이름이다.
    starts = [span[0] if span[0] else one.start - MAX_LABEL, *(term[-1].end for term in one.terms)]
    for begin, term in zip(starts, one.terms, strict=False):
        begin = max(begin, total.end if total.end <= one.start else 0, 0)
        label = text[begin : term[0].start]
        text = text[:begin] + _LEFT_OUT.sub("  ", _INCLUDED.sub("  ", label)) + text[term[0].start :]
    if _NOT_ADDED.search(text) or _LEFT_OUT.search(text) or "+" in text[one.end : span[1]].split(")")[0]:
        return
    if right[1] < total.low and _INCLUDED.search(text):
        return
    named = explicit or bool(_TOTAL.search(f"{title} {part[max(0, total.start - 15) : total.start]}"))
    if right[1] < total.low and not named:
        # "월세 70만 원 (관리비 10만 + 주차 5만)" 은 합계가 아니다.
        if about:
            yield total, right, False
        return
    yield total, right, True


def note(sums: tuple[WrongSum, ...]) -> str:
    """모델에 보낼 확인 요청의 한 줄."""
    wrong = "\n".join(f"  · {one.said} → 옆에 적은 값을 더하면 {one.right}" for one in sums)
    return (
        f"- 합계가 답에 적은 값을 더한 것과 다르다.\n{wrong}\n  잘못 더했으면 합계를 더한 값으로 고친다(따로 적은 값이 틀렸으면 "
        "그 값을 고치고, 빠뜨린 것이 있으면 그것도 적는다). 답의 다른 곳에 적은 같은 합계와, 그 합계로 정한 순위, '저렴하다' 같은 "
        "평가, 결론도 새 합계에 맞게 고친다. 나머지 내용과 표의 모양은 그대로 둔다. 몇 명, 몇 달, 몇 개를 곱했거나 할인이나 덤이 들어간 "
        "맞는 합계이면 고치지 말고 그 말을 옆에 적는다. 사용자가 준 글을 옮긴 합계이면 적힌 값을 그대로 두고, 원래 그렇게 적혀 "
        "있으며 더하면 얼마인지 밝힌다."
    )


def warning(sums: tuple[WrongSum, ...], answer: str) -> str:
    """다시 써도 어긋난 합계를 답 끝에 알리는 말. 무엇을 곱하거나 뺀 맞는 합계일 수 있어 답의 숫자는 바꾸지 않는다."""
    # "더하면 530만 원이라 적힌 값과 다릅니다" 라고 답이 이미 알렸으면 되풀이하지 않는다.
    told = "".join(re.findall(r"(?:더하|더한|합치|합은|합이)[^\n]{0,60}", answer)).replace(" ", "")
    off = [
        f"{one.total} (더하면 {one.right})" for one in sums if one.sure and one.right.replace(" ", "") not in told
    ]
    off = list(dict.fromkeys(off))
    more = f" 외 {len(off) - SHOWN_SUMS}곳" if len(off) > SHOWN_SUMS else ""
    return OFF.format(", ".join(off[:SHOWN_SUMS]) + more) if off else ""

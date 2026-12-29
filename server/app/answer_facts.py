"""끝낸 답의 사실을 답 안의 표, 이번에 읽은 자료와 맞춰 본다.

모델은 제 표에 18분인 곳이 있는데 20분인 곳을 "가장 가깝다" 고 하거나, 읽은 글에 없는 "매운 음식 없이 나옵니다" 를 덧붙인다.
여기서는 의심 가는 문장만 찾고(find_suspects), 어떻게 고칠지는 모델에 한 번 묻는다(question). 답을 통째로 다시 쓰게 하면 맞는
말까지 거둬들이기도 해서, 그 문장만 받아 그 자리만 바꾼다(mend).

맞는 말을 의심하면 답이 나빠지므로, 확실하지 않으면 놓치는 쪽을 고른다. "가장" 은 견준 것이 표나 목록 전체일 때만 보고, 사용자가
써 달라고 한 글과 따온 글은 보지 않는다.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from itertools import dropwhile, islice, pairwise

_CODE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)|https?://\S+")
_WORD = re.compile(r"[0-9A-Za-z가-힣]+")
# "무료입니다.", "**무료입니다**.", "**무료입니다.**"
_SENTENCE_END = re.compile(r"(?<=[가-힣)\]])[*_]*[.!?]+[*_)]*(?=\s|$)")
# "Dr. Kim", "at 3 p.m. today" 의 점은 문장의 끝이 아니다.
_ENGLISH_END = re.compile(r"(?<=[a-z0-9)\]가-힣]{2})[*_]*[.!?]+[*_)]*(?=\s{1,5}\W{0,5}[A-Z]|\s*$)")
_ROW = re.compile(r"^\s*\|.*\|\s*$")
_RULE = re.compile(r"^[\s|:-]+$")
# "- **스테이 세모정원**: ...", "**⑤ 파라다이스시티** — ...", "1. 다온뜰: ..."
_LEAD = re.compile(
    r"^\s*(?:(?:[-*•]|\d+[.)])\s+)?\*\*([^*]{2,60})\*\*|^\s*(?:[-*•]|\d+[.)])\s+([^:：—–*]{2,30}?)\s*[:：—–]\s"
)
# 고쳐 쓸 때 그대로 둘 줄머리. 이름 뒤에 : 이나 — 가 없으면 "**주차 2시간 무료**로 …" 처럼 문장의 앞부분일 수 있다.
_KEPT = re.compile(
    r"\s*(?:>\s*)*(?:(?:[-*•]|\d+[.)])\s+(?:[^:：—*]{2,30}?\s*[:：—]\s+)?)?"
    r"(?:\*\*[^*]{2,60}\*\*\s*[:：—–]\s*|\*\*[^*]{2,60}[:：]\*\*\s*)?"
)
_UNKNOWN = re.compile(r"미확인|확인\s?(?:못|필요|불가|안)|알 수 없|문의")

# 길이를 정해 두어야 숫자만 이어진 긴 글에서 느려지지 않는다.
_HOURS = re.compile(
    r"(?<!\d)(\d{1,3})\s?시간(?:\s?(\d{1,2})\s?분)?|(?<!\d)(\d{1,3})\s?분(?![의기량위류야])"
)
_NUMBER = r"(?:\d{1,3}(?:,\d{3}){1,3}|\d{1,9})"
_WON = re.compile(
    rf"(?<![\d,.])({_NUMBER}(?:\.\d{{1,2}})?)\s?(만)?\s?(?:({_NUMBER})\s?(천)?)?\s?(?:원|(?=[~∼–-]))"
)
_WAY = r"(차로|자가용|자차|도보|걸어서)"
_TRIP = re.compile(
    rf"{_WAY}\S{{0,2}}\s(?:이동\s)?(?:약\s?)?(?:{_HOURS.pattern})|()(?:{_HOURS.pattern})\s?거리"
)
_FEE = re.compile(rf"(1박|1인|한\s?사람|한\s?명)(?:당|에)?\s?(?:약\s?)?{_WON.pattern}")


def _minutes(text: str) -> list[float]:
    return [int(h or 0) * 60 + int(m or only or 0) for h, m, only in _HOURS.findall(text)]


def _won(text: str) -> list[float]:
    found = []
    for amount, ten, rest, thousand in _WON.findall(text):
        won = float(amount.replace(",", "") or 0) * (10_000 if ten else 1)
        found.append(won + float(rest.replace(",", "") or 0) * (1_000 if thousand else 1) if rest else won)
    return [won for won in found if won >= 1_000]


def _show_minutes(value: float) -> str:
    hours, rest = divmod(int(value), 60)
    return " ".join([*([f"{hours}시간"] if hours else []), *([f"{rest}분"] if rest or not hours else [])])


@dataclass(frozen=True)
class _Measure:
    """"가장" 이라고 말하는 것 하나."""

    # 표에서 이 값이 적힌 칸의 이름
    column: re.Pattern[str]
    read: Callable[[str], list[float]]
    show: Callable[[float], str]
    # 작은 것부터, 큰 것부터 늘어놓을 때의 말
    order: tuple[str, str]
    # 목록에서 이 값이 적힌 곳. 첫 묶음이 같은 것끼리만 견준다(1인과 1박, 도보와 자가용).
    listed: re.Pattern[str]
    least: re.Pattern[str]
    most: re.Pattern[str]


def _claims(own: str, noun: str, amount: str) -> re.Pattern[str]:
    """ "가장 가깝고", "이동 부담이 가장 적고" """
    top = r"(?:가장|제일)\s*"
    return re.compile(rf"{top}(?:{own})|(?<![가-힣])(?:{noun})\S{{0,2}}\s+{top}(?:{amount})")


_LITTLE, _MUCH = r"낮[은다고아습]|적[은고어습]|짧[은다고아습]", r"높[은다고아습]|많[은다고아습]|길[고다어]|긴\s"
_TRIP_NOUN, _FEE_NOUN = r"거리|이동(?:\s?(?:시간|거리|부담))?|소요\s?시간", r"요금|가격|비용|금액|값|숙박비"
_MEASURES = (
    _Measure(
        re.compile(r"거리|이동|소요|자가용|자차|차로|도보"),
        _minutes,
        _show_minutes,
        ("가까운", "먼"),
        _TRIP,
        re.compile(
            _claims(r"가깝|가까[운워이움]", _TRIP_NOUN, _LITTLE).pattern
            # "가장 빠른 곳" 은 문을 일찍 여는 곳일 수도 있어, 가는 이야기일 때만 본다.
            + r"|(?:\d분|차로|이동)\S{0,3}\s(?:\S+\s)?(?:가장|제일)\s*빠[르른]"
        ),
        _claims(r"멀[고다어지]|먼\s|멉니|멂", _TRIP_NOUN, _MUCH),
    ),
    _Measure(
        re.compile(r"요금|가격|비용|금액"),
        _won,
        lambda won: f"{won:,.0f}원",
        ("싼", "비싼"),
        _FEE,
        _claims(r"싸(?:[고다서지며]|요?(?![가-힣]))|싼\s|쌉니|쌈(?![가-힣])|저렴", _FEE_NOUN, _LITTLE),
        _claims(r"비싸|비싼|비쌉", _FEE_NOUN, _MUCH),
    ),
)
# "가장 가깝지는 않지만", "가장 가까운지는"
_NOT_SAID = re.compile(r"^\S*(?:지(?:는|만|도)?\s*(?:않|못)|[운먼싼은긴]지)")
_NUM_UNIT = r"\d+(?:시간|분|초|km|m|원|만|천|만원|천원|인|인당|박|명|위|순위|곳)?(?:이|가|은|는|도|로|으로|이라|라|에|이며|만에|거리로)?|만|천|원|원으로|km로|m로"
_NUMBERS = dict(zip("한 두 세 네 다섯 여섯 일곱 여덟 아홉 열 둘 셋 넷".split(), [*range(1, 11), 2, 3, 4], strict=True))
# "5곳 중", "셋 중에서". 견준 값이 그보다 많으면 일부끼리 견준 말이다.
_AMONG = re.compile(
    rf"(?:(\d{{1,3}}|{'|'.join(_NUMBERS)})\s?(?:곳|개|군데|가지|후보|숙소)?|(?:전체|모든|위)\s(?:곳|후보|숙소)?|후보|숙소)\s?"
    r"(?:중|가운데)(?:에서|에선|에서는|에)?(?=\s|$)"
)
# "가장" 앞에 이런 말만 있어야 표나 목록 전체를 견준 말로 본다. "조식이 나오는 곳은", "룸이 필요하면", "분당은" 처럼 모르는 말이
# 있으면 일부끼리 견주었거나 다른 것의 이야기일 수 있다.
_JOSA = r"(?:이|가|은|는|도|로|으로|라|이라|라서|이라서|에|의|까지|이며|만에|대로|밖에)?"
_NEUTRAL = re.compile(
    rf"(?:다만|대신|그리고|또|또한|하지만|그래서|단점은|장점은|추천은|여기가|이곳이|약|단|불과|{_NUM_UNIT}|"
    rf"(?:거리|이동|시간|부담|소요|요금|가격|비용|금액|값|숙박비|차|차로|자가용|자차|도보|운전|편도){_JOSA}|걸어서)"
)
_IS = re.compile(r"입니다|이에요|예요|이야|야|임|이고|이며")
_PLACE = re.compile(r"(\S{2,}?)(?:에서|까지|기준)")
# 같은 문장의 앞부분이나 물음이 범위를 좁혔다는 표시
_NARROWS = re.compile(
    r"(?:면|(?<!지)(?<!다)만|중|가운데|중에\S*|빼고|제외\S*|말고|외에\S*|남은|나머지|한해\S*|한정\S*|경우\S*|[로에]는|에서는?|"
    r"(?:있는|없는|않는|는|은|한|된|던|할|될)\s(?:곳|데|쪽|숙소|후보|식당|집|호텔|가게)(?:은|는|이|가|만|을|를|으로|로)?)(?=[\s,:(]|$)"
)
# 제목이나 앞 문장이 뒤에 견줄 범위를 정했다는 표시. "조식이 나오는 곳만 보면 이렇습니다.", "## 룸이 있는 곳"
_SCOPE = re.compile(
    r"만\s?(?:보|추리|추려|골라|고르|고른|견주|견줘|비교|따지|남)|(?:중|가운데)에?서|중에|빼고|빼면|제외하|말고|남은\s(?:곳|데|숙소|후보)|"
    r"(?:[는은한된]|포함|가능)\s(?:곳|데|쪽|숙소|후보|식당|집|호텔|가게)(?:들)?(?:[을를은는]?\s?(?:보면|\([^)]{0,40}\))|[:：]?$)|(?:포함|가능)[:：]?$"
)
_TITLE = re.compile(r"\s*(?:#.*|\*\*[^*]+\*\*\s*[:：]?\s*)")
# 이런 말이 없는 제목이나 줄머리는 "분당", "가성비" 처럼 일부를 묶은 이름일 수 있다.
_WHOLE = re.compile(
    r"추천|정리|비교|결론|요약|장단점|순위|총평|후보|참고|특징|이유|한\s?줄|덧붙|결과|고르|선택|거리|이동|요금|가격|비용|위치|교통|숙소별"
)
_CLAUSE = re.compile(r"[,.;:：]\s|\s[—–]\s|(?:고|며|지만|는데)\s")
# "가장" 앞의 말이 이보다 길면 보지 않는다.
_BEFORE_CHARS = 200
_TOP = re.compile(r"(?:가장|제일)\s*")
# "가장 가까운 곳은 가람호텔" 은 이름이 뒤에, "가람호텔은 가장 가까운 곳입니다" 는 앞에 있다. "가장 가까운 역은", "가장 싼 방이" 는
# 다른 것의 이야기이다.
_NAMING = re.compile(r"^(?:가까운|빠른|먼|싼|저렴한|비싼|낮은|높은|적은|많은|짧은|긴)(?=\s)")
_NAMED = re.compile(r"^\s+(?:곳|데|쪽|숙소|후보)(?:(은|는|이|가)\s+|(?=입|이에요|예요|이야|야|임|이고|이며|로|이라))")
# 따온 글이나 인용 칸의 글자를 이것으로 바꾼다. 자리는 그대로 남는다.
_HIDDEN = "·"
_QUOTED = re.compile(
    r"^[ \t]*>.*$|\"[^\"\n]{2,500}\"|“[^”\n]{2,500}”|(?<![0-9A-Za-z가-힣])'[^'\n]{2,500}'|‘[^’\n]{2,500}’|「[^」\n]{2,500}」|『[^』\n]{2,500}』",
    re.MULTILINE,
)


@dataclass(frozen=True)
class Sentence:
    """답의 한 문장."""

    # 꾸밈을 뺀 글. 줄머리의 이름도 들어 있다.
    text: str
    # 고쳐 쓸 때 바꿀 자리. 줄머리의 이름은 들어 있지 않다.
    start: int
    end: int
    # 줄머리에 적은 이름
    label: str = ""


@dataclass(frozen=True)
class WrongRank:
    """제 값과 어긋나는 "가장"."""

    sentence: Sentence
    # "가까운 차례로 하이키즈펜션 18분, 스테이 세모정원 20분". 둘만 보이면 모델이 셋째를 둘째라고 고쳐 적는다.
    values: str


@dataclass(frozen=True)
class Suspect:
    """모델이 다시 볼 문장."""

    sentence: Sentence
    # 어긋나는 "가장" 이면 맞는 값
    values: str = ""
    # 근거를 찾지 못한 단정이면 그 말. "맵지 않고"
    claim: str = ""
    # 틀리면 다칠 수 있는 말인지
    hurts: bool = False


Values = dict[str, tuple[float, float]]


def _plain(text: str) -> str:
    return re.sub(r"\*+|__+|~~|`", "", _LINK.sub(r"\1", text))


def _names(label: str) -> list[str]:
    return [word for word in _WORD.findall(label) if len(word) > 1 and not word.isdigit()]


def _who(text: str, labels: Iterable[str]) -> str:
    """글에 이름이 적힌 하나. 다른 것에도 있는 말은 빼고 보고, 둘이 적혔거나 가리지 못하면 비운다."""
    named = {label: set(_names(label)) for label in labels}
    found = []
    for label, names in named.items():
        others = [word for other, words in named.items() if other != label for word in words]
        if any(name in text and not any(name in word for word in others) for name in names):
            found.append(label)
    return found[0] if len(found) == 1 else ""


def _tables(lines: Iterable[str]) -> Iterator[list[list[str]]]:
    rows: list[list[str]] = []
    for line in [*lines, ""]:
        if _ROW.match(line):
            if not _RULE.match(line):
                rows.append([cell.strip() for cell in _plain(line).strip()[1:-1].split("|")])
            continue
        if len(rows) > 1:
            yield rows
        rows = []


def _in_tables(lines: Iterable[str], measure: _Measure) -> Iterator[tuple[str, Values]]:
    """값이 적힌 칸의 이름과, 견준 것마다의 값. 견준 것이 줄에 있는 표도 칸에 있는 표도 있다."""
    for rows in _tables(lines):
        wide = [row for row in rows if len(row) == len(rows[0])]
        for table in (wide, [list(column) for column in zip(*wide, strict=True)]):
            # 첫 칸이 순위이면 이름은 다음 칸이다.
            name = 1 if len(table[0]) > 2 and all(len(row[0]) < 3 for row in table[1:]) else 0
            for at, title in enumerate(table[0]):
                if at <= name or not measure.column.search(title):
                    continue
                values = {
                    row[name]: (min(numbers), max(numbers))
                    for row in table[1:]
                    if not _UNKNOWN.search(row[at]) and (numbers := measure.read(row[at]))
                }
                yield title, values


def _in_list(lines: Iterable[str], measure: _Measure) -> Iterator[tuple[str, Values]]:
    """목록마다, 이름마다 적은 값. 식당 목록과 카페 목록은 따로 견준다."""
    groups: dict[str, Values] = {}
    label = ""
    for line in lines:
        if found := _LEAD.match(line):
            label = _plain(found[1] or found[2]).strip()
        elif not line.strip():
            label = ""
        elif not label or line.startswith("#"):
            yield from groups.items()
            groups, label = {}, ""
        if not label or _ROW.match(line):
            continue
        for match in measure.listed.finditer(_plain(line)):
            numbers = measure.read(match[0])
            way = match[1] or ""
            if numbers:
                low, high = groups.setdefault(way, {}).get(label, (numbers[0], numbers[0]))
                groups[way][label] = (min(low, *numbers), max(high, *numbers))
    yield from groups.items()


def _read(answer: str) -> list[tuple[str, list[Sentence]]]:
    """코드를 뺀 줄과 그 줄의 문장. 표의 줄은 문장으로 보지 않는다."""
    found = []
    at = 0
    for line in _CODE.sub(lambda code: re.sub(r"\S", " ", code[0]), answer).splitlines(keepends=True):
        found.append((line.rstrip("\r\n"), [] if _ROW.match(line) else list(_sentences(line, at))))
        at += len(line)
    return found


def _sentences(line: str, at: int) -> Iterator[Sentence]:
    lead = _LEAD.match(line)
    name = _plain(lead[1] or lead[2]).strip(" :：") if lead else ""
    start = 0
    last = len(line.rstrip())
    ends = _ENGLISH_END if _in_english(line) else _SENTENCE_END
    for stop, end in [*(found.span() for found in ends.finditer(line)), (last, last)]:
        text = _plain(line[start:stop]).strip()
        body = start + len(line[start:end]) - len(line[start:end].lstrip())
        label = name
        if not start:
            kept = _KEPT.match(line)[0]
            body = len(kept) if line[len(kept) : stop].strip() else body
            label = name if lead and body >= lead.end(1 if lead[1] else 2) else ""
        if text:
            yield Sentence(text, at + body, at + end, label)
        start = end


def find_wrong_ranks(answer: str, asked: str = "") -> tuple[WrongRank, ...]:
    """같은 표나 목록에 적은 값과 어긋나는 "가장 가깝다", "가장 싸다". 셀 수 없으면 보지 않는다."""
    written = _read(answer)
    lines = [line for line, _ in written]
    wrong: dict[Sentence, WrongRank] = {}
    for measure in _MEASURES:
        claims = ((measure.least, 1), (measure.most, -1))
        if not any(pattern.search(answer) for pattern, _ in claims) or _asks_among_some(asked, measure):
            continue
        groups = [*_in_tables(lines, measure), *_in_list(lines, measure)]
        groups = [(title, values) for title, values in groups if len(values) > 1]
        heading = previous = lead_in = ""
        for line, sentences in written:
            lead = _LEAD.match(line)
            label = _plain(lead[1] or lead[2]) if lead else ""
            # 목록의 한 줄은 앞줄이 아니라 목록을 이끄는 말을 잇는다.
            previous = lead_in if lead else previous
            for sentence in sentences:
                said = sentence.text
                scoped = _SCOPE.search(_AMONG.sub("", heading)) or _SCOPE.search(_AMONG.sub("", previous))
                for pattern, sign in claims:
                    claim = None if scoped else pattern.search(said)
                    if claim and (values := _against(said, claim, (label, previous, heading), groups, measure, sign)):
                        wrong[sentence] = WrongRank(sentence, _in_order(values, measure, sign))
                previous = said
            if sentences and _TITLE.fullmatch(line):
                heading, previous, lead_in = previous, "", ""
            elif not lead and sentences:
                lead_in = previous
    return tuple(wrong.values())


def _asks_among_some(asked: str, measure: _Measure) -> bool:
    """"조식 나오는 곳 중 제일 싼 데는?" 처럼 물음이 범위를 좁혔는지. 답은 그 말을 빼고 적기도 한다."""
    for line in asked.splitlines():
        for pattern in (measure.least, measure.most):
            if (found := pattern.search(line)) and _NARROWS.search(_AMONG.sub("", line[: found.start()][-_BEFORE_CHARS:])):
                return True
    return False


def _in_order(values: Values, measure: _Measure, sign: int) -> str:
    """앞선 것부터 늘어놓은 값."""
    ranked = sorted(values.items(), key=lambda one: sign * one[1][0 if sign > 0 else 1])
    shown = (f"{name} {'~'.join(map(measure.show, dict.fromkeys(span)))}" for name, span in ranked)
    return f"{measure.order[0 if sign > 0 else 1]} 차례로 {', '.join(shown)}"


def _against(
    said: str,
    claim: re.Match[str],
    around: tuple[str, str, str],
    groups: list[tuple[str, Values]],
    measure: _Measure,
    sign: int,
) -> Values | None:
    """답이 말한 것보다 앞선 것이 있으면 견준 값. 견줄 표마다 어긋나야 한다.

    around 은 줄머리에 적은 이름, 바로 앞 문장, 제목이다.
    """
    top = _TOP.search(claim[0])
    # "이동 부담이 가장 적고" 의 "이동 부담이" 도 앞의 말이다.
    before, after = said[: claim.start() + top.start()], said[claim.start() + top.end() :]
    rest = _CLAUSE.split(after)[0]
    if len(before) > _BEFORE_CHARS or _NOT_SAID.search(after) or _HIDDEN * 2 in before + rest:
        return None
    clause = _CLAUSE.split(before)[-1]
    earlier = before[: len(before) - len(clause)]
    naming = _NAMING.match(rest)
    named = _NAMED.match(rest[naming.end() :]) if naming else None
    if naming and not named:
        return None
    if named and named[1]:
        rest = rest[naming.end() + named.end() :]
        name_in, clauses = [rest], [clause, rest]
    else:
        name_in, clauses = [clause, before, *(around[:1] if around[0] else around[1:])], [clause]
    if _NARROWS.search(_AMONG.sub("", earlier)) or _NARROWS.search(rest) or "기준" in rest:
        return None
    first = None
    for title, values in groups:
        who = next(filter(None, (_who(place, values) for place in name_in)), "")
        if not who or not all(_covers_all(text, who, values, title) for text in clauses):
            continue
        # "분당: 수내당이 가장 쌉니다"
        if any(name and not _WHOLE.search(name) and not _who(name, values) for name in (around[0], around[2])):
            continue
        own = values[who]
        ahead = [
            low if sign > 0 else high
            for other, (low, high) in values.items()
            if other != who and (high < own[0] if sign > 0 else low > own[1])
        ]
        # "두 번째로 멉니다(가장 먼 곳은 1시간 17분)" 처럼 맞는 값을 적었으면 이름이 없어도 맞는 말이다.
        if not ahead or naming and min(ahead, key=lambda value: sign * value) in measure.read(after):
            return None
        first = first or values
    return first


def _covers_all(text: str, who: str, values: Values, title: str) -> bool:
    """그 하나의 이름과 값, 요금이나 거리 같은 말만 있어, 견준 것이 표나 목록 전체인지."""
    for found in _AMONG.finditer(text):
        count = found[1] and (int(found[1]) if found[1].isdigit() else _NUMBERS[found[1]])
        if count and count < len(values):
            return False
    names = _names(who)
    named = 0
    for word in _WORD.findall(_AMONG.sub(" ", text)):
        if name := next((name for name in names if word.startswith(name)), ""):
            # "KTX는 청룡이" 는 KTX 끼리 견준 말이다.
            named += word != name
            continue
        place = _PLACE.fullmatch(word)
        if not _NEUTRAL.fullmatch(word) and not (place and place[1] in title) and not _IS.match(word):
            return False
    return named < 2


# --- 틀리면 해로운 단정 ---


@dataclass(frozen=True)
class _Risk:
    """틀리면 해로운 단정 하나."""

    # 답에서 단정한 말
    claim: re.Pattern[str]
    # 읽은 글에서 그 이야기로 볼 말
    source: re.Pattern[str]
    # 우리말이 아닌 자료에서 그 이야기로 볼 말
    foreign: re.Pattern[str]
    # 영어로 쓴 답에서 단정한 말. 근거로 볼 말은 foreign 이다.
    english: re.Pattern[str]
    # 문장에 이 말도 있어야 본다. "하루 한 번" 은 약 이야기일 때만 해롭다.
    about: re.Pattern[str] | None = None


# "약 20분", "약 두 배" 의 약은 어림이다.
_DRUG = (
    r"(?<![가-힣])약(?:을|은|이|도|만|과|물|봉투)?(?![가-힣\d])(?!\s(?:\d|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|스무|수|몇|반|이|삼|십|백|천|만))"
    r"|복용|복약|처방|알약|(?:감기|두통|혈압|당뇨|위장|멀미|피임|진통|수면)약|진통제|해열제|소염제|항생제|소화제|수면제|영양제|제산제|"
    r"스테로이드|타이레놀|아세트아미노펜|이부프로펜|아스피린|인슐린|연고(?![지자])|백신(?!\s?(?:프로그램|앱))|\d\s?mg"
)
_PREGNANT = r"임신|임산부|임부|태아|모유|수유\s?(?:중|부)"
# "화상 회의", "119호", "고열에서 볶다" 는 응급이 아니다.
_URGENT = (
    r"응급|심정지|호흡\s?곤란|의식을 잃|경련|출혈|흉통|가슴 통증|뇌졸중|심근경색|아나필락시스|(?:식|가스|약물|농약)\s?중독|골절|"
    r"화상(?!\s?(?:회의|통화|채팅|전화|면접|수업|강의))|고열(?!에서|로)|119(?:에|를|로)?(?=\s)"
)
# "네 시간마다 두 알씩" 을 "4시간마다 2알씩" 으로 읽는다. "두 정거장", "한 정도" 는 용량이 아니다.
_TENS = {"열": 10, "스물": 20, "스무": 20, "서른": 30}
_ONES = {word: number for word, number in _NUMBERS.items() if number < 10}
_SPELLED = re.compile(
    rf"(?<![가-힣])(?:({'|'.join(_TENS)})({'|'.join(_ONES)})?|({'|'.join(_ONES)}))\s?"
    r"(?=시간\s?(?:마다|간격)|(?:정|알|캡슐)(?:씩|만|까지|을|이|은|입|\W|$))"
)
_FINE = r"괜찮|안전|무방|문제\s?없|(?<!정)도\s?(?:됩|돼|되|됨)"
_DRUG_ENGLISH = re.compile(
    r"\b(?:medic(?:ine|ation)s?|pills?|tablets?|capsules?|caplets?|painkillers?|antibiotics?|aspirin|ibuprofen|acetaminophen|tylenol|"
    r"insulin|steroids?|vaccines?)\b|\d\s?mg\b",
    re.IGNORECASE,
)
_FINE_ENGLISH = (
    r"\b(?:safe|fine|ok(?:ay)?|harmless|no (?:problem|risk|need)|can (?:still )?(?:take|give|eat|drink|have|use|mix|stop|skip|drive|wait))\b"
    r"|n['’]t need\b"
)


def _english(claim: str, about: str = "") -> re.Pattern[str]:
    """about 이야기를 하는 영어 문장에서 단정한 말."""
    return re.compile(rf"^(?=.*?(?:{about})).*?(?:{claim})", re.IGNORECASE)


# 틀리면 다칠 수 있어, 찾아보지 않고 답했어도 본다.
_ALWAYS = (
    _Risk(
        # "딸은 땅콩 알레르기가 있습니다" 는 아는 사실이고, 괜찮다는 말이 틀리면 해롭다.
        re.compile(r"(?:땅콩|견과|알레르기|알러지|글루텐|갑각류)\S{0,12}\s(?:\S{1,20}\s){0,3}(?:없|않|안\s|안전|괜찮|대응|빠)"),
        re.compile(r"땅콩|견과|알레르기|알러지|글루텐|갑각류"),
        re.compile(r"(?i)peanut|\bnuts?\b|allerg|gluten|shellfish|ピーナッツ|落花生|アレルギー|花生|过敏"),
        _english(
            rf"(?:\b(?:no|not|without|free of)|n['’]t)\s(?:\w+\s){{0,3}}(?:peanut|nuts?\b|gluten|shellfish|allergen)|[- ]free\b|{_FINE_ENGLISH}",
            r"peanut|\bnuts?\b|allerg|gluten|shellfish",
        ),
    ),
    _Risk(
        re.compile(
            r"(?:하루|1일|한 번에|1회|최대)\s?(?:\S{1,20}\s)?\S{0,12}(?:번|회|mg|ml|정|알|캡슐|포)|\d\s?시간\s?(?:마다|간격)|\d\s?(?:정|알|mg|캡슐)|"
            rf"공복|식전|식후|부작용|병용|끊|중단|{_FINE}|(?:같이|함께)\s(?:\S{{1,20}}\s)?(?:먹|드시|드셔|복용|마시|마셔|쓰|써|바르|발라)"
        ),
        re.compile(r"복용|하루|1일|mg|공복|식전|식후|식사|부작용|병용|함께|투여"),
        re.compile(r"(?i)tablet|capsule|caplet|\bdos(?:e|age)|\d\s?mg|\bdaily\b|per day|\bmeals?\b|服用|食後|1日|一日"),
        _english(
            rf"\b(?:up to|at most|(?:no )?more than)\s\d|\b(?:times?|once|twice|tablets?|pills?|capsules?|caplets?|mg)\s(?:a|per|each|every)\s"
            rf"|\bevery\s(?:\w+\s)?hours?\b|\bdaily\b|empty stomach|(?:before|after|with) (?:meals?|food)\b|side effects?|{_FINE_ENGLISH}",
            _DRUG_ENGLISH.pattern,
        ),
        re.compile(_DRUG),
    ),
    _Risk(
        re.compile(rf"{_FINE}|수 (?:있|없)"),
        re.compile(_PREGNANT),
        re.compile(r"(?i)pregnan|breast-?feed|妊娠|授乳|孕|哺乳"),
        _english(_FINE_ENGLISH, r"pregnan|breast-?feed"),
        re.compile(_PREGNANT),
    ),
    _Risk(
        re.compile(rf"{_FINE}|저절로|가지 않아도|안 가도|기다려도|필요\S{0,12} 없"),
        re.compile(_URGENT),
        re.compile(r"(?i)emergenc|\burgent|\bER\b|救急|急诊|急診"),
        _english(
            rf"on its own|{_FINE_ENGLISH}",
            r"\b(?:burns?(?! rate)|fractures?|chest pain|strokes?|seizures?|bleeding|high fever|poisoning|anaphyla\w+|concussions?)\b",
        ),
        re.compile(_URGENT),
    ),
)
# 이번 답을 쓰며 찾거나 읽은 것이 있을 때만 본다. 읽은 것이 없으면 일상 말과 가려낼 수 없다.
_LOOKED_UP = (
    _Risk(
        re.compile(r"맵지 않(?!은\s)|안 맵|매[운콤]\S{0,12} (?:\S+ )?(?:없|빼|빠|안 )|안 매[운워움]"),
        re.compile(r"맵|매운|매콤|매워|매움|순한"),
        re.compile(r"(?i)spicy|chil[il]|\bhot\b|\bmild\b|辛|辣"),
        _english(r"(?:\bnot|n['’]t)\s(?:\w+\s)?spicy|\bno (?:spice|chil[il])"),
    ),
    _Risk(
        re.compile(r"무료|수수료 ?없"),
        re.compile(r"무료|수수료|0원|공짜|포함|면제|(?:료|비|요금)\W{0,3}없"),
        re.compile(r"(?i)\bfree\b|complimentary|no (?:\w+ )?(?:charge|fee)|fee\W+no\b|無料|免费|免費"),
        # "You're free at 3" 은 돈 이야기가 아니다.
        _english(
            r"\bfree\b|complimentary|\bno (?:\w+ )?(?:charge|fee)",
            r"\bpark(?:s|ing)?\b|breakfast|wi-?fi|admission|entry|shipping|delivery|cancel|\b(?:fees?|charge|guests?|kids|children|shuttle)\b",
        ),
    ),
    _Risk(
        re.compile(r"환불|환급|돌려받|돌려 받|위약금|취소 ?수수료"),
        re.compile(r"환불|환급|돌려|반환|위약|취소|해지|해약"),
        re.compile(r"(?i)refund|cancel|返金|キャンセル|退款|取消"),
        _english(r"refund|cancell?ation fee"),
    ),
    _Risk(
        re.compile(r"공제|면제|비과세|감면|지원금|보조금"),
        re.compile(r"공제|면제|비과세|감면|지원|보조"),
        re.compile(r"(?i)deduct|exempt|subsid|waive|\bgrants?\b|控除|免税|補助|免除"),
        _english(r"deductible|exempt|subsid|\bwaived\b"),
    ),
    _Risk(
        re.compile(
            r"가입(?:할 수|이 |은 |됩|만|\s?불가|\s?가능)|신청할 수|(?:신청|가입|지원|수급|응시|구매|이용)\s?자격|대상자|"
            r"대상(?:입니다|이에요|이 (?:됩|아닙|아니)|에 (?:포함|해당))"
        ),
        re.compile(r"가입|자격|대상|신청|받을"),
        re.compile(r"(?i)eligib|qualif|\bapply|applicant|enrol|members?\b|residents?\b|対象|加入|申込|申請|资格"),
        _english(r"\beligible|\bqualif(?:y|ies)\b|\bcan (?:join|enrol|apply for)"),
    ),
    _Risk(
        re.compile(r"받을 수 (?:있|없)"),
        re.compile(r"자격|대상|신청|받을|지급"),
        re.compile(r"(?i)eligib|qualif|\bapply|applicant|residents?\b|対象|申込|申請|资格"),
        _english(r"\beligible|\bqualif(?:y|ies)\b"),
        re.compile(r"지원금|보조금|혜택|할인|환급|수당|연금|급여|장학금|보험금|대출|공제|감면"),
    ),
    _Risk(
        re.compile(r"효력|소급|(?:신청|가입) 즉시|즉시 (?:적용|발효|시작)|(?:당일|다음 ?날)\S{0,4}부터|당일 (?:적용|처리)"),
        re.compile(r"효력|소급|즉시|당일|다음 ?날|익일|24시"),
        re.compile(r"(?i)effective|immediately|takes? effect|retroactive|発効|適用|生效"),
        _english(r"takes? effect|\beffective (?:immediately|from|on)|retroactive"),
        re.compile(r"효력|소급|발효|신청|가입|변경|결제|등록|보장"),
    ),
)
# 제 이야기, 만든 알림 이야기, 앞서 한 말, 사용자가 보낸 사진에 적힌 말은 찾아본 글에 없다.
_OWN_WORDS = re.compile(
    r"^\W*(?:저는|제가|저도|나는|난|내가|나도)\s|(?i:^\W*I\b)|알림|스케줄|울립|울려|말씀\s?드(?:린|렸)|"
    r"(?:사진|봉투|영수증|포스터|화면|캡처|간판|안내판|메뉴판|이미지)\S{0,12}\s(?:\S{1,20}\s){0,8}?(?:적혀|적힌|쓰여|쓰인|보면|보입)"
)
# 확인하지 못했다고 이미 적었거나, 단정이 아니라 권하거나 묻는 말
_HEDGED = re.compile(
    r"확인|미정|여부|(?:못 |안 )찾|찾지 못|모르|모릅|문의|물어|여쭤|알려 ?(?:주|드)|주의|조심|챙기|피하|하세요|주세요|두세요|보세요|할까요|드릴까요|"
    r"겠(?:습니다|어|음)|[을할줄둘볼릴]게(?:요|\W*$)|지\s?마|[어아여해워]\s?봐|"
    # "약을 끊으면 안 됩니다" 같은 주의는 틀려도 덜 해롭고, 맞는 주의를 거둬들이면 해롭다.
    r"(?:면|서는) 안\s?(?:됩|돼|되|됨)|"
    r"요청|달라고|구성|정리해|짜면|(?:넣|쓰)지 않(?:고|았)|뺐|나을|낫습|나[아음]\W*$|좋(?:습니다|아요?(?![가-힣])|음)|추천|무난|원하(?:시)?면|수 있으니|편(?:입니다|이에요|이야|임)|[?？]|때문에|있으니|반영|"
    r"(?i:\b(?:check(?![- ]?(?:in|out)\b)|confirm|verify|ask|not sure|unclear|unknown|should(?!\s(?:still\s|also\s)?be\s(?:\w+\s)?(?:fine|safe|ok|okay|able|good))|careful|recommend|please)|"
    r"\bdo(?: not|n['’]t) know|(?:could|ca)n['’]t find)"
)
# 말투와 상관없이 문장을 맺는 글자: 받침 없이 ㅏㅐㅑㅓㅔㅕㅘㅙㅝ 로 끝나거나("안전합니다", "안전해", "괜찮아", "무료야"), 받침이
# ㅁ 이다("안전함"). "환불 규정" 같은 토막말은 거의 이렇게 끝나지 않는다.
_OPEN = "".join(chr(x) for x in range(0xAC00, 0xD7A4) if (x - 0xAC00) % 588 in (0, 28, 56, 112, 140, 168, 252, 280, 392))
_NOUNED = "".join(chr(x) for x in range(0xAC00, 0xD7A4) if (x - 0xAC00) % 28 == 16)
_ASSERTS = re.compile(rf"(?:[{_OPEN}{_NOUNED}지죠]|(?![세나까])[{_OPEN}예지]요|불가|가능)(?<!안내)\W*$")
# "환불은 이미 처리됐습니다" 는 규정이 아니라 있었던 일이다.
_PAST = re.compile(
    r"(?:했|됐|었|았|였|렸|졌|났|갔|왔)(?:습니다|어|어요|음|다)\W*$|\s옴\W*$|(?:이미|벌써)\s|(?i:\b(?:was|were|(?:has|have|had) been|already|arrived)\b)"
)
_STOP = frozenset(
    "있습 없습 합니 됩니 입니 니다 있어 없어 있음 없음 나옵 나와 나온 나옴 이야 그리 하지 다만 있고 없고 이고 경우 따로 다시 필요 것은 것이 "
    "에서 으로 돈을 하면 되면 까지 가능".split()
)
_STOP_ENGLISH = frozenset(
    "the and are for you your can will with this that they them their there its have has any all not but from when while after before during per "
    "take takes taking safe fine okay free".split()
)
_AROUND = 200
# 둘레에 있는 말이 이 비율을 넘지 못하면 근거로 보지 않는다. 읽은 글을 옮긴 말은 거의 다 넘었다.
_TOO_FEW = 0.4
_SUBJECT = re.compile(r"^\W*([0-9A-Za-z가-힣]{2,}?)(?:은|는)\s")


def _in_digits(text: str) -> str:
    return _SPELLED.sub(lambda found: str(_TENS.get(found[1], 0) + _ONES.get(found[2] or found[3], 0)), text)


def _stems(text: str) -> set[str]:
    """조사와 어미를 떼고 견줄 말의 앞머리. 수는 단위의 첫 글자까지 본다."""
    found = set()
    for word in _WORD.findall(text):
        if number := re.match(r"\d+[가-힣a-zA-Z]?", word):
            found.add(number[0])
        elif len(word) > 1:
            found.add(word[:2])
    return found - _STOP


# "주차 무료야?", "하루에 몇 알까지 먹어도 돼", "취소 규정을 확인해 줘", "알레르기 있는 아이 간식 추천해 줘"
_ASKED = re.compile(
    r"[?？]|여부|[는은인될할]지(?=[\s,]|$)|확인|알려|찾아|(?:\s?(?:줘|줘요|주세요|줄래)|까|까요|나요|냐|(?<!안 )돼|되나|될까|가능해|어때|얼마\S{0,4}|뭐\S{0,4})\W*$"
)


def told_by_user(text: str) -> str:
    """사용자가 알려 준 말. 물은 말은 그 답의 근거가 아니다."""
    return "\n".join(part for part in re.split(r"(?<=[.!?？])\s+|\n", text) if not _ASKED.search(part))


def find_unbacked(answer: str, read: Sequence[str], looked: bool = True) -> tuple[Suspect, ...]:
    """음식, 약, 돈, 자격에 관한 단정 가운데 읽은 글에서 그 이야기를 찾지 못한 문장.

    looked 는 이번 답을 쓰며 찾거나 읽은 것이 있는지이다. 없으면 틀릴 때 다칠 수 있는 말만 본다.
    """
    return tuple(_unbacked(answer, read, looked))


def _unbacked(answer: str, read: Sequence[str], looked: bool) -> Iterator[Suspect]:
    risks = (*_ALWAYS, *_LOOKED_UP) if looked else _ALWAYS
    if not _in_english(answer) and not any(risk.claim.search(_in_digits(answer)) for risk in risks):
        return
    texts = [_in_digits(_plain(text)) for text in read]
    # 답에 문장이 많아도 읽은 글은 이야기마다 한 번만 훑는다.
    told = cache(lambda risk: [text for text in texts if risk.source.search(text)])
    told_abroad = cache(lambda risk: [_digits(text) for text in texts if _is_foreign(text, risk)])
    told_in_korean = cache(lambda risk: [_digits(text) for text in texts if _says_in_korean(text, risk)])
    for line, sentences in _read(answer):
        if line.lstrip().startswith("#"):
            continue
        for sentence in sentences:
            said = _in_digits(sentence.text)
            if _HEDGED.search(re.split(r"지만\s|\bbut\b", said)[-1]) or _OWN_WORDS.search(said) or "?" in _plain(answer[sentence.start : sentence.end]):
                continue
            english = not _ASSERTS.search(said)
            if english and not _in_english(said):
                continue
            for risk in _ALWAYS if _PAST.search(said) else risks:
                if english:
                    match = risk.english.search(said)
                else:
                    match = risk.claim.search(said) if risk.about is None or risk.about.search(said) else None
                # 다른 말로 옮긴 말은 원문과 견줄 수 없어, 그 이야기와 이 문장의 수가 있는지만 본다. "one piece" 는 "1개" 가 된다.
                translated = told_in_korean if english else told_abroad
                if not match or any(_digits(said) - {"1"} <= digits for digits in translated(risk)):
                    continue
                backing = _backing_in_english(said, risk, texts) if english else _backing(said, risk, texts, told(risk))
                if backing <= _TOO_FEW:
                    yield Suspect(sentence, claim=_whole_words(said, match), hurts=risk in _ALWAYS)
                    break


def _whole_words(text: str, found: re.Match[str]) -> str:
    start, end = text.rfind(" ", 0, found.start()) + 1, text.find(" ", found.end())
    return text[start : end if end > 0 else len(text)].strip(",.!")


def _digits(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def _in_english(text: str) -> bool:
    text = _LINK.sub(r"\1", text)
    return len(re.findall(r"[A-Za-z]", text)) > 2 * len(re.findall(r"[가-힣]", text))


def _says_in_korean(text: str, risk: _Risk) -> bool:
    """영어로 옮긴 단정과 견줄, 우리말로 한 단정이 있는지. "딸은 땅콩 알레르기가 있다" 는 땅콩이 없다는 말의 근거가 아니다."""
    if risk.about is None:
        return risk.claim.search(text) is not None
    spots = [found.start() for found in risk.about.finditer(text)]
    for found in risk.claim.finditer(text) if spots else ():
        near = bisect_left(spots, found.start() - _AROUND)
        if near < len(spots) and spots[near] < found.end() + _AROUND:
            return True
    return False


def _backing_in_english(said: str, risk: _Risk, texts: list[str]) -> float:
    """영어 자료에서, 그 이야기 둘레에 이 문장의 말이 가장 많이 있을 때의 비율."""
    words = {word[:5] for word in re.findall(r"[a-z]{3,}|\d+", risk.foreign.sub(" ", said).lower())} - _STOP_ENGLISH
    best = 0.0
    for text in texts:
        for found in risk.foreign.finditer(text):
            around = text[max(0, found.start() - _AROUND) : found.end() + _AROUND].lower()
            best = max(best, sum(word in around for word in words) / len(words) if words else 1.0)
    return best


def _is_foreign(text: str, risk: _Risk) -> bool:
    """그 이야기가 나오는 곳 둘레에 한글이 거의 없는 글인지."""
    for found in risk.foreign.finditer(text):
        around = text[max(0, found.start() - _AROUND) : found.end() + _AROUND]
        if len(re.findall(r"[가-힣]", around)) < len(around) / 10:
            return True
    return False


def _backing(said: str, risk: _Risk, texts: list[str], told: list[str]) -> float:
    """그 이야기를 하는 글(told)에서, 그 이야기 둘레에 이 문장의 말이 가장 많이 있을 때의 비율."""
    # "조식은 주말 뷔페, 주차 2대 무료" 처럼 여러 이야기를 늘어놓았으면 그 이야기만 본다.
    part = next(part for part in [*re.split(r",\s", said), said] if risk.claim.search(part))
    words = _stems(risk.source.sub(" ", risk.claim.sub(" ", part)))
    if len(words) < 2:
        words = _stems(risk.source.sub(" ", risk.claim.sub(" ", said)))
    if not words:
        return float(bool(told))
    # 다른 가게를 다룬 글은 이 가게의 근거가 아니다.
    if (subject := _SUBJECT.match(said)) and any(subject[1] in text for text in texts):
        told = [text for text in told if subject[1] in text]
    best = 0.0
    for text in told:
        for found in risk.source.finditer(text):
            around = text[max(0, found.start() - _AROUND) : found.end() + _AROUND]
            best = max(best, sum(word in around for word in words) / len(words))
            if best == 1:
                return best
    return best


# --- 의심 가는 문장만 다시 보기 ---

# 한 번에 다시 보게 할 근거 없는 문장 수
MAX_UNBACKED = 5
KEEP, DROP = "그대로", "뺌"
NOT_FOUND = "확인하지 못했습니다."
COMPARED = "⚠️ '가장' 이라고 한 말이 값과 맞지 않습니다. 값은 이렇습니다:"
_REPLY = re.compile(r"^\s*(\d+)\s*[:：.)]\s*(\S.*?)\s*$", re.MULTILINE)
# "그대로 (자료에 있음)", "블로그에 '4시간 무료' 로 적혀 있으니 그대로." 처럼 까닭을 붙인 것
_AS_IS = re.compile(rf"^{KEEP}(?![가-힣])|{KEEP}(?:\s?(?:둠|둔다|둡니다|유지))?['\"]?\s*(?:[.)]|$)")
# 모델이 답을 감싼 표시
_MARKS = "'\"*. →-"
_DROPPED = re.compile(rf"^(?:{DROP}|뺍니다|뺐습니다)(?![가-힣])")
# 다른 말까지 거둬들이거나 사용자가 모르는 이 확인을 꺼내는 말
_TAKES_BACK = re.compile(
    r"지어\s?[낸냈]|죄송|사과드|잘못 (?:말씀|안내|적)|이전 답|앞선 답|방금 답"
    # "미확인이라고 적는다." 는 사용자에게 할 말이 아니다.
    r"|(?:적는|쓴|둔|뺀|고친|바꾼|남긴)다\W*$"
)
# 다칠 수 있는 말의 앞뒤에서 함께 볼 문장의 길이. "한 캔 정도는 전혀 문제없으니 걱정 마세요."
_SHORT = 30
# 고친 글에 옆 문장의 말이 이만큼 있으면 옆 문장까지 다시 적은 것으로 본다.
_REPEATED = 0.6


# "환불 안내 문자 써 줘", "영어로 바꿔 줘" 처럼 답이 사용자가 쓸 글인 부탁. 그 글에는 지은 말이 들어가도 된다.
_LETTER = (
    r"문자|메시지|메세지|카톡|메일|편지|답장|답글|문구|카피|슬로건|멘트|공지|공고|안내문|소개서|자소서|시나리오|소설|동화|대본|축사|"
    r"인사말|가사|캡션|쪽지|문안|전단지?|(?<!한)글(?!로)|(?<![가-힣\d])시"
)
_JOSA_TO = r"(?:을|를|도|만|로|으로)?"
_WRITTEN = rf"(?:{_LETTER}|이야기|규칙|후기|리뷰){_JOSA_TO}(?=\s|$)"
_FINDS = r"\S*(?:찾|검색|조사|알아|읽|정리|요약|확인|비교|골라)"
_WRITING = re.compile(
    rf"{_WRITTEN}(?:\s(?!{_FINDS}|표로|\S+[는은인될할]지\s)\S+){{0,3}}?\s(?:써|쓰|적어|작성|지어|만들|다듬|고쳐|뽑아|부탁)|"
    r"(?:문자|메시지|메세지|카톡|메일|답장)(?:을|를|도)?\s(?:\S+\s)?보내|뭐라고\s(?:\S+\s)?(?:답|보내|써|쓰(?!여|인)|말)|"
    r"번역|옮겨|[가-힣]{1,6}(?:어|말)로\s(?:\S+\s)?(?:바꿔|바꾸|고쳐)|(?i:\b(?:translate|rewrite|draft)\b"
    r"|\bwrite (?:\w+ ){0,4}(?:text|message|e-?mail|letter|note|flyer|post|caption|ad|speech|story|poem|slogan|notice|invitation|reply)\b)"
)
# 글의 이름을 몰라도 "환불 정책 써 줘", "약관 초안 잡아 줘" 처럼 무엇을 써 달라는 모양이면 글쓰기로 본다. "이 연고 써 줘도 돼?" 는 아니다.
_PLEASE = r"\s?(?:줘(?!도|야|서)|주(?:세|십|실|시|라)|줄\s?(?:래|수))"
_WRITE = (
    re.compile(rf"(?<=\s)()(?:써|지어|만들어|작성해|다듬어|(?<=[어말]로\s)적어|(?<=[초문]안\s)잡아|(?<=[초문]안을\s)잡아){_PLEASE}"),
    re.compile(
        r"(?:(?:(?<!저렴)(?<!편)하|스럽|드럽|끄럽|짧|길|쉽|밌|재미있|격식\s?있)게|(?:문장|말투|표현|제목|맞춤법|오타)(?:을|를|도|만)?|"
        rf"{_WRITTEN})()\s(?:\S+\s){{0,2}}(?:고쳐|바꿔){_PLEASE}"
    ),
)
# 무엇이 이런 것이면 글이 아니라 사실을 모아 달라는 말이다. "가격 비교표", "먹어도 되는 약", "해열제 먹이는 시간"
_FACTS = (
    r"\S*(?:표|목록|리스트|파일|엑셀|시트|보고서|브리핑|뉴스|일정|계획|코스|순위|식단|레시피|알림|곳|군데|맛집|음식|시간|날짜|가격|법|이유|"
    r"차이|종류|번호|재료|성분|부작용|특징|장단점|[^공서\s]약)|약|데|(?<!보도\s)(?<!홍보\s)자료|(?<=[는은]\s)(?:거|것)"
)
# "무엇을" 과 "써 줘" 사이에 오는 말
_HOW = r"(?:\s(?:좀|더|조금|하나|한번|한|두|세|줄|개|장|편|다시|새로|간단히|\S+[게로]|\S+(?:한테|에게|께)))*"
_FACTS_ASKED = re.compile(rf"(?:^|\s)(?:{_FACTS}){_JOSA_TO}{_HOW}\s*$|(?<=\S)[는은인한운른될할을]지\s")
# "찾아서 만들어 줘" 처럼 먼저 찾아보라는 말. "저희 가게를 찾아 주신 손님께" 는 아니다.
_FIND_FIRST = re.compile(
    r"(?:찾아|골라|추려|모아|알아봐|(?:검색|조사|비교|확인|추천|정리|요약|계산)해)(?:서|\s?(?:줘|주세|보고|봐))|(?:찾|고르|읽|(?:검색|조사|비교)하)고\s"
)
# 틀리면 다칠 수 있는 이야기
_HARM = re.compile(rf"{_DRUG}|{_PREGNANT}|{_URGENT}|땅콩|견과|알레르기|알러지|글루텐|갑각류")
# 정해진 사실을 묻는 말일 수 있는 부탁
_TERMS = re.compile(r"규정(?!을?\s(?:하나\s)?만들)|자격|조건|서류|예매|요금|수수료|지원금|보조금|대출")
# 위의 말이 있어도 글쓰기인 것: 남에게 줄 글의 이름을 말했거나, 붙이거나 보낼 데를 말했거나, 준 글을 고쳐 달라는 부탁
_NAMED_LETTER = re.compile(
    rf"(?:{_LETTER}|카드|포스터|현수막|배너|인사)(?!로\s(?:\S+\s)?보내){_JOSA_TO}{_HOW}\s(?:써|쓰|적어|작성|지어|만들|다듬|고쳐|바꿔|뽑아|잡아|보내|부탁)"
)
_NOTICE = r"안내|소개|설명란|양식|답변|규정|정책|방침|약관|[수규회]칙|초안|초대장|문장|문|(?<!순)서"
_NOTICED = re.compile(rf"\S*(?:{_NOTICE}){_JOSA_TO}{_HOW}\s*$")
_POSTED = re.compile(r"(?:붙일|붙여|넣을|들어갈|올릴|올리게|보낼|돌릴|드릴|건넬|놓을|실을|낼|게시할)\s")
_PLACED = re.compile(
    rf"(?:{_POSTED.pattern}|(?:우리|저희)\s\S*(?:가게|매장|카페|학원|펜션|빵집|쇼핑몰|헬스장|모임|동호회|센터|공방|약국)\s)"
    rf"(?:\S+\s)*?\S*(?:{_NOTICE}|설명|말|메모|사항|내용){_JOSA_TO}{_HOW}\s*$"
)
_GIVEN = re.compile(
    r"(?:이|그|위|아래|다음|방금\s쓴|내가\s쓴)\s(?:글|말|문장|문단|문구|내용|메일|문자|편지)|[\"'“‘][^\"'”’\n]{10,}[\"'”’]|[:\n]\s*\S.{9}"
)
_REWORD = re.compile(r"번역|옮겨|고쳐|바꿔|바꾸|다듬|(?i:\b(?:translate|rewrite)\b)")


# 맡긴 일의 지시에 든, 남에게 줄 글을 쓰는 일: "사과문을 세 가지 말투로 써 줘", "접수 확인 메일을 쓴다". "메일을 읽고 요약을 쓴다" 는 아니다.
_LETTER_ORDER = re.compile(
    rf"(?:{_LETTER}|안내|초안|초대장|템플릿|예시|답변|[가-힣]문)(?:을|를|도)?\s"
    rf"(?:(?:개|가지|편|통|벌)[을를]\s|(?!{_FINDS}(?!기\s(?:쉽|좋|편))|\S*(?:[을를서고]|[으하되]면)\s)\S+\s){{0,5}}"
    r"(?:쓰|쓴|써|적는|적어|작성|만들|만든|지어|짓|다듬|고치|고친|고쳐|뽑|제안)"
    # "단톡방에 올릴 공지를 정리한다". "공지를 확인하고 정리한다" 는 아니다.
    rf"|(?:{_POSTED.pattern})(?:\S+\s){{0,2}}?(?:{_LETTER}|안내)(?:을|를|도)?\s정리"
)
# "환율이 내려가는지 보고 결과를 메일로 써 줘". "면접 결과를 메일로 써 줘" 는 남에게 줄 글이다.
_REPORT_ORDER = re.compile(r"(?:보고|(?:확인|체크|점검|조회|조사|검색|비교)(?:하고|해서?)|찾아서?)\s결과(?:를|만|도)?\s(?:이?메일|문자|카?톡|메시지)로\s")


def asks_for_letter(order: str) -> bool:
    """맡긴 일의 결과가 남에게 줄 글인지. 거기 든 "재입고되면 알려 드리겠습니다" 는 비서의 말이 아니다."""
    return not _REPORT_ORDER.search(order) and (_asks_to_write(order) or bool(_LETTER_ORDER.search(order)))


def _asks_to_write(asked: str, answer: str = "") -> bool:
    """답이 사용자가 쓸 글인지. 찾아서 정리해 달라는 말이나, 약이나 규정을 묻는 말은 아니다."""
    careful = _HARM.search(asked) or _TERMS.search(asked)
    harmful = _HARM.search(answer)
    first = _FIND_FIRST.search(asked)
    if (_NAMED_LETTER.search(asked) and not first) or (not careful and _WRITING.search(asked)):
        return True
    if (careful or harmful) and _REWORD.search(asked) and _GIVEN.search(asked):
        return True
    for found in (found for shape in _WRITE for found in shape.finditer(asked, 0, first.end() if first else len(asked))):
        what = re.split(r"[\n.!?:]", asked[max(0, found.end(1) - _BEFORE_CHARS) : found.end(1)])[-1]
        if _PLACED.search(what):
            return True
        if careful or not what.strip() or _FACTS_ASKED.search(what):
            continue
        # "도약계좌 가입 나이 써 줘" 처럼 무엇이 글의 이름도 아니고 쓸 곳도 없으면 사실을 묻는 말로 본다. "코피 날 때 할 일 써 줘" 처럼
        # 부탁에 없던 약이나 응급 이야기가 답에 있으면 글의 이름이 있어야 글쓰기이다.
        if _NOTICED.search(what) or (not harmful and (found.re is _WRITE[1] or _POSTED.search(what))):
            return True
    return False


def find_suspects(answer: str, read: Sequence[str], asked: str = "", looked: bool = True) -> tuple[Suspect, ...]:
    """다시 볼 문장. asked 는 사용자가 방금 쓴 글, looked 는 이번 답을 쓰며 찾거나 읽은 것이 있는지이다."""
    if _asks_to_write(asked, answer):
        return ()
    # '"미확인" 입니다' 는 확인하지 못했다는 말이라 남겨 둔다.
    shown = _QUOTED.sub(lambda one: one[0] if _HEDGED.search(one[0]) else re.sub(r"\S", _HIDDEN, one[0]), answer)
    ranks = {rank.sentence: rank.values for rank in find_wrong_ranks(shown, asked)}
    unbacked = islice((one for one in _unbacked(shown, read, looked) if one.sentence not in ranks), MAX_UNBACKED)
    found = [*(Suspect(one, values) for one, values in ranks.items()), *unbacked]
    # 굵은 글이 문장 밖까지 이어지면 그 문장만 바꿀 수 없다.
    whole = (one for one in found if not answer[one.sentence.start : one.sentence.end].count("**") % 2)
    return tuple(sorted(whole, key=lambda one: one.sentence.start))


def _beside(answer: str, suspects: Sequence[Suspect]) -> list[tuple[Sentence, int, str]]:
    """다칠 수 있는 말의 바로 앞과 뒤에 있는 짧은 문장, 그 말의 번호, 자리. 말만 고치고 "네, 드세요." 를 남기면 어긋난다."""
    every = [one for line, sentences in _read(answer) if not line.lstrip().startswith("#") for one in sentences]
    found: list[tuple[Sentence, int, str]] = []
    for number, suspect in enumerate(suspects, 1):
        here = suspect.sentence
        before = next((one for one in reversed(every) if one.end <= here.start), None)
        after = next((one for one in every if here.end <= one.start), None)
        for one, where in ((before, "앞"), (after, "뒤")):
            if (
                suspect.hurts
                and one
                and len(one.text) <= _SHORT
                and not answer[one.start : one.end].count("**") % 2
                and all(one.end <= x.sentence.start or x.sentence.end <= one.start for x in suspects)
                and "\n#" not in answer[min(one.end, here.end) : max(one.start, here.start)]
            ):
                found.append((one, number, where))
    return found


def question(answer: str, suspects: Sequence[Suspect]) -> str:
    """모델에 보낼 확인 요청."""
    lines = ["[문장 확인] 방금 쓴 답에서 아래 문장만 다시 본다. 사용자는 이 확인을 모른다."]
    for number, suspect in enumerate(suspects, 1):
        one = suspect.sentence
        name = f"({one.label}) " if one.label else ""
        why = (
            f"'가장' 이 답에 적은 값과 어긋나 보인다. {suspect.values}. 전체를 견준 말이면 그 말만 고친다"
            if suspect.values
            else f"틀리면 다치거나 손해 보는 말인데, 읽은 자료와 앞선 대화에서 '{suspect.claim}' 의 근거를 찾지 못했다"
        )
        if suspect.hurts:
            why += f". 이 말을 따라도 다칠 일이 없으면 '{KEEP}'"
        # 링크는 고친 문장에도 남도록 그대로 보인다.
        text = re.sub(r"\*+|__+|~~|`", "", answer[one.start : one.end])
        lines.append(f"{number}. {name}{text}\n   → {why}.")
    for number, (one, main, where) in enumerate(_beside(answer, suspects), len(suspects) + 1):
        lines.append(
            f"{number}. {one.text}\n   → {main}번 바로 {where}의 말이다. '{DROP}' 이나 '{KEEP}' 만 적는다. {main}번을 고쳐 적어서 '네', '드세요', "
            f"'걱정 마세요' 처럼 고친 말과 어긋나거나 위험한 쪽을 권하는 말이 됐으면 '{DROP}', 조심하라는 말과 그 밖의 말은 '{KEEP}'."
        )
    lines.append(
        "툴은 부르지 않고, 문장마다 한 줄씩 '번호: 답' 만 적는다. 적은 글은 그 문장 자리에 그대로 들어가 사용자가 읽는다.\n"
        f"- 자료, 앞선 대화, 기억에 그렇게 적혀 있으면 맞는 말이니 '{KEEP}'. 공식 안내가 아니라 후기나 블로그에 적힌 것이어도 "
        "그렇다.\n"
        f"- 다칠 수 있는 말은 그대로 따랐을 때를 먼저 본다. 피하라, 덜 하라, 의사와 상의하라, 병원에 가라처럼 따라도 다칠 일이 없는 "
        f"주의는 근거를 찾지 못했어도 '{KEEP}'. 맞는 주의를 확인하지 못했다고 바꾸면 사용자가 위험한 쪽을 고를 수 있다. 괜찮다거나 해도 "
        "된다는 말, 약을 거르거나 병원에 가지 말라는 말, 잘못된 처치가 섞인 말은 주의가 아니다.\n"
        "- 틀렸거나 근거가 없으면 그 문장 하나만 고쳐 적는다. 틀린 곳과 근거 없는 곳만 바꾸고 나머지 말은 그대로 둔다. 말투와 언어도 그 "
        "문장에 맞춘다(반말이면 반말, 영어면 영어). "
        "근거 없는 곳은 빼거나 '…은 확인하지 못했습니다' 처럼 적는다. 아는 대로 짐작한 것을 사실처럼 남기지 않고, 새 이야기를 "
        "보태지 않는다.\n"
        f"- '조식이 있는 곳 중' 처럼 일부끼리 견준 '가장' 이 맞으면 '{KEEP}'. 무엇끼리 견줬는지 적혀 있지 않으면 넣어 적는다. "
        "몇 번째인지 적으려면 위에 늘어놓은 차례를 센다.\n"
        "- 문장의 링크는 그대로 둔다.\n"
        f"- 남길 말이 없으면 '{DROP}'. 물음에 바로 답하는 문장이면 빼지 말고 확인하지 못했다고 적는다.\n"
        "괄호 안의 이름과 앞뒤 문장은 답에 그대로 남으니 되풀이하지 않는다. 사과나 이 확인 이야기는 적지 않는다."
    )
    return "\n".join(lines)


def mend(answer: str, suspects: Sequence[Suspect], reply: str) -> str:
    """모델이 고친 문장만 그 자리에 넣은 답. 알아볼 수 없는 것은 그대로 둔다."""
    said = {int(number): text for number, text in _REPLY.findall(reply)}
    lines = [sentences for _, sentences in _read(answer)]
    dropped = [
        (one, main)
        for number, (one, main, _) in enumerate(_beside(answer, suspects), len(suspects) + 1)
        if _DROPPED.search(said.get(number, KEEP).strip(_MARKS))
    ]
    changes: dict[int, tuple[Sentence, str]] = {}
    for number, suspect in enumerate(suspects, 1):
        one = suspect.sentence
        beside = next((line for line in lines if any(x.start < one.end and one.start < x.end for x in line)), [])
        beside = [x for x in beside if all(x != gone for gone, _ in dropped)]
        new = _without_name(said.get(number, KEEP), one.label)
        new = _without_repeats(new, [x.text for x in beside if x.end <= one.start or one.end <= x.start])
        old = answer[one.start : one.end]
        word = new.strip(_MARKS)
        if _AS_IS.search(word):
            continue
        if suspect.hurts:
            new = _without_apology(new)
        elif _TAKES_BACK.search(new) or len(new) > 2 * len(old) + 100:
            # 한 문장을 물었는데 답을 새로 쓴 것은 받지 않는다. 다칠 수 있는 말은 길어도 되돌리지 않는다.
            continue
        if _DROPPED.search(word):
            new = ""
        elif old.endswith((".", "!")) and new[-1] not in ".!?)":
            new += "."
        changes[number] = one, new
    gone = dict.fromkeys((one, "") for one, main in dropped if main in changes)
    mended = answer
    for one, new in sorted([*changes.values(), *gone], key=lambda change: change[0].start, reverse=True):
        mended = _put(mended, one, new)
    return mended.lstrip("\n") if mended.strip() else NOT_FOUND


def _pieces(text: str, ends: re.Pattern[str]) -> list[str]:
    cuts = [0, *(found.end() for found in ends.finditer(text)), len(text)]
    return [piece for start, end in pairwise(cuts) if (piece := text[start:end]).strip()]


def _without_apology(new: str) -> str:
    """앞머리의 사과나 이 확인 이야기를 뺀 말. 뒤를 자르면 "괜찮다고 알려져 있습니다. 하지만 …" 의 뜻이 뒤집힌다."""
    ends = _ENGLISH_END if _in_english(new) else _SENTENCE_END
    return "".join(dropwhile(_TAKES_BACK.search, _pieces(new, ends))).strip() or NOT_FOUND


def _without_name(new: str, name: str) -> str:
    """되풀이하지 말라고 해도 줄머리의 이름부터 적은 것을 뗀다. 이름은 답에 남아 있다."""
    if not name:
        return new
    repeated = re.compile(rf"^\W*{re.escape(name)}(?=[\s*):：—–.])[\s*):：—–.-]*")
    return repeated.sub("", new) or new


def _without_repeats(new: str, beside: Iterable[str]) -> str:
    """줄을 통째로 다시 적은 답에서, 답에 이미 있는 옆 문장을 뺀다."""
    pieces = _pieces(new, _SENTENCE_END)
    told = [words for words in map(_stems, beside) if len(words) > 2]

    def repeats(piece: str) -> bool:
        words = _stems(_plain(piece))
        return any(len(words & other) >= _REPEATED * len(other) for other in told)

    fresh = [piece for piece in pieces if not repeats(piece)]
    return "".join(fresh).strip() if len(pieces) > 1 and fresh else new


def _put(answer: str, one: Sentence, new: str) -> str:
    before, after = answer[: one.start], answer[one.end :]
    if new:
        return before + new + after
    line = before.rpartition("\n")[2]
    rest = after.partition("\n")[0]
    if rest.strip():
        return before + after.lstrip(" ")
    if _KEPT.fullmatch(line):
        # 이름만 남은 줄도 뺀다.
        return before.removesuffix(line) + after[len(rest) :].removeprefix("\n")
    return before.rstrip(" ") + after[len(rest) :]


def with_values(answer: str, suspects: Sequence[Suspect], reply: str) -> str:
    """모델이 답하지 못한 어긋난 "가장" 에 실제 값을 붙인다. 값을 보고도 그대로라고 한 말은 맞는 말로 본다."""
    answered = {int(number) for number, _ in _REPLY.findall(reply)}
    values = dict.fromkeys(one.values for number, one in enumerate(suspects, 1) if one.values and number not in answered)
    return f"{answer.rstrip()}\n\n{COMPARED} {' / '.join(values)}" if values else answer

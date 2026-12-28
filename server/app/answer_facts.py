"""끝낸 답의 사실을 답 안의 표, 이번에 읽은 자료와 맞춰 본다.

모델은 제 표에 18분인 곳이 있는데 20분인 곳을 "가장 가깝다" 고 하거나, 읽은 글에 없는 "매운 음식 없이 나옵니다" 를 덧붙인다.
여기서는 의심 가는 문장만 찾고(find_suspects), 어떻게 고칠지는 모델에 한 번 묻는다(question). 답을 통째로 다시 쓰게 하면 맞는
말까지 거둬들이기도 해서, 그 문장만 받아 그 자리만 바꾼다(mend).
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise

_CODE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)|https?://\S+")
_WORD = re.compile(r"[0-9A-Za-z가-힣]+")
# "무료입니다.", "**무료입니다**.", "**무료입니다.**"
_SENTENCE_END = re.compile(r"(?<=[가-힣)\]])[*_]*[.!?]+[*_)]*(?=\s|$)")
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
            _claims(r"가깝|가까[운워이]", _TRIP_NOUN, _LITTLE).pattern
            # "가장 빠른 곳" 은 문을 일찍 여는 곳일 수도 있어, 가는 이야기일 때만 본다.
            + r"|(?:\d분|차로|이동|도착)\S{0,3}\s(?:\S+\s)?(?:가장|제일)\s*빠[르른]"
        ),
        _claims(r"멀[고다어지]|먼\s|멉니", _TRIP_NOUN, _MUCH),
    ),
    _Measure(
        re.compile(r"요금|가격|비용|금액"),
        _won,
        lambda won: f"{won:,.0f}원",
        ("싼", "비싼"),
        _FEE,
        _claims(r"싸[고다서지며]|싼\s|쌉니|저렴", _FEE_NOUN, _LITTLE),
        _claims(r"비싸|비싼|비쌉", _FEE_NOUN, _MUCH),
    ),
)
# "가장 가깝지는 않지만", "가장 가까운지는"
_NOT_SAID = re.compile(r"^\S*(?:지(?:는|만|도)?\s*(?:않|못)|[운먼싼은긴]지)")
# "5곳 중", "셋 중" 이 아니라 "풀빌라 중에서" 이면 표에 있는 다른 것까지 견준 말이 아니다.
_AMONG = re.compile(r"(\S+)\s*(?:중|가운데)(?:에|에서|에선|에서는|엔)?\s+$")
_ALL = re.compile(r"^(?:\d+|[한두세네]|다섯|여섯|둘|셋|넷|이|이들|그|위|모두)?\s?(?:곳|개|군데|가지|후보|숙소)?$")
# 띄어쓰기 없는 긴 글에서 느려지지 않게, "가장" 앞의 말은 이만큼만 본다.
_BEFORE_CHARS = 30
_NEXT = re.compile(r"(?:다음으로|번째로|그다음)\s+$")
_FROM = re.compile(r"(\S{2,}?)(?:에서|까지)(?:는|도)?\s")
_FIXED_START = re.compile(r"에서|까지|기준")
_TOP = re.compile(r"(?:가장|제일)\s*")
_NAMING = re.compile(r"^(?:가까운|빠른|먼|싼|저렴한|비싼|낮은|높은|적은|많은|짧은|긴)\s+(곳|데|쪽|숙소|후보)?")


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


Values = dict[str, tuple[float, float]]


def _plain(text: str) -> str:
    return re.sub(r"\*+|__+|~~|`", "", _LINK.sub(r"\1", text))


def _names(label: str) -> list[str]:
    return [word for word in _WORD.findall(label) if len(word) > 1 and not word.isdigit()]


def _who(text: str, labels: Iterable[str]) -> str:
    """글에 이름이 적힌 하나. 다른 것에도 있는 말은 빼고 보고, 가리지 못하면 비운다."""
    named = {label: set(_names(label)) for label in labels}
    scores = {
        label: sum(
            len(name)
            for name in names
            if name in text and not any(name in x for other, x in named.items() if other != label)
        )
        for label, names in named.items()
    }
    best = max(scores.values(), default=0)
    top = [label for label, score in scores.items() if score == best]
    return top[0] if best > 1 and len(top) == 1 else ""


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
    """목록의 이름마다 적은 값."""
    groups: dict[str, Values] = {}
    label = ""
    for line in lines:
        if found := _LEAD.match(line):
            label = _plain(found[1] or found[2]).strip()
        elif not line.strip() or line.startswith("#"):
            label = ""
        if not label or _ROW.match(line):
            continue
        for match in measure.listed.finditer(_plain(line)):
            numbers = measure.read(match[0])
            way = match[1] or ""
            if numbers:
                low, high = groups.setdefault(way, {}).get(label, (numbers[0], numbers[0]))
                groups[way][label] = (min(low, *numbers), max(high, *numbers))
    yield from groups.items()


def _in_results(read: Iterable[str]) -> Iterator[tuple[str, Values]]:
    """이번에 부른 길찾기의 출발지와, 도착지마다의 시간."""
    groups: dict[tuple[str, str], Values] = {}
    for text in read:
        if '"duration_seconds"' not in text:
            continue
        try:
            trip = json.loads(text)
            start, end = (trip[name]["query"] for name in ("origin", "destination"))
            minutes = round(trip["duration_seconds"] / 60)
        except (ValueError, KeyError, TypeError):
            continue
        groups.setdefault((start, trip.get("mode", "")), {})[end] = (minutes, minutes)
    for (start, _), values in groups.items():
        yield start, values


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
    for stop, end in [*(found.span() for found in _SENTENCE_END.finditer(line)), (last, last)]:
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


def find_wrong_ranks(answer: str, read: Sequence[str] = ()) -> tuple[WrongRank, ...]:
    """답에 적은 값이나 이번에 잰 길과 어긋나는 "가장 가깝다", "가장 싸다". 셀 수 없으면 보지 않는다."""
    written = _read(answer)
    lines = [line for line, _ in written]
    wrong: dict[Sentence, WrongRank] = {}
    for measure in _MEASURES:
        if not (measure.least.search(answer) or measure.most.search(answer)):
            continue
        groups = [*_in_tables(lines, measure), *_in_list(lines, measure)]
        if measure is _MEASURES[0]:
            groups += _in_results(read)
        groups = [(title, values) for title, values in groups if len(values) > 1]
        for line, sentences in written:
            lead = _LEAD.match(line)
            about = _plain(lead[1] or lead[2]) if lead else ""
            for sentence in sentences:
                said = sentence.text
                for pattern, sign in ((measure.least, 1), (measure.most, -1)):
                    claim = pattern.search(said)
                    if claim and (values := _against(said, claim, about, groups, measure, sign)):
                        wrong[sentence] = WrongRank(sentence, _in_order(values, measure, sign))
                about = about if lead else said
    return tuple(wrong.values())


def _in_order(values: Values, measure: _Measure, sign: int) -> str:
    """앞선 것부터 늘어놓은 값."""
    ranked = sorted(values.items(), key=lambda one: sign * one[1][0 if sign > 0 else 1])
    shown = (f"{name} {'~'.join(map(measure.show, dict.fromkeys(span)))}" for name, span in ranked)
    return f"{measure.order[0 if sign > 0 else 1]} 차례로 {', '.join(shown)}"


def _against(
    said: str,
    claim: re.Match[str],
    about: str,
    groups: list[tuple[str, Values]],
    measure: _Measure,
    sign: int,
) -> Values | None:
    """답이 말한 것보다 앞선 것이 있으면 견준 값. 견줄 표마다 어긋나야 한다.

    about 은 줄머리에 적은 이름이고, 없으면 바로 앞 문장이다.
    """
    top = _TOP.search(claim[0])
    before, adjective = said[: claim.start()], said[claim.start() + top.end() :]
    just_before = before[-_BEFORE_CHARS:]
    if _NOT_SAID.search(adjective) or _NEXT.search(just_before):
        return None
    among = _AMONG.search(just_before)
    if among and not _ALL.match(among[1]):
        return None
    naming = _NAMING.match(adjective)
    clause = re.split(r"[,.;]\s|(?:고|며|지만|는데)\s", before)[-1]
    if naming is None:
        places = [clause, about, before]
    elif naming[1]:
        places = [adjective, clause, about]
    else:
        # "가장 가까운 호텔은 가람호텔" 은 보고, "가람호텔: 가장 가까운 역은 대화역" 은 보지 않는다.
        places = [adjective]
    start = _FROM.findall(just_before + " ")
    first = None
    for title, values in groups:
        if start and _FIXED_START.search(title) and start[-1] not in title:
            continue
        who = next(filter(None, (_who(place, values) for place in places)), "")
        if not who:
            continue
        own = values[who]
        ahead = [
            low if sign > 0 else high
            for other, (low, high) in values.items()
            if other != who and (high < own[0] if sign > 0 else low > own[1])
        ]
        # "두 번째로 멉니다(가장 먼 곳은 1시간 17분)" 처럼 맞는 값을 적었으면 이름이 없어도 맞는 말이다.
        if not ahead or naming and min(ahead, key=lambda value: sign * value) in measure.read(adjective):
            return None
        first = first or values
    return first


# --- 틀리면 해로운 단정 ---

# (답에서 단정한 말, 읽은 글에서 그 이야기로 볼 말). 이것만 본다.
_RISKS = tuple(
    (re.compile(said), re.compile(source))
    for said, source in (
        (r"맵지 않|안 맵|매[운콤]\S* (?:\S+ )?(?:없|빼|빠|안 )|안 매[운워]", r"맵|매운|매콤|매워|매움|순한"),
        (
            # "딸은 땅콩 알레르기가 있습니다" 는 아는 사실이고, 괜찮다는 말이 틀리면 해롭다.
            r"(?:땅콩|견과|알레르기|알러지|글루텐|갑각류)\S*\s(?:\S+\s){0,3}(?:없|않|안\s|안전|괜찮|대응|빠)",
            r"땅콩|견과|알레르기|알러지|글루텐|갑각류",
        ),
        (r"무료|수수료 ?없", r"무료|수수료|0원|공짜|포함"),
        (r"환불|환급|돌려받|돌려 받|위약금|취소 ?수수료", r"환불|환급|돌려|반환|위약|취소|해지|해약"),
        (r"공제|면제|비과세|감면|지원금|보조금", r"공제|면제|비과세|감면|지원|보조"),
        (r"가입(?:할 수|이 |은 |됩|만|\s?불가|\s?가능)|자격|대상(?:입|이 |은 |자)|신청할 수|받을 수 (?:있|없)", r"가입|자격|대상|신청|받을"),
        (r"효력|소급|신청 즉시|즉시 (?:적용|시작)|(?:당일|다음 날)부터", r"효력|소급|즉시|당일|다음 ?날|익일|24시"),
        (r"복용|하루 (?:최대 |세 |두 |한 )?\d*\s?(?:번|회|mg|정|알)|공복|식후|부작용|같이 먹|함께 먹", r"복용|하루|1일|mg|공복|식후|식사|부작용|병용|함께"),
    )
)
# 확인하지 못했다고 이미 적었거나, 단정이 아니라 권하거나 묻는 말
_HEDGED = re.compile(
    r"확인|미정|모르|모릅|문의|물어|여쭤|알려 ?(?:주|드)|주의|조심|챙기|피하|하세요|주세요|두세요|보세요|할까요|드릴게요|드릴까요|겠습니다|"
    r"요청|달라고|구성|정리해|짜면|(?:넣|쓰)지 않(?:고|았)|뺐|나을|낫습|좋습니다|좋아요|추천|무난|원하시면|수 있으니|편입니다|편이에요|[?？]|때문에|있으니|반영"
)
_ASSERTS = re.compile(r"(?:니다|[어아여해예에네지]요|죠|음|됨|함|임|불가|가능)\W*$")
_STOP = frozenset("있습 없습 합니 됩니 입니 니다 그리 하지 다만 있어 없어 있고 없고 이고 경우 따로 다시 필요 것은 것이 에서 으로".split())
_AROUND = 200
# 둘레에 있는 말이 이 비율을 넘지 못하면 근거로 보지 않는다. 읽은 글을 옮긴 말은 거의 다 넘었다.
_TOO_FEW = 0.4
_SUBJECT = re.compile(r"^\W*([0-9A-Za-z가-힣]{2,}?)(?:은|는)\s")


def _stems(text: str) -> set[str]:
    """조사와 어미를 떼고 견줄 말의 앞머리. 수는 단위의 첫 글자까지 본다."""
    found = set()
    for word in _WORD.findall(text):
        if number := re.match(r"\d+[가-힣a-zA-Z]?", word):
            found.add(number[0])
        elif len(word) > 1:
            found.add(word[:2])
    return found - _STOP


def find_unbacked(answer: str, read: Sequence[str]) -> tuple[Suspect, ...]:
    """음식, 약, 돈, 자격에 관한 단정 가운데 읽은 글에서 그 이야기를 찾지 못한 문장."""
    if not any(said.search(answer) for said, _ in _RISKS):
        return ()
    texts = [_plain(text) for text in read]
    found = []
    for line, sentences in _read(answer):
        if line.lstrip().startswith("#"):
            continue
        for sentence in sentences:
            said = sentence.text
            if _HEDGED.search(said) or not _ASSERTS.search(said):
                continue
            for claim, source in _RISKS:
                if (match := claim.search(said)) and _backing(said, claim, source, texts) <= _TOO_FEW:
                    found.append(Suspect(sentence, claim=_whole_words(said, match)))
                    break
    return tuple(found)


def _whole_words(text: str, found: re.Match[str]) -> str:
    start, end = text.rfind(" ", 0, found.start()) + 1, text.find(" ", found.end())
    return text[start : end if end > 0 else len(text)].strip(",.!")


def _backing(said: str, claim: re.Pattern[str], source: re.Pattern[str], texts: list[str]) -> float:
    """그 이야기가 나오는 곳 둘레에 이 문장의 말이 가장 많이 있을 때의 비율."""
    # "조식은 주말 뷔페, 주차 2대 무료" 처럼 여러 이야기를 늘어놓았으면 그 이야기만 본다.
    part = next(part for part in [*re.split(r",\s", said), said] if claim.search(part))
    words = _stems(claim.sub(" ", part))
    if len(words) < 2:
        words = _stems(claim.sub(" ", said))
    if not words:
        return 1.0
    # 다른 가게를 다룬 글은 이 가게의 근거가 아니다.
    if (subject := _SUBJECT.match(said)) and any(subject[1] in text for text in texts):
        texts = [text for text in texts if subject[1] in text]
    best = 0.0
    for text in texts:
        for found in source.finditer(text):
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
_DROPPED = re.compile(rf"^{DROP}(?![가-힣])")
# 다른 말까지 거둬들이거나 사용자가 모르는 이 확인을 꺼내는 말
_TAKES_BACK = re.compile(
    r"지어\s?[낸냈]|죄송|사과드|잘못 (?:말씀|안내|적)|이전 답|앞선 답|방금 답"
    # "미확인이라고 적는다." 는 사용자에게 할 말이 아니다.
    r"|(?:적는|쓴|둔|뺀|고친|바꾼|남긴)다\W*$"
)
# 고친 글에 옆 문장의 말이 이만큼 있으면 옆 문장까지 다시 적은 것으로 본다.
_REPEATED = 0.6


def find_suspects(answer: str, read: Sequence[str]) -> tuple[Suspect, ...]:
    ranks = {rank.sentence: rank.values for rank in find_wrong_ranks(answer, read)}
    unbacked = [one for one in find_unbacked(answer, read) if one.sentence not in ranks][:MAX_UNBACKED]
    found = [*(Suspect(one, values) for one, values in ranks.items()), *unbacked]
    # 굵은 글이 문장 밖까지 이어지면 그 문장만 바꿀 수 없다.
    whole = (one for one in found if not answer[one.sentence.start : one.sentence.end].count("**") % 2)
    return tuple(sorted(whole, key=lambda one: one.sentence.start))


def question(answer: str, suspects: Sequence[Suspect]) -> str:
    """모델에 보낼 확인 요청."""
    lines = ["[문장 확인] 방금 쓴 답에서 아래 문장만 다시 본다. 사용자는 이 확인을 모른다."]
    for number, suspect in enumerate(suspects, 1):
        one = suspect.sentence
        name = f"({one.label}) " if one.label else ""
        why = (
            f"'가장' 이 답이나 길찾기 결과의 값과 어긋난다. {suspect.values}. 그 말만 고친다"
            if suspect.values
            else f"틀리면 다치거나 손해 보는 말인데, 읽은 자료와 앞선 대화에서 '{suspect.claim}' 의 근거를 찾지 못했다"
        )
        lines.append(f"{number}. {name}{_plain(answer[one.start : one.end])}\n   → {why}.")
    lines.append(
        "툴은 부르지 않고, 문장마다 한 줄씩 '번호: 답' 만 적는다. 적은 글은 그 문장 자리에 그대로 들어가 사용자가 읽는다.\n"
        f"- 자료, 앞선 대화, 기억에 그렇게 적혀 있으면 맞는 말이니 '{KEEP}'. 공식 안내가 아니라 후기나 블로그에 적힌 것이어도 "
        "그렇다.\n"
        "- 틀렸거나 근거가 없으면 그 문장 하나만 고쳐 적는다. 틀린 곳과 근거 없는 곳만 바꾸고 나머지 말과 말투는 그대로 둔다. "
        "근거 없는 곳은 빼거나 '…은 확인하지 못했습니다' 처럼 적는다. 아는 대로 짐작한 것을 사실처럼 남기지 않고, 새 이야기를 "
        "보태지 않는다.\n"
        "- 다른 것끼리 견준 '가장' 이면 무엇과 견줬는지 넣어 적는다. 몇 번째인지 적으려면 위에 늘어놓은 차례를 센다.\n"
        f"- 남길 말이 없으면 '{DROP}'. 물음에 바로 답하는 문장이면 빼지 말고 확인하지 못했다고 적는다.\n"
        "괄호 안의 이름과 앞뒤 문장은 답에 그대로 남으니 되풀이하지 않는다. 사과나 이 확인 이야기는 적지 않는다."
    )
    return "\n".join(lines)


def mend(answer: str, suspects: Sequence[Suspect], reply: str) -> str:
    """모델이 고친 문장만 그 자리에 넣은 답. 알아볼 수 없는 것은 그대로 둔다."""
    said = {int(number): text for number, text in _REPLY.findall(reply)}
    lines = [sentences for _, sentences in _read(answer)]
    mended = answer
    for number, suspect in reversed(list(enumerate(suspects, 1))):
        one = suspect.sentence
        beside = next((line for line in lines if one in line), [])
        new = _without_name(said.get(number, KEEP), one.label)
        new = _without_repeats(new, [other.text for other in beside if other != one])
        old = answer[one.start : one.end]
        word = new.strip("'\"*. ")
        # 한 문장을 물었는데 답을 새로 쓴 것은 받지 않는다.
        if _AS_IS.search(word) or _TAKES_BACK.search(new) or len(new) > 2 * len(old) + 100:
            continue
        if _DROPPED.search(word):
            new = ""
        elif old.endswith((".", "!")) and new[-1] not in ".!?)":
            new += "."
        mended = _put(mended, one, new)
    return mended if mended.strip() else NOT_FOUND


def _without_name(new: str, name: str) -> str:
    """되풀이하지 말라고 해도 줄머리의 이름부터 적은 것을 뗀다. 이름은 답에 남아 있다."""
    if not name:
        return new
    repeated = re.compile(rf"^\W*{re.escape(name)}(?=[\s*):：—–.])[\s*):：—–.-]*")
    return repeated.sub("", new) or new


def _without_repeats(new: str, beside: Iterable[str]) -> str:
    """줄을 통째로 다시 적은 답에서, 답에 이미 있는 옆 문장을 뺀다."""
    ends = [0, *(found.end() for found in _SENTENCE_END.finditer(new)), len(new)]
    pieces = [piece for start, end in pairwise(ends) if (piece := new[start:end]).strip()]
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


def with_values(answer: str, read: Sequence[str]) -> str:
    """고쳐 써도 남은 어긋난 "가장" 에 실제 값을 붙인다."""
    values = dict.fromkeys(rank.values for rank in find_wrong_ranks(answer, read))
    return f"{answer.rstrip()}\n\n{COMPARED} {' / '.join(values)}" if values else answer

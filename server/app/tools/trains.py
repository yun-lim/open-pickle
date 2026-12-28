"""두 역 사이의 기차를 시각표에서 차례로 보여 준다(train_times).

- 서버에 든 시각표와 운임표(rail_times.json.gz)만 읽는다. 밖으로 요청하지 않고 키도 없다.
- 빈자리, 지연, 임시열차, 관광열차는 시각표에 없어 모른다고 답하고, 예매는 사용자가 누를 링크만 준다.
- SRT 는 2026-09-01 에 KTX 로 합쳐졌다. SRT 를 물으면 그렇게 알리고 수서역 KTX 를 찾는다.
  국토교통부 2026-08-31 https://www.korea.kr/news/policyNewsView.do?newsId=148970889
  코레일 2026-08-05 https://info.korail.com/info/selectBbsNttView.do?bbsNo=199&key=911&nttNo=27135
"""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any

from ..router import ToolSpec
from ..schemas import RiskLevel
from . import rail
from .memory import DISPLAY_ZONE
from .places import _time_argument
from .registry import Tool, ToolError

BOOK_URL = "https://www.korail.com/ticket/main"
MERGED = (
    "SRT 는 2026년 9월 1일부터 KTX 로 합쳐졌습니다"
    "(국토교통부 발표 https://www.korea.kr/news/policyNewsView.do?newsId=148970889 )"
)
NOT_KNOWN = (
    "빈자리, 지연, 임시열차, 관광열차는 이 시각표에 없어 모름. "
    "웹에서 찾거나 코레일 사이트를 열지 말고, 사용자가 book_url 을 눌러 확인하게 안내"
)
# 코레일 시각표에는 가운데 역의 도착 시각이 없다.
MIDWAY = "끝 역이 아닌 곳의 도착 시각은 그 역을 떠나는 시각이라 실제로는 몇 분 먼저 닿음"
# 도시 이름만 말하면 그 도시의 역을 모두 본다. 한 기차가 여러 역에 서면 앞에 적힌 역을 쓴다.
CITIES = {
    "서울": "서울 용산 수서 청량리 영등포 상봉 왕십리 옥수",
    "부산": "부산 부전 구포 신해운대 센텀 기장 사상 화명",
    "대구": "동대구 서대구 대구",
    "대전": "대전 서대전 신탄진",
    "광주": "광주송정 광주 극락강 서광주 효천",
    "울산": "울산 태화강 북울산 남창",
    "경주": "경주 서경주 안강 아화",
    "창원": "창원중앙 창원 마산 중리",
    "천안": "천안 천안아산 성환",
    "아산": "천안아산 아산 온양온천",
    "김천": "김천 김천구미",
    "구미": "구미 김천구미",
    "여수": "여수엑스포 여천",
    "원주": "원주 서원주 만종",
    "평택": "평택 평택지제 서정리 안중",
    "청주": "청주 오송 오근장 청주공항",
    "춘천": "춘천 남춘천",
}
OLD_NAMES = {"신경주": "경주", "지제": "평택지제", "판교경기": "판교"}
KINDS = ("KTX", "SRT", "ITX", "새마을", "무궁화", "누리로")
DEFAULT_LIMIT, MAX_LIMIT = 5, 20
# 언제부터 언제까지 떠나는 기차를 물으면 그 사이의 것을 모두 보인다. 가장 많은 서울과 대전 사이가 오전에 67편이다.
MAX_BETWEEN = 70
WEEK = "월화수목금토일"


def _plain(name: str) -> str:
    return re.sub(r"[\s()]|KTX|SRT", "", name.upper()).replace("EXPO", "엑스포")


def _known() -> dict[str, int]:
    return {_plain(name): index for index, (name, line, *_) in enumerate(rail._times().stations) if line == rail.TRAIN}


def _bare(text: str) -> str:
    return re.sub(r"(?<=..)(?:(?:특별자치|특별|광역)?시|역)$", "", _plain(text))


def _like(text: str) -> list[str]:
    """이름에 그 말이 든 기차역. '송정' 이면 광주송정."""
    name = _bare((text.split() or [""])[-1])
    return [one for one in _known() if len(name) > 1 and name in one]


def find_stations(text: str) -> list[int]:
    """말한 역이나 도시의 기차역. '서울역'은 그 역만, '서울'은 서울의 기차역을 모두 찾는다.

    '부산 송정', '중앙역' 처럼 이름이 비슷할 뿐인 다른 도시의 역은 짐작해 고르지 않는다.
    """
    known = _known()
    if re.search("경기.*광주", text):
        return []  # 경기 광주에는 전철만 선다. 광주광역시로 찾으면 안 된다.
    place, _, last = text.strip().rpartition(" ")
    cities = [CITIES[city].split() for city in CITIES if city in _plain(place)]
    for part in dict.fromkeys((text, last)):
        name = _bare(part)
        if name in CITIES and not (_plain(part).endswith("역") and name in known):
            return [known[one] for one in CITIES[name].split() if one in known]
        name = OLD_NAMES.get(name, name)
        found = [name] if name in known else [one for one in _like(part) if any(one in city for city in cities)]
        if part != text and name in known:
            # '서울 양평역' 은 양평군의 역이 아니고, '전라남도 장흥' 은 양주의 장흥역이 아니다.
            here = any(name in city for city in cities) if cities else _like(part) == [name]
            found = found if here else []
        if len(found) == 1:
            return [known[found[0]]]
    return []


def _that_day(stops: dict[int, tuple[int, int]], day: date) -> list[rail.Train]:
    """그날 첫차부터 새벽 막차까지. 자정을 넘겨 떠나는 기차는 앞날의 것이다."""
    begin = datetime.combine(day, time(rail._NEW_DAY_HOUR))
    found = [train for one in (day - timedelta(days=1), day) for train in rail._times().trains(stops, one)]
    return sorted(
        (train for train in found if begin <= train.leaves < begin + timedelta(days=1)),
        key=lambda train: train.leaves,
    )


def _is_kind(kind: str) -> Callable[[rail.Train], bool]:
    if kind == "SRT":
        return lambda train: train.kind.startswith("KTX") and "수서" in (train.first, train.last)
    return lambda train: kind in train.kind


def _fare(train: rail.Train) -> str:
    return "미확인" if train.fare is None else f"{train.fare:,}원"


def find_trains(
    origin: str, destination: str, *, kind: str = "",
    leave: datetime | None = None, before: datetime | None = None, by: datetime | None = None,
    now: datetime, limit: int = DEFAULT_LIMIT,
) -> dict[str, Any]:
    """두 곳을 한 번에 가는 기차. 없으면 supported=False 와 이유(reason).

    before 는 그 전에 떠나는 기차만, by 는 그때까지 닿는 기차만 남긴다.
    """
    times = rail._times()
    if "SRT" in f"{origin}{destination}".upper():
        kind = "SRT"
    merged = {"srt_note": MERGED} if kind == "SRT" else {}

    def refuse(reason: str) -> dict[str, Any]:
        return {"supported": False, "reason": reason, **merged, "book_url": BOOK_URL}

    notes = []
    starts, ends = find_stations(origin), find_stations(destination)

    def others(found: list[int], text: str) -> str:
        """이름이 비슷한 다른 역. 사용자가 말한 곳인지는 모른다."""
        names = [one for one in _like(text) if one not in {_plain(times.stations[index][0]) for index in found}]
        where = {one: city for city, stations in CITIES.items() for one in stations.split()}
        some = ", ".join(f"{one}역" + (f"({where[one]})" if one in where else "") for one in names[:5])
        return some and (
            f"'{text}' 와(과) 이름이 비슷한 기차역: {some}. 사용자가 말한 곳인지 분명하지 않으면 그 역으로 답하지 말고 되물으세요. "
        )

    for found, text in ((starts, origin), (ends, destination)):
        if not found:
            return refuse(
                f"'{text}' 은(는) 기차가 서는 역이나 도시로 찾지 못했습니다. {others(found, text)}가까운 기차역 이름으로 다시 "
                "부르거나, 역까지 가는 길도 함께 찾으려면 directions 를 mode=transit 으로 부르세요"
            )
        name = times.stations[found[0]][0]
        if len(found) == 1 and _plain(name) not in _plain(text):
            notes.append(f"'{text}' 은(는) {name}역으로 봄")
    stops = times.train_stops(starts, [one for one in ends if one not in starts])
    if not stops:
        return refuse(
            "".join(f"{note}. " for note in notes)
            + f"{origin}에서 {destination}까지 한 번에 가는 기차가 시각표에 없습니다. {others(starts, origin)}"
            f"{others(ends, destination)}갈아타는 길은 directions 를 mode=transit 으로 불러 찾으세요"
        )

    night: list[rail.Train] = []
    if before is not None:
        begin = datetime.combine(rail._service_day(before - timedelta(minutes=1)), time(rail._NEW_DAY_HOUR))
        if leave is None:
            leave = now.replace(second=0, microsecond=0) if begin <= now < before else begin
        elif leave >= before:
            raise ToolError("leave_before 는 leave_at 보다 늦은 시각이어야 합니다")
        elif leave < begin:
            if leave.date() != begin.date():
                raise ToolError("leave_at 과 leave_before 는 같은 날로 적으세요. 여러 날이면 하루씩 나눠 부르세요")
            night = [train for train in _that_day(stops, begin.date() - timedelta(days=1)) if train.leaves >= leave]
            night = [train for train in night if _is_kind(kind)(train) and (by is None or train.arrives <= by)]
            leave = begin
    if leave is None:
        leave = now.replace(second=0, microsecond=0)
        if by is not None and rail._service_day(by) != rail._service_day(leave):
            leave = datetime.combine(rail._service_day(by), time(rail._NEW_DAY_HOUR))
    day = rail._service_day(leave)
    if f"{day:%Y%m%d}" > times.trains_until:
        until = datetime.strptime(times.trains_until, "%Y%m%d")
        return refuse(f"기차 시각표가 {until:%Y-%m-%d} 까지뿐이라 그 뒤는 모릅니다")
    label = ["기차"]
    asked_next = {}

    def clock(moment: datetime) -> str:
        return f"{moment:%H:%M}" if moment.date() == day else f"{moment:%m-%d %H:%M}"

    def line(train: rail.Train) -> str:
        return (
            f"{clock(train.leaves)} {train.start} → {clock(train.arrives)} {train.end} "
            f"({train.kind} {train.number}, {rail._span(train.minutes)}, {_fare(train)})"
        )

    def on(day: date, can: Callable[[rail.Train], bool]) -> tuple[list[rail.Train], list[rail.Train]]:
        """그날의 기차와 그 가운데 탈 수 있는(can) 것. 바란 종류에 탈 것이 없으면 다른 종류를 보이고 까닭을 적는다."""
        every = _that_day(stops, day)
        for one in dict.fromkeys((kind, "KTX" if kind == "SRT" else kind, "")):
            chosen = [train for train in every if _is_kind(one)(train)]
            fits = [train for train in chosen if can(train)]
            if not fits:
                continue
            label[0] = "수서역 KTX" if one == "SRT" else one or "기차"
            if one != kind:
                wanted = "수서역에서 떠나거나 닿는 KTX" if kind == "SRT" else kind
                asked = [train for train in every if _is_kind(kind)(train)]
                if not asked:
                    why = f"{wanted} 기차는 이날 이 두 곳을 한 번에 가지 않아"
                elif asked[-1].leaves < leave:
                    why = f"{wanted} 기차는 {asked[-1].start}역 {asked[-1].leaves:%H:%M} 막차로 끝났고, 이날 아직 남은"
                    after = [train for train in _that_day(stops, day + timedelta(days=1)) if _is_kind(kind)(train)]
                    asked_next.update({"asked_kind_next_day": f"{wanted} 첫차: {line(after[0])}"} if after else {})
                else:
                    later = next(train for train in asked if train.leaves >= leave)
                    if before is not None and later.leaves >= before:
                        why = f"{wanted} 기차는 {clock(before)} 전에 떠나는 것이 없어(그 뒤 첫 기차: {line(later)})"
                    else:
                        why = f"{wanted} 기차로는 {by:%H:%M} 까지 닿지 못해"
                stations = ", ".join(f"{name}역" for name in dict.fromkeys(train.start for train in fits))
                notes.append(f"{why} 다른 기차를 보임(떠나는 역: {stations})")
            return chosen, fits
        return every, []

    what = f"{leave:%H:%M} 뒤" if by is None else f"{by:%H:%M} 까지 도착하는"
    most = limit
    if before is not None:
        since = "" if leave == begin else f"{leave:%H:%M} 뒤 "
        what = f"{since}{clock(before)} 전에 " + ("떠나는" if by is None else f"떠나 {what}")
        most = MAX_BETWEEN

    def in_time(train: rail.Train) -> bool:
        return train.leaves >= leave and (by is None or train.arrives <= by)

    trains, fits = on(day, lambda train: in_time(train) and (before is None or train.leaves < before))
    if before is not None and not fits:
        none = f"{what} 기차는 없음"
        before, most, what = None, limit, "더 늦게 떠나는" if by is None else f"{by:%H:%M} 까지 도착하는"
        trains, fits = on(day, in_time)
        if fits:
            notes.append(f"{none}. 더 늦게 떠나는 기차를 보임")
    late = by is not None and not fits
    if late:
        trains, fits = on(day, lambda train: train.leaves >= leave)
        fits = sorted(sorted(fits, key=lambda train: train.arrives)[:3], key=lambda train: train.leaves)
        what = "그 뒤에 가장 먼저 닿는"
        if fits:
            notes.append(f"{by:%H:%M} 까지 닿는 기차는 없음. 그 뒤에 닿는 기차를 보임")
    if not fits:
        gone, day = bool(trains), day + timedelta(days=1)
        trains, fits = on(day, lambda train: True)
        if not fits:
            before = day - timedelta(days=1)
            unsure = rail.holiday_note(before, day)
            return refuse(f"{before:%Y-%m-%d} 과 다음 날에 다니는 기차가 시각표에 없습니다" + f". {unsure}" * bool(unsure))
        notes.append(f"{leave:%m-%d %H:%M} 뒤에는 {'기차가 끝나' if gone else '다니는 기차가 없어'} 다음 날 첫차부터 보임")
        what, late = "다음 날", by is not None

    def marks_of(train: rail.Train) -> list[str]:
        return [mark for mark, one in marked.items() if one == train] + ["이미 떠남"] * (train.leaves < now)

    until = by is not None and not late

    def best(some: list[rail.Train]) -> rail.Train:
        if until:
            return max(some, key=lambda train: train.leaves)
        return min(some, key=lambda train: (train.arrives, train.minutes))

    goal = "가장 늦게 떠나도 됨" if until else "가장 먼저 도착"
    marked = {goal: best(fits), "걸리는 시간이 가장 짧음": min(fits, key=lambda train: train.minutes)}
    # 도시로 물으면 기차가 가장 많은 역의 것도 함께 고른다. 서울에서 수서역까지 가기 어려운 사람이 많다.
    main = Counter(train.start for train in fits).most_common(1)[0][0]
    if marked[goal].start != main:
        marked[f"{main}역에서 {goal}"] = best([train for train in fits if train.start == main])
    shown = fits[-most:] if until else fits[:most]
    shown = [train for train in fits if train in shown or train in marked.values()]
    usual = Counter((train.start, train.end) for train in trains).most_common(1)[0][0]

    def edge(name: str, place: int) -> str:
        """첫차나 막차. 그 기차가 서는 역이 여느 기차와 다르면 기차가 가장 많은 역의 것도 적는다."""
        chosen = [trains[place], [train for train in trains if (train.start, train.end) == usual][place]]
        parts = []
        for train in dict.fromkeys(chosen):
            left = int((train.leaves - leave).total_seconds() // 60)
            near = f"{name}가 가까움. {rail._span(left)} 뒤: " * (name == "막차" and 0 <= left <= rail.SOON_MINUTES)
            parts.append(near + line(train) + " (이미 떠남)" * (train.leaves < now))
        return f". {usual[0]}역에서 {usual[1]}역까지 가는 {name}: ".join(parts)

    kinds = dict(
        next((start, made) for start, made in times.fare_dates.items() if train.kind.startswith(start))
        for train in shown if train.fare is not None
    )
    # 물은 날의 기차가 끝났다는 말도 그날이 공휴일이면 틀릴 수 있어, 물은 날과 보이는 날을 함께 본다.
    told = {rail._service_day(leave), day, *([day + timedelta(days=1)] if asked_next else [])}
    holiday = rail.holiday_note(*told)
    return {
        "supported": True,
        **({"holiday_note": holiday} if holiday else {}),
        "date": f"{day:%Y-%m-%d}({WEEK[day.weekday()]})",
        **({"note": ". ".join(notes)} if notes else {}),
        **merged,
        **asked_next,
        "summary": f"{what} {label[0]} {len(fits)}편. " + ". ".join(
            f"{mark}: {line(train)}" for mark, train in marked.items()
        ),
        "trains": [
            {
                "train": f"{train.kind} {train.number}",
                "leave": f"{clock(train.leaves)} {train.start}",
                "arrive": f"{clock(train.arrives)} {train.end}",
                "takes": rail._span(train.minutes),
                "fare": _fare(train),
                **({"mark": ", ".join(marks)} if (marks := marks_of(train)) else {}),
            }
            for train in shown
        ],
        **({"not_shown": len(fits) - len(shown)} if len(fits) > len(shown) else {}),
        **(
            {"see_rest": f"나머지는 leave_at 을 {fits[most].leaves:%Y-%m-%dT%H:%M} 로 적어 다시 부르면 보임"}
            if before is not None and not until and len(fits) > most else {}
        ),
        **({"after_midnight": [line(train) for train in night]} if night else {}),
        "first_train": edge("첫차", 0),
        "last_train": edge("막차", -1),
        **({"arrive_note": MIDWAY} if any(train.end != train.last for train in shown) else {}),
        "fare_note": "어른 일반실 정가이고 할인은 넣지 않음. 운임표 기준일 "
        + ", ".join(f"{start} {made}" for start, made in kinds.items()) if kinds else "요금은 확인하지 못함",
        "not_known": NOT_KNOWN,
        "timetable_date": f"코레일 {times.dates[rail.TRAIN]}",
        "source": rail.TRAIN_SOURCE,
        "book_url": BOOK_URL,
    }


def build_train_tool(*, now: Callable[[], datetime] | None = None) -> Tool:
    """모델에게 노출하는 train_times 툴 (읽기 전용 · LOW)."""
    clock = now or (lambda: datetime.now(DISPLAY_ZONE).replace(tzinfo=None))

    async def train_times(arguments: dict[str, Any]) -> str:
        names = []
        for key, example in (("origin", "서울"), ("destination", "부산")):
            value = arguments.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ToolError(f"{key} 인자에는 기차역이나 도시 이름이 필요합니다 (예: {example})")
            names.append(" ".join(value.split())[:40])
        kind = arguments.get("kind") or ""
        if kind and kind not in KINDS:
            raise ToolError(f"kind 는 {', '.join(KINDS)} 중 하나여야 합니다. 상관없으면 비우세요")
        limit = arguments.get("limit") or DEFAULT_LIMIT
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise ToolError(f"limit 은 1~{MAX_LIMIT} 사이의 정수여야 합니다")
        leave, before, by = (_time_argument(arguments, name) for name in ("leave_at", "leave_before", "arrive_by"))
        return json.dumps(
            find_trains(*names, kind=kind, leave=leave, before=before, by=by, now=clock(), limit=limit),
            ensure_ascii=False,
        )

    return Tool(
        spec=ToolSpec(
            name="train_times",
            description=(
                "두 역이나 두 도시 사이의 기차(KTX, ITX, 새마을, 무궁화, 누리로) 시간표. 'KTX 제일 빠른 거', 기차 시간표, "
                "첫차와 막차, '저녁 7시 전에 부산 도착', 기차 요금을 물으면 웹에서 찾지 말고 이 툴을 쓴다. 웹에는 "
                "옛 시간표가 많다. 서버에 든 코레일 시각표에서 그날 다니는 기차만 골라 종류와 번호, 떠나는 시각과 도착 "
                "시각, 걸리는 시간, 요금을 주고, 가장 먼저 도착하는 것과 걸리는 시간이 가장 짧은 것을 표시한다. '제일 빠른' "
                "것을 물으면 그 둘을 함께 말한다. 첫차와 막차는 first_train 과 last_train 에 적힌 것만 말하고, 역에 따라 둘이면 "
                "둘 다 말한다. trains 는 일부라 거기서 막차를 고르지 않는다. '오전 기차', '저녁에 가는 기차' 는 떠나는 시각으로 "
                "보고 leave_at 과 leave_before 로 찾는다. 그러면 그 사이의 기차가 모두 나오니 빼지 말고 적고, 줄여 적으면 몇 편을 "
                "뺐는지 말한다. after_midnight 는 그날 0시를 넘겨 떠나는 기차라 함께 적는다. 기차 이름, 시각, 요금은 결과에 있는 "
                "것만 그대로 적고, '미확인' 은 모른다고 적는다. 빈자리, 지연, 임시열차를 물으면 모른다고 말하고, 확인과 예매는 "
                "book_url 을 눌러 하라고 한다. 그것을 알아보려고 웹에서 찾거나 그 링크와 코레일 사이트를 열지 않는다. "
                "holiday_note 가 있으면 답의 첫 문장에 그 말을 꼭 적는다. "
                "srt_note 가 있으면 그 말을 날짜와 함께 먼저 전한다. note 는 빠뜨리지 않고 전한다. 물은 종류가 끝나 다른 "
                "종류를 보이면 그날 남은 그 기차를 떠나는 역과 함께 먼저 말하고, 기차가 끝났다고 하지 않는다. reason 에 "
                "비슷한 역이 있으면 사용자가 말한 곳인지 되묻는다. 집이나 가게에서 떠나는 길 전체는 directions 로 찾는다."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "origin": {
                        "type": "string",
                        "description": (
                            "떠나는 역이나 도시. '서울'이면 서울의 기차역(서울, 용산, 수서, 청량리 등)을 모두, '서울역'이면 "
                            "그 역만 본다. 사용자가 말하지 않았으면 기억에 있는 사는 도시를 쓰고, 어디서 떠나는 "
                            "것으로 봤는지 답에 적는다"
                        ),
                    },
                    "destination": {"type": "string", "description": "가는 역이나 도시 (예: 부산, 광주송정역)"},
                    "kind": {
                        "type": "string",
                        "enum": list(KINDS),
                        "description": "기차 종류. 사용자가 말했을 때만 적는다. SRT 를 말했으면 SRT 로 적는다",
                    },
                    "leave_at": {
                        "type": "string",
                        "description": (
                            "이 시각 뒤에 떠나는 기차 (예: 2027-01-18T18:00). 비우면 지금부터 본다. 그날의 첫차부터 "
                            "보려면 그날 04:00 을 적는다"
                        ),
                    },
                    "leave_before": {
                        "type": "string",
                        "description": (
                            "이 시각 전에 떠나는 기차. leave_at 부터 이때까지 떠나는 기차를 모두 보인다. '오전' 이면 leave_at 은 "
                            "그날 00:00, 이것은 그날 12:00 (예: 2027-01-18T12:00). 떠나는 시각인지 닿는 시각인지 분명하지 "
                            "않으면 떠나는 시각으로 보고 이것을 쓴다"
                        ),
                    },
                    "arrive_by": {
                        "type": "string",
                        "description": (
                            "늦어도 이때까지 도착하는 기차 (예: 2027-01-18T19:00). '7시까지 도착' 처럼 닿는 시각을 "
                            "말했을 때만 적는다"
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "description": f"보여 줄 기차 수. 기본 {DEFAULT_LIMIT}, 최대 {MAX_LIMIT}. leave_before 를 적으면 쓰지 않는다",
                        "minimum": 1,
                        "maximum": MAX_LIMIT,
                    },
                },
                "required": ["origin", "destination"],
            },
        ),
        risk=RiskLevel.LOW,
        handler=train_times,
        title="기차 시간표",
    )

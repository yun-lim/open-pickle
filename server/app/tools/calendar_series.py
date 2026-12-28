"""반복 일정의 규칙(RRULE)으로 회차의 날짜를 세고, 나누거나 옮긴 뒤의 규칙을 만든다. Google 에는 접속하지 않는다."""
from __future__ import annotations

from calendar import monthrange
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from itertools import islice, zip_longest
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr

Moment = date | datetime
# 짝이 맞는지 보는 회차의 수. 매달이면 80년, 매일이면 3년쯤이다.
PAIRS = 1000
# 끝이 있는 반복은 끝까지 센다. 이보다 많으면 세는 동안 서버가 멈춘다.
MAX_DAYS = 10_000
DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


class OddRule(ValueError):
    """여기서 셀 수 없는 규칙."""


def _parts(rule: str) -> dict[str, str]:
    try:
        return dict(part.split("=", 1) for part in rule.split(";"))
    except ValueError as exc:
        raise OddRule(rule) from exc


def same_rule(one: str, other: str) -> bool:
    """항목의 순서만 다른 규칙은 같다."""
    return _parts(one) == _parts(other)


def _joined(parts: dict[str, str]) -> str:
    return ";".join(f"{name}={value}" for name, value in parts.items())


def _written(moment: Moment) -> str:
    if isinstance(moment, datetime):
        return f"{moment.astimezone(UTC):%Y%m%dT%H%M%SZ}"
    return f"{moment:%Y%m%d}"


def _read(value: str, zone: ZoneInfo | None) -> datetime:
    """규칙에 적힌 때를 그 일정의 시간대로 읽는다. 시간대 없이 견주므로 tzinfo 는 뺀다."""
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is not None and zone is not None:
        moment = moment.astimezone(zone)
    return moment.replace(tzinfo=None)


@dataclass(frozen=True)
class Series:
    # "RRULE:" 를 뺀 규칙
    rule: str
    # 첫 회차. 시각이 있으면 그 시리즈의 시간대이다.
    start: Moment

    def __iter__(self) -> Iterator[Moment]:
        """규칙이 만드는 모든 회차. 지운 회차도 들어 있다."""
        timed = isinstance(self.start, datetime)
        zone = self.start.tzinfo if timed else None
        first = self.start.replace(tzinfo=None) if timed else datetime.combine(self.start, time())
        parts = _parts(self.rule)
        until = parts.pop("UNTIL", None)
        try:
            last = _read(until, zone) if until else datetime.max
            if until and len(until) == 8:
                last = datetime.combine(last, time.max)
            found = rrulestr(_joined(parts), dtstart=first)
        except ValueError as exc:
            raise OddRule(self.rule) from exc
        for index, moment in enumerate(found):
            if moment > last:
                return
            if index >= MAX_DAYS and not self.endless:
                raise OddRule(self.rule)
            yield moment.replace(tzinfo=zone) if timed else moment.date()

    @property
    def endless(self) -> bool:
        return not {"COUNT", "UNTIL"} & _parts(self.rule).keys()

    def ending_before(self, moment: Moment) -> str:
        """moment 의 회차부터 없앤 규칙."""
        parts = {k: v for k, v in _parts(self.rule).items() if k not in ("COUNT", "UNTIL")}
        step = timedelta(seconds=1) if isinstance(moment, datetime) else timedelta(days=1)
        return _joined({**parts, "UNTIL": _written(moment - step)})


def with_count(rule: str, count: int | None) -> str:
    """count 번 되풀이하는 규칙. None 이면 끝나지 않는다."""
    parts = {k: v for k, v in _parts(rule).items() if k not in ("COUNT", "UNTIL")}
    return _joined({**parts, **({"COUNT": str(count)} if count is not None else {})})


def exact_until(rule: str, start: Moment) -> str:
    """날짜만 적은 UNTIL 을 그날의 끝으로 바꾼다. 시각이 있는 일정이면 Google 이 UTC 로 읽어 마지막 회차가 빠질 수 있다."""
    parts = _parts(rule)
    until = parts.get("UNTIL", "")
    if len(until) != 8 or not isinstance(start, datetime):
        return rule
    try:
        last = datetime.combine(date.fromisoformat(until), time(23, 59, 59), start.tzinfo)
    except ValueError as exc:
        raise OddRule(rule) from exc
    return _joined({**parts, "UNTIL": _written(last)})


def _spelled(name: str, freq: str, day: date) -> list[str]:
    """그날을 규칙에 적는 두 가지 방법. 달의 앞에서 세거나 끝에서 센다."""
    last = monthrange(day.year, day.month)[1]
    if name == "BYDAY":
        weekday = DAYS[day.weekday()]
        if freq == "WEEKLY":
            return [weekday, weekday]
        return [f"{(day.day - 1) // 7 + 1}{weekday}", f"-{(last - day.day) // 7 + 1}{weekday}"]
    if name == "BYMONTHDAY":
        return [str(day.day), str(day.day - last - 1)]
    return [str(day.month)] * 2 if name == "BYMONTH" else []


def moved_rule(rule: str, before: date, after: date) -> str:
    """before 의 회차를 after 로 옮긴 규칙. 요일이 여럿이면 어느 요일을 옮기는지 알 수 없어 OddRule 이다."""
    if before == after:
        return rule
    parts = _parts(rule)
    for name, value in parts.items():
        if not name.startswith("BY"):
            continue
        ways = _spelled(name, parts["FREQ"], before)
        if value not in ways:
            raise OddRule(rule)
        moved = _spelled(name, parts["FREQ"], after)[ways.index(value)]
        if name == "BYDAY" and moved.startswith("5"):
            # 다섯째 월요일은 없는 달이 많다.
            raise OddRule(rule)
        parts[name] = moved
    return _joined(parts)


def moved_start(series: Series, rule: str, before: Moment, after: Moment) -> Moment:
    """before 의 회차를 after 로 옮기면 시리즈가 언제 시작하는지. rule 은 옮긴 뒤의 규칙이다."""
    timed = isinstance(after, datetime)

    def at(day: date) -> Moment:
        return datetime.combine(day, after.timetz()) if timed else day

    old, new, begun = (
        m.date() if isinstance(m, datetime) else m for m in (before, after, series.start)
    )
    if old != new and _parts(rule)["FREQ"] in ("MONTHLY", "YEARLY"):
        if "BYDAY" in _parts(rule):
            # 셋째 월요일과 셋째 화요일의 간격은 달마다 다르다.
            if (old.year, old.month) != (new.year, new.month):
                raise OddRule(rule)
            return next(iter(Series(with_count(rule, None), at(begun.replace(day=1)))))
        # 달의 길이가 달라 날수로 옮기면 하루 이틀 어긋난다.
        months = begun.year * 12 + begun.month + (new.year - old.year) * 12 + new.month - old.month - 1
        try:
            return at(date(months // 12, months % 12 + 1, new.day))
        except ValueError as exc:
            raise OddRule(rule) from exc
    return at(begun + (new - old))


def keeps_step(
    rule: str, old: Iterable[Moment], new: Iterable[Moment], before: Moment, after: Moment
) -> bool:
    """before 를 after 로 옮긴 회차가 앞의 회차와 하나씩 짝이 맞는지.

    31일을 30일로 옮기면 31일이 없는 달에도 생겨, 횟수와 빼 둔 날이 다른 회차로 밀린다.
    """

    def apart(one: Moment, other: Moment) -> tuple[int, int]:
        return (
            other.toordinal() - one.toordinal(),
            (other.year - one.year) * 12 + other.month - one.month,
        )

    days, months = apart(before, after)
    monthly = _parts(rule).get("FREQ") in ("MONTHLY", "YEARLY")
    for one, other in islice(zip_longest(old, new), PAIRS):
        if one is None or other is None:
            return False
        moved_days, moved_months = apart(one, other)
        if moved_days != days and not (monthly and moved_months == months):
            return False
    return True


def skipped(lines: Iterable[str], start: Moment) -> set[Moment]:
    """EXDATE 줄에 적힌, 빼 둔 회차."""
    found: set[Moment] = set()
    for line in lines:
        head, _, values = line.partition(":")
        zone = start.tzinfo if isinstance(start, datetime) else None
        written_in = next((x[5:] for x in head.split(";") if x.startswith("TZID=")), None)
        for value in values.split(","):
            try:
                moment = datetime.fromisoformat(value)
                if zone is None:
                    found.add(moment.date())
                    continue
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=ZoneInfo(written_in) if written_in else zone)
                found.add(moment.astimezone(zone))
            except (ValueError, KeyError) as exc:
                raise OddRule(line) from exc
    return found


def skip_line(moment: Moment) -> str:
    if isinstance(moment, datetime):
        return f"EXDATE;TZID={moment.tzinfo}:{moment:%Y%m%dT%H%M%S}"
    return f"EXDATE;VALUE=DATE:{moment:%Y%m%d}"

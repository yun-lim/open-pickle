"""스케줄러 / 크론 엔진.

- `compute_next_run_at`: once(특정 시각 1회) · interval(N초마다) · daily(매일 HH:MM, 시간대 반영)의
  다음 실행 시각을 계산한다. 모든 시각은 UTC 기준 tz-aware datetime 으로 다룬다.
- `SchedulerService`: `next_run_at <= now` 인 활성 스케줄을 원자적으로 클레임해 실행 콜백으로
  넘기는 경량 백그라운드 루프. 테스트에서는 `run_once(now)` 를 직접 불러 sleep 없이 검증한다.
- `merge_schedule_update`: PATCH 요청을 기존 스케줄과 합쳐 검증하고 `next_run_at` 변경을 계산한다.

중복 실행 방지: 클레임은 `store.claim_due_schedule(now)` 한 번으로 끝난다. 클레임과 동시에
다음 `next_run_at` 을 저장하고(once 는 enabled=False) last_status 를 running 으로 바꾸므로,
같은 시각으로 다시 불러도 두 번 집히지 않는다. 또 두 저장소 모두 `last_status = 'running'` 인
스케줄은 다음 `next_run_at` 이 지났어도 클레임하지 않으므로, 이전 실행이 끝나기 전에 같은
스케줄이 겹쳐 실행되지 않는다. 메모리 저장소는 이벤트 루프 안에서 원자적이고, Postgres 저장소는
`SELECT ... FOR UPDATE SKIP LOCKED` 로 여러 연결·프로세스가 같은 스케줄을 동시에 가져가지 못하게
한다.
"""
from __future__ import annotations

import asyncio
import logging
import re
from calendar import monthrange
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from . import schemas as s

if TYPE_CHECKING:  # 순환 import 방지: store.py 가 이 모듈의 시간 계산 함수를 가져다 쓴다.
    from .store import Store

logger = logging.getLogger("open_pickle.scheduler")

DAILY_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# 이 값이 바뀌면 next_run_at 을 다시 계산한다.
SCHEDULE_TIMING_FIELDS = (
    "schedule_type",
    "run_at",
    "interval_seconds",
    "daily_time",
    "weekdays",
    "month_day",
    "timezone",
)
SCHEDULE_EDITABLE_FIELDS = (
    "title",
    "prompt",
    "schedule_type",
    "run_at",
    "interval_seconds",
    "daily_time",
    "weekdays",
    "month_day",
    "timezone",
    "enabled",
    "silent_if_unchanged",
    "condition",
    "stop_when_met",
)
# PATCH 에서 null 로 지울 수 있는 필드. 나머지는 null 이 와도 무시한다.
_NULLABLE_PATCH_FIELDS = frozenset((*s.SCHEDULE_TIMING_NAMES, "condition"))


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    """tz-aware 는 UTC 로 바꾸고, naive 는 UTC 로 간주한다."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def parse_daily_time(value: str) -> time:
    if not DAILY_TIME_PATTERN.match(value):
        raise ValueError("daily_time 은 HH:MM 형식이어야 합니다 (예: 09:00)")
    hour, minute = value.split(":")
    return time(hour=int(hour), minute=int(minute))


def _runs_on(schedule: s.Schedule | s.ScheduleCreate, day: date) -> bool:
    if schedule.schedule_type is s.ScheduleType.WEEKLY:
        return day.weekday() in (schedule.weekdays or ())
    if schedule.schedule_type is s.ScheduleType.MONTHLY:
        return day.day == min(schedule.month_day or 1, monthrange(day.year, day.month)[1])
    return True


def compute_next_run_at(
    schedule: s.Schedule | s.ScheduleCreate, now: datetime
) -> datetime | None:
    """now 다음에 이 스케줄이 실행될 시각(UTC). 비활성이거나 계산할 수 없으면 None.

    - once: run_at 그대로 (이미 지났으면 과거 시각 → 다음 틱에 즉시 실행된다)
    - interval: now + interval_seconds
    - daily·weekly·monthly: schedule.timezone 기준으로 now 보다 엄격히 뒤의 다음 HH:MM.
      monthly 는 그 달에 month_day 가 없으면 말일
    """
    if not schedule.enabled:
        return None
    moment = ensure_utc(now)
    if schedule.schedule_type is s.ScheduleType.ONCE:
        return ensure_utc(schedule.run_at) if schedule.run_at is not None else None
    if schedule.schedule_type is s.ScheduleType.INTERVAL:
        if not schedule.interval_seconds:
            return None
        return moment + timedelta(seconds=schedule.interval_seconds)
    zone = ZoneInfo(schedule.timezone)
    at = parse_daily_time(schedule.daily_time or "")
    local_now = moment.astimezone(zone)
    # 매월 실행도 두 달 안에 다음 날짜가 반드시 있다.
    for offset in range(63):
        day = local_now.date() + timedelta(days=offset)
        candidate = datetime.combine(day, at, tzinfo=zone)
        if candidate > local_now and _runs_on(schedule, day):
            return candidate.astimezone(UTC)
    return None


def schedule_validation_message(exc: ValidationError) -> str:
    """pydantic 검증 오류를 사용자에게 보여 줄 한 줄 메시지로 바꾼다."""
    for error in exc.errors():
        message = str(error.get("msg", "요청 값이 올바르지 않습니다"))
        return message.removeprefix("Value error, ")
    return "요청 값이 올바르지 않습니다"


def merge_schedule_update(
    current: s.Schedule, patch: s.ScheduleUpdate, now: datetime
) -> dict[str, Any]:
    """PATCH 본문을 기존 스케줄과 합쳐 저장할 필드만 돌려준다 (바뀐 값 + 필요하면 next_run_at).

    유형이 바뀌면 이전 유형 전용 필드는 지운다. 새 유형에 필요한 값이 빠졌거나 다른 유형 전용
    필드를 함께 보내면 pydantic.ValidationError 를 올린다 (호출자가 422 로 바꾼다).
    """
    changes = {
        name: value
        for name, value in patch.model_dump(exclude_unset=True).items()
        if name in SCHEDULE_EDITABLE_FIELDS
        and (value is not None or name in _NULLABLE_PATCH_FIELDS)
    }
    merged: dict[str, Any] = {name: getattr(current, name) for name in SCHEDULE_EDITABLE_FIELDS}
    merged.update(changes)
    new_type = s.ScheduleType(merged["schedule_type"])
    if new_type is not current.schedule_type:
        required = s.SCHEDULE_TIMING[new_type]
        for name in s.SCHEDULE_TIMING_NAMES:
            if name not in changes and name not in required:
                merged[name] = None
    body = s.ScheduleCreate.model_validate(merged)  # 검증 + run_at UTC 정규화
    fields: dict[str, Any] = {}
    for name in SCHEDULE_EDITABLE_FIELDS:
        value = getattr(body, name)
        if value != getattr(current, name):
            fields[name] = value
    timing_changed = any(name in fields for name in SCHEDULE_TIMING_FIELDS)
    reenabled = body.enabled and not current.enabled
    if "condition" in fields or reenabled:
        fields.update(condition_met=None, check_failing=False)
    if not body.enabled:
        fields["enabled"] = False
        if current.next_run_at is not None:
            fields["next_run_at"] = None
    elif timing_changed or reenabled or current.next_run_at is None:
        preview = current.model_copy(update={**fields, "enabled": True})
        fields["next_run_at"] = compute_next_run_at(preview, ensure_utc(now))
    return fields


DueHandler = Callable[[s.Schedule], Awaitable[None]]


def _log_background_failure(task: asyncio.Task[None]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("schedule run task failed: %s", exc, exc_info=exc)


class SchedulerService:
    """next_run_at <= now 인 스케줄을 클레임해 on_due 콜백으로 실행을 넘기는 백그라운드 루프."""

    def __init__(
        self,
        store: Store,
        *,
        on_due: DueHandler | None = None,
        poll_interval: float = 5.0,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._on_due = on_due
        self._poll_interval = max(poll_interval, 0.01)
        self._clock = clock
        self._loop_task: asyncio.Task[None] | None = None
        self._running_tasks: set[asyncio.Task[None]] = set()

    @property
    def running(self) -> bool:
        return self._loop_task is not None and not self._loop_task.done()

    @property
    def poll_interval(self) -> float:
        return self._poll_interval

    async def start(self) -> None:
        if self.running:
            return
        self._loop_task = asyncio.create_task(self._loop(), name="open-pickle-scheduler")

    async def stop(self) -> None:
        task, self._loop_task = self._loop_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        running = list(self._running_tasks)
        for item in running:
            item.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        self._running_tasks.clear()

    async def _loop(self) -> None:
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("scheduler tick failed")
            await asyncio.sleep(self._poll_interval)

    async def run_once(self, now: datetime | None = None) -> list[s.Schedule]:
        """실행할 때가 된 스케줄을 모두 클레임해 실행을 접수하고, 클레임한 스케줄을 돌려준다.

        클레임과 동시에 다음 next_run_at 이 저장되므로(once 는 비활성화) 같은 now 로 다시 불러도
        같은 스케줄이 두 번 실행되지 않는다.
        """
        moment = ensure_utc(now if now is not None else self._clock())
        claimed: list[s.Schedule] = []
        while True:
            schedule = await self._store.claim_due_schedule(moment)
            if schedule is None:
                break
            claimed.append(schedule)
            self._dispatch(schedule)
        return claimed

    def _dispatch(self, schedule: s.Schedule) -> None:
        if self._on_due is None:
            return
        task = asyncio.create_task(self._on_due(schedule), name=f"schedule-run:{schedule.id}")
        self._running_tasks.add(task)
        task.add_done_callback(self._running_tasks.discard)
        task.add_done_callback(_log_background_failure)

    async def wait_idle(self) -> None:
        """접수해 둔 실행 태스크가 모두 끝날 때까지 기다린다 (테스트·종료 확인용)."""
        while self._running_tasks:
            await asyncio.gather(*list(self._running_tasks), return_exceptions=True)

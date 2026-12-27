"""아침 브리핑. 구글 계정을 처음 연결하면 매일 아침 스케줄을 하나 만들어 준다."""
from __future__ import annotations

from . import schemas as s
from .store import Store

CREATED = "briefing.created"
BRIEFING = s.ScheduleCreate(
    title="아침 브리핑",
    schedule_type=s.ScheduleType.DAILY,
    daily_time="07:00",
    prompt=(
        "아침 브리핑을 쓴다. 30초 안에 읽고 하루를 시작할 수 있게 한다.\n"
        "먼저 확인한다.\n"
        "1. 캘린더에서 오늘과 내일 일정\n"
        "2. 최근 하루 동안 온 안 읽은 메일 중 내가 답하거나 처리해야 하는 것. 광고, 소식지, 자동 알림은 뺀다\n"
        "3. 할 일 목록에서 오늘까지인 것\n"
        "4. 오늘 첫 일정이 있는 곳의 날씨. 갈 곳이 없으면 기억에 있는 사는 곳의 날씨\n"
        "이 순서로 짧게 쓴다.\n"
        "- 오늘 꼭 챙길 것 한두 가지: 겹치거나 이동 시간이 모자란 일정, 준비물, 눈이나 비, 오늘 끝나는 일. "
        "모자라면 어떻게 하면 되는지도 적는다\n"
        "- 오늘 일정을 시각 순서로\n"
        "- 답하거나 정해야 할 것\n"
        "- 날씨 한 줄\n"
        "- 내일 아침 일찍 나가야 하면 그 준비\n"
        "없는 항목은 적지 않는다. 확인하지 못한 것은 확인하지 못했다고 적는다."
    ),
)


async def add_briefing_once(store: Store) -> s.Schedule | None:
    """처음 한 번만 만든다. 사용자가 끄거나 지운 뒤에는 다시 만들지 않는다."""
    if await store.was_recorded(CREATED):
        return None
    schedule = await store.create_schedule(
        title=BRIEFING.title,
        prompt=BRIEFING.prompt,
        schedule_type=BRIEFING.schedule_type,
        daily_time=BRIEFING.daily_time,
        timezone=BRIEFING.timezone,
    )
    await store.add_audit("system", CREATED, schedule.id, {})
    return schedule

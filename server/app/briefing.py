"""아침 브리핑. 구글 계정을 처음 연결하면 매일 아침 스케줄을 하나 만들어 준다."""
from __future__ import annotations

from hashlib import sha256

from . import schemas as s
from .store import Store

CREATED = "briefing.created"
RENEWED = "briefing.renewed"
# 전에 쓰던 기본 지시문의 sha256. 지시문을 고치면 고치기 전 것의 값을 더한다.
OLD_PROMPTS = frozenset({"053200a967e8fc25bad939bcca493619ea234169eec8554165f3cb64d861e140"})
BRIEFING = s.ScheduleCreate(
    title="아침 브리핑",
    schedule_type=s.ScheduleType.DAILY,
    daily_time="07:00",
    prompt=(
        "아침 브리핑을 쓴다. 30초 안에 읽고 하루를 시작할 수 있게 모두 600자 안으로 쓴다.\n"
        "먼저 확인한다.\n"
        "1. 캘린더에서 오늘과 내일 일정. 병원처럼 가야 하는 일인데 장소가 비어 있으면 제목에 있는 병원, 진료과, "
        "사람 이름으로 메일과 기억을 찾고, 없으면 장소 검색과 웹 검색으로 어디인지 알아낸다\n"
        "2. 오늘 장소가 다른 일정이 이어지면 앞 일정이 있는 곳에서 가는 시간\n"
        "3. 최근 하루 동안 온 안 읽은 메일 중 내가 답하거나 처리해야 하는 것과, 오늘 돈을 내거나 오늘 끝나는 것. "
        "오늘 내거나 끝나는 것은 자동으로 온 메일이어도 넣는다. 광고와 소식지는 뺀다\n"
        "4. 할 일 목록에서 오늘까지인 것\n"
        "5. 오늘 첫 일정이 있는 곳의 날씨. 갈 곳이 없으면 기억에 있는 사는 곳의 날씨\n"
        "이 순서로 짧게 쓴다. 한 번 적은 것은 아래에서 다시 적지 않는다.\n"
        "- 오늘 꼭 챙길 것: 겹치거나 이동 시간이 모자란 일정, 오늘 내거나 끝나는 것, 준비물, 눈이나 비. "
        "시간이 모자라면 몇 시까지 누구에게 무엇을 정하면 되는지 한 줄로 적는다\n"
        "- 오늘 일정을 시각 순서로 한 줄씩. 장소를 알아낸 일정은 어디로 보았는지 적고, 이름이 같은 곳이 여럿이면 "
        "그중 어디로 보고 시간을 셌는지 적는다\n"
        "- 답하거나 정해야 할 것\n"
        "- 날씨 한 줄\n"
        "- 내일 아침 일찍 나가야 하면 그 준비 한 줄\n"
        "없는 항목은 적지 않는다. 확인하지 못한 것은 확인하지 못했다고 적는다."
    ),
)


async def renew_briefing(store: Store) -> None:
    """사용자가 고치지 않은 기본 지시문만 새것으로 바꾼다. 시각과 켜고 끈 것은 그대로 둔다."""
    for schedule in await store.list_schedules():
        if sha256(schedule.prompt.encode()).hexdigest() in OLD_PROMPTS:
            await store.update_schedule(schedule.id, prompt=BRIEFING.prompt)
            await store.add_audit("system", RENEWED, schedule.id, {})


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

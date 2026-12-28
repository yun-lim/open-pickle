"""아침 브리핑. 구글 계정을 처음 연결하면 매일 아침 스케줄을 하나 만들어 준다."""
from __future__ import annotations

from hashlib import sha256

from . import schemas as s
from .store import Store

CREATED = "briefing.created"
RENEWED = "briefing.renewed"
# 전에 쓰던 기본 지시문의 sha256. 지시문을 고치면 고치기 전 것의 값을 더한다.
OLD_PROMPTS = frozenset({
    "053200a967e8fc25bad939bcca493619ea234169eec8554165f3cb64d861e140",
    "127381958d5c2cb55c56a9d36b2719b132700be3718440c804f9677c9dc3fc8e",
})
BRIEFING = s.ScheduleCreate(
    title="아침 브리핑",
    schedule_type=s.ScheduleType.DAILY,
    daily_time="07:00",
    prompt=(
        "아침 브리핑을 쓴다. 폰에서 30초 안에 읽게 500자 안으로 쓰고, 넘으면 덜 급한 것부터 뺀다.\n"
        "먼저 확인한다.\n"
        "1. 캘린더에서 오늘과 내일 일정. 병원처럼 가야 하는데 장소가 비어 있으면 제목의 병원, 진료과, 사람 이름으로 "
        "메일을 찾는다. 예약 안내는 몇 주 전에도 오니 날짜를 좁히지 않는다. 없으면 기억, 장소 검색, 웹 검색으로 찾는다\n"
        "2. 오늘 장소가 다른 일정이 이어지면 앞 일정이 있는 곳에서 가는 시간. 길찾기에 앞 일정이 끝나는 "
        "시각(leave_at)과 다음 일정의 시각(arrive_by)을 함께 넣는다\n"
        "3. 최근 하루 동안 온 안 읽은 메일 중 내가 답하거나 처리할 것과, 자동 메일이어도 오늘 돈을 내거나 끝나는 것. "
        "광고와 소식지는 뺀다\n"
        "4. 오늘까지인 할 일\n"
        "5. 오늘 첫 일정이 있는 곳의 날씨. 없으면 기억에 있는 사는 곳의 날씨\n"
        "이 순서로 한 가지에 한 문장씩 쓴다. 한 번 적은 것, 찾은 과정, 뺀 것은 적지 않는다. 전화번호는 일정, 메일, "
        "공식 누리집에서 본 것만 적는다. 일정의 시각은 시작하는 때로 적고, 끝나는 때를 쓰면 끝나는 때라고 밝힌다.\n"
        "- 오늘 꼭 챙길 것: 겹치거나 이동 시간이 모자란 일정, 오늘 내거나 끝나는 것, 준비물, 눈이나 비. 이동 "
        "시간이 모자라거나 빠듯하면 길찾기가 준 늦는 분이나 여유 분을 그대로 적고 셈하지 않는다. 그 분이 어디서 몇 "
        "시에 나서는 것으로 본 것인지 늘 함께 적는다. 첫 일정 전에 누구에게 연락해 무엇을 정할지도 적는다(예: 회의가 "
        "끝나는 15:00 에 나서면 25분 늦습니다. 첫 일정 전에 학원에 전화해 늦출 수 있는지 물어보세요). 어디인지 모르면 "
        "무엇을 보고 확인할지 적는다\n"
        "- 오늘 일정: 시각, 이름, 장소. 찾아낸 장소는 구 이름까지 적는다(예: 한빛학원, 마포구로 봄). 같은 이름이 "
        "여럿이면 다른 곳일 수 있다고 덧붙인다\n"
        "- 답하거나 정해야 할 것 중 위에 없는 것\n"
        "- 날씨\n"
        "- 내일 아침 일찍 나가야 하면 그 준비\n"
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

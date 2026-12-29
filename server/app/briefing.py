"""아침 브리핑. 구글 계정을 처음 연결하면 매일 아침 스케줄을 하나 만들어 준다.

연결하지 않았으면 구글 없이 쓰는 브리핑을 꺼 둔 채로 스케줄 목록에 넣고, 대화에서 한 번만 권한다. 사용자가 켜면 보낸다.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from hashlib import sha256

from . import schemas as s
from .scheduler import merge_schedule_update, utcnow
from .store import Store

CREATED = "briefing.created"
OFFERED = "briefing.offered"
RENEWED = "briefing.renewed"
ASKED = "briefing.asked"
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
        "시에 나서는 것으로 본 것인지와, 첫 일정 전에 누구에게 연락해 무엇을 정할지를 늘 함께 적는다(예: 회의가 끝나는 "
        "15:00 에 나서면 25분 늦습니다. 첫 일정 전에 학원에 전화해 늦출 수 있는지 물어보세요). 어디인지 모르면 무엇을 "
        "보고 확인할지 적는다\n"
        "- 오늘 일정: 시각, 이름, 장소. 찾아낸 장소는 구 이름까지 적는다(예: 한빛학원, 마포구로 봄). 같은 이름이 "
        "여럿이면 다른 곳일 수 있다고 덧붙인다\n"
        "- 답하거나 정해야 할 것 중 위에 없는 것\n"
        "- 날씨\n"
        "- 내일 아침 일찍 나가야 하면 그 준비\n"
        "없는 항목은 적지 않는다. 확인하지 못한 것은 확인하지 못했다고 적는다."
    ),
)
# 고치면 전에 넣어 둔 것을 알아보지 못해, 구글을 연결해도 바꾸지 못한다. 고칠 때는 옛 글도 알아보게 한다.
WITHOUT_GOOGLE = (
    "아침 브리핑을 쓴다. 폰에서 30초 안에 읽게 500자 안으로 쓰고, 넘으면 덜 급한 것부터 뺀다. 구글 계정 없이 쓰는 "
    "브리핑이라 캘린더, 메일, 할 일은 열지 않는다. 거기서 본 것처럼 쓰지 않고, 보지 못한다는 말도 적지 않는다.\n"
    "먼저 확인한다.\n"
    "1. 기억과 지난 대화(memory_search)에서 사용자가 오늘 하기로 했거나 오늘까지인 일\n"
    "2. 스케줄(list_schedules)에서 오늘 할 것과 어제 아침 뒤에 나온 결과, 맡긴 일(list_background_jobs)에서 어제 아침 "
    "뒤에 끝났거나 실패했거나 승인을 기다리는 것. 이 브리핑과 꺼진 스케줄은 뺀다\n"
    "3. 기억에 있는 사는 곳의 오늘 날씨\n"
    "4. 사용자가 관심 있다고 말한 주제의 어제오늘 소식 두 개까지. 말한 주제가 없으면 찾지 않는다\n"
    "이 순서로 항목마다 줄을 바꿔, 한 가지에 한 문장씩 쓴다. 찾은 과정과 뺀 것은 적지 않는다.\n"
    "- 오늘 챙길 것: 오늘 하기로 한 일, 답을 기다리는 승인, 준비물, 눈이나 비. 언제 한 말인지 분명하지 않으면 그렇다고 "
    "적는다\n"
    "- 스케줄과 맡긴 일의 결과\n"
    "- 날씨. 사는 곳을 모르면 어디 날씨를 볼지 알려 달라고 한 문장으로 적는다\n"
    "- 관심 있는 주제의 소식과 그 기사의 링크\n"
    "없는 항목은 적지 않는다. 확인하지 못한 것은 확인하지 못했다고 적는다."
)
CONNECT_HINT = "맨 끝에 '구글을 연결하면 일정과 메일도 함께 봅니다.' 라고 그대로 한 줄 적는다."
# "응" 이라고 하면 켜라는 말로 알아듣는 문장이다(asks_to_set).
ASK = (
    "아침마다 날씨와 그날 챙길 일을 정리해서 보내 드릴까요? "
    "꺼 둔 '{0.title}'을 켜면 매일 {0.daily_time} 에 보냅니다."
)
# "오늘 날씨 어때?", "우산 챙겨야 해?", "내일 할 일 뭐 있지?" 처럼 아침에 볼 것을 묻는 짧은 말
_WEATHER = re.compile(r"날씨|기온|우산|미세 ?먼지|(?<![가-힣])[비눈](?:이|가|은|는|도)? ?(?:와|오|올|옴|내[려리])")
_TO_DO = re.compile(r"(?:오늘|내일)[^\n]*(?:일정|할 ?일|챙길)")
_SHORT = 40
# 그런 물음에 쓰는 말. 이 밖의 말은 '발리' 같은 곳의 이름일 수 있다.
_PLAIN = re.compile(
    r"(?:오늘|내일|모레|지금|현재|이따|아침|점심|오전|오후|저녁|새벽|주말|이번|다음|요즘|출근|퇴근|날씨|기온|온도|미세|먼지|우산|일정"
    r"|어때|어떨|어떻|어떤|알려|보여|말해|챙[겨기길]|있|없|필요|추[워울]|더[워울]|춥|덥|우리|동네|바깥)[가-힣]{0,4}"
    r"|[비눈밤낮밖](?:이|가|은|는|도|에)?|할|할일[은이]?|일[은이]?|주|주간|몇|몇도|도|도야|심해|심해요|뭐|뭐야|뭐지|뭘|무슨|좀|나|내|여기"
    r"|와|와요|오나요?|오니|올까요?|온대요?|오려나|내려|내리나|해|해요|할까요?|하나요?|하지|돼|되나|될까|야|야해|줘|줘요|주세요|봐|봐줘|들고|가져가야"
)
_LIVES = re.compile(r"사는 ?곳|(?<![을를] )산다|살고|살아|거주|(?<![가-힣])집[은이]? |자택")
_SOMEONE_ELSE = re.compile(
    r"(?:부모님?|어머니|아버지|엄마|아빠|할머니|할아버지|동생|누나|언니|오빠|형|딸|아들|친구|동료)(?:은|는|이|가|의|께서) "
)
# 되묻는 답과 알아내지 못한 답
_UNFINISHED = re.compile(
    r"[?？]|(?:알려|말씀해|말해|적어|골라) ?주(?:시면|세요|십시오)|지 ?못했|못 ?(?:했|찾았|읽었)"
)
_LINK = re.compile(r"https?://\S+")
_SENDS_IT = re.compile("날씨|브리핑")


def asked_now(schedule: s.Schedule) -> str:
    """이번 실행에 할 부탁. 구글 없는 브리핑을 처음 보낼 때만 연결하면 더 볼 수 있다고 알린다."""
    if schedule.prompt == WITHOUT_GOOGLE and schedule.last_result is None:
        return f"{schedule.prompt}\n{CONNECT_HINT}"
    return schedule.prompt


async def renew_briefing(store: Store) -> None:
    """사용자가 고치지 않은 기본 지시문만 새것으로 바꾼다. 시각과 켜고 끈 것은 그대로 둔다."""
    for schedule in await store.list_schedules():
        if sha256(schedule.prompt.encode()).hexdigest() in OLD_PROMPTS:
            await store.update_schedule(schedule.id, prompt=BRIEFING.prompt)
            await store.add_audit("system", RENEWED, schedule.id, {})


async def add_briefing_once(store: Store) -> s.Schedule | None:
    """처음 한 번만 만든다. 사용자가 끄거나 지운 뒤에는 다시 만들지 않는다.

    구글 없이 쓰던 것이 있으면 새로 만들지 않고 그것을 바꾼다. 사용자가 끄거나 지웠거나 지시문을 고쳤으면 그대로 둔다.
    """
    if await store.was_recorded(CREATED):
        return None
    if await store.was_recorded(OFFERED):
        schedule = await _with_google(store)
    else:
        schedule = await _create(store, BRIEFING.prompt)
    await store.add_audit("system", CREATED, schedule.id if schedule else "", {})
    return schedule


async def offer_briefing_once(store: Store) -> None:
    """구글 없이 쓰는 브리핑을 목록에 한 번 넣는다. 부탁하지 않은 알림이 가지 않게 꺼 두고, 켜는 것은 사용자가 한다."""
    if await store.was_recorded(CREATED) or await store.was_recorded(OFFERED):
        return
    schedule = await _create(store, WITHOUT_GOOGLE, enabled=False)
    await store.add_audit("system", OFFERED, schedule.id, {})


async def _create(store: Store, prompt: str, *, enabled: bool = True) -> s.Schedule:
    return await store.create_schedule(
        title=BRIEFING.title,
        prompt=prompt,
        schedule_type=BRIEFING.schedule_type,
        daily_time=BRIEFING.daily_time,
        timezone=BRIEFING.timezone,
        enabled=enabled,
    )


async def ask_once(store: Store, said: str, answer: str) -> str:
    """꺼 둔 브리핑을 켤지 묻는 글. 이미 물었거나, 사용자가 브리핑을 건드렸거나, 어울리지 않는 때면 비운다.

    답이 되묻고 있으면 물음이 둘이 되고, 구글을 연결하라고 하고 있으면 권하는 것이 둘이 된다. 한 번밖에 못 묻는데 브리핑은
    사는 곳의 날씨를 보내므로, 사는 곳을 모르거나 다른 곳 이야기면 다음으로 미룬다.
    """
    if len(said) > _SHORT or not (_WEATHER.search(said) or _TO_DO.search(said)):
        return ""
    if "구글" in answer or _UNFINISHED.search(_LINK.sub("", answer)):
        return ""
    if await store.was_recorded(ASKED) or not _is_about_home(said, answer, await store.list_memories()):
        return ""
    schedules = await store.list_schedules()
    waiting = [x for x in schedules if x.prompt == WITHOUT_GOOGLE and _untouched(x) and not x.enabled]
    if not waiting or any(x.enabled and _SENDS_IT.search(f"{x.title} {x.prompt}") for x in schedules):
        return ""
    # 먼저 적는다. 답을 남기다 실패하면 권하지 못할 뿐 두 번 권하지는 않는다.
    await store.add_audit("system", ASKED, waiting[0].id, {})
    return ASK.format(waiting[0])


def _is_about_home(said: str, answer: str, memories: list[s.Memory]) -> bool:
    homes = [
        word
        for memory in memories
        if _LIVES.search(memory.content) and not _SOMEONE_ELSE.search(memory.content)
        for word in re.findall(r"\w+", memory.content)
        if not _PLAIN.fullmatch(word) and not word.startswith("사용자")
    ]

    def is_home(word: str) -> bool:
        # "수원은" 처럼 조사가 붙은 말도 된다.
        return any(home.startswith(part) for part in (word, word[:-1]) if len(part) > 1 for home in homes)

    asked = [word for word in re.findall(r"\w+", said) if not _PLAIN.fullmatch(word)]
    if not homes or not all(map(is_home, asked)):
        return False
    # 발리 이야기를 잇는 "내일은 비 와?" 에는 곳 이름이 없다.
    return not _WEATHER.search(said) or any(map(is_home, re.findall(r"\w+", answer)))


def _untouched(schedule: s.Schedule) -> bool:
    return schedule.updated_at == schedule.created_at


async def _with_google(store: Store) -> s.Schedule | None:
    """넣어 둔 브리핑이 일정과 메일도 보게 한다. 사용자가 지시문을 고쳤으면 그대로 돌려준다."""
    [(_, offered, _, _)] = await store.list_audit_since(datetime.min.replace(tzinfo=UTC), OFFERED)
    schedule = next((x for x in await store.list_schedules() if x.id == offered), None)
    if schedule is None or schedule.prompt != WITHOUT_GOOGLE:
        return schedule
    # 한 번도 건드리지 않았으면 꺼 달라고 한 적이 없는 것이다.
    patch = s.ScheduleUpdate(prompt=BRIEFING.prompt, enabled=schedule.enabled or _untouched(schedule))
    return await store.update_schedule(schedule.id, **merge_schedule_update(schedule, patch, utcnow()))

"""생각하는 단계 없이 답을 시작할 짧은 말인지 정한다.

모델에게 묻지 않고 글의 모양으로만 고른다. 인사, 기억해 달라는 말, 한 번 울리는 알림, 날짜와 하루 일정을 묻는 말뿐이고,
앞의 대화를 알아야 하는 말이나 헷갈리는 말은 고르지 않는다. 잘못 고르면 답이 나빠지고, 못 고르면 몇 초 늦을 뿐이다.
"""
from __future__ import annotations

import re

MAX_CHARS = 40
# 끈 채 시작한 답이 이 툴만 부르고 모두 됐으면 끝까지 생각하지 않는다.
QUICK_TOOLS = frozenset(
    {"calendar_list_events", "create_schedule", "get_current_time", "memory_save"}
)

_END = r"\s*(?:줘|줘요|줄래|주세요|둬|두세요)?\W*"
_GREETING = re.compile(
    r"\W*(?:(?:정말|진짜|너무)\s*)?(?:(?:안녕(?:하세요)?|하이|좋은 아침(?:이야|이에요)?|굿모닝|잘 ?자(?:요)?|고마워(?:요)?"
    r"|고맙습니다|감사(?:해요|합니다)|땡큐|수고했어(?:요)?|수고하셨습니다)[\Wㅋㅎㅠ]*)+"
)
# 기억할 말을 다 한 뒤에 하는 "기억해 줘". 비서가 찾아야 하는 것을 기억해 달라는 말은 아니다.
_REMEMBER = re.compile(
    r".{2,}(?:[.,!]|[야어아여려셔져와워봐해돼네다요]\s|[라다]고\s)\s*기억해" + _END
)
_TIME = (
    r"(?:(?:오늘|내일|모레|이따가?)\s*)?(?:(?:아침|오전|점심|오후|저녁|밤|새벽)에?\s*)?"
    r"(?:\d{1,3}\s*(?:분|시간)\s*(?:뒤|후|있다가)|\d{1,2}\s*시(?:\s*반|\s*\d{1,2}\s*분)?)에?\s+"
)
_ALERT = re.compile(_TIME + r"(?:\S.*라고\s*(?:알려|말해|얘기해|깨워)|깨워)" + _END)
_DATE = re.compile(
    r"(?:(?:오늘|내일|모레|어제)(?:은|이)?\s*(?:무슨 요일|며칠)|지금\s*몇 시)"
    r"(?:이야|야|이지|지|이죠|죠|인가요|이에요|예요)?\W*"
)
_PLAN = re.compile(
    r"(?:오늘|내일|모레)\s*(?:첫|마지막)?\s*일정(?:은|이)?\s*(?:뭐야|뭐지|뭐 있어|있어|(?:알려|말해|보여)" + _END + r")\W*"
)
# 앞의 대화를 가리키거나, 되풀이하거나, 조건이 있거나, 찾아야 답할 수 있거나, 남에게 전하는 말
_NOT_QUICK = re.compile(
    r"(?:^|\s)[그이저](?:거|걸|것|건|게|때|날|분|곳|쪽)?(?:[로는은도만에]|\s)|거기|여기|아까|방금|지난|말한|말했|대로"
    r"|마다|매일|매주|매달|매월|평일|주말|면\s|한테|에게|께\s"
    r"|뭐|뭘|무엇|무슨|어디|어느|어떤|어떻게|언제|누구|누가|얼마|몇|왜|찾아|확인|http"
)


def is_quick(text: str) -> bool:
    said = text.strip()
    if len(said) > MAX_CHARS:
        return False
    if any(kind.fullmatch(said) for kind in (_GREETING, _DATE, _PLAN)):
        return True
    return not _NOT_QUICK.search(said) and any(
        kind.fullmatch(said) for kind in (_REMEMBER, _ALERT)
    )

"""때를 정한 알림이나 되풀이되는 일을 시켰는지 본다.

"매일 아침 7시에 날씨 알려 줘", "비 오면 알려 줘" 에 모델이 스케줄을 만들지 않고 "매일 아침 7시에 날씨 알려드림" 이라고만 할 수 있다. 하겠다는 말은
말끝이 저마다 달라 답에서 다 찾을 수 없으므로 부탁을 본다. "내일 3시 회의 어디야?", "7시에 출발하는 기차 알려 줘" 처럼 지금 답할
말은 아니다. 헷갈리는 말은 놓친다.
"""
from __future__ import annotations

import re

from .speech import ANYTHING_ELSE, QUOTED, YES


def _ending_in(*finals: int) -> str:
    """받침이 finals 인 글자를 모두 이은 것. ㄴ 은 4, ㄹ 은 8 이다."""
    return "".join(chr(x) for x in range(0xAC00, 0xD7A4) if (x - 0xAC00) % 28 in finals)


# 시킨 말은 짧다. 붙여 넣은 긴 글은 끝만 본다.
_MAX_CHARS = 200
_AFTER_MAX_CHARS = 40
_NUMBER = r"(?:\d{1,3}|(?<![가-힣])(?:한|두|세|석|네|넉|다섯|여섯|일곱|여덟|아홉|열(?:한|두)?|반|몇))"
_HOUR = (
    rf"(?:{_NUMBER}\s?시(?!간|장|청|작|도)(?:\s?\d{{1,2}}\s?분|\s?반|\s?정각)?|\d{{1,2}}:\d\d|(?<![가-힣])(?:정오|자정))(?:쯤|경)?"
)
_LENGTH = rf"(?:{_NUMBER}\s?(?:초|분|시간|일|주일?|달|개월)(?:\s?반|\s?\d{{1,2}}분)?|(?<![가-힣])(?:하루|이틀|사흘|나흘|일주일|조금|좀))"
_DAY = r"[월화수목금토일]요일"
_PART = r"(?<![가-힣])(?:아침|점심|저녁|밤|새벽|오전|오후|출근|퇴근|자기)"
_EACH = (
    r"(?:(?<![가-힣])(?:매(?:일|주|달|월|년|시간|시|분)(?:매일|같이)?(?![가-힣])|날마다|격[일주]|(?:평일|주말|주중|시간|정각)마다)"
    rf"|{_PART}마다|(?!몇){_NUMBER}\s?(?:분|시간|일|주|달|개월)(?:마다|에\s한\s?번(?:씩)?)|(?:{_DAY}|(?!몇){_HOUR})마다)"
)
_AT = r"(?:에(?:는|도|만)?(?=\s|$)|마다|(?:이|가)?\s?되면)"
# 알릴 때가 분명한 말: "7시에", "30분 뒤에", "회의 10분 전에"
_MOMENT = rf"(?:{_HOUR}{_AT}|{_LENGTH}\s?(?:만\s|정도\s)?(?:(?:뒤|후|전)에|있다가?|이따가?|지나(?:면|서)))"
_DATE = (
    rf"(?:(?<![가-힣])(?:오늘|내일|모레|글피|그날|다음\s?[주달]|이번\s?주|주말|평일)|{_DAY}|\d{{1,2}}일|{_PART}(?:\s?[때전후])?"
    rf"|{_LENGTH}\s?(?:뒤|후)|{_HOUR})"
)
_THEN = r"(?<![가-힣])(?:내일|모레|글피|그\s?때|그\s?시[각간]에)"
_WHEN = re.compile(rf"(?P<each>{_EACH})|(?P<moment>{_MOMENT})|(?P<on>{_DATE}{_AT}|{_THEN})|(?P<date>{_DATE})")
_ONLY_WHEN = re.compile(rf",?(?:\s*(?:{_EACH}|{_MOMENT}|{_THEN}|{_DATE}(?:{_AT})?)(?:부터|요)?)+\s*")

# "알려 줘서 고마워", "알려 달라고 했잖아", "알려 줄 수 있는 게 뭐야?" 는 시키는 말이 아니다.
_PLEASE = (
    r"\s?(?:줘(?!야|서|도)|주(?:세요|십시오|시겠|라(?![고는])|렴|실\s?(?:수\s?있(?!는)|래)|시?면\s?(?:안|좋|고맙|감사))|줬으면|줄\s?(?:수\s?있(?!는)|래)"
    r"|달라(?![고는던])|다오|둬|부탁)(?!\s?(?:라|이라|하)고|라는)"
)
_TELL = (
    r"(?:알려|말해|얘기해|이야기해|일러|불러|전해|읽어|들려|챙겨|상기시켜|연락해|전화해|(?:문자|카?톡|브리핑|잔소리|리마인드|노티)\s?해"
    r"|보내|물어봐|(?<=라고)\s?해)"
)
_LOOK = r"(?:요약|정리|확인|체크|점검|검색|번역|조사|기록|업데이트)\s?해|찾아|모아|골라|뽑아"
_ASK = re.compile(
    rf"(?P<tell>{_TELL})(?:{_PLEASE}|(?P<bare>)(?=[\s~]*$))|(?P<look>{_LOOK}){_PLEASE}|(?P<any>[가-힣]{{1,8}}){_PLEASE}"
)
_WAKE = re.compile(rf"깨워(?:(?P<asks>{_PLEASE})|[\s~]*$)")
_ALARM = r"(?:알림|알람|타이머|리마인더|리마인드|브리핑|모닝콜)"
_ASK_ALARM = re.compile(
    rf"{_ALARM}[을를도만]?\s?(?:(?:하나|좀|다시|꼭|새로)\s)*"
    rf"(?:(?:맞춰|설정해|켜|해|걸어|만들어|보내|등록해|예약해|추가해|잡아|넣어|울려)?{_PLEASE}|(?:설정|등록|예약)?\s*$)"
)
_TIMER = re.compile(
    rf"(?:{_LENGTH}(?:짜리)?\s?타이머\S?|타이머\S?\s{_LENGTH})\s?(?:(?:하나|좀)\s)?(?:(?:맞춰|설정해|켜|해|재){_PLEASE}|$)"
)
_CHANGE = re.compile(
    rf"(?:{_ALARM}|스케줄|(?:알려|보내|깨워)\s?주는\s?[거것건])[^\n]*"
    rf"(?:꺼|취소해|지워|삭제해|없애|멈춰|중지해|그만해|바꿔|변경해|수정해|옮겨|미뤄|당겨|늦춰){_PLEASE}"
)
# "비 오면 알려 줘". "다 되면", "결과 나오면" 은 하던 일이고 "틀린 게 있으면" 은 지금 볼 것이다.
_WHEN_IT_HAPPENS = re.compile(
    r"(?:(?:(?<![가-힣])(?:오|내리|오르|그치|넘으|뜨|(?<!결과 )(?<!결과가 )(?<!답 )(?<!답이 )나오|바뀌|변하|열리|생기|들어오|올라오|내려가|올라가|풀리|나쁘|심하|추우|더우|높으|낮으|강하|막히|늦어지"
    r"|(?:표|자리|공석)(?:가|이)?\s나|(?:올|내릴|추울|더울)\s것\s같으)"
    r"|(?<!고쳐)(?<!만들어)지|\d\S{0,6}\s?되|(?:도착|시작|재입고|입고|품절|공개|발표|출시|출발|개봉|오픈|할인|세일|마감|지연|취소|연기|결항|파업)\s?[하되])면\s"
    # "취소표가 나올 때마다". "필요할 때마다", "물어볼 때마다" 는 사용자가 말할 때이다.
    rf"|(?:(?<![가-힣])올|내릴|오를|뜰|나올|바뀔|변할|열릴|생길|들어올|올라올|내려갈|올라갈|풀릴)\s?때(?:마다)?\s)"
    rf"(?:(?:꼭|바로|좀|다시|폰으로|나한테|[가-힣]{{1,4}}해서|{_DATE}에)\s){{0,2}}(?:(?:\S{{1,10}}\s){{0,3}}\S{{1,10}}라고\s)?{_TELL}{_PLEASE}"
)
_SUBJECT = re.compile(r"(?:^|\s)(?:나|난|전)\s|[가-힣][이가은는]\s")
_ADVERB = re.compile(
    r"(?<!\S)(?:꼭|좀|다시|또|한\s?번(?:만|씩)?|하나씩?|미리|바로|잊지\s?말고|까먹지\s?말고|[나저](?:한테|에게)|내게|제게|폰으로|알림으로"
    r"|(?:문자|카?톡|메시지)(?:[를을로]|으로)?|간단[히하]게?|간략[히하]게?|짧게|자세[히하]게?|\d+\s?(?:개|가지|줄|건|문장|단어)(?:씩|만|로)?|[가-힣]*해서|모아서?|골라서?|뽑아서?|찾아서?"
    r"|나랑|내|제)(?!\S)"
)
_AS_SAID = re.compile(r"(?:[라다자냐]고|도록|게끔|하게|가게)$")
_TO_OTHERS = re.compile(r"(?<![나저])(?:에게|한테|께)(?=\s|$)")
# "7시에 출발하는 기차", "매일 먹을 반찬", "매일 먹기 좋은 과일". "오늘 할 일" 은 일정이다.
_MODIFIES = re.compile(
    r"(?:[가-힣]는|[가-힣]을|(?<![가-힣])(?:할(?!\s일)|볼|쓸|갈|탈|올|살|칠|[가-힣]{1,3}(?:할|킬|릴|만한)))(?=\s)|[가-힣]기(?:에|가)?\s(?:좋|쉬|편|딱|적당)"
)
# "3시에 온 메일", "3시에 잡힌 회의". 받침이 ㄴ, ㄹ 인 지역과 날은 아니다.
_DESCRIBED = re.compile(rf"(?<!\S)(?!(?:서울|울산|부산|대전|인천|수원|천안|오늘|내일|주간|월간)\s)\S*[{_ending_in(4, 8)}]\s")
_ASKS_NOW = re.compile(r"뭐|무엇|뭘|몇|어디|언제|누구|누가|얼마|어떤|어떻|어느|왜|무슨|(?:데|니까|려고|려면)(?:\s|$)|(?<!라)(?<!냉)면\s")
# "매일 운동하는 법", "매주 월요일 회의 시간" 은 지금 답할 것이다.
_ABOUT = re.compile(
    r"(?:법|방법|이유|까닭|효과|효능|장점|단점|부작용|차이|뜻|의미|순서|습관|루틴|계획|식단|양식|공식|팁|요령|시간|장소|위치|주소|번호|이름)[을를도만]?$"
)
_NEWS = re.compile(
    r"(?:날씨|기온|미세\s?먼지|비\s?소식|뉴스|소식|기사|일정|할\s?일|환율|주가|주식|증시|코스피|나스닥|시세|가격|비트코인|교통|메일|운세"
    r"|회의|미팅|약속|수업|약|결과|점수|명언|단어|퀴즈|메뉴|상황|현황|정보|요약|브리핑)[을를도만]?$"
)
# 준 글을 고치거나 옮겨 달라는 말에 든 부탁은 그 글이다.
_ON_TEXT = r"(?:번역|영작|통역|교정|맞춤법|요약|영어로|일본어로|중국어로|한국어로|무슨\s?뜻|고쳐|바꿔|다듬어)"
_TEXT_ORDER = re.compile(rf"{_ON_TEXT}\s?(?:해\s?)?(?:줘|주세요|부탁|봐|[:\n]|$)")
_TEXT_AFTER = re.compile(rf"\s?(?:[를을이가는은란]|라는\s?말|이란)?\s?(?:\S+\s)?{_ON_TEXT}")

_EVERY = (
    r"\b(?:(?:every|each)\s+(?:single\s+|other\s+)?(?:\d+\s+)?(?:day|morning|noon|afternoon|evening|night|week(?:day|end)?s?|month|year"
    r"|min(?:ute)?s?|hours?|(?:mon|tues|wednes|thurs|fri|satur|sun)day)|daily|weekly|monthly|hourly|nightly)\b"
)
_ENGLISH_PLEASE = (
    r"(?:^\W*|,\s*|\b(?:please|pls|can you|could you|will you|would you|and|then|day|morning|evening|night|tomorrow|tonight|noon|minutes?"
    r"|hours?|\d(?:\s?[ap]m)?)\s+)"
)
_ENGLISH_REMIND = re.compile(
    rf"{_ENGLISH_PLEASE}(?:wake\s+me|set\s+(?:an?|the|my)\s+(?:\S+\s)?(?:alarm|timer|reminder)|remind\s+me(?!\s+(?:again\s+)?(?:of\s+)?(?:what|how|who|when|where|why|which)\b)"
    r"|(?:tell|text|ping|notify|alert|message|call|let)\s+me(?:\s+know)?(?:\s+again)?\s+(?:at\s+\d|in\s+(?:\d+|an?|half)\s|tomorrow\W*$|tonight\W*$)"
    r"|(?:notify|alert|ping|tell|let)\s+me(?:\s+know)?\s+(?:when|once|as soon as)\s+(?!you\b)(?!.*\b(?:done|finish\w*|ready|complete\w*)\b))",
    re.IGNORECASE,
)
_ENGLISH_ASK = re.compile(
    rf"{_ENGLISH_PLEASE}(?:(?:send|text|e-?mail|tell|give|notify|alert|ping|message|update|brief|show|get|read)\s+me"
    r"|(?:check|summari[sz]e|read|send|post)\s+(?:my|the|a)\b)",
    re.IGNORECASE,
)
_ENGLISH_EVERY = re.compile(_EVERY, re.IGNORECASE)
_ENGLISH_NOW = re.compile(r"\b(?:i|we|people|which|that|what|why|how|who)\b(?:\s+\w+)*?\s+(?:every|each|daily|weekly)\b|\b(?:how|why)\b", re.IGNORECASE)

# 맡긴 일은 답을 쓰면 끝난다. 그 답에 적은 "내려가면 알려드림" 은 지킬 수 없는 말이다.
_ON_AND_ON = r"(?<![가-힣])(?:앞으로도?|계속|수시로|주기적으로|정기적으로|꾸준히|틈틈이)"
_LATER = re.compile(
    rf"{_EACH}|{_MOMENT}|{_THEN}|{_DATE}{_AT}|(?:{_ON_AND_ON}|(?<![가-힣])(?:나중에|다음에|또))(?=\s)"
    rf"|[가-힣](?:면|는\s?(?:대로|즉시))\s|지켜(?:본\s(?:뒤|후|다음)에?|보고|보다가?)\s|[{_ending_in(8)}]\s?때(?:마다)?\s"
)
_I_WILL = re.compile(
    rf"(?:{_TELL}|챙겨)\s?(?:드리겠|드릴[게께]|드릴\s?예정|줄[게께]|주겠|줄\s?예정)"
    r"|(?:연락|말씀|보고|안내|공지|문자|카?톡|메일|알림(?:을|도)?|소식(?:을|도)?)\s?(?:드리겠|드릴[게께]|드릴\s?예정|하겠|할[게께]|보내겠|보낼[게께]|보낼\s?예정)|알리겠|알릴[게께]"
    r"|(?<![가-힣])말(?:하겠|할[게께])"
)
# "앞으로도 계속 확인하겠습니다", "내일 아침에 다시 확인해 드리겠습니다". "로그인이 끝나면 다시 확인해 드리겠습니다" 와 "내일 날씨를 확인해
# 드리겠습니다" 는 지금 하는 일이다.
_KEEPS_LOOKING = re.compile(
    rf"(?:{_EACH}|{_ON_AND_ON})\s(?:\S+\s){{0,4}}?(?:(?:확인|체크|점검|조회|추적|모니터링)(?:을|를)?\s?"
    r"(?:하겠|할[게께]|해\s?(?:드리겠|드릴[게께]|줄[게께]))|(?:지켜|살펴)\s?(?:보겠|볼[게께]))"
    rf"|(?:{_MOMENT}|{_DATE}{_AT}|{_THEN})\s(?:{_PART}에?\s)?(?:다시|또|한\s?번\s?더)\s(?:확인|체크|점검|조회)(?:하겠|할[게께]|해\s?(?:드리겠|드릴[게께]|줄[게께]))"
)
# "재입고되면 알려 드립니다" 는 가게의 안내를 옮긴 말일 수도 있어, 나중에 알려 달라고 했을 때만 비서의 말로 본다.
_I_DO = re.compile(
    rf"(?:{_TELL}|(?:연락|말씀|보고|안내|알림))\s?(?:드립니다|드려요|드림)(?![가-힣])|(?:확인|체크|점검|조회|지켜)\S*\s(?:\S+\s){{0,4}}{_TELL}\s?줌(?![가-힣])"
    r"|(?:(?:바로|즉시|꼭|다시)\s(?:알림|연락|보고|안내)|(?:알림|연락|보고|안내)\s?예정)(?=\W*$)"
)
# "자리가 나면 문자 드리겠다고 했습니다" 는 가게의 말을 전한 것이다.
_RELAYED = re.compile(r"다[고는며]|습니다(?:라[고는]|였)|요?라[고는]|대|답니다")
# "필요하시면 더 찾아 드릴게요" 는 사용자가 말하면 하겠다는 말이다.
_IF_YOU_ASK = re.compile(
    r"(?:필요|원|바라|괜찮|궁금|말씀|말|얘기|요청|부탁|답|답장|허락|승인|골라|정해|알려|보내|눌러)(?:하|해|만)?\s?\S{0,3}(?:시면|주면|하면|으면|면)\s|[가-힣]시면\s"
)
_ENGLISH_LATER = re.compile(
    r"\bI(?:['’]ll| will|['’]m going to)\b[^.\n]*\b(?:(?:let you know|notify|alert|ping|tell you|update you|message you|text you|e-?mail you|remind you|send you)\b"
    r"[^.\n]*\b(?:if|when|once|as soon as|every|each|daily|weekly|tomorrow|tonight|later)|keep (?:checking|watching|monitoring|an eye|you (?:posted|updated)))\b"
    r"|\bI(?:['’]ll| will)\b[^.\n]*\b(?:every|each|daily|weekly|tomorrow)\b[^.\n]*\b(?:let you know|notify|alert|ping|tell you|update you|send you)\b"
    r"|\byou(?:['’]ll| will) (?:get|receive|hear)\b[^.\n]*\b(?:every|each|daily|weekly|from me)\b",
    re.IGNORECASE,
)
# "You'll get a confirmation email once the order ships" 는 가게의 안내를 옮긴 말일 수 있다.
_YOU_WILL_GET = re.compile(r"\byou(?:['’]ll| will) (?:get|receive|hear)\b[^.\n]*\b(?:if|when|once|as soon as)\b", re.IGNORECASE)
_ENGLISH_IF_YOU_ASK = re.compile(r"\bif you(?:['’]d)?\s(?:want|like|need|prefer|wish|tell|ask|say|let)\b|\blet me know\b", re.IGNORECASE)
_SENTENCE = re.compile(r"[^.!?？\n]+[?？]?")
_OFFER = re.compile(r"\s?(?:드릴까요|줄까요?|둘까요?|드려요|드려도 될까요)\s?[?？]")
_ENGLISH_OFFER = re.compile(r"\b(?:shall|should|do you want|would you like)\b.*\b(?:remind|wake|every|daily)\b.*\?", re.IGNORECASE)
_NEVER_MIND = re.compile(
    r"(?:\W*(?:아니(?:야|요|오)?|아냐|됐(?:어|다|고)?요?|괜찮아요?|고마워요?|감사(?:해요|합니다)|취소(?:해\s?줘)?|나중에(?:\s할게요?)?|하지\s?마(?:세요)?"
    r"|그만(?:해)?|안\s?해도\s?돼요?|필요\s?없어요?|no|nope|never\s?mind|thanks?(?:\s?you)?|cancel))+\W*",
    re.IGNORECASE,
)
_NEW_ASK = re.compile(r"[?？]|(?:알려|말해|보여|찾아|검색해|번역해|요약해|정리해|추천해|설명해|계산해)\s?(?:줘|주|봐)")


def asks_to_set(said: str, before: str = "", answered: str = "") -> bool:
    """이번 말이나, 비서가 되물은 바로 앞의 말에서 때를 정한 알림이나 되풀이되는 일을 시켰는지.

    before 와 answered 는 바로 앞에 나눈 말이다. "매일 날씨 알려 줘" 에 "몇 시에요?" 라고 물었으면 "7시" 도 그 일을 시키는 말이다.
    """
    if _sets(said):
        return True
    questions = [x for x in _SENTENCE.findall(answered) if x.endswith(("?", "？")) and not ANYTHING_ELSE.search(x)]
    said = said.strip()
    if not questions or _NEVER_MIND.fullmatch(said):
        return False
    offered = any(_ENGLISH_OFFER.search(x) or _sets(_OFFER.sub(" 줘", x)) for x in questions)
    # "아침마다 날씨를 보내 드릴까요?" 에 "내일은?" 은 새로 묻는 말이고, "8시로 해 줄래?" 는 시키는 말이다.
    timed = _WHEN.match(said) and (re.search(_HOUR, said) or not _NEW_ASK.search(said))
    if offered and (YES.fullmatch(said) or timed):
        return True
    return not _NEW_ASK.search(said) and _sets(before)


def promises_later(sentence: str, asked: bool) -> bool:
    """나중에 확인하거나 알려 주겠다고 한 문장인지. asked 는 때를 정한 알림이나 되풀이되는 일을 시켰는지이다."""
    sentence = QUOTED.sub(" ", sentence)[-_MAX_CHARS:]
    if sentence.rstrip().endswith(("?", "？")):
        return False
    if _ENGLISH_LATER.search(sentence) or asked and _YOU_WILL_GET.search(sentence):
        return not _ENGLISH_IF_YOU_ASK.search(sentence)
    if looks := _KEEPS_LOOKING.search(sentence):
        return not _RELAYED.match(sentence, looks.end()) and not _IF_YOU_ASK.search(sentence[: looks.start()])
    told = _I_WILL.search(sentence) or asked and _I_DO.search(sentence)
    if not told or _RELAYED.match(sentence, told.end()):
        return False
    before = sentence[: told.start()]
    return _LATER.search(before) is not None and not _IF_YOU_ASK.search(before)


def _sets(said: str) -> bool:
    said = QUOTED.sub(" ", said).strip()
    lines = [line for line in said.splitlines() if line.strip()]
    # 여러 줄이면 가운데는 붙여 넣은 글일 때가 많다.
    ends = [*lines[:1], *lines[1:][-1:]]
    for line in ends:
        earlier = "\n".join(other for other in ends if other is not line)
        for sentence in _SENTENCE.findall(line):
            if not _TEXT_ORDER.search(earlier) and (_sets_korean(sentence[-_MAX_CHARS:]) or _sets_english(sentence[-_MAX_CHARS:])):
                return True
            earlier += sentence
    return False


def _sets_korean(sentence: str) -> bool:
    if (woken := _WAKE.search(sentence)) and (woken["asks"] or not _SUBJECT.search(sentence[: woken.start()])):
        return True
    if _WHEN_IT_HAPPENS.search(sentence) or _TIMER.search(sentence):
        return True
    if not _WHEN.search(sentence):
        return False
    return bool(_ASK_ALARM.search(sentence) or _CHANGE.search(sentence)) or any(
        _is_timed(sentence, ask) for ask in _ASK.finditer(sentence)
    )


def _is_timed(sentence: str, ask: re.Match[str]) -> bool:
    """시키는 말(ask) 앞에 적은 때가 그 일을 할 때인지. "7시에 출발하는 기차 알려 줘" 의 7시는 기차의 때이다."""
    before, after = sentence[: ask.start()], sentence[ask.end() :]
    if _TEXT_AFTER.match(after) or ask["bare"] is not None and _SUBJECT.search(before):
        return False
    whens = [*_WHEN.finditer(before)]
    asked = before[whens[-1].end() :] if whens else before
    if len(after) <= _AFTER_MAX_CHARS and _ONLY_WHEN.fullmatch(after):
        # "날씨 알려 줘, 매일 아침 7시에"
        whens += _WHEN.finditer(after)
    if not whens or _TO_OTHERS.search(before[: whens[0].start()]) and whens[0].string is before:
        return False
    each = any(x["each"] for x in whens)
    moment = any(x["moment"] for x in whens)
    thing = _ADVERB.sub(" ", asked).strip()
    if not each and ask["tell"] in ("보내", "전해") and ("메일" in asked or _TO_OTHERS.search(asked)):
        # "3시에 간다고 메일 보내 줘"
        return False
    if re.search(_ALARM, asked) or re.search(_PLEASE, asked) or _TO_OTHERS.search(thing.split()[-1] if thing else ""):
        return False
    # "9시에 오늘 있는 일정 알려 줘" 에서 '있는' 은 오늘의 일정을 말한다.
    if not re.match("오늘|내일|그날", whens[-1][0]) and not _AS_SAID.search(thing) and _MODIFIES.search(f"{thing} "):
        return False
    if each and moment:
        return True
    if not thing:
        return ask["any"] is None and (each or any(x["moment"] or x["on"] for x in whens))
    if _AS_SAID.search(thing):
        return ask["tell"] is not None and (each or any(x["moment"] or x["on"] for x in whens) or thing.endswith("라고"))
    if _ASKS_NOW.search(thing) or _ABOUT.search(thing):
        return False
    if each:
        return ask["any"] is None
    return moment and ask["tell"] is not None and _NEWS.search(thing) is not None and not _DESCRIBED.search(thing)


def _sets_english(sentence: str) -> bool:
    if _ENGLISH_REMIND.search(sentence):
        return True
    return bool(_ENGLISH_EVERY.search(sentence) and _ENGLISH_ASK.search(sentence) and not _ENGLISH_NOW.search(sentence))

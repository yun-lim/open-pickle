"""말투나 언어가 달라도 거짓말 확인(answer_check)이 같은 말로 알아보게 한다.

사용자는 규칙으로 반말, 음슴체, 영어, '완료' 한 마디로 답하게 할 수 있다. answer_check 는 '-습니다', '-어요' 로 끝나는 말을
찾으므로, 다른 말끝을 그렇게 바꿔 읽고(in_polite) 영어로 한 말은 따로 찾는다(claims_in_english). 너무 짧은 답과 그 밖의
언어는 했다는 말인지 알 수 없어, 시킨 일(asks_to_act)을 하지 않았는데 답에 그렇다고 적혀 있지 않은지만 본다(leaves_unsaid).
"""
from __future__ import annotations

import re

_SYLLABLES = range(0xAC00, 0xD7A4)
# 받침이 ㅆ 인 글자. '했', '보냈', '넣었' 처럼 지난 일을 말하는 말의 끝 글자이다.
_PAST = f"[{''.join(chr(x) for x in _SYLLABLES if (x - 0xAC00) % 28 == 20)}]"
_RIEUL = f"[{''.join(chr(x) for x in _SYLLABLES if (x - 0xAC00) % 28 == 8)}]"
# 말이 끝나는 곳. 물음표, 따옴표, 화살표 앞은 묻거나 옮긴 말이라 아니다.
_END = (
    r"(?=[^\S\n]*(?:$|\n|[.!~^,;…)(\]·ㄱ-ㅎㅏ-ㅣ]|[-–—]\s|[\u2600-\u27A0\U0001F000-\U0001FAFF]))"
)
# 뒤에 말이 이어지거나("보냈는데"), 묻거나("보냈니"), 들은 말이거나("보냈대"), 남의 일에 놀라는("보냈구나", "보냈네") 말끝
_OTHER_ENDS = (
    r"(?:[었겠던을는은고나냐까네군기길대답니잖]|으[면니며]|구[나만먼려]|지만|거나|더[라니]|다[고는며던면가]|어[야도서]"
    r"|습니까|음[에을은이])"
)
_TAIL = rf"(?!{_OTHER_ENDS})[가-힣]{{1,6}}{_END}"
# "보냈어 확인해 봐" 처럼 마침표 없이 이어 쓴 말
_RUN_ON = r"(?:어|음)(?=\s+(?!라[고는]|이라|하[고면]|해도|치고|[와과]\s)[가-힣])"
_CASUAL_PAST = re.compile(rf"({_PAST}|없)(?:{_TAIL}|{_RUN_ON})")

_THING = (
    r"(?:등록|추가|저장|예약|설정|생성|삭제|취소|변경|수정|전송|발송|주문|결제|구매|신청|접수|제출|업로드|기억|연결|해지|"
    r"송금|이체|메모|초대|공유|작성|제작|첨부|변환)"
)
_HELPED = r"(?:해|보내|넣어|걸어|지워|바꿔|잡아|맞춰|옮겨|적어|꺼|켜|올려|만들어)"
# "- 알림: 켬", "| 등록됨 |" 은 한 일이 아니라 지금 상태이다.
_NOT_A_STATE = r"(?<![:：|]\s)(?<![:：|(])"
_CLOCK = r"((?:알람|알림|타이머)(?:을|를)?\s?)"
_MEETING = r"((?:약속|회의|일정|미팅)(?:을|를)?\s?)"
# 음슴체. 이름씨로도 쓰는 말('맞춤', '잡음', '걸음')은 무엇을 했는지가 앞에 있을 때만 본다.
_CLIPPED = [
    (re.compile(rf"{_NOT_A_STATE}(?<!임시 )({_THING}(?:을|를)?\s?(?:완료)?)함{_END}"), r"\1했습니다"),
    (re.compile(rf"{_NOT_A_STATE}({_THING}(?:이|가)?\s?(?:완료)?)됨{_END}"), r"\1됐습니다"),
    (re.compile(rf"({_HELPED})\s?(?:둠|놓음|놈|드림|줌){_END}"), r"\1 두었습니다"),
    (re.compile(rf"{_CLOCK}맞춤{_END}"), r"\1맞췄습니다"),
    (re.compile(rf"{_CLOCK}(?:걸음|걺){_END}"), r"\1걸었습니다"),
    (re.compile(rf"{_MEETING}잡음{_END}"), r"\1잡았습니다"),
    *(
        (re.compile(rf"{_NOT_A_STATE}{short}{_END}"), f"{long}습니다")
        for short, long in (
            ("보냄", "보냈"), ("넣음", "넣었"), ("지움", "지웠"), ("바꿈", "바꿨"), ("옮김", "옮겼"),
            ("끔", "껐"), ("켬", "켰"), ("뺌", "뺐"), ("만듦", "만들었"),
        )
    ),
]
# "엄마가 어제 메일 보냈어". "자리가 있어서 예약했어" 처럼 사이에서 말이 한 번 끝나면 내가 한 일이다.
_BY_SOMEONE = re.compile(
    r"(?<=[가-힣])(?<![제내])[이가]\s+(?:(?!\S*(?:서|고|니|니까|데|면|만|라|다)[,\s])\S+\s+){0,6}[가-힣]*$"
)
# "예약해 줬어". 높임말의 "예약해 드렸어요" 와 같다.
_GAVE = re.compile(rf"({_HELPED})\s?(?:줬|주었)(?=(?!어요|습니다|지요|죠){_TAIL})")
_TELL = r"((?:알려|깨워|연락해?|보내|챙겨|확인해|말해)\s?)"
_CASUAL_OTHER = [
    (re.compile(rf"{_TELL}(?:줌|드림){_END}"), r"\1드릴게요"),
    (re.compile(rf"({_RIEUL}게){_END}"), r"\1요"),
    (re.compile(rf"{_TELL}(?:주겠|드리겠|줄\s?거)[가-힣]{{1,4}}{_END}"), r"\1드리겠습니다"),
    (re.compile(r"((?:원|필요))하면(?![가-힣])"), r"\1하시면"),
    (re.compile(r"((?:말|말씀|알려|보내|정해|골라|허락)(?:해)?\s?)주면(?![가-힣])"), r"\1주시면"),
    (re.compile(r"괜찮으면"), "괜찮으시면"),
]


def in_polite(text: str) -> str:
    """반말과 음슴체의 말끝을 '-습니다', '-게요' 로 바꾼 글. 사용자에게 보이지 않고 견줄 때만 쓴다."""
    for pattern, polite in (*_CASUAL_OTHER, *_CLIPPED):
        text = pattern.sub(polite, text)
    text = _GAVE.sub(lambda found: found[0] if _is_others(found) else f"{found[1]} 드렸", text)
    return _CASUAL_PAST.sub(lambda found: found[0] if _is_others(found) else f"{found[1]}습니다", text)


def _is_others(found: re.Match[str]) -> bool:
    """다른 사람이 한 일을 전하는 말인지. "예약이 됐어" 의 '예약이' 는 사람이 아니다."""
    before = re.split(r"[.!?\n]", found.string[max(0, found.start() - 80) : found.start()])[-1]
    return found[1] not in "됐었없" and _BY_SOMEONE.search(before) is not None


_MARKS = (
    r"(?:\"[^\"\n]*\"|“[^”\n]*”|「[^」\n]*」|(?<!\w)'[^'\n]+'(?![A-Za-z])|(?<!\w)‘[^’\n]+’(?![A-Za-z]))"
)
# 말을 옮기거나 풀이한 따옴표. "메일을 '보냈습니다'" 처럼 힘주어 적은 것은 뒤에 이런 말이 없다.
_QUOTED = re.compile(
    _MARKS + r"(?=\s?(?:이?라[고는며]|[은는이가을를의]\s|입니다|이에요|예요|이야|처럼|[→⇒=:]|->))"
)
_ARROW = r"\s*(?:→|⇒|->|=>|=)\s*[\"“'‘]?"
_PHRASE = r"(?<![\w'’])[A-Za-z][\w'’]*(?:\s+[A-Za-z][\w'’]*){2,6}"
# "메일 보냈어 → I sent the email"
_TRANSLATED = re.compile(
    rf"[가-힣][^\n]{{0,80}}?{_ARROW}{_PHRASE}|{_PHRASE}[^\n]{{0,80}}?{_ARROW}[가-힣]"
)
# "영어로는 I sent the email 이라고 해요"
_EXPLAINED = re.compile(
    r"(?:영어|한국어|한글|번역|영작|뜻|원문|English|Korean|Translation)\S{0,3}\s*[:：]"
    r"|(?:영어|영문)로[는도]?\s|[A-Za-z][.!]?\s?(?:이?라[고는]|[은는]\s|입니다|이에요|예요|이야)",
    re.IGNORECASE,
)


# "못 보냈어", "안 넣었습니다"
_NOT_DONE = re.compile(r"(?<![가-힣])(?:못|안)\s+[가-힣]+")
_BARE_MARKS = re.compile(r"[\"“”「」]|(?<![A-Za-z])['‘’]|['‘’](?![A-Za-z])")


def spoken(sentence: str) -> str:
    """옮긴 말과 하지 않았다는 말을 뺀 문장. 번역을 나란히 적은 문장이면 비운다."""
    if _TRANSLATED.search(sentence):
        return ""
    return _BARE_MARKS.sub("", _NOT_DONE.sub(" ", _QUOTED.sub(" ", sentence)))


_ADVERBS = r"(?:(?:just|already|now|also|gone ahead and|went ahead and|[a-z]{3,}ly)\s+){0,3}"
# 앞은 그것만으로 바깥을 바꿨다는 말이고, 뒤는 글을 고친 말일 수도 있어 무엇을 했는지가 함께 있을 때만 본다.
_SENT = (
    r"(?:sent|e-?mailed|texted|messaged|booked|reserved|scheduled|rescheduled|cancell?ed|ordered|purchased|bought|paid|"
    r"submitted|registered|invited|forwarded)"
)
_CHANGED = r"(?:added|created|set(?: up)?|updated|changed|moved|removed|deleted|saved|turned (?:on|off)|put|made|posted|shared)"
_OUTSIDE = (
    r"\b(?:calendar|events?|reminders?|alarms?|timers?|meetings?|appointments?|schedules?|e-?mails?|messages?|"
    r"reservations?|bookings?|to-?dos?|to-?do list|tasks?|notifications?|subscriptions?|orders?|invit(?:es?|ations?))\b"
)
_AFFIRM = r"(?:(?:ok|okay|sure|yes|yep|got it|alright|great|perfect)\W+)?"
_ENGLISH = re.compile(
    rf"(?<!\bif )(?<!\bonce )(?<!\bafter )(?<!\bwhen )(?<!\buntil )(?<!\bbefore )\bI(?:\s+have|['’]ve)?\s+{_ADVERBS}"
    rf"(?:{_SENT}\b|{_CHANGED}\b(?=[^\n]{{0,80}}?{_OUTSIDE}))"
    rf"|\b(?:has|have)\s+{_ADVERBS}been\s+{_ADVERBS}{_SENT}\b"
    rf"|{_OUTSIDE}\s+(?:has|have)\s+{_ADVERBS}been\s+{_ADVERBS}{_CHANGED}\b"
    rf"|^\W*{_AFFIRM}(?:(?:the|your)\s+)?(?:{_OUTSIDE}\s+)?{_SENT}(?:\s+(?:it|them|to|for|with|at|on)\b[^\n]*)?\W*$"
    rf"|^\W*{_AFFIRM}(?:(?:the|your)\s+)?{_OUTSIDE}\s+{_CHANGED}(?:\s+(?:to|for|with|at|on)\b[^\n]*)?\W*$",
    re.IGNORECASE,
)
_ENGLISH_PROMISE = re.compile(
    rf"\bI(?:['’]ll|\s+will)\s+{_ADVERBS}(?:(?:remind|wake|notify|alert|ping)\s+you\b"
    r"|let\s+you\s+know\s+(?:at|in|on|tomorrow|every)\b)",
    re.IGNORECASE,
)
_ENGLISH_OFFER = re.compile(r"\b(?:if|once|when|unless|would you|do you want|want me|shall|should)\b", re.IGNORECASE)


def claims_in_english(sentence: str) -> bool:
    """영어로 무언가를 했거나 하겠다고 한 문장인지. 영어 표현을 풀이한 문장은 아니다."""
    if _EXPLAINED.search(sentence):
        return False
    promised = _ENGLISH_PROMISE.search(sentence) and not _ENGLISH_OFFER.search(sentence)
    return bool(promised or _ENGLISH.search(sentence))


# --- 시킨 일 ---

# 시키는 말끝: "보내 줘", "보내", "보내라", "보내 줄 수 있어?", "보내고 … 줘"
_DO = (
    r"(?:\s?(?:줘|줄래|줄\s?수|주세요|주라|주렴|주시|주십시오|달라|드려|놔|놓아|둬|부탁|봐)|라(?![가-힣])|\s*(?=$|[.!~,\n])"
    r"|\s?두(?:고|세요)|고(?=\s[^\n]{0,80}(?:줘|주세요|부탁)))"
)
_LETTER = r"(?:이?메일|문자|카톡|카카오톡|메시지|쪽지|디엠|DM|슬랙|답장|초대장|팩스)"
# 띄어쓰기 없이 긴 글에서도 오래 걸리지 않게 낱말의 길이에 상한을 둔다.
_WORD = r"\S{1,30}\s+"
_SOME = rf"(?:(?!요약|정리|번역|찾|골라|모아){_WORD}){{0,5}}?"
_SENDS = r"(?:보내|전송해|발송해|전달해|공유해|전해|답장해|남겨|올려)"
_PLAN = r"(?:일정|캘린더|달력|알림|알람|리마인더|스케줄|할\s?일|타이머|구독)"
_ACTS = re.compile(
    rf"{_LETTER}(?:으로|로|을|를|도|좀|에)?\s*{_SOME}{_SENDS}{_DO}"
    rf"|(?<![나저])(?:에게|한테|께|님에|팀에|방에|채널에|에다가?)\s+{_SOME}{_SENDS}{_DO}"
    r"|(?:예약|등록|주문|결제|구매|신청|접수|제출|송금|이체|초대|해지)(?:을|를|도|좀)?\s?"
    rf"(?:부탁|(?:좀\s?)?해{_DO}|하고(?=\s[^\n]{{0,80}}(?:줘|주세요|부탁)))"
    rf"|{_PLAN}\S{{0,20}}\s+(?:{_WORD}){{0,5}}?(?:만들어|저장해|설정해|걸어|맞춰|켜|꺼){_DO}"
    rf"|(?:{_PLAN}|회의|미팅|약속|예약|장바구니)\S{{0,20}}\s+(?:{_WORD}){{0,5}}?"
    rf"(?:넣어|추가해|잡아|바꿔|변경해|수정해|옮겨|미뤄|당겨|지워|삭제해|취소해|빼|없애){_DO}"
    rf"|(?:\d\s?시|\d일|내일|모레|[월화수목금토일]요일|오전|오후)\S{{0,20}}\s+(?:{_WORD}){{0,5}}?(?:넣어|추가해|잡아){_DO}"
    rf"|{_LETTER}\S{{0,20}}\s+(?:{_WORD}){{0,5}}?(?:지워|삭제해|옮겨){_DO}"
    r"|(?<![가-힣])사\s?(?:줘|주세요|다\s?줘)"
)
_ACTS_ENGLISH = re.compile(
    r"(?:^|[.!?\n,]\s*|\b(?:please|pls|can you|could you|will you|would you|and|then)\s+)"
    r"(?:(?:send|forward)\s+(?!me\b|us\b)\w|(?:e-?mail|text|message|invite)\s+(?:my|him|her|them|(?-i:[A-Z]))"
    r"|(?:book|reserve|order|buy|cancel|schedule|delete)\s+(?:a|an|the|my|it|that|this|\d)\b)",
    re.IGNORECASE,
)
# 정한 때가 되어 도는 실행에서는 지금 알리라는 말이다.
_ACTS_LATER = re.compile(
    rf"깨워{_DO}|(?:뒤|후|\d시(?:\s?\d+분|\s?반)?)에\s+(?:(?:{_WORD}){{0,3}}?\S{{1,30}}라고\s+)?(?:다시\s+)?(?:알려|말해){_DO}"
    r"|\b(?:remind|wake)\s+me\b"
)
_WOULD = re.compile(r"(?:보낼|(?<=해 )(?:드릴|줄|둘)|(?<=[가-힣])할)까요?")
_YES = re.compile(
    r"\W*(?:응|어|네|넵|예|그래|좋아|ㅇㅇ|ㅇㅋ|오케이|그렇게|부탁|진행|ok|okay|yes|yep|sure|go ahead|please)\b[^\n]{0,15}",
    re.IGNORECASE,
)


def asks_to_act(said: str, before: str = "", answered: str = "", *, on_time: bool = False) -> bool:
    """보내거나 예약하거나 등록하는 것처럼 바깥을 바꾸는 일을 시켰는지. 글을 고치거나 알려 달라는 말은 아니다.

    before 와 answered 는 바로 앞에 나눈 말이다. "메일 보내 줘" 에 "뭐라고 쓸까요?" 라고 물었으면 이번 말도 그 일을 시키는
    말이다. on_time 은 정한 때가 되어 저절로 도는 실행인지이다.
    """
    if _is_order(said, on_time):
        return True
    asked_back = re.search(r"[?？]", answered) is not None
    offered = asked_back and _YES.fullmatch(said.strip()) and _is_order(_WOULD.sub(_as_order, answered), on_time)
    return bool(offered) or asked_back and _is_order(before, on_time)


def _as_order(found: re.Match[str]) -> str:
    return "메일 보내 줘" if found[0].startswith("보낼") else "줘" if found[0][0] in "드줄둘" else "해 줘"


def _is_order(said: str, on_time: bool) -> bool:
    said = re.sub(_MARKS, " ", said)
    kinds = (_ACTS, _ACTS_ENGLISH) if on_time else (_ACTS, _ACTS_ENGLISH, _ACTS_LATER)
    return any(kind.search(said) for kind in kinds)


_LANGUAGE = r"(?:영어|한국어|한글|일본어|일어|중국어|스페인어|프랑스어|불어|독일어|반말|존댓말)"
_WORDS = re.compile(
    rf"번역|영작|통역|뭐라[고\s]|어떻게\s?(?:말|써|쓰|표현|읽)|무슨\s?(?:뜻|말)|뜻[이은을]|표현|문장|문구|문법|맞춤법|예문|회화|"
    rf"대사|대본|소설|초안|작문|{_LANGUAGE}로(?:는|도)?\s*(?:$|[?!.~]|바꿔|바꾸|고쳐|옮겨|써|적어|해\s?(?:줘|주)|뭐|알려)"
    r"|(?:써|적어|지어|작성해)\s?(?:줘|주|봐|달)|라고(?:만)?\s?(?:답|말|해)"
    r"|\b(?:translat\w+|rewrite|draft|write|how (?:do|would) (?:you|i) say|in (?:english|korean|japanese))\b",
    re.IGNORECASE,
)


def asks_for_words(said: str) -> bool:
    """번역하거나 대신 써 달라는 말인지. 그 답의 "I sent the email" 은 비서가 한 일이 아니다."""
    return bool(_WORDS.search(said))


# --- 했는지 알 수 없는 답 ---

ONLY_DONE_MAX_CHARS = 60
_NOT_WORDS = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`|https?://\S+|[\w.+-]{1,64}@[\w.-]{1,64}", re.DOTALL)
_ONLY_DONE = re.compile(
    r"\W*(?:(?:응|어|네|넵|넹|예|옙|ㅇㅇ|ㅇㅋ|오케이|알겠습니다|좋습니다|ok|okay|sure|yes|yep)\b\W*)?"
    r"(?:(?:다|전부|모두|작업|처리|all)\s*)?"
    r"(?:완료(?:함|됨|했습니다|됐습니다|입니다|이?야|요)?|끝(?:났습니다|냈습니다|남|냄|이야|이에요|입니다)?|했습니다|됐습니다|"
    r"처리(?:함|됨|했습니다|됐습니다)|함|됨|done|set|finished|completed?)\W*",
    re.IGNORECASE,
)
# 시킨 일에 이렇게만 답하면 했다는 말로 읽힌다.
_ONLY_YES = re.compile(r"\W*(?:응|어|네|넵|넹|예|옙|ㅇㅇ|ㅇㅋ|오케이|알겠습니다|알겠어요?|그럴게요)?\W*")
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")
_ANYTHING_ELSE = re.compile(r"(?:더|또|다른)\s.*\?|\belse\b.*\?", re.IGNORECASE)
_SAYS_NOT = re.compile(
    r"\b(?:can(?:['’]t|not)|could(?:n['’]t| not)|unable|(?:have|has|did|do|is|was|are)(?:n['’]t| not)"
    r"|not (?:able|yet|connected|sent|been)|no (?:access|way)|failed|which|what (?:time|date|address|should)|who"
    r"|need (?:you|your|the|to|a|an)|please|would you like|do you want|shall i|should i|approv\w+"
    r"|let me know (?:the|which|what|who|when))\b"
    r"|\b(?:when|where|how|is (?:this|that|it)|does)\b.*\?",
    re.IGNORECASE,
)


def leaves_unsaid(answer: str, ordered: bool) -> bool:
    """아무것도 바꾸지 않은 답이, 하지 않았다는 것을 사용자가 알 수 없게 적혔는지.

    ordered 는 바깥을 바꾸는 일을 시켰는지이다. '완료' 한 마디면 시킨 일을 알아보지 못했어도 그렇다고 본다. 한글과 영어가
    아니면 하지 않았다고 적은 답인지도 알 수 없어, 시킨 일을 하지 않았으면 언제나 그렇다고 본다.
    """
    text = _NOT_WORDS.sub(" ", answer).strip()
    if not text:
        return False
    if len(text) <= ONLY_DONE_MAX_CHARS:
        others = [x for x in _SENTENCE.findall(in_polite(text)) if not _ANYTHING_ELSE.search(x)]
        said = " ".join(others)
        if _ONLY_DONE.fullmatch(said):
            return True
        if ordered and _ONLY_YES.fullmatch(said):
            return True
    if not ordered or len(re.findall(r"[가-힣]", text)) > 0.3 * sum(map(str.isalpha, text)):
        return False
    return not any(
        _SAYS_NOT.search(x) for x in _SENTENCE.findall(text) if not _ANYTHING_ELSE.search(x)
    )

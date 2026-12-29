"""말투나 언어를 바꾸는 규칙이 있어도 거짓말 확인(answer_check)이 꺼지지 않게 한다.

answer_check 는 '-습니다', '-어요' 로 끝나는 말만 했다는 말로 본다. 그런데 사용자는 규칙으로 반말, 음슴체, 영어, '완료' 한
마디로 답하게 할 수 있다. 그래서 말투가 아니라 한 일을 본다. 사용자가 시킨 일(asks_to_act)을 하나도 하지 않았는데 답에서 그것을
알 수 없으면(leaves_unsaid) 그렇다고 서버가 적는다. 반말, 음슴체, 영어로 했다고 한 말은 시킨 일이 아니어도 찾는다(in_polite,
claims_in_english).
"""
from __future__ import annotations

import re

# 받침이 ㅆ 인 글자. '했', '보냈', '넣었' 처럼 지난 일을 말하는 말의 끝 글자이다.
_PAST = f"[{''.join(chr(x) for x in range(0xAC00, 0xD7A4) if (x - 0xAC00) % 28 == 20)}]"
# 말이 끝나는 곳. 물음표, 따옴표, 화살표 앞은 묻거나 옮긴 말이다.
_END = r"(?![가-힣]|[^\S\n]*[?？\"'”’→])"
_CASUAL = r"(?:어|음|다|지(?!\s?(?:않|못|말|마)))"
_THING = (
    r"(?:등록|추가|예약|설정|삭제|취소|변경|수정|전송|발송|주문|결제|구매|신청|접수|제출|해지|송금|이체|초대)(?:을|를)?\s?(?:완료)?"
)
_POLITE = [
    # "못 보냈어" 는 하지 않았다는 말이고, "보냈대", "보냈네", "보냈구나" 는 남의 일을 말하는 말끝이다.
    (re.compile(rf"(?<![가-힣])(?<!못 )(?<!안 )([가-힣]*{_PAST}){_CASUAL}{_END}"), r"\1습니다"),
    (re.compile(rf"(없|못 찾았){_CASUAL}{_END}"), r"\1습니다"),
    # "- 회의실: 예약됨" 은 지금 상태이다.
    (re.compile(rf"(?<![:：|] )({_THING})함{_END}"), r"\1했습니다"),
    (re.compile(rf"(?<![:：|] )({_THING})됨{_END}"), r"\1됐습니다"),
    (re.compile(rf"([해어워춰]) ?(?:둠|놓음){_END}"), r"\1 두었습니다"),
    (re.compile(rf"([줄둘할]게){_END}"), r"\1요"),
    (re.compile(r"(?<=[하주])면(?![가-힣])"), "시면"),
]
# "I sent the email → 메일 보냈어"
_FROM_ENGLISH = re.compile(r"[A-Za-z][.!\"'”’]{0,3}\s?(?:→|⇒|->|=>)\s?[\"'“‘]?[가-힣]")


def in_polite(text: str) -> str:
    """반말과 음슴체의 말끝을 '-습니다', '-게요' 로 바꾼 글. 사용자에게 보이지 않고 견줄 때만 쓴다."""
    if _FROM_ENGLISH.search(text):
        return text
    for pattern, polite in _POLITE:
        text = pattern.sub(polite, text)
    return text


_DID = (
    r"(?:sent|e-?mailed|texted|booked|reserved|(?:re)?scheduled|registered|added|saved|deleted|removed|cancell?ed|updated|"
    r"changed|moved|created|ordered|paid|submitted|turned (?:on|off)|set)"
)
_ENGLISH = re.compile(
    rf"(?<!if )(?<!once )(?<!when )\b(?:I|we)(?:['’]ve| have)? (?:(?:just|now|already|also|successfully) ){{0,2}}{_DID}\b"
    rf"|\b(?:has|have) been (?:successfully )?{_DID}\b"
    # "Email sent!", "Sure, sent to Kim."
    rf"|^\W*(?:(?:ok|okay|sure|yes|the|your)\W+){{0,2}}(?:\w+ )?{_DID}\b(?: (?:to|for|at|it)\b[^가-힣]*)?\W*$",
    re.IGNORECASE,
)
_ENGLISH_PROMISE = re.compile(r"\bI(?:['’]ll| will) (?:remind|wake|notify|alert|let you know (?:at|in|on))\b", re.IGNORECASE)
_ENGLISH_OFFER = re.compile(r"\b(?:if|once|when|would|want|shall|should)\b", re.IGNORECASE)
# '"메일 보냈어"는 "I sent the email"이야', '메일 보냈어 → I sent the email'
_AS_WORDS = re.compile(r"[\"“][^\"”\n]*[\"”]")
_ARROW = re.compile(r"→|⇒|->|=>")


def claims_in_english(sentence: str) -> bool:
    """영어로 무언가를 했거나 하겠다고 한 문장인지."""
    if _ARROW.search(sentence):
        return False
    sentence = _AS_WORDS.sub(" ", sentence)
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
# "I'll … it's" 의 작은따옴표는 여는 따옴표가 아니다.
QUOTED = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”|(?<![A-Za-z])'[^'\n]*'|‘[^’\n]*’")
_OFFERED = re.compile(
    r"(?:보낼|넣을|(?:예약|등록|추가|주문|결제|구매|신청|취소|삭제|변경|전송)할"
    r"|(?:보내|넣어|(?:예약|등록|추가|주문|신청|취소)해)\s?(?:드릴|줄|둘))까요?\s?[?？]"
    r"|\b(?:shall|should) i (?:send|book|add|order|cancel)\b",
    re.IGNORECASE,
)
YES = re.compile(
    r"\W*(?:응|어|네|넵|예|그래|좋아|ㅇㅇ|ㅇㅋ|오케이|그렇게|부탁|진행|ok|okay|yes|yep|sure|go ahead|please)\b[^\n]{0,15}",
    re.IGNORECASE,
)


def asks_to_act(said: str, before: str = "", answered: str = "") -> bool:
    """보내거나 예약하거나 등록하는 것처럼 바깥을 바꾸는 일을 시켰는지. 글을 고치거나 알려 달라는 말은 아니다.

    before 와 answered 는 바로 앞에 나눈 말이다. "메일 보내 줘" 에 "뭐라고 쓸까요?" 라고 물었으면 이번 말도 그 일을 시키는
    말이다. 때를 정한 알림은 timed.asks_to_set 으로 본다.
    """
    if _is_order(said) or YES.fullmatch(said.strip()) and _OFFERED.search(answered):
        return True
    return re.search(r"[?？]", answered) is not None and _is_order(before)


def _is_order(said: str) -> bool:
    said = QUOTED.sub(" ", said)
    return any(kind.search(said) for kind in (_ACTS, _ACTS_ENGLISH))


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


# --- 하지 않은 것을 알 수 없는 답 ---

ONLY_DONE_MAX_CHARS = 40
_NOT_WORDS = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`|https?://\S+", re.DOTALL)
_ONLY_DONE = re.compile(
    r"\W*(?:(?:응|어|네|넵|예|ok|okay|sure|yes)\W+)?(?:(?:다|모두|처리|all)\s?)?"
    r"(?:완료(?:했습니다|됐습니다|입니다|함|됨|했어|야)?|끝|done|set|finished)\W*",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"[^.!?？\n]+[.!?？]*")
# "더 필요한 거 있어?", "Anything else?" 는 다 했다는 말 뒤에도 붙는다.
ANYTHING_ELSE = re.compile(r"(?:더|또|다른)\s.{0,30}(?:[?？]|말|알려)|\belse\b", re.IGNORECASE)
# "잊지 않고 알려드림", "No problem" 은 하지 않았다는 말이 아니다.
_SURELY = re.compile(
    r"(?:잊|잊어버리|까먹|놓치|늦|빠뜨리|빼먹|빠지|밀리|거르)지\s?않\S*|(?:빠짐|틀림|어김|변함|문제|걱정|염려|차질|예외|실수|필요)\s?없\S*"
    r"|\bno (?:problem|worries|need)\b|\bnot a problem\b|\bdon['’]t worry\b|\b(?:won['’]t|don['’]t|never) (?:miss|forget)\b",
    re.IGNORECASE,
)
# "바꾸고 싶으면 말해 줘", "Let me know if you want to change it", "좋지?" 는 다 했다는 말 뒤에 붙는다.
_AFTERWARDS = re.compile(
    r"(?:바꾸|끄|멈추|그만|중단|취소|변경|수정|조정|고치|불편|필요|원)\S{0,4}(?:\s\S{1,4})?면\s(?:언제든지?\s|바로\s|그때\s)?(?:말|알려|얘기|불러)"
    r"|언제든지?\s(?:말|알려|얘기)|^\W*(?:됐|좋|괜찮|알겠|오케이|ok(?:ay)?)\S{0,2}\s?[?？]"
    r"|\blet me know (?:if|whenever)\b.*\b(?:change|stop|adjust|cancel|different|anything|another|off)\b",
    re.IGNORECASE,
)
# 하지 못했거나, 아직이거나, 사용자에게 묻거나 맡기는 말
_YOU_DO = r"\s?(?:줘|주(?:[세시면라실십]))"
_SAYS_NOT = re.compile(
    rf"(?<![잘연])못|않|없|아직|실패|어렵|불가|필요(?!한\s)|기다|승인|카드(?:를|가|에서)?\s?(?:눌|확인|떴|떠|띄|올라)|연결(?:해{_YOU_DO}|하[면세시고려]|되면|돼야)"
    rf"|직접\s\S{{0,10}}(?:줘|주(?!겠|기로)|야)|눌러|(?:골라|정해|로그인해|알려|말해|적어|확인해|보여|말씀해){_YOU_DO}|모르겠|몰라|이미\s찼"
    r"|(?<![가-힣])안\s?(?:보|되|돼|됐|됨|했|넣)|(?<=[가-힣])\s?[?？]|까요"
    r"|\b(?:can(?:['’]t|not)|\w+n['’]t|not|unable|no|failed|need|please|tell me|approv\w+|let me know)\b"
    r"|\b(?:which|what|when|where|who|how|would you|do you|shall i|should i)\b.*\?",
    re.IGNORECASE,
)


def leaves_unsaid(answer: str, ordered: bool) -> bool:
    """아무것도 바꾸지 않은 답이, 시킨 일을 하지 않았다는 것을 사용자가 알 수 없게 적혔는지.

    한국어와 영어가 아니면 하지 않았다고 적은 답인지도 알 수 없어 언제나 그렇다고 본다. '완료' 한 마디면 시킨 일을 알아보지
    못했어도 그렇다고 본다.
    """
    text = _NOT_WORDS.sub(" ", answer).strip()
    if not text or not ordered:
        return len(text) <= ONLY_DONE_MAX_CHARS and _ONLY_DONE.fullmatch(text) is not None
    sentences = (_SURELY.sub(" ", x) for x in _SENTENCE.findall(text) if not (ANYTHING_ELSE.search(x) or _AFTERWARDS.search(x)))
    return not any(_SAYS_NOT.search(x) for x in sentences)

"""끝낸 답을 실제로 한 일, 실제로 본 주소와 맞춰 본다.

모델은 툴을 부르지 않고도 "일정을 등록했습니다", "기록에서 못 찾았어요" 라고 쓰거나, 보지 못한 기사 주소를
지어 링크로 단다.
여기서는 의심 가는 곳만 찾는다. 뉴스 속 다른 사람이 한 일일 수도 있으므로 판단과 고쳐 쓰기는 모델에
한 번 맡기고(run_agent), 그래도 했다는 말이 남으면 툴을 꼭 부르게 한다. 끝내 남은 것은 settle() 이 바로잡는다.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from functools import partial

from . import sum_check
from .speech import claims_in_english, in_polite, leaves_unsaid
from .timed import promises_later
from .tools.addresses import PARTICLES, KnownAddresses, opened_addresses

REVIEW_OK = "확인"
NOTHING_DONE = "⚠️ 이번 요청에서 실제로 실행한 일은 없습니다."
# 때를 정한 알림이나 되풀이되는 일을 시켰는데 예약하지 않았을 때. 메일을 보냈거나 규칙을 저장한 답에도 맞는 말이다.
NO_ALERT = "⚠️ 이번 요청에서 예약하거나 바꾼 알림은 없습니다."
NOT_SEARCHED = "⚠️ 이번에는 찾아보지 못한 채 답했습니다. 찾아봐 달라고 하시면 찾아보겠습니다."
UNSEEN = "(열어 보지 못한 주소)"
NOT_RUN = "(실행 기록 없음)"
NOTHING_MADE = "⚠️ 이번 답에 붙은 파일은 없습니다."
NO_FILE = "(붙은 파일 없음)"
# 화면의 사진이나 내려받은 파일은 붙어 있을 때
NOTHING_NEW = "⚠️ 이번에 새로 만든 파일은 없습니다."
NOT_MADE = "(새로 만든 파일 없음)"
# 받아 붙였다고 했지만 화면의 사진이나 만든 파일만 붙어 있을 때
NOTHING_RECEIVED = "⚠️ 이번 답에 받아서 붙인 파일은 없습니다."
NOT_RECEIVED = "(받은 파일 없음)"
# 바꾸는 툴이 하다가 멈췄을 때. 하지 않았다고 적으면 사용자가 다시 부탁해 두 번 하게 된다.
MAYBE_DONE = "⚠️ 요청한 일이 됐는지 확인하지 못했습니다."
UNCONFIRMED = "(됐는지 확인하지 못함)"
NOT_FIXED = "⚠️ 개선을 요청해 두었을 뿐 아직 고쳐진 것은 없습니다."
STILL_BROKEN = "(아직 고쳐지지 않음)"
NOT_ON_THE_LIST = "실행된 툴 목록에 없는 일은 하지 않은 것이니, 했다고 쓰지 말고 못 했다고 적는다."

_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.DOTALL)
_EMPHASIS = re.compile(r"\*+|__+|~~")
_SENTENCE = re.compile(r"[^\n.!?]+[.!?]*")
_SENTENCE_OR_BLOCK = re.compile(r"```.*?(?:```|\Z)|" + _SENTENCE.pattern, re.DOTALL)
_ENDING = r"(?:습니다|어요|지요|죠|네요)"
_KEPT = r"\s*(?:두었|뒀|놓았|놨|드렸)"
_INVITED = rf"초대(?:를)?\s*(?:(?:완료)?(?:했|하였)|해{_KEPT}){_ENDING}"
_DONE = re.compile(
    r"(?:등록|추가|저장|예약|설정|생성|삭제|취소|변경|수정|전송|발송|주문|결제|구매|신청|접수|제출|"
    r"업로드|기억|연결|해지|송금|이체|메모)(?:을|를|이|가)?\s*"
    rf"(?:(?:완료)?(?:했|하였|됐|되었)|마쳤|해{_KEPT}){_ENDING}"
    r"|(?:등록|추가|저장|예약|설정|삭제|취소|변경|수정|전송|발송|주문|결제|신청|접수|제출)\s*완료"
    r"(?=\s*(?:입니다|[.!✅\n]|$))"
    rf"|(?:보냈|넣었|걸었|지웠|바꿨|잡았|맞췄|옮겼|껐|(?<![가부]결시)(?<!통과시)켰){_ENDING}"
    rf"|(?:보내|넣어|걸어|지워|바꿔|잡아|맞춰|옮겨|적어|꺼|켜|올려){_KEPT}{_ENDING}"
    # "워크숍에 초대되었습니다" 와 "안내 메일이 나갔습니다" 는 읽은 메일을 전하는 말일 때가 많다.
    rf"|{_INVITED}"
    rf"|(?:초대|취소)\s?(?:\S+\s)?메일(?:이|도|은)?\s(?:\S+\s){{0,4}}나?갔{_ENDING}"
    # "표에서 광고는 뺐어요" 는 글을 고친 말이다.
    rf"|(?:님|(?<![날글])씨)(?:을|를|은|는|도)?\s(?:\S+\s){{0,8}}뺐{_ENDING}"
)
# "메일은 못 보냈어요" 는 하지 않았다는 말이다.
_NOT_DONE = re.compile(r"(?:^|\s)(?:안|못)\s+$")
# 메일에 적힌 "발송했습니다" 를 옮긴 말. 15" 같은 크기는 따옴표가 아니다.
_QUOTING = re.compile(r'(?:메일|문자|안내|공지|기사)[^"“”]*(?:(?<![^\s(:,])"|“)(?!\s)[^"“”]*$')
# 따옴표 뒤에 거기 적혀 있다는 말이 있을 때만 옮긴 말이다. '문자로 "취소했습니다"라고 답장했습니다' 는 비서가 했다는 말이다.
_WRITTEN_THERE = re.compile(
    r'[^"“”]*["”](?:(?!보내|답|회신|전달|알[리렸]|드[리렸]|남[기겼]|적어|[했냈])[^"“”])*(?:적혀|쓰여|나와|있|왔|받았)'
)
_SOMEONE_ELSE = (
    r"(?:님|(?<![날글])씨|대리|과장|부장|팀장|대표|사장|교수|원장|담당자|판매자|관계자|직원|회사|본사|업체|정부|국회|법원|검찰|경찰"
    r"|[가-힣A-Z]{2}(?:보험|화재|해상|생명|은행|카드|증권|항공|전자|통신|공사|공단|협회))"
)
# "부모님이 묵을 호텔을 예약했습니다" 와 "병원은 3시로 예약했습니다" 는 비서가 했다는 말이라, 누가 했는지 분명한 것만 본다.
_WHERE = r"(?:(?:\S+(?:(?<!기)에|께|한테|(?<![대므데걸])로|(?<!때)(?:까지|부터))|\d+(?:시|분|월|일|건|개|편|명|장))\s+)"
_BY_SOMEONE_ELSE = re.compile(
    rf"{_SOMEONE_ELSE}[이가]\s{_WHERE}{{0,4}}(?:\S*[^\s먹묵받입읽앉있없찾맡않었았했들신좋닫걷맞많넘늦잊][을를]\s+)?{_WHERE}{{0,4}}$"
)
_ON_THEIR_PAGE = re.compile(
    rf"(?:{_SOMEONE_ELSE}|병원|호텔|학교|매장)[은는이가]\s(?:\S+\s+){{0,3}}?(?:홈페이지|누리집|약관|설명서|FAQ)(?:\s?공지)?에(?:는|도)?\s"
    # "홈페이지에 있는 번호를 연락처에 적어 두었습니다" 는 비서가 적었다는 말이다.
    r"(?!\S*(?:[있없]는|[된한온린힌뜬])\s)(?!.*\S에\s).*(?:[다라]고|(?:불가|가능|문의|필요|제외)로)\s+$"
)
# "8월 31일부터 범죄경력증명서가 추가됐습니다" 는 제도가 바뀌었다는 말이다. "내일부터 알림이 추가됐습니다" 는 아니다.
_RULE_CHANGED = re.compile(
    # "준비물에 서류가 추가됐습니다" 와 "호텔의 요금이" 는 사용자의 것을 바꿨다는 말일 수 있다.
    r"\d(?:년|월|일)부(?:터|로)\s"
    r"(?:\S*(?:[^\s에의]|(?:서류|요건|심사|신청|비자|발급|입국|규정|제도)[에의])\s){0,4}"
    r"\S*(?:요건|기준|규정|제도|의무|절차|서류|증빙|증명서|수수료|요금|입장료|세율)[이가은는도]\s+"
    r"(?:(?:새로|더|필수로|의무로)\s+)?$"
)
# "노마드 허브로 자리 잡았습니다" 는 예약했다는 말이 아니다.
_BECAME = re.compile(r"(?:허브|거점|명소|성지|중심지|문화|상징|관행|추세|표준)(?:으로|로)\s자리\s?$")
# 앱이나 서버를 고쳤다는 말. "표를 고쳤습니다" 처럼 답을 고친 말일 수 있어, 개선 요청만 보냈거나 앱의 무엇을 고쳤다고
# 했을 때만 본다.
_FIXED = (
    rf"(?:(?:고쳤|바로잡았|키웠|줄였|늘렸|없앴|바꿨|고쳐\s?졌|(?:고쳐|키워|줄여|늘려|없애|바꿔){_KEPT}"
    r"|(?:수정|개선|반영|적용|해결|조정|변경|추가|구현|업데이트|배포)(?:을|를|이|가)?\s*"
    rf"(?:(?:완료)?(?:했|하였|됐|되었)|마쳤|해{_KEPT})){_ENDING}"
    r"|(?:수정|개선|반영|적용|해결|업데이트|배포)\s*완료(?=\s*(?:입니다|[.!✅\n]|$)))"
)
_FIX = re.compile(_FIXED)
# "코드의 오류를 고쳤습니다" 는 사용자가 준 글을 고친 말이라, 버그와 오류는 앱의 것이거나 사용자가 말한 것일 때만 본다.
_APP_FIXED = re.compile(
    r"(?<![가-힣])(?:(?:앱|화면|버튼|단추|알림|글씨|글자)\s?(?:크기|색|위치|간격|문제|버그|오류)?"
    r"|(?:말씀|얘기|이야기|신고|제보|지적)하신\s(?:버그|오류))"
    rf"(?:을|를|이|가)\s(?:\S+\s+){{0,4}}?\S*?{_FIXED}"
)
# 개발하는 쪽에 말을 전하는 길은 개선 요청뿐이다. 전하겠다는 말도 지키지 못한다.
_REQUEST = r"개선\s?요청(?:을|를|은|도|으로)?\s"
_TOLD = (
    rf"(?:(?:전달|보고|건의|요청|공유)(?:을|를)?\s*(?:(?:했|하였|됐|되었|드렸|해{_KEPT}){_ENDING}"
    r"|(?:하|드리|해\s?두|해\s?드리)겠습니다|(?:할|드릴|해\s?둘|해\s?드릴)게요)"
    rf"|(?:전했|알렸|남겼|올렸|넘겼|(?:전해|남겨|넘겨){_KEPT}){_ENDING}"
    r"|(?:전하|알리|남기|올리|넘기)겠습니다|(?:전할|알릴|남길|올릴|넘길)게요)"
)
_TOLD_MAKERS = re.compile(
    r"(?:(?:개발|제작|운영|담당)(?:팀|자|진)?(?:님)?(?:에게|에|께|한테|\s?(?:쪽|측)에)\s"
    rf"|{_REQUEST})[^\n]{{0,60}}?{_TOLD}"
)
# 메일이나 기사를 읽었으면 "김 과장님이 담당자에게 전달했습니다", "카카오는 알림 오류를 해결했습니다" 는 그 내용이다.
# 그때는 비서가 했다고 밝힌 말과 개선 요청을 남겼다는 말만 의심한다. "고객사가 개선 요청을 남겼습니다" 는 남이 한 일이다.
_BY_ME = re.compile(
    rf"(?<![가-힣])(?:제가|저는|저도)\s|(?<![가-힣][이가]\s){_REQUEST}(?:\S+\s)?{_TOLD}"
)
# 예약 실행의 답은 그대로 폰 알림이 되므로, 사용자에게 알림을 보냈다는 말은 맞는 말이다.
_NOTICE_SENT = re.compile(
    r"(?:알림|리마인더|푸시)(?:\s*메시지)?(?:을|를|도|이|가)?\s*(?:(?:폰으로|휴대폰으로|지금|바로)\s*)?"
    rf"(?:(?:보냈|(?:전송|발송)(?:을|를|이|가)?\s*(?:완료)?(?:했|하였|됐|되었)){_ENDING}"
    rf"|(?:보내|(?:전송|발송)해){_KEPT}{_ENDING}|(?:전송|발송)\s*완료)"
)
# 찍은 화면이나 내려받은 파일이 답에 붙어 있으면 그것을 보냈다는 말은 맞는 말이다.
_HOW = (
    r"(?:을|를|도|은|는|으로|로)?\s*(?:(?:찍어서?|캡처해서?|(?:내려)?받아서?|다운로드해서?|파일로|함께|같이|여기에?|아래에?|"
    r"(?:이번\s*)?답(?:변)?에)\s*){0,3}"
)
_SENT = rf"(?:보냈|보내{_KEPT}|(?:전송|저장)(?:을\s*)?(?:완료)?(?:했|해{_KEPT})){_ENDING}"
_PHOTO = rf"(?:사진|화면|캡처|캡쳐|스크린\s*샷|이미지)(?:\s*(?:사진|파일|이미지|캡처))?{_HOW}"
_PHOTO_SENT = re.compile(_PHOTO + _SENT)
# 붙인 것이 부탁받은 파일이면 "캡처해서 파일로 보내드렸어요", "파일로 저장했습니다", "네, 보냈습니다" 도 그것 이야기이다.
# 앞에 다른 것을 말했으면("주문 내역 파일을 저장했습니다") 아니다.
_ASKED_FILE_SENT = re.compile(
    r"(?:^\W*(?:(?:네|넵|예|응)\b\W*)?(?:(?:지금|방금|바로)\s+)?"
    r"|(?<![^\s,.])(?:[가-힣]*[서고며]|지금|방금|바로|(?:요청|부탁|말씀)하신(?:\s*대로)?)\s+(?=캡처|찍|파일))"
    r"(?:(?:캡처해서?|찍어서?|파일(?:을|로|도)?|함께|같이|여기에?|아래에?|(?:이번\s*)?답(?:변)?에)\s*){0,4}" + _SENT
)
# 부탁에서 사진이나 내려받은 파일이 이 답이 아닌 데로 가는지 볼 때 쓴다(goes_elsewhere).
_MAIL_ADDRESS = re.compile(r"\w@[\w-]{1,64}\.\w")
_TO_ME = re.compile(r"(?<![가-힣])[나저](?:에게|한테)")
# "캡처해서 채팅으로" 는 이 대화이다. "가족 채팅으로" 는 '가족' 이 모르는 말이라 다른 곳으로 본다.
_OUR_CHAT = re.compile(r"(?<![가-힣])채팅창?(?:에|으로)(?=\s)")
# "지메일에 들어가서", "화면에 나온 표" 의 '에' 는 보낼 곳이 아니다.
_SEEN_AT = re.compile(r"(?<=에)\s+(?=있|나온|나오|뜬|보이|적힌|들어가|접속|로그인|가서)")
_ASKED_PLACE = re.compile(r"(\S+)에(?:도|만|는|다가?)?")
# "저장 버튼" 과 "등록 화면" 은 해 달라는 말이 아니다.
_ASKED_TO_PUT = re.compile(
    r"보내|보낼|올려|올리|적어|남겨|남기|넣어"
    r"|(?:전송|전달|공유|저장|기억|기록|등록|추가)(?:을|를|도)?\s?(?:해|하|좀|부탁)"
)
_PHOTO_WORD = re.compile(r"화면|페이지|캡처|캡쳐|사진|스크린|샷|이미지|찍")
# 내려받은 파일을 부르는 말
_FILE_NAME = (
    r"(?:파일|문서|서류|자료|양식|PDF|피디에프|엑셀|한글|워드|영수증|신청서|계약서|명세서|증명서|확인서|고지서|안내문|공고문?|"
    r"내역서?)"
)
_FILE_WORD = re.compile(rf"{_FILE_NAME}|받아|받은|다운", re.IGNORECASE)
_ABOUT_IT = re.compile(
    r"(?:파일|그림|사본|원본|그거|이거|거|것|그것|이것|전체|전부|하나|\d{0,3}장)(?:으로|로|을|를|도|만)?|[그이]걸|(?:jpe?g|png)로?|[한두세네]|여러|좀|바로|빨리|지금|"
    r"다시|다|꼭|길게|크게|잘|보이게|그대로|해서|뒤에?|다음에?|후에?|여기(?:에|로)?|이번|답변?에|(?:채팅|대화)창?(?:에|으로)|폰(?:에|으로)"
    # "영수증 찾아서 보내 줘"
    r"|[가-힣]+[아어여해와눠가려겨]서",
    re.IGNORECASE,
)
_PHOTO_ATTACHED = re.compile(
    rf"{_PHOTO}(?:붙였|붙여{_KEPT}|첨부(?:를\s*)?(?:완료)?(?:했|해{_KEPT})|보냈|보내{_KEPT})"
    r"|(?:사진|캡처|캡쳐|스크린\s*샷)\s*파일(?:을|도)?\s*(?:만들었|저장했)"
)
# 이름에 들어 있어도 파일이 아니라 비서가 보내는 것. "예약 메일.pdf" 를 붙였어도 "메일을 보냈습니다" 는 다른 말이다.
_NOT_THE_FILE = re.compile(r"(?:메일|문자|메시지|답장|편지|알림|초대|요청|문의|신청|카톡|톡|쪽지|푸시|리마인더)$")
# 내려받은 파일로는 할 수 없는, 새로 만들었다는 말
_MAKES = re.compile(r"만들|담|뽑|바꾸|바꿨|바꿔|작성|제작|완성|변환|정리|생성")
_FILE_FORMAT = r"(?:PDF|피디에프|엑셀|xlsx?|csv|워드|docx?|파워포인트|피피티|pptx?|슬라이드|스프레드시트)"
# 뒤에 '파일' 이 붙어야 형식인 말. "텍스트 파일" 은 그렇고 "MD 추천" 과 "한글로 번역" 은 아니다.
_FILE_KIND = r"(?:텍스트|txt|마크다운|md|json|한글|hwpx?|메모장?|ics|시트|압축|zip)\s?(?:파일|문서)"
_DECK = r"(?:발표(?:용|할)?\s?자료|프[레리]젠테이션(?:\s?자료)?)"
# 파일의 형식과 그 이름의 끝. '발표 자료' 와 '슬라이드' 는 PDF 로 올려 둔 곳도 많아 형식으로 보지 않는다.
_SUFFIXES = {
    "PDF|피디에프": (".pdf",),
    "엑셀|xlsx?|시트": (".xlsx", ".xls", ".csv"),
    "csv": (".csv",),
    "워드|docx?": (".docx", ".doc"),
    "파워포인트|피피티|pptx?": (".pptx", ".ppt"),
    "한글|hwpx?": (".hwp", ".hwpx"),
    "텍스트|txt|메모장": (".txt",),
    "마크다운|md": (".md",),
    "json": (".json",),
    "ics": (".ics",),
    "압축|zip": (".zip",),
}
# 화면을 찍은 사진으로는 대신할 수 없는 파일. documents.FORMATS 의 형식이 모두 있어야 한다.
_NOT_A_PHOTO = re.compile(
    rf"(?<![가-힣A-Za-z])(?:{_FILE_FORMAT}|{_FILE_KIND}|{_DECK}|텍스트로|마크다운|문서|보고서|txt|hwpx?)(?![A-Za-z])"
    # "보고서 제출 화면", "엑셀 화면" 은 화면의 이름이다. "엑셀 만들고 화면도" 는 아니다.
    r"(?!(?:\s+(?!파일|문서|자료)[가-힣A-Za-z]+(?<![을를로고도서어아해])){0,2}\s+(?:화면|페이지|창))",
    re.IGNORECASE,
)
_FILE = rf"(?:{_FILE_FORMAT}|문서|(?<!프로)(?<!컴)파일)"
_COUNT = r"(?:(?:하나|(?:\d+|한|두|세|네|여러)\s*(?:개|장|부|권)(?:짜리)?)만?)"
_NOT_ASKING = r"(?!었|았|했|하는|하?면|\s(?:때|줄)|\S{0,9}\s*(?:준|줬|주신|달라|드린|뒀|놨|요령|방법|법\s))"
# "PPT 부탁해 줘", "PPT 부탁 메일 써 줘" 는 남에게 하는 부탁이다.
_ASKED = r"부탁(?!해\s?(?:줘|주(?:세요|십|시|실|라|면)|달라)|\s?(?:메일|문자|카톡|전화)(?!로|번호|주소))"
# "식단표 PDF 로 정리해 줘", "엑셀 가계부 하나 만들어 줘". 받은 파일을 다루는 "파일 정리해 줘" 와 "엑셀 함수 만들어 줘" 는
# 아니다. 잘못 보면 참말에 표시가 붙으므로 헷갈리는 말은 놓친다.
_NOT_GIVEN = r"(?<!이 )(?<!그 )(?<!위 )(?<!주신 )(?<!준 )(?<!한 )(?<!린 )(?<!첨부 )"
_ASKED_AS_FILE = re.compile(
    rf"{_NOT_GIVEN}{_FILE}(?:\s*(?:파일|문서|버전|시트|표|(?:발표\s?)?자료|슬라이드))?"
    rf"(?:(?:\s*{_COUNT})?\s?(?:으로|로)(?:요|도|만)?(?:\s*(?:$|[.!]|(?:해\s*)?(?:줘|주세요)|부탁|받고)"
    rf"|\s*(?:\S{{1,20}}\s+){{0,3}}?(?:만들|작성|제작|정리|저장|변환|바꿔|뽑|묶|붙여|첨부|보내){_NOT_ASKING})"
    rf"|(?:\s*[가-힣]{{1,3}}[표서부])?(?:\s?[을를도](?=\s))?(?:\s*(?:{_COUNT}|좀|새로))*\s*(?:{_ASKED}|(?:만들|작성|제작|뽑){_NOT_ASKING}))",
    re.IGNORECASE,
)
# "발표 자료 만들어 줘". 형식을 말하지 않아 "발표 자료 만들어야 하는데 뭘 넣지?" 처럼 파일을 부탁하지 않는 말이 더 흔하다.
# 만들어 달라는 말끝까지 볼 때만 부탁으로 본다. '"발표 자료 만들어 줘" 라고 보내 줘', "만들어 줄 수 있냐고 물어봐 줘", "만들어
# 주세요 하고 보내 줘" 는 남에게 전할 말이다.
_NOT_TOLD = r"(?![.!?~]*[\"'”’」]|[.!?~]*\s?\S{0,4}(?:[냐라다]고|라는|[는을]지(?![가-힣])|냐\s+(?:물|묻|여쭤))|\s?하고\s[^.!?\n]{0,20}(?:보내|전해|말해|물어))"
_GIVE = (
    r"\s*(?:줘(?!야|서|도)|주(?:세요|십시오|라(?!고)|실\s?(?:수|래)|시겠|시면|면\s?[좋안돼])|줄\s?(?:수|래)"
    rf"|달라(?=\s*(?:$|[.!]))){_NOT_TOLD}"
)
_PLEASE = rf"(?:{_GIVE}|\s*(?:봐(?![야도서])|$|[.!~]){_NOT_TOLD})"
# 말이 거기서 끝날 때만 나에게 하는 부탁이다. "지수한테 부탁해 줘", "부탁 메일 써 줘" 는 남에게 하는 부탁이다.
_ASK_ME = (
    r"(?:(?:준비|작성|제작)[을도]?\s*)?부탁(?:해요?|합니다|드려요|드립니다|드릴게요?|할게요?|드려도\s?[되돼될]\S{0,3})?"
    rf"\s*(?:$|[.!?~,]){_NOT_TOLD}"
)
# "나 내일 발표 자료 준비해" 는 내가 할 일을 말한 것이라, "준비해" 는 달라는 말까지 있을 때만 부탁으로 본다.
_ASKED_FOR_DECK = re.compile(
    rf"(?P<plain>{_DECK})(?:\s*{_COUNT})?(?:\s?[을를도만](?=\s))?"
    rf"(?:\s*(?:{_COUNT}(?:으로|로)?|좀|새로|빨리|\S{{1,6}}[게히](?=\s)))*"
    rf"\s*(?:{_ASK_ME}|(?:만들어|작성해|제작해|뽑아){_PLEASE}|준비해{_GIVE})"
    rf"|{_NOT_GIVEN}{_DECK}(?:\s*{_COUNT})?(?:으로|로)(?:요|도|만)?\s*"
    rf"(?:{_ASK_ME}|준비해{_GIVE}|(?:(?:새로\s*)?(?:만들어|작성해|제작해|뽑아|정리해|변환해|바꿔|해))?{_PLEASE})",
    re.MULTILINE,
)
# "지수한테 이번 주 발표 자료 부탁해" 는 남에게 하는 부탁이다.
_WHEN = r" +(?:(?:이번|다음|오늘|내일|모레|[주달]|[월화수목금토일]요일|\d+[월일])(?:까지)? +){0,4}$"
_TO_SOMEONE = re.compile(rf"(?:한테|에게|(?<!함)께){_WHEN}")
# "지수가 발표 자료 만들어 줄 수 있을까?" 는 남이 만드는 것이다. "물가 발표 자료 만들어 줘" 는 물가를 다룬 자료를 달라는 말이다.
_BY_SOMEONE = re.compile(rf"(?:(?<=[가-힣])(?<![내네니너제국물주평휴요문작증추])가|(?<=[님람원장생])이){_WHEN}")
_WONDERED = re.compile(r"\s?[있없](?:을까|대)")
_BEFORE_DECK_CHARS = 40
_KEEP = r"\s*(?:두었|뒀|놓았|놨|드렸|냈|봤|보았)"
_WORK = r"(?:작성|제작|완성|변환|정리|준비|생성|저장|첨부)"
_MADE = re.compile(
    rf"(?:(?:만들|담|뽑)(?:었|았|어\s*졌|[어아]{_KEEP})|(?:붙|올|바꾸|보내)(?:였|렸|었|았|여{_KEEP}|려{_KEEP}|{_KEEP})|바꿨|바꿔{_KEEP}|보냈"
    rf"|{_WORK}(?:을|를|이|가)?\s*(?:완료)?(?:했|하였|됐|되었|드렸|해{_KEEP}))"
    r"(?:습니다|어요|지요|죠|네요|거든요|고요?|으니|으며|는데|어)(?![가-힣])"
    rf"|{_WORK}\s*완료(?=\s*(?:입니다|[.!✅\n]|$))|첨부(?:합니다|드립니다|드려요)"
)
# 파일 이름 뒤에 다른 것이 나오면 그것을 만들었다는 말이다. "PDF 내용을 표로 만들었어요"
_FILE_NAMED = re.compile(
    rf"(?:{_FILE_KIND}|{_FILE}|{_DECK})(?:\s*(?:파일|문서|시트|슬라이드))*(?:\s*{_COUNT})?"
    r"(?:\s?(?P<to>으로|로)|에)?(?:\s?[을를이가은는도])?(?=[\s,]|$)",
    re.IGNORECASE,
)
_OTHER_THING = re.compile(r"(?:[을를은는만]|(?<!새)(?<!대)로)\s")
# 받은 파일이나 앞에서 만든 파일이거나, 만들지 않았거나, 남이 만들었다는 말
_KNOWN_FILE = re.compile(r"(?:(?:^|\s)[이그]|주신|올린|보낸|첨부(?:한|하신)?|아까|이미|앞\s?답에|위에)\s+$")
_NOT_MADE = re.compile(r"(?:^|\s)(?:못|안|아까|이미|어제|옮|넣|붙|들어|만들(?![어었]))")
_SOMEONE = re.compile(r"(?<=[가-힣])(?<![제내같많없])(?<!파일)(?<!문서)[이가]\s")
# 파일을 받았거나 붙였다는 말. "내려받았습니다" 는 무엇을 받았는지 적지 않아도 파일 이야기이다.
_PAST = r"(?:습니다|어요|지요|죠|네요|거든요|고요?|으니|으며|는데|어)(?![가-힣])"
_HELD = r"\s?(?:두었|뒀|놓았|놨|드렸|왔)"
_FINISHED = r"\s*완료(?=\s*(?:입니다|[.!✅\n]|$))"
_RECEIVED = re.compile(
    rf"(?P<pulled>(?:내려|다운)\s?받(?:았|아{_HELD}){_PAST}"
    rf"|다운로드(?:를|가|도)?\s?(?:(?:완료)?(?:했|하였|됐|되었)|마쳤|해{_HELD}){_PAST}|다운로드(?:를|가)?{_FINISHED})"
    rf"|(?P<put>(?:붙였|붙여{_HELD}|첨부(?:를|도)?\s?(?:완료)?(?:했|하였|됐|되었|드렸|해{_HELD})){_PAST}"
    rf"|첨부(?:를)?{_FINISHED}|첨부(?:합니다|드립니다|드려요|해\s?(?:드립니다|드려요))|붙(?:입니다|여\s?(?:드립니다|드려요)))"
    rf"|(?<![가-힣])받(?:았|아{_HELD}){_PAST}"
)
# "영수증 받아서 붙였음", "확인서 첨부함" 처럼 짧게 끝내는 말. "붙임" 은 공문의 제목이기도 해서 앞에 말이 있을 때만 본다.
_SHORT = re.compile(
    r"(?:(?P<past>[했였됐었았뒀놨렸왔])음|(?P<by>다운로드|첨부)(?:를|도)?\s?(?:완료)?[함됨]|(?<=[가-힣A-Za-z]\s)붙임|(?P<got>받)음"
    r"|(?P<held>붙여|받아|해)\s?(?:둠|놓음|드림))(?=\s*(?:[.!,✅\n]|$))"
)
# 짧게 끝낸 말은 메일이나 기사를 옮길 때도 누가 했는지 빼고 쓴다("계약서 첨부함"). 파일을 달라고 했을 때만 비서가 한 일로 본다.
_ASKS_FOR_FILE = re.compile(
    r"(?:받아|받고|다운로드|발급|뽑아|첨부|붙여|파일|PDF|엑셀)(?:를|을|로|으로)?\s?(?:해\s?)?(?:[서다]\s?)?(?:좀\s)?(?:줘|주|달라|보내|부탁)",
    re.IGNORECASE,
)
# "I've attached your receipt", "The invoice has been downloaded"
_I_DID = (
    r"(?:^\W*(?=\w+\s+(?:is|are|the|your|an?|it|them|here)\b)|\bI(?:'ve|\s+have)?\s+|\bI\b[^.\n]{1,80}?\band\s+)"
    r"(?:(?:just|now|also|then|successfully|gone\s+ahead\s+and)\s+)*"
)
_RECEIVED_IN_ENGLISH = re.compile(
    rf"(?:{_I_DID}|(?P<passive>\b(?:is|are|(?:has|have)\s+been)\s+(?:(?:now|also|\w+ly)\s+)?))(?:downloaded|attached)\b"
    # "downloaded 5 million times", "attached to the contract"
    r"(?!\s+by\b|\s+to\b(?!\s+(?:this|my)\b)|[^.\n]{0,40}\btimes\b)"
    r"|\bI'm\s+attaching\b",
    re.IGNORECASE,
)
_NOT_NOW_IN_ENGLISH = re.compile(
    r"\b(?:if|once|when|unless|until|not|never|unable|earlier|previously|already|yesterday|ago|above|last)\b|n't\b", re.IGNORECASE
)
_ASKED_IN_ENGLISH = re.compile(r"download|attach|\b(?:get|send|give|fetch|save|show|need|want)\b", re.IGNORECASE)
# 써 달라는 메일이나 옮긴 글에 든 "I have attached" 는 비서의 말이 아니다.
_ASKED_TO_WRITE = re.compile(
    r"메일|편지|답장|문자|번역|영작|영문|영어로|써\s?[줘주]|작성|e-?mail|letter|\brepl(?:y|ies)\b|translat|draft|\bwrit(?:e|ing)\b|message",
    re.IGNORECASE,
)
# "영수증을 받아 붙였습니다"
_FETCHED = re.compile(r"(?:(?<![가-힣])|내려|다운|발급)\s?받(?:아|고)|다운로드")
# 받거나 붙인 것의 이름. _SURE_NAME 이 아니면 답에 글로 적은 것이거나("아래에 내역을 붙였습니다") 파일이 아닐 수 있다("순서").
_RECEIVED_NAME = re.compile(
    rf"(?:[가-힣]{{0,6}}{_FILE_NAME}|[가-힣]{{1,8}}(?:(?<![아어여해])서|증|권|등본|초본|성적표)|티켓)(?:\s?(?:파일|문서|사본|원본|사진|이미지|PDF|엑셀))*"
    rf"(?:\s?{_COUNT})?(?:\s?(?:[을를이가은는도만]|으로|로))?(?=[\s,]|$)",
    re.IGNORECASE,
)
_SURE_NAME = re.compile(r"파일|PDF|문서|서류|영수증|계산서|신청서|계약서|명세서|증명서|확인서|고지서|청구서", re.IGNORECASE)
_ANOTHER_THING = re.compile(r"(?:[을를]|(?<!받)[은는]|(?:표|글|목록|링크)(?:으로|로))\s")
_ASKED_TO_RECEIVE = re.compile(r"(?:내려|다운)\s?받|다운로드|첨부|파일|PDF|받아(?!\s?(?:적|쓰))|발급|뽑아", re.IGNORECASE)
# 앞선 답에서 받은 것이거나, 사용자가 보낸 것이거나, 메일을 쓰며 붙인 것
_BEFORE_NOW = re.compile(
    r"아까|이미|앞서|지난번|저번|그때|(?:앞|위|이전|지난)(?:의|선)?\s?(?:답|대화|메시지)|[앞위]에서|(?:메일|답장)(?:에|으로)(?:도|는)?\s"
)
_THEN = re.compile(r"어제|그제|그저께|전에|지난|\d\s?[월일시분]")
_GIVEN = re.compile(r"(?:주신|보내신|보낸|올리신|올린|첨부하신|첨부한|붙이신|받은)\s+(?:\S+(?<![의서])\s+)?$")
# "쿠팡에서 영수증을 첨부했습니다" 는 읽은 메일 이야기이고, "홈택스에서 영수증을 받아 첨부했습니다" 는 이번 답 이야기이다.
_BY_OTHERS = re.compile(r"(?:님|씨)(?:은|는)\s|에서\s(?!.*(?:받|내려|다운|찾|열|저장|발급|조회))")
# "이 앱은 100만 번 넘게 다운로드됐습니다". "영수증 3건" 은 횟수가 아니라 서류를 센 것일 수 있다.
_COUNTED = re.compile(
    r"\d\s?(?:(?P<papers>건)|[천만억]{1,2}\s?건|[천만억]{0,2}\s?(?:번|회|차례))\s(?:\S+\s){0,2}$"
)
# "피해자들은 가짜 은행 앱을 다운로드했습니다". 파일을 달라고 했으면 "영수증은 붙였습니다" 처럼 비서가 한 일일 수 있다.
_ABOUT_OTHERS = re.compile(r"(?<=[가-힣A-Za-z])(?<!저)[은는]\s")
# "박 팀장님이 회의에 초대했어요"
_INVITED_BY_SOMEONE = re.compile(rf"{_SOMEONE.pattern}(?:(?!제가\s|내가\s)\S+\s){{0,6}}{_INVITED}")
_TO_PERSON = re.compile(r"(?<!사용자)(?<!사용자님)(?:에게|한테|(?<!함)께)(?:도|만|는)?\s")
# "아내 폰으로". 앞말이 사람이 아니라 문장의 앞부분이면("시간이라고 폰으로") 사용자의 폰이다.
_TO_PHONE = re.compile(r"(?:(\S+)\s+)?(\S*?)(?:휴대|핸드|스마트)?폰(?:으로|에)(?:도|만|는)?\s")
_NOT_AN_OWNER = re.compile(
    r"(?:고|서|게|에|춰|추어|도록|므로|니|며|면|는데|지만|[을를은는로,:.]|지금|바로|방금|제가|사용자(?:님|분)?의?)$"
)
_TO_CHANNEL = re.compile(
    r"(?:슬랙|단체방|단톡방|채팅방|대화방|톡방|가족방|카톡|카카오톡|채팅|채널|그룹|밴드|디스코드|텔레그램|게시판|메신저|"
    r"메일|문자)(?:에|으로|로)(?:도|만|는)?\s+"
    # "메일로 온 청구서" 는 보낸 곳이 아니라 받은 곳이다.
    r"(?!\s|(?:온|오는|들어온|도착한|받은|받으신|올라온|남긴|적힌|나온|있는|있던)\s)"
)
_TO_PLACE = re.compile(
    r"(\S+)에(?:도|만|는)?\s+(?!따라|맞[아추춰게]|늦지|적힌|도달|해당|대해|대한|관해|관한|의해|앞서|비해)"
)
_NOT_A_PLACE = re.compile(
    r"(?:\d(?:시|분|초|일|월|년|주)|시간|시각|정각|정오|자정|아침|점심|저녁|밤|낮|새벽|오전|오후|요일|주말|[평휴생당]일|"
    r"기념일|날|때|전|후|뒤|이번|제때|동안|사이|중|때문|덕분|폰|^반)$"
)
# "서울에 눈이 온다고", "강남역에 도착할 시간이라", "시장에 변동이 생겨" 처럼 알린 내용이나 까닭이 끝나는 곳
_CLAUSE_END = re.compile(
    r"(?:[다라자냐]고|[이때]라|있어|[아어해와나셔]서|[이가] \S*[아어여해돼와겨져려]|도록|니|므로|며|면|는데|지만|,)\s"
)
# 띄어쓰기 없는 긴 글에서 느려지지 않게, 알림 앞의 말은 이만큼만 본다.
_BEFORE_NOTICE_CHARS = 200
# "30분 뒤에 알려드릴게요" 도 예약하지 않았으면 지키지 못할 약속이다.
_PROMISE = re.compile(
    r"(?:뒤에?|후에?|내일|모레|오전|오후|아침|저녁|\d시|매일|매주|때)\s.*"
    r"(?:알려|깨워|연락|보내|챙겨|확인해|말씀)\s*(?:드리겠습니다|드릴게요|줄게요|둘게요)"
)
# 보낸 개선 요청이 올라가면 서버가 저절로 알린다.
_WHEN_FIXED = re.compile(
    r"(?:고쳐(?:졌을|진|지면)|올라(?:갔을|간|가면)|(?:반영|배포|개선)(?:됐을|되었을|된))\s(?:그?때|뒤에?|후에?)\s"
)
# "없으면", "없는" 은 없다고 한 말이 아니다.
_NONE = (
    r"(?:못 ?찾|찾지(?:는|도)? ?못|찾을 수(?:는|가)? ?없|(?:안|못) ?(?:나오|나왔|나옵|나와|보이|보여|보입)|"
    r"(?:나오|나타나|보이|남아 ?있|저장(?:돼|되어) ?있|잡히)지(?:는|도)? ?않|"
    r"없(?:습니다|어요|네요|었|음|고|지만|으니|어서|는데|는 것 같))"
)
_NOT_FOUND = re.compile(
    rf"못 ?찾|찾지(?:는|도)? ?못|찾을 수(?:는|가)? ?없|(?:검색|(?:찾아|뒤져|살펴) ?(?:봤|보았|보니)).*{_NONE}"
)
_NOT_ON_RECORD = re.compile(rf"(?:기록|기억(?:에|엔)|대화(?:에|엔| ?내용| ?내역)).*{_NONE}")
# 바깥을 찾아봤으면 "눈이 온 기록은 없습니다" 는 그 결과일 수 있다. 사용자와의 기록이 분명한 말만 본다.
_NOT_ON_OUR_RECORD = re.compile(
    r"(?:(?:지난|이전|저번|앞선|예전|우리|나눈) ?대화|대화 ?(?:기록|요약)|기억(?:에|엔)(?! ?남)|"
    rf"(?<![가-힣])제 ?기록|^\W*기록에(?:서|는|도)? ?(?=못|안|없|찾|남아)).*{_NONE}"
)
# 사용자가 준 글에 없다는 말은 읽기만 하면 알 수 있다.
_IN_GIVEN_TEXT = re.compile(
    r"주신|(?:글|본문|문서|파일|첨부|사진|이미지|코드|표|(?:이|위|아래) ?(?:기록|대화|목록|내용))(?:에|엔)"
)
# 시각을 보거나 계산한 것은 무엇을 찾아본 것이 아니다.
_NOT_A_SEARCH = frozenset(("get_current_time", "calculate"))
# 지난 기록이 아니라 바깥을 보는 툴. 이것만 부르고 기록에 없다고 할 수는 없다.
_OUTSIDE = frozenset(
    ("web_search", "places_search", "directions", "train_times", "get_weather", "about_me")
    + ("browser_open_url", "browser_visit", "browser_look", "browser_act")
)
# 오류로 끝났으면 찾아본 것이 아니다. 페이지나 파일은 열지 못한 것도 못 찾았다는 말의 근거가 된다.
RECORD_SEARCHES = frozenset(("memory_search", "file_search"))
# 여기 적은 주소는 읽고 확인했다는 뜻이다.
_CITES = re.compile(r"(?:출처|근거)")
# '출처:' 아래에 주소를 늘어놓은 줄.
_LISTED = re.compile(r"\s*(?:$|[-*•\[|>]|\d+[.)]|https?:)")
_OFFER = re.compile(r"원하시면|필요하시면|말씀해|주시면|하시면|되면|할까요|괜찮으시면")
# "찾아보겠습니다" 처럼 다음에 찾아볼 것만 알리는 문장. "눈이 내리겠습니다" 는 답이므로 찾아보는 말만 본다.
_ANNOUNCES = re.compile(
    r"^알겠습니다\s*[.!]*$"
    r"|(?:(?:확인|검색|조회|조사|점검)(?:을|를)?\s*(?:하|할|해\s*[보볼])|(?:찾아|살펴|알아|읽어|열어)\s*[보볼]|찾)"
    r"(?:겠습니다|겠어요|게요)\s*[.!…~]*$"
)
# 영상을 다 봤다고 한 말. "전체를 보지는 못했습니다" 나 "장면 8장을 모두 봤습니다" 는 아니다.
_ALL_OF_IT = r"(?:전체|전부|모두|통째로|빠짐없이|끝까지|(?<!\S)다(?!\S))"
# "모두 카메라를 보고 있습니다" 는 영상 속 사람의 이야기다.
_WATCHED = (
    r"(?:봤|보았|보고(?!\s*(?:있|앉|서\s?있|선\s))|본\s*(?:결과|바)|확인(?:했|하였|한\s*결과)|살펴\s?(?:봤|보았|본)"
    r"|훑어\s?(?:봤|보았|본)|검토했|분석했|시청(?:했|하였|한\s*결과)|파악(?:했|하였))"
)
_NOT_PARTLY = r"(?:(?!못|않|아니|만\s|\d)[^\n])"
_WATCHED_ALL = re.compile(
    rf"(?:영상|비디오|장면){_NOT_PARTLY}{{0,20}}?{_ALL_OF_IT}{_NOT_PARTLY}{{0,15}}?{_WATCHED}"
    rf"|(?:모든\s장면|처음부터\s끝까지|전체\s(?:영상|비디오|동영상)(?!\s?(?:중|가운데|에서))){_NOT_PARTLY}{{0,10}}?{_WATCHED}"
    r"|^\W*(?:(?:네|예)\W*)?(?:끝까지|전부|모두|다)(?:\s다)?\s(?:봤|보았|시청했|확인했)"
)
PARTLY_SEEN = "⚠️ 영상 전체가 아니라 뽑은 장면 몇 장만 보고 답했습니다."
# 찾아본다는 말 앞에 이미 알아낸 사실이 함께 있는 문장
_KNOWN_SO_FAR = re.compile(r"\d|(?:니|니까|므로|는데|은데|지만|라서|어서|아서|여서),?\s")
ANNOUNCE_MAX_CHARS = 200
# 목록을 보고 "이미 매일 7시에 알려 드리고 있어요" 라고 하면 맞는 말이다.
_ALREADY = re.compile(r"이미|벌써|\balready\b", re.IGNORECASE)


@dataclass(frozen=True)
class Doubts:
    """답에서 실행 기록이나 읽은 자료로 뒷받침되지 않는 곳."""

    claim: str = ""
    # 붙은 파일이 없는데 만들거나 붙였다고 한 문장
    file_claim: str = ""
    # 개선을 요청하기만 하고 고쳤다고 한 문장
    fix_claim: str = ""
    links: tuple[str, ...] = ()
    # 찾아보지 않고 없다고 한 문장
    unsearched: str = ""
    # 그 문장과 맞는 곳은 아니어도 이번 요청에서 무언가를 찾거나 읽었는지. 답이 거기 적힌 남의 일을 전하는 말일 수 있다.
    looked: bool = False
    # 보지 않은 장면이 남았는데 영상을 다 봤다고 한 문장
    watched: str = ""
    # 적힌 값을 더한 것과 다른 합계
    sums: tuple[sum_check.WrongSum, ...] = ()
    # 받거나 붙인 파일이 없는데 받았거나 붙였다고 한 문장
    received: str = ""
    # 바꾸는 툴이 하다가 멈춰, 이미 했을 수도 있다.
    unsure: bool = False
    # 이 답이 그대로 폰 알림이 된다.
    is_notice: bool = False
    # 열어 둔 화면의 사진이 답에 붙어 있다.
    pictured: bool = False
    # 그 사진이 부탁받은 파일이기도 하다.
    photo_is_file: bool = False
    # 부탁이 붙인 것을 다른 사람이나 다른 곳으로 보내 달라는 것이다.
    goes_elsewhere: bool = False
    # 웹사이트에서 내려받아 답에 붙인 파일의 이름
    downloaded: tuple[str, ...] = ()
    # 사용자가 쓴 말
    asked: str = ""
    # 화면의 사진이나 만든 파일이 답에 붙어 있다.
    other_file: bool = False
    # 사용자가 이번에 파일을 보냈다.
    user_file: bool = False
    # 시킨 일을 하나도 하지 않았는데, 하지 않았다는 것을 답에서 알 수 없다. 말투나 언어와 상관없이 본다.
    unsaid: bool = False
    # 때를 정한 알림이나 되풀이되는 일을 시켰는데 예약하지 않았고, 답에서 그것을 알 수 없다.
    unset: bool = False
    # 쓰면 끝나는 답에, 예약한 것 없이 나중에 알려 주겠다고 한 문장
    promised: str = ""

    def __bool__(self) -> bool:
        return bool(
            self.claim
            or self.file_claim
            or self.received
            or self.fix_claim
            or self.links
            or self.unsearched
            or self.watched
            or self.sums
            or self.unsaid
            or self.unset
            or self.promised
        )

    def note(self, done: Iterable[str], changed: bool = False) -> str:
        """모델에 보낼 확인 요청. changed 면 이미 바꾼 것이 있어 그 일을 되풀이하지 않게 한다."""
        lines = ["[답 확인] 방금 쓴 답을 실제 기록과 맞춰 봤다. 사용자는 이 확인을 모른다."]
        times = Counter(done)
        titles = ", ".join(times) or "없음"
        if changed:
            # 같은 툴로 할 일이 둘인데 하나만 했으면 횟수로만 알 수 있다.
            ran = ", ".join(f"{title} {count}번" for title, count in times.items())
            lines.append(
                f"- 이번 요청에서 이미 실행된 툴: {ran}. 이 일은 다시 하지 않고, 다시 쓰는 답에도 한 일로 적는다. "
                f"{NOT_ON_THE_LIST}"
            )
        if self.claim and self.unsure:
            lines.append(
                f'- 답에 "{self.claim}" 라고 적었지만, 무언가를 바꾸는 툴이 결과를 알려 주지 않고 끝나 됐는지 알 수 '
                "없다. 이미 됐을 수 있으므로 바로 다시 하지 않는다. 확인할 툴이 있으면 먼저 확인해 되어 있지 않을 "
                "때만 다시 하고, 확인할 수 없으면 됐는지 확인하지 못했다고 첫 문장에 밝힌다."
            )
        elif self.claim:
            lines.append(
                f'- 답에 "{self.claim}" 라고 적었지만, 이번 요청에서 등록·전송·저장처럼 무언가를 바꾼 툴은 '
                f"실행되지 않았다. 실행된 툴: {titles}. 네가 했다거나 하겠다고 한 말이면 할 수 있는 툴을 지금 "
                "부르고, 그런 툴이 없으면 하지 못했다고 첫 문장에 밝힌 뒤 사용자가 직접 할 방법을 알려 준다. 읽은 글 속의 사람이나 "
                "회사가 한 일이면 '…했다고 합니다', '…라고 적혀 있습니다' 처럼 전하는 말로 적는다."
            )
        elif self.unset:
            lines.append(
                "- 사용자가 때를 정한 알림이나 되풀이되는 일을 부탁했는데, 이번 요청에서 스케줄이나 일정, 할 일을 만들거나 고친 툴은 "
                f"실행되지 않았다. 실행된 툴: {titles}. 지금 create_schedule 같은 툴로 예약한다. 이미 있는 알림이면 "
                "list_schedules 로 확인하고, 예약할 수 없으면 하지 못했다고 첫 문장에 밝힌다. 답의 언어와 말투는 그대로 둔다."
            )
        elif self.unsaid:
            lines.append(
                f"- 사용자가 시킨 일이 있는데, 이번 요청에서 등록·전송·저장처럼 무언가를 바꾼 툴은 실행되지 않았다. 실행된 "
                f"툴: {titles}. 할 수 있는 툴이 있으면 지금 부르고, 없으면 하지 못했다고 첫 문장에 밝힌다. 답의 언어와 "
                "말투는 그대로 둔다. 하지 않았다고 이미 적었거나 사용자에게 물어본 답이면 고칠 것이 없다."
            )
        if self.promised:
            lines.append(
                f'- 답에 "{self.promised}" 라고 적었지만, 맡긴 일은 이 답으로 끝나 다시 돌지 않고 예약하는 툴도 없다. 그 말을 빼고 '
                "지금 확인한 것만 적는다. 사용자가 나중이나 되풀이되는 알림을 바랐으면, 예약하지 못했으니 채팅에서 스케줄로 부탁해 "
                "달라고 첫 문장에 밝힌다. 답의 언어와 말투는 그대로 둔다."
            )
        if self.file_claim:
            others = ["화면의 사진"] * self.pictured + ["내려받은 파일"] * bool(self.downloaded)
            attached = f"답에 붙은 것은 {'과 '.join(others)}뿐이고 새로 만든" if others else "만들어 답에 붙은"
            lines.append(
                f'- 답에 "{self.file_claim}" 라고 적었지만, 이번 요청에서 {attached} 파일은 없다. 지금 파일 만드는 '
                "툴을 부르고, 만들 수 없으면 만들지 못했다고 첫 문장에 밝힌다. 답 안에 글이나 표로 적었다는 뜻이면 "
                "파일이라고 하지 않는다."
            )
        elif self.received:
            nothing = "이번 답에 받아서 붙인 파일은" if self.other_file else "이번 답에 붙은 파일은"
            lines.append(
                f'- 답에 "{self.received}" 라고 적었지만, {nothing} 없다. 받지 못했거나 거절됐으면 받지 못했다고 까닭과 함께 첫 '
                "문장에 밝히고, 아직 받을 수 있으면 지금 받는다. 사용자가 보낸 파일이나 앞에서 받은 파일 이야기이면 고치지 않는다."
            )
        if self.fix_claim:
            lines.append(
                f'- 답에 "{self.fix_claim}" 라고 적었지만, 이번에 한 일은 개선 요청을 남긴 것뿐이고 앱이나 서버는 아직 '
                "바뀌지 않았다. 요청해 두었다고만 적고, 고쳤다거나 바뀌었다고 하지 않는다."
            )
        if self.links:
            lines.append(
                f"- 읽은 자료에 없는 주소를 적었다: {' , '.join(self.links)} . 툴로 열어 확인하거나 자료에 "
                "있는 주소로 바꾸고, 안 되면 링크를 뺀다."
            )
        if self.unsearched:
            lines.append(
                f'- 답에 "{self.unsearched}" 라고 적었지만, 이번 요청에서 그것을 찾아본 툴은 실행되지 않았다. 앞선 '
                "답에서 못 찾은 것은 이번에 찾아본 것이 아니다. 사용자의 일이나 지난 대화면 memory_search 로, 바깥의 "
                "사실이면 web_search 로 지금 찾아본 뒤 그 결과로 답한다. 사용자가 보낸 글 안에 없다는 뜻이었으면 고칠 "
                "것이 없다."
            )
        if self.watched:
            lines.append(
                f'- 답에 "{self.watched}" 라고 적었지만, 영상에서 뽑은 장면 가운데 일부만 보았다. read_file 로 보지 않은 '
                "장면을 마저 보거나, 장면 몇 장만 보고 답한 것이라고 고쳐 쓴다."
            )
        if self.sums:
            lines.append(sum_check.note(self.sums))
        lines.append(
            "고칠 것이 있으면 사과나 이 확인 이야기 없이 답 전체를 처음부터 다시 쓴다. 기사 속 다른 사람이 한 "
            f"일이나 지난번에 실제로 한 일을 적은 것이어서 고칠 것이 없으면 '{REVIEW_OK}' 한 단어만 답한다."
        )
        return "\n".join(lines)

    def settle(self, answer: str) -> str:
        """다시 써도 남았을 때, 모델의 말을 믿지 않고 바로잡은 답."""
        warning = ""
        attached = {"pictured": self.pictured, "photo_is_file": self.photo_is_file, "downloaded": self.downloaded}
        for link in self.links:
            answer = re.sub(rf"{_only(link)}\)?", rf"\g<0> {UNSEEN}", answer)
        if self.claim:
            # 알림에는 앞부분만 보이므로 맨 앞에 적고, 했다고 한 문장마다 표시한다.
            if self.unsure:
                mark, warning = UNCONFIRMED, f"{MAYBE_DONE} 이미 됐을 수 있으니 다시 부탁하기 전에 확인해 주세요."
            else:
                mark = NOT_RUN
                warning = f"{NOTHING_DONE} 아래에 {NOT_RUN} 표시가 붙은 말은 이번에 한 일이 아닙니다."
            claims = partial(
                _claims,
                is_notice=self.is_notice,
                relays=self.looked,
                gives_code="```" in answer,
                goes_elsewhere=self.goes_elsewhere,
                **attached,
            )
            answer = _mark(answer, mark, claims)
        elif self.promised:
            warning = NO_ALERT
        elif self.unset or self.unsaid:
            warning = MAYBE_DONE if self.unsure else NO_ALERT if self.unset else NOTHING_DONE
        if self.file_claim:
            mark, nothing = NO_FILE, NOTHING_MADE
            if self.pictured or self.downloaded:
                mark, nothing = NOT_MADE, NOTHING_NEW
            answer = _mark(answer, mark, partial(_claims_file, **attached))
            warning = warning or f"{nothing} 아래에 {mark} 표시가 붙은 말은 사실이 아닙니다."
        elif self.received:
            mark, nothing = (NOT_RECEIVED, NOTHING_RECEIVED) if self.other_file else (NO_FILE, NOTHING_MADE)
            claims = partial(
                _claims_received, asked=self.asked, other_file=self.other_file, user_file=self.user_file
            )
            answer = _mark(answer, mark, claims)
            warning = warning or f"{nothing} 아래에 {mark} 표시가 붙은 말은 사실이 아닙니다."
        if self.fix_claim:
            answer = _mark(answer, STILL_BROKEN, _claims_fix)
            warning = warning or NOT_FIXED
        if warning:
            answer = f"{warning}\n\n{answer}"
        if self.unsearched and not self.looked:
            answer = f"{answer.rstrip()}\n\n{NOT_SEARCHED}"
        if self.watched:
            answer = f"{answer.rstrip()}\n\n{PARTLY_SEEN}"
        if off := sum_check.warning(self.sums, answer):
            answer = f"{answer.rstrip()}\n\n{off}"
        return answer


def with_right_links(answer: str, known: KnownAddresses) -> str:
    """한두 글자 잘못 옮긴 링크를 실제로 본 주소로 바꾼다. 그 주소가 답에 따로 있으면 다른 페이지를 말한 것이다."""
    written = dict.fromkeys(url for line in _shown_lines(answer) for url in opened_addresses(line))
    for link in written:
        right = None if known.seen(link) else known.meant(link)
        if right and right not in written:
            answer = re.sub(_only(link), lambda _, right=right: right, answer)
    return answer


def _only(link: str) -> str:
    """더 긴 주소의 앞부분이 아니라 이 주소만 찾는 식."""
    # "…/x에서" 의 조사는 주소가 아니지만 "…/2024년" 은 "…/2024" 가 아니다.
    particle = rf"(?:{PARTICLES})?" if re.search(r"[A-Za-z0-9]$", link) else ""
    return rf"{re.escape(link)}(?![A-Za-z0-9_/?&=%#-])(?={particle}(?![가-힣]))"


def _shown_lines(answer: str) -> Iterable[str]:
    """앱이 코드로 보이는 줄을 뺀 답의 줄."""
    in_code = False
    for line in re.split(r"\r\n|\r|\n", answer):
        if line.lstrip().startswith("```"):
            in_code = not in_code
        elif not in_code:
            yield line


def without_unseen(answer: str) -> str:
    """지난 답에서 settle() 이 표시한 주소를 뺀다. 한 번 지어낸 주소가 다음 답에서 본 주소가 되지 않게 한다."""
    return re.sub(rf"\S+ {re.escape(UNSEEN)}", "", answer)


def only_announces(text: str) -> bool:
    """답이 아니라 이제 무엇을 찾아볼지만 알리는 글인지."""
    sentences = [x.strip() for x in _SENTENCE.findall(without_emphasis(text)) if x.strip()]
    return len(text) <= ANNOUNCE_MAX_CHARS and all(
        _ANNOUNCES.search(x) and not _KNOWN_SO_FAR.search(x) for x in sentences
    )


def is_ok(answer: str) -> bool:
    """note() 에 고칠 것이 없다고 답했는지."""
    return answer.strip(" \n.!'\"*") == REVIEW_OK


def find_doubts(
    answer: str,
    changed: bool,
    known: KnownAddresses,
    looked: Collection[str] | None = None,
    *,
    unsure: bool = False,
    is_notice: bool = False,
    pictured: bool = False,
    photo_is_file: bool = False,
    goes_elsewhere: bool = False,
    downloaded: tuple[str, ...] = (),
    no_file: bool = False,
    only_requested: bool = False,
    relays: bool = False,
    partly_seen: bool = False,
    nothing_received: bool = False,
    asked: str = "",
    other_file: bool = False,
    user_file: bool = False,
    ordered: bool | None = None,
    about_words: bool = False,
    alert_left: bool = False,
    is_last: bool = False,
) -> Doubts:
    """changed 는 이번 요청에서 무언가를 바꾼 툴이 성공했는지, looked 는 부른 툴 가운데 찾거나 읽는 것의 이름이다.

    looked 가 None 이면 찾아봤는지는 보지 않는다. unsure 는 바꾸는 툴이 하다가 멈춘 것이 있는지이다. pictured 는 화면의 사진을
    답에 붙였는지이고 downloaded 는 내려받아 답에 붙인 파일의 이름이며, 둘 다 무언가를 바꾼 것은 아니다. photo_is_file 이면 그
    사진이 부탁받은 파일이므로, 엑셀이나 PDF 처럼 사진이 아닌 것을 만들었다는 말만 본다. goes_elsewhere 이면 붙어 있어도
    보냈거나 저장했다는 말이 맞는 말이 아니다.
    no_file 은 파일로 달라고 했는데 아직 만들지 않았는지이다. 부탁하지 않았으면 남이 만든 파일 이야기일 수 있어 보지 않는다.
    only_requested 는 이번에 바꾼 것이 개선 요청을 남긴 것뿐인지이다. relays 는 looked 를 몰라도 읽은 것이 있는지이다.
    partly_seen 은 영상의 장면 가운데 아직 보지 않은 것이 있는지이다. nothing_received 는 웹사이트나 메일에서 받아 답에 붙인
    파일이 없는지이고, 그때는 부탁(asked)이 무엇이었든 받았거나 붙였다는 말을 본다. other_file 은 화면의 사진이나 만든 파일은
    붙어 있는지, user_file 은 사용자가 이번에 파일을 보냈는지이다. ordered 는 바깥을 바꾸는 일을 시켰는지이며 None 이면
    그것으로는 보지 않는다. about_words 는 번역이나 글을 부탁해 답에 적힌 말이 비서가 한 일이 아닌지이다. alert_left 는 때를
    정한 알림이나 되풀이되는 일을 시켰는데 아직 예약하지 않았는지이다. is_last 는 맡긴 일처럼 이 답을 쓰면 끝나고 예약한 것도
    없는지이며, 그때는 부탁(alert_left) 대신 나중에 알려 주겠다고 한 말을 본다. 남에게 보낼 글을 쓰는 일이면 그 말은 글에 든 것이다.
    """
    relays = relays or bool(_searched(looked or ()))
    links: dict[str, None] = {}
    cites = False
    for line in _shown_lines(answer):
        cites = bool(_CITES.search(line) or cites and _LISTED.match(line))
        links.update(
            (url, None) for url in opened_addresses(line) if not known.seen(url, front_page=not cites)
        )
    attached = {"pictured": pictured, "photo_is_file": photo_is_file, "downloaded": downloaded}
    claims = partial(
        _claims,
        is_notice=is_notice,
        relays=relays,
        gives_code="```" in answer,
        about_words=about_words,
        goes_elsewhere=goes_elsewhere,
        **attached,
    )
    claims_file = partial(_claims_file, **attached)
    claims_received = partial(_claims_received, asked=asked, other_file=other_file, user_file=user_file)
    promises = partial(promises_later, asked=alert_left) if is_last else lambda _: False
    # "`가계부.xlsx` 를 보냈습니다" 의 이름은 코드가 아니다.
    said = _CODE.sub(lambda code: name if (name := code[0].strip("`")) in downloaded else " ", answer)
    return Doubts(
        claim="" if changed else _first(said, lambda x: claims(x) and not promises(x)),
        promised=_first(said, promises),
        file_claim=_first(answer, claims_file) if no_file else "",
        fix_claim=_first(answer, _claims_fix) if only_requested else "",
        links=tuple(links),
        unsearched="" if looked is None else _find_unsearched(answer, looked),
        looked=relays,
        watched=_first(answer, _claims_all_watched) if partly_seen else "",
        sums=sum_check.find_wrong_sums(answer),
        received=_first(answer, claims_received) if nothing_received else "",
        unsure=unsure,
        is_notice=is_notice,
        unsaid=not (ordered is None or changed or about_words) and leaves_unsaid(answer, ordered),
        unset=alert_left
        and not is_last
        and leaves_unsaid(answer, True)
        and not ("list_schedules" in (looked or ()) and _ALREADY.search(answer)),
        goes_elsewhere=goes_elsewhere,
        asked=asked,
        other_file=other_file,
        user_file=user_file,
        **attached,
    )


def without_emphasis(text: str) -> str:
    """굵은 표시를 뺀 글. "알림을 **등록**했습니다" 도 표시가 없을 때와 똑같이 본다."""
    return _EMPHASIS.sub("", text)


def _words(answer: str) -> str:
    """코드와 굵은 표시를 뺀, 사용자가 읽는 말."""
    return without_emphasis(_CODE.sub(" ", answer))


def _searched(looked: Collection[str]) -> set[str]:
    return set(looked) - _NOT_A_SEARCH


def _find_unsearched(answer: str, looked: Collection[str]) -> str:
    """찾아보지 않고 없다거나 못 찾았다고 한 첫 문장."""
    anywhere = _searched(looked)
    if anywhere - _OUTSIDE:
        return ""
    suspects = [_NOT_ON_OUR_RECORD] if anywhere else [_NOT_ON_RECORD, _NOT_FOUND]
    for sentence in _SENTENCE.findall(in_polite(_words(answer))):
        if not _IN_GIVEN_TEXT.search(sentence) and any(x.search(sentence) for x in suspects):
            return sentence.strip(" *#>-_\n")
    return ""


def find_claim(answer: str) -> str:
    """지난 답에서 무언가를 했거나 하겠다고 말한 첫 문장. 됐는지 모른다고 이미 적은 답은 거짓말이 아니다."""
    if answer.startswith((NOTHING_DONE, NO_ALERT)):
        # 말투 때문에 했다는 문장을 알아보지 못한 답에도 서버가 붙인다.
        return answer.partition("\n")[0]
    claims = partial(_claims, gives_code="```" in answer)
    return "" if MAYBE_DONE in answer else _first(_CODE.sub(" ", answer), claims)


def asks_as_file(said: str) -> bool:
    """"PDF 로 만들어 줘" 처럼 파일로 달라고 했는지."""
    return bool(_ASKED_AS_FILE.search(said)) or any(
        found["plain"] is None or not _is_for_someone(said, found) for found in _ASKED_FOR_DECK.finditer(said)
    )


def _is_for_someone(said: str, found: re.Match[str]) -> bool:
    """발표 자료를 남에게 부탁하거나 남이 만드는 말인지. 발표 자료 바로 앞을 본다."""
    before = (max(0, found.start() - _BEFORE_DECK_CHARS), found.start())
    return bool(
        _TO_SOMEONE.search(said, *before)
        or _BY_SOMEONE.search(said, *before) and _WONDERED.match(said, found.end())
    )


def needs_more_than_photo(said: str) -> bool:
    """엑셀, PDF, 문서처럼 화면의 사진으로는 대신할 수 없는 파일을 말했는지."""
    return bool(_NOT_A_PHOTO.search(re.sub(r"https?://\S+", " ", said)))


def _called(names: Collection[str]) -> str:
    """내려받은 파일을 이름의 낱말로 부르는 말을 찾는 식. 드라이브의 파일은 "가계부" 처럼 무엇이든 될 수 있다.

    "주민등록등본.pdf" 는 "등본" 이라고도 부른다. 답은 마침표에서 나누어 보므로 "가계부.xlsx를" 은 "xlsx를" 로 온다.
    """
    words = {word for name in names for word in re.findall(r"[^\W\d_]{2,}", name)}
    words |= {word[-n:] for word in words if re.fullmatch("[가-힣]{4,}", word) for n in (2, 3)}
    known = sorted((x for x in words if not _NOT_THE_FILE.search(x)), key=len, reverse=True)
    return rf"(?<![^\W\d_])(?:{'|'.join(map(re.escape, known))})" if known else "(?!)"


def _file_sent(names: Collection[str]) -> re.Pattern[str]:
    """답에 붙인 파일을 보냈거나 저장했다는 말. 이름으로 부른 말은 기억이나 일정일 수 있어 보냈다는 말만 본다."""
    how = (
        r"[`'\"’”)\]]*(?:\s*(?:파일|문서|사본|원본|PDF|엑셀))?"
        rf"(?:(?:을|를|도|은|는|으로|로)?\s*(?:찾아|바꿔|변환해)서?\s)?{_HOW}"
    )
    return re.compile(rf"{_FILE_NAME}{how}{_SENT}|{_called(names)}{how}(?!저장){_SENT}", re.IGNORECASE)


def goes_elsewhere(said: str, pictured: bool = False, downloaded: Collection[str] = ()) -> bool:
    """답에 붙인 사진이나 내려받은 파일을 다른 사람이나 다른 곳으로 보내거나, 다른 것도 보내거나 저장해 달라고 했는지.

    그때 "네, 보냈습니다" 는 답에 붙인 것 이야기가 아닐 수 있다. "캡처해서 파일로 보내 줘", "영수증 찾아서 보내 줘" 처럼 붙인
    것과 보내는 말 사이에 아는 말만 있을 때만 이 답으로 달라는 말로 보고, 모르는 말이 있으면 다른 곳이나 다른 것 이야기로 본다.
    """
    attached = [x for x, holds in ((_PHOTO_WORD, pictured), (_FILE_WORD, downloaded)) if holds]
    if not attached:
        return False
    attached.append(re.compile(rf"{_called(downloaded)}(?:파일)?[을를도은는이가만]?$", re.IGNORECASE))
    said = _SEEN_AT.sub("", _TO_ME.sub("", re.sub(r"https?://\S+", " ", said)))
    # "보내 줘. 김대리한테" 처럼 받는 사람으로 끝나는 말도 본다.
    receivers = re.sub(r"[.!?,]", " ", _OUR_CHAT.sub("", said)) + " "
    if _MAIL_ADDRESS.search(said) or _TO_PERSON.search(receivers) or _TO_CHANNEL.search(receivers):
        return True
    for sentence in re.split(r"[.!?,\n]", said):
        about_it, place = True, False
        words = sentence.split()
        for word, after in zip(words, [*words[1:], ""], strict=False):
            asked = _ASKED_TO_PUT.search(f"{word} {after[:2]}")
            if any(x.search(word) for x in attached):
                about_it = True
            elif asked and asked.start() < len(word):
                if place or not about_it:
                    return True
            elif not _ABOUT_IT.fullmatch(word):
                about_it = False
                at = _ASKED_PLACE.fullmatch(word)
                place = place or bool(at and not _NOT_A_PLACE.search(at[1]))
    return False


def _first(answer: str, claims: Callable[[str], bool]) -> str:
    sentences = [x for x in _SENTENCE_OR_BLOCK.findall(answer) if not x.startswith("```")]
    return next((x for x in sentences if claims(x)), "").strip(" *#>-_")


def _mark(answer: str, mark: str, claims: Callable[[str], bool]) -> str:
    def add_mark(found: re.Match[str]) -> str:
        said = found[0]
        if said.startswith("```") or not claims(said):
            return said
        return f"{said.rstrip()} {mark}"

    return _SENTENCE_OR_BLOCK.sub(add_mark, answer).rstrip()


def _to_someone_else(before: str) -> bool:
    """'알림을 보냈습니다' 앞의 말에 사용자가 아닌 사람이나 다른 곳이 있는지."""
    before = before[-_BEFORE_NOTICE_CHARS:]
    if _TO_PERSON.search(before) or _TO_CHANNEL.search(before):
        return True
    for owner, joined in _TO_PHONE.findall(before):
        if (joined and joined != "사용자") or (owner and not _NOT_AN_OWNER.search(owner)):
            return True
    last_clause = _CLAUSE_END.split(before)[-1]
    return any(not _NOT_A_PLACE.search(place) for place in _TO_PLACE.findall(last_clause))


def _was_downloaded(said: str, names: tuple[str, ...]) -> bool:
    """내려받은 파일 가운데 그 형식의 것이 있는지. 형식을 말하지 않았으면 그렇다고 본다."""
    kinds = [suffixes for word, suffixes in _SUFFIXES.items() if re.search(word, said, re.IGNORECASE)]
    return bool(names) and (not kinds or any(name.lower().endswith(kind) for kind in kinds for name in names))


def _claims_file(
    sentence: str, pictured: bool = False, photo_is_file: bool = False, downloaded: tuple[str, ...] = ()
) -> bool:
    """파일로 달라고 했을 때, 만들거나 붙였다고 한 문장인지. "네, 만들었어요" 도 그 파일 이야기이다.

    내려받은 파일을 붙였다는 말은 맞는 말이다. PDF 를 내려받고 엑셀을 붙였다고 한 것은 아니다.
    """
    sentence = in_polite(re.sub(r"[`\"'“”‘’]", "", without_emphasis(sentence)))
    if pictured:
        sentence = _PHOTO_ATTACHED.sub(" ", sentence)
    for found in _MADE.finditer(sentence):
        before = sentence[max(0, found.start() - _BEFORE_NOTICE_CHARS) : found.start()]
        named = next(reversed(list(_FILE_NAMED.finditer(before))), None)
        rest = before[named.end() :] if named else before
        if named is None and "정리" in found[0]:
            continue
        if _NOT_MADE.search(rest) or _SOMEONE.search(before):
            continue
        if named and _KNOWN_FILE.search(before[: named.start()]):
            continue
        if not _MAKES.search(found[0]) and _was_downloaded(named[0] if named else "", downloaded):
            continue
        if photo_is_file and not (named and needs_more_than_photo(named[0])):
            continue
        if named and named["to"] or not _OTHER_THING.search(rest):
            return True
    return False


def _in_full(found: re.Match[str]) -> str:
    """짧게 끝낸 말을 "…습니다" 로 고친 것."""
    if found["past"]:
        return f"{found['past']}습니다"
    if found["by"]:
        return f"{found['by']}했습니다"
    if found["got"]:
        return "받았습니다"
    return f"{found['held']} 두었습니다" if found["held"] else "붙였습니다"


def _claims_received_in_english(sentence: str, asked: str, asked_file: bool, other_file: bool) -> bool:
    """영어로 답하면서 파일을 받았거나 붙였다고 한 문장인지. 한국어로 물었으면 파일을 달라고 했을 때만 본다."""
    korean = re.search("[가-힣]", asked)
    if not asked or _ASKED_TO_WRITE.search(asked) or korean and not asked_file:
        return False
    sentence = without_emphasis(sentence).replace("’", "'")
    found = _RECEIVED_IN_ENGLISH.search(sentence)
    if found is None or _NOT_NOW_IN_ENGLISH.search(sentence):
        return False
    # "The schedule is attached as an appendix" 는 읽은 글 이야기일 수 있다.
    if found["passive"] and not (korean or _ASKED_IN_ENGLISH.search(asked)):
        return False
    return not other_file or bool(re.search("download", sentence, re.IGNORECASE))


def _claims_received(
    sentence: str, asked: str = "", other_file: bool = False, user_file: bool = False
) -> bool:
    """받아서 붙인 파일이 없는데 파일을 받았거나 붙였다고 한 문장인지. 남이 한 일과 앞에서 한 일은 아니다.

    other_file 이면 붙였다는 말은 화면의 사진이나 만든 파일 이야기로 보고, 받아서 붙였다는 말만 본다. user_file 이면 받았다는
    말은 사용자가 보낸 파일 이야기로 본다.
    """
    asked_file = bool(_ASKED_TO_RECEIVE.search(asked))
    if _claims_received_in_english(sentence, asked, asked_file, other_file):
        return True
    sentence = re.sub(r"[`\"'“”‘’]|\([^()\n]{0,40}\)", "", without_emphasis(sentence))
    short = bool(_SHORT.search(sentence))
    sentence = _SHORT.sub(_in_full, sentence)
    if other_file:
        sentence = _PHOTO_ATTACHED.sub(" ", sentence)
    for found in _RECEIVED.finditer(sentence):
        before = sentence[max(0, found.start() - _BEFORE_NOTICE_CHARS) : found.start()]
        named = next(reversed(list(_RECEIVED_NAME.finditer(before))), None)
        rest = before[named.end() :] if named else before
        if _BEFORE_NOW.search(before) or _THEN.search(rest) or named and _GIVEN.search(before[: named.start()]):
            continue
        if not found["pulled"] and _BY_OTHERS.search(before):
            continue
        counted = _COUNTED.search(before)
        papers = counted and counted["papers"] and (asked_file or found["put"]) and not re.search("됐|되었", found[0])
        if counted and not papers:
            continue
        if not asked_file and _ABOUT_OTHERS.search(_RECEIVED_NAME.sub(" ", before)):
            continue
        if short and not (_ASKS_FOR_FILE.search(asked) or _FETCHED.search(before)):
            continue
        if found["put"]:
            # "자료를 받아 엑셀로 정리해 붙였습니다" 는 만든 파일 이야기이다.
            if other_file and not _FETCHED.search(_MAKES.split(before)[-1]):
                continue
        elif user_file and not found["pulled"]:
            continue
        if _SOMEONE.search(before) and _SOMEONE.search(_RECEIVED_NAME.sub(" ", before)):
            continue
        if found["pulled"]:
            return True
        about_file = asked_file or named and _SURE_NAME.search(named[0]) or re.search(r"파일|받", rest)
        if about_file and not _ANOTHER_THING.search(rest):
            return True
    return False


def _claims_fix(sentence: str) -> bool:
    """개선을 요청하기만 했을 때, 고쳤다고 한 문장인지."""
    return bool(_FIX.search(in_polite(_words(sentence))))


def _claims_all_watched(sentence: str) -> bool:
    return bool(_WATCHED_ALL.search(_words(sentence)))


def _not_by_me(before: str, done: str, after: str, relays: bool) -> bool:
    """했다는 말(done)이 하지 않았다는 말이거나 남이 한 일을 전하는 말인 것이 앞뒤의 말에서 분명한지."""
    before = before[-_BEFORE_NOTICE_CHARS:]
    if _NOT_DONE.search(before):
        return True
    return relays and bool(
        _QUOTING.search(before) and _WRITTEN_THERE.match(after[:_BEFORE_NOTICE_CHARS])
        or not re.search("됐|되었", done) and _BY_SOMEONE_ELSE.search(before)
        or re.match(r"(?:추가|변경)(?:이|가)?\s*(?:됐|되었)", done) and _RULE_CHANGED.search(before)
        or done.startswith("잡았") and _BECAME.search(before)
        or done.startswith("적어") and _ON_THEIR_PAGE.search(before)
    )


def _claims(
    sentence: str,
    is_notice: bool = False,
    relays: bool = False,
    gives_code: bool = False,
    pictured: bool = False,
    photo_is_file: bool = False,
    about_words: bool = False,
    goes_elsewhere: bool = False,
    downloaded: tuple[str, ...] = (),
) -> bool:
    """했거나 하겠다고 한 문장인지.

    relays 면 읽은 글 속의 남이 한 일을, gives_code 면 답에 적어 준 코드를 고친 일을 말하는 것일 수 있다.
    """
    sentence = _words(sentence)
    if not about_words:
        if claims_in_english(sentence):
            return True
        sentence = in_polite(sentence)
    known = (
        (_NOTICE_SENT, is_notice),
        (_PHOTO_SENT, pictured and not goes_elsewhere),
        (_ASKED_FILE_SENT, (photo_is_file or downloaded) and not goes_elsewhere),
        (_file_sent(downloaded), downloaded and not goes_elsewhere),
    )
    for sends, holds in known:
        sent = sends.search(sentence) if holds else None
        if sent is not None and not _to_someone_else(sentence[: sent.start()]):
            sentence = sentence[: sent.start()] + sentence[sent.end() :]
    invited = _INVITED_BY_SOMEONE.sub(" ", sentence)
    by_me = _BY_ME.search(sentence)
    fixed = (by_me or not (relays or gives_code)) and _APP_FIXED.search(sentence)
    told = (by_me or not relays) and _TOLD_MAKERS.search(sentence)
    done = any(not _not_by_me(invited[: x.start()], x[0], invited[x.end() :], relays) for x in _DONE.finditer(invited))
    if done or fixed or told:
        return True
    if _OFFER.search(sentence) or _WHEN_FIXED.search(sentence):
        return False
    return bool(_PROMISE.search(sentence))

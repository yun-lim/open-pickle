"""about_me 툴: 비서가 자기 모델과 자기 앱에 대해 답할 때 보는 짧은 자료.

모델은 자기 이름도, 사용자가 보는 화면도 모른다. 그래서 물으면 확신할 수 없다고 하거나 없는 설정 화면을 지어낸다.
설정과 등록된 툴에서 알 수 있는 것은 그때그때 읽고, 앱 화면은 앱 코드(android)를 보고 적는다. 따옴표 안의 글자는
화면에 나오는 그대로이고, 앱에 아직 있는지 tests/test_about_me.py 가 맞춰 본다. 키, 토큰, 주소는 넣지 않는다.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from typing import Any

from ..agent import CREATE_FILE, CREATE_IMAGE, CREATE_VIDEO
from ..connectors import Connector
from ..documents import FORMATS
from ..router import Capability, ModelRouter, ToolSpec
from ..schemas import RiskLevel
from .registry import Tool, ToolRegistry

NAME = "about_me"
ABOUT_NOW = (
    "[서버가 방금 읽은 네 정보다. 지난 답과 다르면 이쪽이 맞다. 물은 것만 골라 짧게 답하고, 여기 없는 것은 모른다고 "
    "한다. 사용자가 너나 이 앱에 대해 물은 것이 아니면 무시한다]"
)
NOT_ABLE = "전화 걸기, 문자나 카카오톡 보내기, 폰의 다른 앱 조작, 소리로 답하기"
NO_IMAGES = "- 그림과 영상 만들기, 글자 넣기 말고 사진을 고치는 일은 이 서버에 설정되어 있지 않아 할 수 없다"
NO_VIDEOS = "- 영상 만들기는 이 서버에서 꺼 두어 할 수 없다"
FILES = (
    f"- 파일 만들기: {', '.join(FORMATS)} 만 만든다. 한글(hwp, hwpx) 파일은 만들지 못한다. 받은 파일을 고칠 때도 글을 읽어 "
    "새 파일로 만들므로 원래의 글꼴, 색, 그림, 링크, 머리말, 쪽 배치는 옮겨지지 않는다"
)
APP_GUIDE = """[앱 화면] 안드로이드 앱이고 채팅 화면은 하나다.
- 맨 위 '오픈 피클' 옆의 초록 점: 앱이 이 서버와 실시간으로 연결되어 있고 대화와 승인 목록까지 읽었다는 실제 연결 상태다. \
연결이 끊기면 사라지고, 그 아래에 주황 점이나 빨간 점과 함께 '실시간 연결 중…', '연결 끊김', '연결할 수 없음' 같은 글이 \
보인다. 모델이나 검색이 잘 되는지까지 보여 주는 것은 아니다.
- 오른쪽 위 돋보기 '지난 글 찾기': 말을 적으면 전에 나눈 글이 새것부터 나온다. '날짜로 가기' 와 주고받은 '사진·영상', '파일' \
모아 보기도 있고, 누르면 채팅의 그 자리로 간다.
- 그 옆의 단추 '설정': '알림', '스케줄', '맡긴 일', '기억', '규칙', 'Google 연결', '볼트', '대화', '서버 연결', '폰에서 찾기' 가 있다. '규칙' 에는 \
앞으로 이렇게 해 달라고 한 것이 모이고, 거기서 끄고 켜고 고치고 지운다. '볼트' 에서 '쓴 기록 보기' 를 누르면 \
저장한 카드와 계정을 언제 어느 사이트에 넣었는지 나온다. 이 기록은 나에게는 보이지 않는다. 로그인에 '인증 앱 설정 키' 도 \
저장해 두면, 승인한 로그인에 이어서 묻는 인증 앱 코드를 내가 넣는다. 문자로 오는 번호는 사용자가 넣는다. '대화' 에서 지금까지의 \
대화를 읽을 수 있는 글(.txt)이나 JSON 으로 '파일로 저장' 하거나 '다른 앱으로 보내기' 를 하고, '대화 모두 지우기' 로 지운다. 서버 주소와 토큰은 '서버 연결' 에 있다. \
'폰에서 찾기' 에서는 이 폰의 '연락처' 와 '캘린더' 를 찾게 할지 따로 켜고 끈다. 찾는 일은 폰이 하고 맞는 것만 서버로 온다. \
다른 설정 화면은 없고, 모델 이름, 버전, 지식 기준일을 보거나 바꾸는 곳도 없다.
- 승인 카드: 승인이 필요한 일을 하기 전에 뜬다. 할 일과 '위험도', 남은 시간을 보고 '승인' 이나 '거절' 을 누른다.
- 답 아래의 '됐음', '안 됐음': 승인받아 한 일이 됐는지 확인하지 못했을 때만 보인다. '안 됐음' 을 누르면 다시 할지 새 승인 카드로 \
묻는다.
- 입력 칸: '파일 첨부' 는 사진, 영상, PDF, 워드, 엑셀, 파워포인트, 한글, 글 파일을 한 번에 5개까지 보낸다. 영상은 '사진·영상 고르기' 로 \
고르고, 소리 없이 장면 24장까지만 간다. 원본은 폰에만 있다. '받아쓰기' 는 말을 글로 옮긴다.
- 개선 요청: 앱이나 서버를 고쳐 달라고 하면 공개 저장소에 올릴 글을 승인 카드로 보여 주고, 승인하면 개발하는 쪽에 \
보낸다. 보냈다고 바로 고쳐지지는 않는다. 목록 화면은 없고, 어떻게 됐는지 채팅에서 물으면 알려 준다.
- 답을 만드는 동안에는 '답을 준비하고 있습니다' 나 지금 쓰는 툴 이름(웹 검색 등)이 보인다. 그 옆의 네모 단추(답 멈추기)를 \
누르거나 그만하라고 보내면 바로 멈추고, 그때까지 쓴 글은 남는다.
- 뒤에서 하는 맡긴 일은 부탁한 자리에 제목과 지금 하는 일, 지난 시간이 한 줄로 보인다. 그 줄을 누르면 지금까지 한 일과 멈추는 \
네모 단추가 나온다. '설정' 의 '맡긴 일' 에는 하고 있는 일과 끝난 일이 모두 있고, 끝난 일을 누르면 채팅의 그 결과로 간다.
- 폰에 늘 떠 있는 '알림을 기다리고 있습니다': 앱을 닫아도 알림을 받으려고 서버에 연결해 두었다는 뜻이다."""

_ITSELF = re.compile(
    r"(?<![가-힣])(?:너(?:는|도|의|랑)?|넌|네(?=\s)|네가|니|니가|당신(?:은|이|의)?)(?![가-힣])|오픈 ?피클"
)
_IDENTITY = re.compile(
    r"모델|버전|엔진|LLM|GPT|딥시크|deepseek|누구|정체|(?:뭐|뭘|무엇|무슨|어떤|어디까지)[^.?!\n]*(?:할|못)",
    re.IGNORECASE,
)
_KNOWS_UNTIL = re.compile(
    r"컷 ?오프|cut-?off|날리지|지식 ?기준|(?:학습|훈련)(?:한|된)? ?(?:데이터|시점|기준|날짜|때|게 ?언제)|언제까지 ?(?:학습|배[운웠])",
    re.IGNORECASE,
)
_SCREEN = re.compile(r"(?<![가-힣])앱|화면|상단|맨 ?위|오른쪽 ?위|오픈 ?피클")
_SHOWN = re.compile(
    r"초록|녹색|주황|빨간|동그라미|(?<![가-힣])점(?:은|이|의|도)?(?![가-힣])|표시|아이콘|버튼|단추|메뉴|설정"
)


def asks_about_app(text: str) -> bool:
    """비서의 모델이나 할 수 있는 일, 앱 화면을 묻는 말인지. 아닌 말에 자료가 붙어도 답은 달라지지 않는다."""
    return bool(
        _KNOWS_UNTIL.search(text)
        or (_ITSELF.search(text) and _IDENTITY.search(text))
        or (_SCREEN.search(text) and _SHOWN.search(text))
    )


def _names(connector: Connector, scopes: list[str]) -> str:
    return ", ".join(connector.service.scopes[scope] for scope in scopes)


def build_about_tool(
    version: str,
    router: ModelRouter,
    tools: ToolRegistry,
    connectors: Mapping[str, Connector],
    unseen: Callable[[], Collection[str]] = tuple,
) -> Tool:
    """unseen 은 지금 앱에서 쓸 수 없어 할 수 있는 일에 적지 않을 툴이다."""

    async def about_me(_arguments: dict[str, Any]) -> str:
        first, *others = [p.model for p in router.resolve(Capability.TOOL_CALLING)]
        spare = f" (안 되면 {', '.join(others)})" if others else ""
        accounts = [await connector.status() for connector in connectors.values()]
        return "\n".join(
            [
                "[나]",
                f"- 지금 쓰는 모델의 정확한 이름: {first}{spare}. 서버 설정에 적힌 그대로이고, 서버 설정에서만 바꾼다",
                f"- 서버 버전: {version}",
                "- 지식 기준일(컷오프): 서버에도 적혀 있지 않아 모른다. 날짜를 짐작하지 말고 모른다고 한 뒤, 바뀌는 "
                "사실은 찾아보고 답한다고 알린다",
                f"[할 수 있는 일] {', '.join(t.title or t.spec.name for t in tools.without(*unseen()).tools)}",
                *(
                    f"- {a.title} 일정, 메일, 할 일, 드라이브는 "
                    + (
                        f"앱의 '{a.title} 연결' 에서 계정을 연결해야 할 수 있다"
                        if a.configured
                        else "이 서버에 설정되어 있지 않아 할 수 없다"
                    )
                    for a in accounts
                    if not a.connected
                ),
                *(
                    f"- {a.title} 연결에 빠진 권한: {_names(connectors[a.name], a.missing_scopes)}. 이 일은 앱의 "
                    f"'{a.title} 연결' 에서 다시 연결해야 할 수 있고, 나머지는 지금도 된다"
                    for a in accounts
                    if a.missing_scopes
                ),
                *([FILES] if tools.get(CREATE_FILE) else []),
                *(
                    [NO_IMAGES]
                    if tools.get(CREATE_IMAGE) is None
                    else [NO_VIDEOS] if tools.get(CREATE_VIDEO) is None else []
                ),
                f"[할 수 없는 일] 위에 없는 일은 할 수 없다. 예: {NOT_ABLE}",
                APP_GUIDE,
                "키, 토큰, 서버 주소는 여기 없고 말하지도 않는다. 서버 주소와 토큰은 사용자가 '설정' 의 '서버 연결' 에서 본다.",
            ]
        )

    return Tool(
        ToolSpec(
            NAME,
            "내(오픈 피클) 모델 이름, 서버 버전, 지식 기준일, 할 수 있는 일과 없는 일, 앱 화면의 표시와 단추가 무엇인지 "
            "읽는다. 나나 이 앱에 대해 물으면 짐작하지 말고 먼저 부른다.",
            {"type": "object", "properties": {}},
        ),
        RiskLevel.LOW,
        about_me,
        title="내 정보 확인",
    )

"""답하는 중에 온 말: 하던 답이 이어받거나, 새 답이 따로 답한다.

새 말의 답은 기다리지 않고 바로 시작하면서 지금 무엇에 답하는 중인지 본다. 하던 답에 덧붙이거나 고치는 말이면
ADD_TO_ANSWER 로 넘기고 끝나며, 다른 질문이면 그대로 답한다. 하던 답은 새 말이 어느 쪽인지 정해질 때까지 다음
단계로 가거나 끝내지 않는다. 넘긴 말은 하던 답이 받은 뒤에야 끝난 것이 되고, 받지 못하면 넘긴 쪽이 직접 답한다.
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import schemas as s
from .tools.addresses import KnownAddresses

ADD_TO_ANSWER = "add_to_answer"
# 새 말이 어떤 말인지 정해지기를 하던 답이 기다리는 시간. 넘으면 하던 대로 간다.
DECIDE_SECONDS = 20.0

ADD_RULE = (
    "사용자는 '지금 답하는 중'에 적힌 부탁의 답을 기다리다가 이번 말을 보냈다. 이번 말이 그 부탁에 조건을 더하거나, 고치거나, "
    f"그만두게 하거나, 비서가 물은 것에 대답하는 말이면 글을 쓰지 말고 {ADD_TO_ANSWER} 만 부른다. 그러면 하던 답이 그 말까지 "
    "반영해 한 번에 답한다. 다른 것을 묻거나 부탁하는 말이면 하던 답은 이야기하지 말고 이번 말에만 바로 답한다. "
    "얼마나 됐는지 묻는 말이면 거기 적힌 것으로 알려 준다."
)
# 승인 카드가 떠 있으면 이번 말이 카드를 어떻게 하라는 말인지 적게 한다. 넘기면 카드를 닫으므로, 그대로 하라는 말까지
# 넘기면 같은 카드가 다시 뜨기만 한다.
AS_IS = "as_is"
CARD = {
    "type": "string",
    "enum": [AS_IS, "change", "stop"],
    "description": "떠 있는 승인 카드를 두고 한 말의 뜻. '응', '그렇게 해 줘' 처럼 카드대로 하라면 as_is, 내용을 "
    "바꾸거나 더하면 change, 하지 말라면 stop",
}
PRESS_CARD = (
    "넘기지 않았고 카드는 그대로 떠 있습니다. 글로는 승인되지 않으니, 위 카드에서 승인을 눌러 달라고만 한 문장으로 답하세요"
)
MORE_SAID = (
    "바로 위 사용자의 말은 이 답을 기다리다 이어서 보낸 것이다. 앞의 부탁에 이 말을 반영해 답 하나로 마친다. "
    "이미 쓴 답이 있으면 사용자에게는 새로 쓰는 답만 보이므로 처음부터 다시 쓴다."
)


# 하던 답을 그만두라는 말뿐인 글. "알림 그만 보내 줘" 처럼 다른 말이 있으면 모델이 무슨 뜻인지 본다.
_STOP = re.compile(
    r"(?:이제|됐어|야)?[\s,.]*"
    r"(?:그만(?:\s*좀)?(?:\s*(?:해|하자|하세요|둬|두세요))?|멈춰|멈추세요|(?:중지|중단)(?:\s*(?:해|하세요))?|스톱|stop)"
    r"(?:\s*(?:줘|주세요|라))?요?[\s.,!~…]*",
    re.IGNORECASE,
)


def answer_message_id(task_id: str) -> str:
    """태스크마다 하나로 정해, 이어서 한 답이 앱에 남은 쓰다 만 글을 대신하게 한다."""
    return f"msg_{task_id.removeprefix('task_')}"


def says_stop(text: str) -> bool:
    return _STOP.fullmatch(text.strip()) is not None


class HandedOver(Exception):
    """이번 말을 하던 답이 이어받았다. 여기서는 답하지 않고 끝낸다."""

    def __init__(self, task_id: str) -> None:
        super().__init__(task_id)
        self.task_id = task_id


@dataclass(eq=False)
class Said:
    """하던 답에 넘긴 말 하나."""

    message_id: str
    text: str
    sent_at: datetime
    # 하던 답이 받았으면 그 태스크 id, 받지 못하고 끝났으면 None
    taken_by: asyncio.Future[str | None] = field(
        default_factory=lambda: asyncio.get_running_loop().create_future()
    )

    def settle(self, task_id: str | None) -> None:
        if not self.taken_by.done():
            self.taken_by.set_result(task_id)


@dataclass(eq=False)
class Answer:
    """채팅에서 지금 만드는 답 하나."""

    task_id: str
    conversation_id: str
    # 이 답을 시작할 때 이미 만들고 있던 답들
    older: list[Answer] = field(default_factory=list)
    # 지금까지 쓴 글
    written: Callable[[], str] = str
    # 지금까지 앱에 보낸 조각과 툴 시작의 수. 마지막 것의 차례 번호(seq)이기도 하다.
    pieces: int = 0
    # 지금 도는 툴을 시작할 때 보낸 것(tool.started)
    doing: dict[str, Any] | None = None
    # 다 써서 저장하기 시작했다.
    saved: bool = False
    # 사용자가 쓴 글과 읽은 페이지의 링크
    known: KnownAddresses = field(default_factory=KnownAddresses)
    # 사용자가 누르기를 기다리는 승인 카드
    card: s.Approval | None = None
    # 띄우기 시작한 승인 카드의 글. 알림을 보내기 전에도 사용자는 카드를 볼 수 있으므로 card 보다 먼저 적는다.
    asking: str = ""
    # 이어서 온 말 때문에 닫은 승인 카드의 id
    withdrawn: str = ""
    # 사용자가 폰에서 화면을 마치기를 기다리는 중
    needs_hand: bool = False
    # 이어서 온 말을 들었다. 그 말까지 이 답의 몫이라 이제 다른 답에 넘기지 못한다.
    heard: bool = False
    # 더 받지 않는다.
    closed: bool = False
    # 사용자가 멈추라고 했다. 하던 일의 결과가 나오면 끝나고, 그사이 넘겨받은 말은 듣지 않고 돌려준다.
    stopping: bool = False
    # 멈추라고 한 것을 저장하는 동안 잡는다. 저장하지 못하면 이어서 하므로, 그사이 이 답은 다음 일을 시작하지 않고 기다린다.
    being_stopped: asyncio.Lock = field(default_factory=asyncio.Lock)
    # 멈추라고 했는데 저장소가 답하지 않아 멈추지 못한 때와, 승인을 저장하기 시작한 때. 답은 이어서 하지만, 멈추지 못하기 전에 한
    # 승인으로는 버튼을 누르지 않는다.
    unstopped_at: float = 0
    approved_at: float = 0
    # 더 받지 않는데 끝나기를 기다리는 말이 있다. 그 말이 막히지 않게 승인 카드를 띄워 두지 않는다.
    awaited: bool = False
    # 이어서 온 말 전에 다 쓴 답이 있다. 승인하지 않아도 그 답은 남긴다.
    keeps_answer: bool = False
    # 끝났고 답도 저장했다.
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    # 이 말을 이어받은 답
    handed_to: Answer | None = None
    _inbox: list[Said] = field(default_factory=list)
    _undecided: set[Answer] = field(default_factory=set)
    _news: asyncio.Event = field(default_factory=asyncio.Event)

    def number(self) -> int:
        """앱에 보낼 다음 것의 차례 번호. 시간이 다 되어 끊긴 툴은 끝났다는 말 없이 글이 이어지므로 하던 툴도 여기서 지운다."""
        self.pieces += 1
        self.doing = None
        return self.pieces

    def decide(self) -> None:
        """이 말을 하던 답에 넘길지 정했다."""
        for answer in self.older:
            answer._undecided.discard(self)
            answer._news.set()

    def give(self, said: Said) -> bool:
        """이어서 온 말을 받는다. 이미 끝내는 중이면 받지 않는다."""
        if self.closed:
            return False
        self._inbox.append(said)
        return True

    @property
    def has_unheard(self) -> bool:
        # 넘기고 기다리던 답을 사용자가 멈췄으면 그 말은 듣지 않는다.
        self._inbox = [said for said in self._inbox if not said.taken_by.cancelled()]
        return bool(self._inbox)

    async def has_news(self) -> bool:
        """그사이 온 말이 어떤 말인지 정해지기를 기다려, 넘겨받은 말이 있는지 돌려준다."""
        self.decide()
        if self.closed:
            return False
        with suppress(TimeoutError):
            async with asyncio.timeout(DECIDE_SECONDS):
                while self._undecided:
                    self._news.clear()
                    await self._news.wait()
        return self.has_unheard

    async def listen(self, finishing: bool) -> list[Said]:
        """넘겨받은 말을 꺼낸다. 끝내려는데 없으면 더 받지 않는다."""
        if not await self.has_news() and finishing:
            self.closed = True
        said, self._inbox = self._inbox, []
        self.heard = self.heard or bool(said)
        return said

    def end(self) -> None:
        """답이 어떻게 끝났든 부른다. 받지 못한 말은 이 말을 이어받은 답에 넘기거나, 넘긴 쪽에 돌려준다."""
        self.closed = True
        self.decide()
        for said in self._inbox:
            if self.handed_to is None or not self.handed_to.give(said):
                said.settle(None)
        self._inbox = []
        self.ended.set()


class Turns:
    def __init__(self) -> None:
        self._answers: dict[str, Answer] = {}

    def start(self, task_id: str, conversation_id: str) -> Answer:
        older = [a for a in self._answers.values() if a.conversation_id == conversation_id]
        answer = Answer(task_id, conversation_id, older)
        for other in older:
            other._undecided.add(answer)
        self._answers[task_id] = answer
        return answer

    def get(self, task_id: str | None) -> Answer | None:
        return self._answers.get(task_id or "")

    def end(self, answer: Answer) -> None:
        self._answers.pop(answer.task_id, None)
        answer.end()

    def __iter__(self) -> Iterator[Answer]:
        return iter(list(self._answers.values()))

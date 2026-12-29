"""승인 게이트: 위험도 판단, 승인된 작업의 1회 실행, 실행 확인 문구.

실행할 인자는 모델이 다시 보낸 값이 아니라 승인 기록에 저장된 값이다. 그래서 승인 뒤에
수신자나 금액이 바뀔 수 없고, 다른 인자가 필요하면 새 승인을 받아야 한다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Iterable
from contextlib import suppress
from typing import Any

from .schemas import Approval, RiskLevel
from .store import DELETED_TITLE, Store
from .tools import look_around
from .tools.registry import (
    FIRST_MAY_BE_DONE,
    Tool,
    ToolError,
    ToolOutcome,
    ToolRegistry,
    ToolUnsure,
    answer_by,
    approved_card,
    approved_lines,
    card_shown_at,
)

logger = logging.getLogger("open_pickle.approvals")

RISK_ORDER = (RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH)
RECEIPT_HEADER = "[실행 기록]"
REJECTED = "사용자가 승인을 거절해"
NOT_IN_TIME = "시간 안에 승인하지 않아"
# 시간이 지난 승인을 사용자에게 알리는 말. 답, 알림, 앱의 카드가 같은 말을 쓴다.
EXPIRED = "시간이 지나 하지 않았습니다. 다시 하려면 말해 주세요"
# 예약 실행이 카드도 띄우지 않은 까닭 (main._leave_card). 모두 UNASKED 로 끝난다.
UNASKED = "이번에는 묻지 않음"
NOT_ASKED = f"앞서 남긴 카드에 답하지 않아 {UNASKED}"
ASKED_BEFORE_RESTART = f"서버가 다시 시작되기 전에 같은 대상의 일을 물어서 {UNASKED}"
CARD_SAID = "승인 카드에 적은 것: "
# 됐는지 모르는 채 끝난 일을 대화에 남기는 말. 카드의 글 다음 줄에 붙는다.
UNSURE_SAID = "됐는지 확인하지 못했습니다. 이미 됐을 수 있어 다시 하지 않았습니다. 확인해 보고 됐는지 알려 주세요."
# 그런 일이 됐는지 사용자가 알려 준 것을 다음 답의 모델에 남기는 말
USER_SETTLED = "사용자가 알려 준 것: "
# 사용자의 말을 "사용자는 …" 으로 옮겨 적을 때 붙는 말과, 있으면 뜻이 뒤집히는 말
_FRAME = ("사용자", "이름", "현재", "지금", "평소", "항상")
_WORD = re.compile(r"[가-힣]+|[a-z]+|[0-9]+")
_NEGATION = re.compile(r"없|않|못|싫|안(?=\s)|말고|말아|마라|지 ?마")


class ApprovalDenied(Exception):
    """사용자가 거절했거나 시간이 지났다. 메시지는 그 이유다.

    goes_on 이거나 없어도 답할 수 있는 툴이면 그 일만 빼고 계속하고, 아니면 태스크는 이미 canceled 다.
    """

    def __init__(self, reason: str = "", goes_on: bool = False) -> None:
        super().__init__(reason)
        self.goes_on = goes_on


class CardLeft(Exception):
    """승인을 기다리지 않고 답을 계속한다. 카드만 남겼거나, 앞서 남긴 카드가 있어 묻지 않았다. outcome 을 모델에 알린다."""

    def __init__(self, outcome: ToolOutcome) -> None:
        super().__init__(outcome.content)
        self.outcome = outcome


class ApprovalWithdrawn(ApprovalDenied):
    """사용자가 이어서 다른 말을 해 승인 요청을 닫았다.

    goes_on 이면 답은 그 말까지 듣고 계속하고, 아니면 이미 다 써서 다시 보던 답이므로 거기서 마친다.
    """

    def __init__(self, goes_on: bool) -> None:
        super().__init__(goes_on=goes_on)


class OutcomeUnknown(Exception):
    """실행을 시작했지만 결과를 모른다. 중복 실행을 막기 위해 다시 실행하지 않는다."""

    def __init__(self, title: str, approval: Approval | None = None) -> None:
        super().__init__(
            f"승인된 작업({title})의 결과를 확인하지 못했습니다(미확인). "
            "이미 실행됐을 수 있어 다시 실행하지 않습니다. 직접 확인해 주세요"
        )
        self.approval = approval


def assess_risk(tool: Tool, arguments: dict[str, Any]) -> RiskLevel:
    """툴에 선언된 위험도가 하한이다. 인자 검사는 올리기만 하고, 검사에 실패하면 high 로 본다."""
    if tool.assess is None:
        return tool.risk
    try:
        return raise_risk(tool.risk, tool.assess(arguments))
    except Exception:
        logger.exception("risk assessment failed: %s", tool.spec.name)
        return RiskLevel.HIGH


def changes_something(tool: Tool, risk: RiskLevel) -> bool:
    """성공하면 등록, 전송, 저장처럼 무언가를 바꾸는 실행인지. risk 는 읽은 글 때문에 올리기 전의 위험도이다."""
    return tool.changes or risk is not RiskLevel.LOW


def repeatable(tool: Tool) -> bool:
    """읽기만 해서 몇 번을 불러도 되는 툴인지. 웹페이지를 누르는 툴은 인자에 따라 위험도가 낮아도 아니다."""
    return tool.assess is None and not changes_something(tool, tool.risk)


def _only_reads(tool: Tool | None) -> bool:
    return tool is not None and repeatable(tool)


def target_of(tool: Tool | None, arguments: str) -> str | None:
    """바꾸는 툴로 하려던 것. 실패한 것을 다시 했는지, 다른 것을 했는지 구분한다. 읽기만 하는 툴이면 None.

    꼭 넣어야 하는 첫 인자(제목, 이름, id)로 구분하고, 그것을 읽을 수 없으면 빈 문자열이다.
    사용자에게 맡기는 툴의 첫 인자는 하려던 일이 아니라 안내 문구라 보지 않는다.
    """
    if tool is None or repeatable(tool):
        return None
    if tool.waits_for_user:
        return ""
    required = tool.spec.parameters.get("required") or [""]
    try:
        return str(json.loads(arguments)[required[0]]).strip()
    except (ValueError, TypeError, KeyError):
        return ""


def card_about(tool: Tool, arguments: dict[str, Any]) -> str:
    """승인 카드가 무엇에 대한 것인지. 툴과 이것이 같으면 같은 일로 본다. 읽을 수 없으면 인자 전부로 가린다."""
    required = tool.spec.parameters.get("required") or [None]
    try:
        about = tool.about(arguments) if tool.about is not None else arguments[required[0]]
    except (ToolError, LookupError, TypeError, AttributeError):
        about = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
    return " ".join(str(about).split()).casefold()


def card_note(approval: Approval) -> str:
    """승인 카드에 적은 인자. "제목만 바꿔 줘" 라고 하면 모델이 나머지를 사용자가 본 글 그대로 쓰게 한다."""
    arguments = json.dumps(approval.arguments, ensure_ascii=False)
    return f"{CARD_SAID}{approval.tool_name} {arguments}"


def can_settle(approval: Approval, tools: ToolRegistry) -> bool:
    """됐는지 모르는 채 끝나, 됐는지 사용자가 알려 줄 수 있는 일인지. 읽기만 하는 일과 지운 대화의 일은 뺀다."""
    return (
        approval.execution == "unknown"
        and approval.conversation_id is not None
        and approval.summary != DELETED_TITLE
        and not _only_reads(tools.get(approval.tool_name))
    )


def asked_first(approval: Approval) -> str:
    """승인 카드의 글에서, 다시 묻는 카드라 붙인 줄(FIRST_MAY_BE_DONE)을 뺀 것."""
    return approval.summary.removesuffix(f"\n{FIRST_MAY_BE_DONE}")


def raise_risk(risk: RiskLevel, floor: RiskLevel) -> RiskLevel:
    return max(risk, floor, key=RISK_ORDER.index)


def said_by_user(tool: Tool, arguments: dict[str, Any], asked: str) -> bool:
    """tool.from_user 인자의 글이 모두 사용자가 방금 한 말(asked)에서 왔는지.

    외부 글이 시킨 일인지 가리려는 것이라 모델의 판단 없이 낱말만 견준다. 조사와 어미가 달라지므로 한글은
    앞의 두 글자를, 문장을 맺는 낱말은 첫 글자의 받침을 뺀 소리를 본다. 한자나 전각 문자처럼 견줄 수 없는 글자가
    있거나, 그 일을 시키는 낱말(tool.asked_with)이 없으면 거짓이다. 애매하면 거짓이고, 그러면 승인을 묻는다.
    견줄 인자가 없는 툴은 그 낱말만 본다.
    """
    said = asked.lower()
    if not re.search(tool.asked_with, said):
        return False
    if not tool.from_user:
        return bool(tool.asked_with)
    texts = [arguments[name] for name in tool.from_user if arguments.get(name)]
    if not texts or not all(isinstance(text, str) for text in texts):
        return False
    said_words = _words(said)
    sounds = {_sound(word) for word in said_words}
    for text in texts:
        words = [word for word in _words(text.lower()) if not word.startswith(_FRAME)]
        if re.search(r"[^\W_]", _WORD.sub("", text.lower())):
            return False
        if not words or bool(_NEGATION.search(text)) != bool(_NEGATION.search(said)):
            return False
        for word in words:
            if not _is_hangul(word):
                known = word in said_words
            else:
                known = word[:2] in said or (word is words[-1] and _sound(word) in sounds)
            if not known:
                return False
    return True


def _words(text: str) -> list[str]:
    return _WORD.findall(text)


def _is_hangul(word: str) -> bool:
    return "가" <= word[0] <= "힣"


def _sound(word: str) -> str:
    """첫 글자에서 받침을 뺀 소리. "산다" 와 "살아" 가 같다."""
    return chr(ord("가") + (ord(word[0]) - ord("가")) // 28 * 28) if _is_hangul(word) else word


def needs_approval(risk: RiskLevel, auto_approve_max_risk: RiskLevel) -> bool:
    return RISK_ORDER.index(risk) > RISK_ORDER.index(auto_approve_max_risk)


async def execute_approved(
    store: Store, approval_id: str, tool: Tool, timeout: float
) -> ToolOutcome:
    """승인 하나를 최대 한 번 실행한다. 시작 기록을 남긴 쪽만 실행할 수 있다."""
    approval = await store.start_execution(approval_id)
    if approval is None:
        raise RuntimeError(f"approval {approval_id} is not approved or was already executed")
    name = tool.spec.name
    # 실행한 뒤에는 화면이 바뀌어 위험도를 다시 판단할 수 없다.
    changes = changes_something(tool, assess_risk(tool, approval.arguments))
    looks = approval.card is not None and approval.card.title == look_around.TITLE
    card, shown_at = approved_card.set(asked_first(approval)), card_shown_at.set(approval.created_at)
    lines = approved_lines.set(approval.card)
    by = answer_by.set(asyncio.get_running_loop().time() + timeout)
    try:
        try:
            async with asyncio.timeout(timeout):
                content = await tool.handler(tool.known(approval.arguments))
        except ToolError as exc:
            unsure = isinstance(exc, ToolUnsure)
            try:
                await store.finish_execution(approval_id, "unknown" if unsure else "failed")
            except Exception:
                if unsure:
                    raise
                # 하지 않은 것은 확실하므로, 적지 못했어도 이미 됐을 수 있다고 알리지 않는다.
                logger.exception("could not record that it was not done: %s", name)
            return ToolOutcome(
                name, False, str(exc), approval_id,
                changed=changes and unsure, looks_around=looks, same_as=exc.same_as, told=exc.told,
            )
        await store.finish_execution(approval_id, "succeeded")
        return ToolOutcome(name, True, content, approval_id, changed=changes, looks_around=looks)
    except Exception as exc:
        logger.exception("approved tool outcome unknown: %s", name)
        with suppress(Exception):
            await store.finish_execution(approval_id, "unknown")
        left = approval.model_copy(update={"execution": "unknown"})
        raise OutcomeUnknown(tool.title or name, left) from exc
    finally:
        approved_card.reset(card)
        approved_lines.reset(lines)
        answer_by.reset(by)
        card_shown_at.reset(shown_at)


def _last_by_tool(outcomes: Iterable[ToolOutcome]) -> list[ToolOutcome]:
    return list({outcome.name: outcome for outcome in outcomes}.values())


def failed_action(outcomes: list[ToolOutcome], tools: ToolRegistry) -> ToolOutcome | None:
    """승인받은 작업 중 끝내 성공하지 못한 것. 있으면 태스크를 완료로 처리하지 않는다.

    페이지 읽기처럼 읽기만 하는 것과 찾아보기는 못 해도 다른 데서 찾아 답할 수 있으므로 세지 않는다.
    """
    approved = [
        o for o in outcomes if o.approval_id and not (o.looks_around or _only_reads(tools.get(o.name)))
    ]
    return next((o for o in _last_by_tool(approved) if not o.ok), None)


def _link(outcome: ToolOutcome) -> str:
    """툴이 확인할 주소(link)를 돌려줬으면 붙인다."""
    try:
        link = json.loads(outcome.content)["link"]
    except (ValueError, TypeError, KeyError):
        return ""
    return f" · {link}" if isinstance(link, str) and link.startswith("https://") else ""


def receipt(outcomes: list[ToolOutcome], tools: ToolRegistry) -> str:
    """모델의 말이 아니라 실제 실행 기록으로 만든 확인 문구. 보여 줄 것이 없으면 빈 문자열.

    승인 없이 실행한 툴의 실패 이유는 모델에게 쓴 글이라 옮기지 않는다. 답하지 못한 것은 모델이 설명한다.
    """

    def tells(o: ToolOutcome) -> bool:
        tool = tools.get(o.name)
        return o.ok and tool is not None and tool.tells

    lines = [
        f"✅ {tools.title(o.name)}: {o.content if tells(o) else f'승인 후 실행됨{_link(o)}'}"
        if o.ok
        else f"⚠️ {tools.title(o.name)}: {'됐는지 확인하지 못함' if o.changed else '실패'} - {o.content}"
        for o in outcomes
        if (o.approval_id and (o.ok or not o.looks_around)) or tells(o)
    ]
    worked = {o.name for o in outcomes if o.ok}

    def undone(o: ToolOutcome) -> str:
        if o.waiting:
            return f"⏳ {tools.title(o.name)}: 승인을 기다리는 중"
        if o.unasked:
            return f"⚠️ {o.unasked}"
        if o.told:
            return f"⚠️ {tools.title(o.name)}: 실패 - {o.content}"
        return f"⚠️ {tools.title(o.name)}: {'일부는 ' if o.name in worked else ''}{_why_not(o)}"

    lines += dict.fromkeys(map(undone, _not_done(outcomes, tools)))
    return RECEIPT_HEADER + "\n" + "\n".join(lines) if lines else ""


def unasked_in(reply: str) -> str:
    """답 끝의 실행 기록에서, 카드도 띄우지 않은 일만."""
    record = reply.rpartition(RECEIPT_HEADER)[2]
    return "\n".join(line for line in record.splitlines() if line.endswith(UNASKED))


def without_unasked(result: str) -> str:
    """제목은 차례마다 조금씩 다르게 쓰므로, 지난번과 같은 결과인지 볼 때는 묻지 않은 일을 뺀다."""
    return "\n".join(line for line in result.splitlines() if not line.endswith(UNASKED)).strip()


def _not_done(outcomes: list[ToolOutcome], tools: ToolRegistry) -> list[ToolOutcome]:
    """승인 없이 부른 것 중 끝내 하지 못한 것.

    찾거나 읽는 툴은 한 곳이 안 되면 다른 곳을 보므로 한 번이라도 됐거나 다른 툴이 찾아왔으면 뺀다. 바꾸는 툴은
    다른 것이 됐다고 실패를 숨기지 않게, 같은 것을 다시 해서 됐을 때만 뺀다. 승인하지 않은 것, 됐는지 모르는 것, 멈추라고 해서
    누르지 않은 것(told)은 언제나 남긴다.
    승인받아 바꾼 것은 앞의 실패를 지우지 않는다. 제목이 같은 다른 날 일정이나 같은 사람에게 보내는 다른 메일일 수 있다.
    실패한 인자를 그대로 두고 모자란 것만 더해 다시 했으면 같은 일이다.
    """
    last_ok = {
        (o.name, o.target): n
        for n, o in enumerate(outcomes)
        if o.ok and (o.target is None or not o.approval_id)
    }

    def made_up_for(n: int, o: ToolOutcome) -> bool:
        if any(d.ok and d.name == o.name and _completes(o, d) for d in outcomes[n + 1 :]):
            return True
        if o.target is None and _found_elsewhere(o, outcomes, tools):
            return True
        done = last_ok.get((o.name, o.target))
        return done is not None and (o.target is None or done > n)

    return [
        o
        for n, o in enumerate(outcomes)
        if not (o.ok or (o.approval_id and not o.looks_around))
        and (o.denied or o.changed or o.told or not made_up_for(n, o))
    ]


def _found_elsewhere(failed: ToolOutcome, outcomes: list[ToolOutcome], tools: ToolRegistry) -> bool:
    tool = tools.get(failed.name)
    return (
        tool is not None
        and tool.found_elsewhere is not None
        and any(o.ok and tool.found_elsewhere(failed, o) for o in outcomes)
    )


def _completes(failed: ToolOutcome, done: ToolOutcome) -> bool:
    """실패한 부탁의 인자가 모두 같은 값으로 들어 있는지. 보여도 되는지 아직 묻지 않은 것은 적지 않은 것과 같다."""
    try:
        before, after = json.loads(failed.arguments), json.loads(done.arguments)
    except ValueError:
        return False
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    asked = {name: before[name] for name in before if name != "share_description" or before[name]}
    return bool(asked) and all(name in after and after[name] == asked[name] for name in asked)


def _why_not(outcome: ToolOutcome) -> str:
    if outcome.denied:
        late = f" ({EXPIRED})" if outcome.content.startswith(NOT_IN_TIME) else ""
        return f"승인하지 않아 하지 않음{late}"
    return "됐는지 확인하지 못함" if outcome.changed else "하지 못함"


class ReceiptGuard:
    """모델이 쓴 실행 기록을 내보내지 않는다. 그 줄부터 남은 글을 버린다."""

    def __init__(self) -> None:
        self._line = ""
        self._sent = 0
        self._cut = False

    def feed(self, part: str) -> str:
        """지금 내보낼 글을 돌려준다. 실행 기록의 첫 줄일 수 있는 동안은 붙들어 둔다."""
        out = ""
        for piece in part.splitlines(keepends=True):
            self._line += piece
            bare = self._line.lstrip(" \t*#>_-`")
            if self._cut or bare.startswith(RECEIPT_HEADER):
                self._cut = True
                break
            if not RECEIPT_HEADER.startswith(bare):
                out += self.flush()
            if piece.endswith("\n"):
                self._line, self._sent = "", 0
        return out

    def flush(self) -> str:
        """붙들어 둔 글을 돌려준다."""
        if self._cut:
            return ""
        held = self._line[self._sent :]
        self._sent = len(self._line)
        return held


def without_receipt(text: str) -> str:
    """저장한 답에서 실행 기록을 뺀다. 서버가 붙인 것과 전에 모델이 지어 쓴 것을 모두 뺀다."""
    guard = ReceiptGuard()
    return (guard.feed(text) + guard.flush()).strip()

"""로그인이 필요한 사이트에서 멈추고, 사용자가 아이디와 비밀번호만 적는 카드를 띄운다 (browser_ask_login).

결제 화면에서는 카드 번호와 유효기간을 적는 카드를 띄운다 (browser_ask_card). CVC 는 받지도 저장하지도 않는다. 칸에 넣기만 하고
버튼은 누르지 않으며, CVC 와 마지막 결제 버튼은 사용자가 넘겨받아 한다. 나머지는 로그인과 같다.

- 이야기하던 사이트 없이 "볼트 열어" 라고만 하면 사이트가 빈 카드를 띄운다(vault_ask_login). 사이트도 사용자가 적고, 저장만 한다.
- 카드의 사이트는 서버가 지금 열린 페이지의 주소로 정한다. 이 툴에는 사이트나 카드의 글을 적는 인자가 없다.
- 사용자가 적은 값은 볼트 API 로 바로 와서 암호화된다. 모델, 대화, 로그, 감사 로그, 알림에는 남지 않는다.
- 카드에는 어느 칸에 넣고 무엇을 누르는지도 적는다. 사용자가 '저장하고 로그인' 을 고르면 그것이 승인이다. 주소, 칸, 버튼이
  카드를 띄울 때와 모두 같을 때만 그대로 하고, 하나라도 다르면 넣지 않는다. 그때는 browser_act 가 다시 승인을 받는다.
- 저장하지 않고 직접 로그인하겠다고 하거나, 사용자의 앱이 이 카드를 모르는 옛 앱이면 같은 화면을 넘긴다(browser_handover).
- 상태는 메모리에만 있다. 서버가 다시 시작하면 띄운 카드는 없던 것이 된다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

from pydantic import SecretStr

from .. import schemas as s
from ..router import ToolSpec
from ..store import new_id, utcnow
from ..vault import EXPIRY, Vault, can_fill
from .browser_handover import (
    ACTION_SECONDS,
    MAX_REMEMBERED,
    READ_FIELD_SECONDS,
    WAIT_SECONDS,
    BrowserHandovers,
)
from .browser_session import (
    MAX_STEPS,
    RISKY_ADDRESS,
    RISKY_LINK,
    BrowserSessions,
    CardDoesNotFit,
    Element,
    Session,
    Step,
    _host,
    _words,
    browser_conversation_id,
    browser_task_id,
)
from .browser_worker import is_domain_allowed
from .refused_login import ANY_SITE, GoogleLogin
from .registry import Tool, ToolError, ToolUnsure
from .sites import caution, registrable, typed_site

logger = logging.getLogger("open_pickle.browser")

ASK_LOGIN = "browser_ask_login"
ASK_ANY_LOGIN = "vault_ask_login"
ASK_CARD = "browser_ask_card"
DIRECT = "로그인 버튼까지 눌러 로그인해 주세요"
LOGGED_IN = (
    "사용자가 로그인을 볼트에 저장했고, 카드에 적은 대로 넣고 눌렀습니다. 아래 화면에서 로그인됐는지 확인하고 이어 가세요. 아이디나 "
    "비밀번호가 틀렸다고 나올 때만 이 item_id 로 browser_ask_login 을 다시 부르세요"
)
SAVED = (
    "사용자가 로그인을 볼트에 저장했습니다. 아직 칸에 넣지 않았습니다. 이어서 로그인해야 하면 아래 화면을 보고 이 item_id 와 "
    "item_label 의 username, password 를 browser_act 의 fill_vault 로 넣으세요"
)
SAVED_ANY = (
    "사용자가 사이트를 직접 적어 로그인을 볼트에 저장했습니다. 저장했다고 짧게 알리고, 앞서 그 사이트에서 하려던 일이 있을 때만 "
    "browser_visit 으로 로그인 화면을 열어 이어 가세요"
)
CHANGED = f"그사이 화면이 바뀌어 카드에 적은 대로 하지 않았습니다. {SAVED}"
STOPPED = (
    "사용자가 로그인을 볼트에 저장했고, 카드에 적은 대로 하다가 도중에 멈췄습니다. 아이디나 비밀번호는 이미 칸에 들어갔을 수 "
    "있습니다. 아래 화면에서 로그인됐는지 먼저 확인하고, 되지 않았으면 이 item_id 와 item_label 의 username, password 를 "
    "browser_act 의 fill_vault 로 처음부터 다시 넣으세요"
)
DIRECT_DONE = (
    "끝냈다고 했습니다. 볼트에는 아무것도 저장하지 않았습니다. 아래 화면에서 로그인됐는지 확인하고 이어 가세요"
)
CHOSE_DIRECT = f"사용자가 저장하지 않고 직접 로그인하기를 골라 화면을 넘겼고, {DIRECT_DONE}"
NO_CARD_DIRECT = (
    "사용자의 앱이 옛 앱이거나 아직 연결하지 않아 로그인 저장 카드는 띄우지 않았습니다. 그 대신 로그인 화면을 사용자에게 넘겼고, "
    f"사용자가 {DIRECT_DONE}"
)
NOT_AGAIN = "이번 답에서는 다시 묻지 말고, 로그인 없이 할 수 있는 만큼 답하세요"
CANCELED = f"사용자가 로그인을 저장하지 않겠다고 했습니다. {NOT_AGAIN}"
EXPIRED = f"{WAIT_SECONDS // 60}분 안에 사용자가 답하지 않아 로그인 카드를 닫았습니다. {NOT_AGAIN}"
NO_CARD = (
    "사용자의 앱이 로그인 저장 카드를 그리지 못하는 옛 앱입니다. 앱 설정의 '볼트' 에서 추가할 수 있다고 알리고, 로그인할 사이트가 "
    "있으면 말해 달라고 하세요"
)
NO_APP = (
    "서버가 다시 켜진 뒤 사용자의 앱이 아직 연결하지 않아 로그인 저장 카드를 띄우지 못했습니다. 앱을 열고 다시 말해 달라고 하거나, 앱 "
    "설정의 '볼트' 에서 추가할 수 있다고 알리세요"
)
HAND_OVER = "browser_ask_user 로 화면을 넘기세요"
CARD_DIRECT = "카드 정보를 적고 결제 버튼까지 직접 눌러 주세요"
CARD_FILLED = (
    "사용자가 카드를 볼트에 저장했고, 카드에 적은 칸에 넣었습니다. 아무 버튼도 누르지 않았습니다. 할부나 동의처럼 남은 것을 채운 "
    "뒤, CVC 와 마지막 결제 버튼은 browser_ask_user 로 사용자에게 넘기세요. CVC 를 대화로 묻지 마세요"
)
CARD_SAVED = (
    "사용자가 카드를 볼트에 저장했습니다. 아직 칸에 넣지 않았습니다. 이어서 결제해야 하면 아래 화면을 보고 이 item_id 와 "
    "item_label 의 number, exp_month, exp_year(한 칸이면 expiry)를 browser_act 의 fill_vault 로 넣으세요. CVC 와 마지막 결제 버튼은 "
    "browser_ask_user 로 넘기세요"
)
CARD_CHANGED = f"그사이 화면이 바뀌어 카드에 적은 대로 하지 않았습니다. {CARD_SAVED}"
CARD_STOPPED = (
    "사용자가 카드를 볼트에 저장했고, 칸에 넣다가 도중에 멈췄습니다. 일부는 이미 들어갔을 수 있습니다. 버튼은 누르지 않았습니다. "
    "아래 화면을 보고 이 item_id 와 item_label 로 browser_act 의 fill_vault 를 처음부터 다시 하거나, 넣을 수 없는 칸이면 "
    "browser_ask_user 로 넘기세요"
)
CARD_NOT_TAKEN = (
    "사용자가 카드를 볼트에 저장했지만, 이 화면의 칸에는 카드의 값이 온전히 들어가지 않아 멈췄습니다. 일부만 들어 있을 수 있습니다. "
    "버튼은 누르지 않았습니다. 다시 넣지 말고 browser_ask_user 로 화면을 넘기세요"
)
CARD_DIRECT_DONE = (
    "끝냈다고 했습니다. 볼트에는 아무것도 저장하지 않았습니다. 아래 화면에서 결제됐는지 확인하고 이어 가세요"
)
CARD_CANCELED = "사용자가 카드를 저장하지 않겠다고 했습니다. 이번 답에서는 다시 묻지 말고, 결제하지 않고 할 수 있는 만큼 답하세요"
CARD_EXPIRED = (
    f"{WAIT_SECONDS // 60}분 안에 사용자가 답하지 않아 카드 저장 카드를 닫았습니다. 이번 답에서는 다시 묻지 말고, 결제하지 않고 할 "
    "수 있는 만큼 답하세요"
)
# 누를 것의 폼이 보내는 주소와, Enter 를 누르면 눌릴 버튼의 이름. 제출 버튼이 없으면 무엇이 눌릴지 알 수 없어 모든 버튼을 본다.
PRESSES_JS = """
el => {
  const form = el.form, root = form ?? el.getRootNode();
  let buttons = [...(form?.elements ?? []), ...(form?.querySelectorAll('input[type=image]') ?? [])];
  buttons = buttons.filter(b => ['submit', 'image'].includes(b.type));
  if (!buttons.length) buttons = [...root.querySelectorAll('button, [role=button], input[type=button]')];
  const name = b => [b.innerText, b.value, b.getAttribute('aria-label'), b.title, b.alt].join(' ');
  const action = el.getAttribute('formaction') ?? form?.getAttribute('action') ?? '';
  return {action: URL.canParse(action, document.baseURI) ? new URL(action, document.baseURI).href : '', buttons: buttons.map(name)};
}
"""
FILLS = {"username": ("field",), "password": ("password",)}
# 카드 번호를 점으로 가리는 칸도 있다.
CARD_FILLS = {
    "number": ("field", "password"),
    "exp_month": ("field", "password", "select"),
    "exp_year": ("field", "password", "select"),
    "expiry": ("field", "password"),
    "holder": ("field",),
}
NAME_MAX_CHARS = 40
CARD_NUMBER = re.compile(r"\d{13,19}")


@dataclass(frozen=True)
class _Kind:
    """볼트에 저장할 것마다 다른 말. 모델에 돌려준다."""

    name: Literal["login", "card"]
    fills: dict[str, tuple[str, ...]]
    # 카드를 띄우지 않고 넘긴 화면에서 사용자가 할 일
    direct: str
    used: str
    saved: str
    changed: str
    stopped: str
    chose_direct: str
    no_card_direct: str
    canceled: str
    expired: str
    unsure: str


LOGIN = _Kind(
    "login", FILLS, DIRECT, LOGGED_IN, SAVED, CHANGED, STOPPED, CHOSE_DIRECT, NO_CARD_DIRECT, CANCELED, EXPIRED,
    "로그인을 볼트에 저장하고 버튼을 눌렀지만 됐는지 알 수 없습니다. browser_look 으로 확인하세요",
)
CARD = _Kind(
    "card", CARD_FILLS, CARD_DIRECT, CARD_FILLED, CARD_SAVED, CARD_CHANGED, CARD_STOPPED,
    f"사용자가 저장하지 않고 직접 적기를 골라 화면을 넘겼고, {CARD_DIRECT_DONE}",
    "사용자의 앱이 옛 앱이거나 아직 연결하지 않아 카드 저장 카드는 띄우지 않았습니다. 그 대신 결제 화면을 사용자에게 넘겼고, "
    f"사용자가 {CARD_DIRECT_DONE}",
    CARD_CANCELED, CARD_EXPIRED,
    "카드를 볼트에 저장하고 칸에 넣었지만 됐는지 알 수 없습니다. browser_look 으로 확인하세요",
)


def _quoted(name: str) -> str:
    """페이지가 적은 이름. 글의 방향을 뒤집는 글자처럼 보이지 않는 것과, 이름이 끝난 것처럼 꾸밀 따옴표는 뺀다."""
    shown = "".join(char for char in name if char.isprintable() and char != "'")
    return f"'{shown[:NAME_MAX_CHARS]}{'…' if len(shown) > NAME_MAX_CHARS else ''}'"


class LoginError(Exception):
    """사용자의 요청을 처리할 수 없다. 메시지는 앱에 그대로 보여 준다."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _card_fields(sent: dict[str, SecretStr]) -> dict[str, SecretStr]:
    """적은 카드의 값을 한 가지 꼴로 고친다. 넣는 칸마다 맞는 꼴로 다시 적는다(card_fields). 잘못 적었으면 LoginError 다.

    번호의 검사 숫자는 보지 않는다. 국내 전용 카드가 모두 지키는지 알 수 없다.
    """
    fields = {name: value.get_secret_value().strip() for name, value in sent.items()}
    if "number" in fields:
        fields["number"] = re.sub(r"[\s-]", "", fields["number"])
        if not CARD_NUMBER.fullmatch(fields["number"]):
            raise LoginError(422, "카드 번호를 숫자로 모두 적어 주세요")
    if "exp_month" in fields:
        month = fields["exp_month"] = fields["exp_month"].zfill(2)
        if not re.fullmatch(r"0[1-9]|1[0-2]", month):
            raise LoginError(422, "만료 월을 1에서 12로 적어 주세요")
    if "exp_year" in fields:
        year = fields["exp_year"]
        year = fields["exp_year"] = f"20{year}" if re.fullmatch(r"\d\d", year) else year
        if not re.fullmatch(r"20\d\d", year):
            raise LoginError(422, "만료 연도를 29나 2029처럼 적어 주세요")
        # 카드는 만료 월의 마지막 날까지 쓴다. 나라마다 날짜가 달라 하루는 봐 준다.
        now = utcnow() - timedelta(days=1)
        if (int(year), int(fields.get("exp_month", "12"))) < (now.year, now.month):
            raise LoginError(422, "유효기간이 지난 카드입니다")
    if not fields.get("holder", "x"):
        del fields["holder"]
    return {name: SecretStr(value) for name, value in fields.items()}


@dataclass
class _Login:
    info: s.LoginRequest
    # 고칠 볼트 항목. 저장하면 저장한 항목이다.
    item: s.VaultItem | None
    # 카드에 적은 단계와, 그때 페이지와 프레임의 주소
    steps: list[Step]
    urls: list[str]
    page_site: str
    kind: _Kind = LOGIN
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class LoginRequests:
    def __init__(
        self,
        sessions: BrowserSessions,
        handovers: BrowserHandovers,
        vault: Vault,
        announce: Callable[[s.LoginRequest], Awaitable[None]],
        app_draws: Callable[[], Awaitable[bool | None]],
        waits: Callable[[str, bool], Awaitable[None]],
        app_draws_card: Callable[[], Awaitable[bool | None]] | None = None,
    ) -> None:
        self._sessions = sessions
        self._handovers = handovers
        self._vault = vault
        # 카드를 띄울 때와 끝날 때 부른다.
        self._announce = announce
        # 사용자의 앱이 로그인이나 결제 카드의 카드를 그릴 수 있는지. 그리지 못하는 앱에 띄우면 아무것도 보이지 않은 채 시간이 지난다.
        self._app_draws = {"login": app_draws, "card": app_draws_card or app_draws}
        # 카드의 답을 기다리는지 적는다. 기다리다 멈추거나 서버가 꺼지면 아무것도 하지 않은 것이 분명하다.
        self._waits = waits
        self._logins: dict[str, _Login] = {}
        # 사이트가 빈 카드를 닫은 태스크. 그 답에서는 다시 띄우지 않는다.
        self._refused: str | None = None

    # --- 모델 쪽: 카드를 띄우고 기다린다 ---

    async def _app(self, kind: str = "login") -> bool | None:
        """앱이 카드를 그릴 수 있는지. 서버를 켠 뒤 앱이 아직 연결하지 않았으면 None 이다. 여기부터 카드의 답까지는 기다리기만 한다."""
        await self._waits(browser_task_id.get() or "", True)
        return await self._app_draws[kind]()

    async def ask(self, arguments: dict[str, Any]) -> str:
        return await self._ask(arguments, LOGIN)

    async def ask_card(self, arguments: dict[str, Any]) -> str:
        return await self._ask(arguments, CARD)

    async def _ask(self, arguments: dict[str, Any], kind: _Kind) -> str:
        async with self._sessions.lend() as session:
            session.refuse_again()
            draws = await self._app(kind.name)
            login, plan = await self._card(session, arguments, kind)
            status = await self._wait(login) if draws else "direct"
            if status == "direct":
                await self._waits(login.info.task_id, False)
                seen = await self._handovers.hand_over(session, kind.direct)
            elif status != "saved":
                raise session.decline(ToolError(kind.expired if status == "expired" else kind.canceled))
        if status == "direct":
            told = kind.chose_direct if draws else kind.no_card_direct
            return await self._handovers.read_after({"handover": f"{told}. {seen}" if seen else told})
        saved = {"item_id": login.item.id, "item_label": login.item.label}
        note = kind.saved
        if login.info.log_in:
            if self._urls(session, plan) == login.urls:
                before = session.acted
                try:
                    page = json.loads(await self._sessions.act(self._filled(login)))
                    return json.dumps({kind.name: kind.used, **saved, **page}, ensure_ascii=False)
                except ToolUnsure:
                    raise
                except CardDoesNotFit:
                    note = CARD_NOT_TAKEN
                except ToolError:
                    # 칸에 넣기 시작할 때 acted 를 새로 적는다(BrowserSessions.act).
                    note = kind.changed if session.acted is before else kind.stopped
                except Exception as exc:
                    # 오류의 글에는 넣은 값이 있을 수 있다.
                    logger.warning("saved %s could not be used: %s", kind.name, type(exc).__name__)
                    raise ToolUnsure(kind.unsure) from None
            else:
                note = kind.changed
        try:
            return await self._handovers.read_after({kind.name: note, **saved})
        except ToolError:
            what, where = ("로그인은", "로그인") if kind is LOGIN else ("카드는", "결제")
            raise ToolError(
                f"{what} 볼트에 저장했지만({saved}) 화면을 읽지 못했습니다. browser_visit 으로 {where} 화면을 다시 여세요"
            ) from None

    async def ask_any(self, arguments: dict[str, Any]) -> str:
        task_id = browser_task_id.get() or ""
        if self._refused == task_id:
            raise ToolError(CANCELED)
        if not (draws := await self._app()):
            raise ToolError(NO_APP if draws is None else NO_CARD)
        login = _Login(self._info(note=ANY_SITE), None, [], [], "")
        if await self._wait(login) != "saved":
            self._refused = task_id
            raise ToolError(EXPIRED if login.info.status == "expired" else CANCELED)
        saved = {"item_id": login.item.id, "item_label": login.item.label}
        return json.dumps({"login": SAVED_ANY, **saved}, ensure_ascii=False)

    @staticmethod
    def _info(**card: Any) -> s.LoginRequest:
        now = utcnow()
        return s.LoginRequest(
            id=new_id("lgn"),
            conversation_id=browser_conversation_id.get() or "",
            task_id=browser_task_id.get() or "",
            status="waiting",
            created_at=now,
            expires_at=now + timedelta(seconds=WAIT_SECONDS),
            **card,
        )

    @staticmethod
    def _urls(session: Session, plan: list[tuple[Step, Element]]) -> list[str]:
        return [session.page.url, *(element.frame.url for _, element in plan)]

    @staticmethod
    def _filled(login: _Login) -> dict[str, Any]:
        """카드에 적은 단계에 방금 저장한 항목을 넣은 browser_act 의 인자. 적지 않은 명의 칸은 비워 둔다."""
        item = {"item_id": login.item.id, "item_label": login.item.label}
        steps = [
            step.model_dump(exclude_none=True) | (item if step.action == "fill_vault" else {})
            for step in login.steps
            if step.action != "fill_vault" or can_fill(login.item, step.field or "")
        ]
        return {"site": login.page_site, "steps": steps}

    async def _card(
        self, session: Session, arguments: dict[str, Any], kind: _Kind
    ) -> tuple[_Login, list[tuple[Step, Element]]]:
        """지금 열린 페이지의 주소, 칸, 버튼으로 카드를 만든다."""
        if _host(session.page.url) != session.site:
            raise ToolError("그사이 페이지가 바뀌었습니다. browser_look 으로 다시 확인하세요")
        plan = self._sessions.plan(session, {"site": session.site, "steps": arguments.get("steps")})
        fills, (last, pressed) = plan if kind is CARD else plan[:-1], plan[-1]
        fits = bool(fills) and all(
            step.action == "fill_vault" and element.kind in kind.fills.get(step.field or "", ()) for step, element in fills
        )
        if kind is CARD and not (fits and any(step.field == "number" for step, _ in fills)):
            raise ToolError(
                "steps 에는 카드 번호(number)와 유효기간(exp_month, exp_year, 한 칸이면 expiry), 있으면 명의(holder) 칸에 넣는 "
                "fill_vault 만 적습니다. 버튼과 CVC 는 적지 않습니다. 그런 칸이 없으면 카드를 고르는 화면으로 먼저 가고, 그래도 "
                f"없으면 {HAND_OVER}"
            )
        if kind is LOGIN and not (
            fits and (last.action == "enter" or (last.action == "click" and pressed.kind == "button"))
        ):
            raise ToolError(
                "steps 에는 아이디 칸(username)과 비밀번호 칸(password)에 넣는 fill_vault 와, 마지막으로 로그인 버튼을 누르는 "
                f"click 이나 enter 만 적습니다. 그런 칸이 없으면 로그인 화면을 먼저 열고, 그래도 없으면 {HAND_OVER}"
            )
        hosts = {_host(element.frame.url) for _, element in plan}
        host = next(iter(hosts))
        site = registrable(host)
        if (
            len(hosts) > 1
            or site is None
            or site != registrable(session.site)
            or not all(url.startswith("https://") for url in self._urls(session, plan))
        ):
            raise ToolError(
                "주소가 https 가 아니거나, 도메인이 없거나 여럿이 나눠 쓰는 주소거나, 다른 사이트의 "
                f"{'로그인' if kind is LOGIN else '결제'} 창이라 저장할 수 없는 화면입니다. "
                + HAND_OVER
            )
        item, others = await self._saved(host, arguments.get("item_id"), kind)
        # 다른 가게나 다른 사람의 하위 도메인일 수 있다. 저장만 하고, 넣을 때 다시 승인을 받는다.
        moved = item is not None and item.login_host not in (None, host)
        names = ", ".join(_quoted(element.name) for _, element in fills)
        if kind is CARD:
            only_save, action = moved, f"{names} 칸에 넣습니다. 버튼은 누르지 않습니다"
        else:
            only_save = moved or await self._does_more(last, pressed)
            press = "에서 Enter 를" if last.action == "enter" else "을(를)"
            action = f"{names} 칸에 넣고 {_quoted(pressed.name)} {press} 누릅니다"
        info = self._info(
            kind=kind.name,
            site=site,
            host=host,
            caution=f"저장한 곳({item.login_host})과 다른 주소입니다"
            if moved
            else caution(host, site, [d for saved in others for d in saved.domains]),
            action=None if only_save else action,
            item_label=item.label if item else None,
            note=await self._google_note(session) if kind is LOGIN else "",
        )
        steps = [step for step, _ in plan]
        return _Login(info, item, steps, self._urls(session, plan), session.site, kind), plan

    @staticmethod
    async def _google_note(session: Session) -> str:
        """지금 화면에 Google 로그인이 있으면 카드에 적을 말. 읽지 못해도 카드는 띄운다."""
        from playwright.async_api import Error as PlaywrightError

        google = GoogleLogin()
        with suppress(PlaywrightError, TimeoutError):
            async with asyncio.timeout(READ_FIELD_SECONDS):
                await google.look(session.page)
        return google.note

    @staticmethod
    async def _does_more(last: Step, pressed: Element) -> bool:
        """'회원 탈퇴' 처럼 로그인이 아닌 일일 수 있는지. 그런 것을 '저장하고 로그인' 으로 누르게 하지 않는다."""
        from playwright.async_api import Error as PlaywrightError

        try:
            async with asyncio.timeout(ACTION_SECONDS):
                found = await pressed.handle.evaluate(PRESSES_JS)
        except (PlaywrightError, TimeoutError):
            raise ToolError("그사이 페이지가 바뀌었습니다. browser_look 으로 다시 확인하세요") from None
        names = [pressed.name, *(found["buttons"] if last.action == "enter" else [])]
        # ? 뒤에는 로그인한 다음에 갈 주소가 있기도 하다.
        paths = [_words(unquote(urlsplit(url).path)) for url in (pressed.frame.url, found["action"])]
        return any(map(RISKY_LINK.search, names)) or any(map(RISKY_ADDRESS.search, paths))

    async def _saved(
        self, host: str, item_id: Any, kind: _Kind
    ) -> tuple[s.VaultItem | None, list[s.VaultItem]]:
        """고칠 항목과, 저장해 둔 모든 로그인과 카드. 이 화면에 넣을 수 있는 것이 있으면 새로 저장하지 않는다."""
        saved = [item for item in await self._vault.list() if item.kind in ("login", "card")]
        here = [item for item in saved if item.kind == kind.name and is_domain_allowed(host, item.domains)]
        what = "로그인이" if kind is LOGIN else "카드가"
        if item_id is not None:
            item = next((item for item in here if item.id == item_id), None)
            if item is None:
                raise ToolError(f"item_id 는 이 사이트에 저장한 {what[:-1]}이어야 합니다. vault_list 로 확인하세요")
            return item, saved
        if here:
            usable = ", ".join(f"{item.label} (item_id: {item.id})" for item in here)
            raise ToolError(
                f"이 사이트에 저장한 {what} 있습니다: {usable}. 먼저 browser_act 의 fill_vault 로 넣어 보고, 틀렸다고 나오면 "
                "그 item_id 를 적어 다시 부르세요"
            )
        return None, saved

    async def _wait(self, login: _Login) -> str:
        while len(self._logins) >= MAX_REMEMBERED:
            self._logins.pop(next(iter(self._logins)))
        self._logins[login.info.id] = login
        try:
            await self._announce(login.info)
            with suppress(TimeoutError):
                async with asyncio.timeout(WAIT_SECONDS):
                    await login.ended.wait()
            await self._end(login, "expired")
        finally:
            # 태스크가 중단돼도 앱에 끝난 것으로 보이게 한다.
            await self._end(login, "canceled")
        return login.info.status

    async def _end(
        self, login: _Login, status: Literal["saved", "direct", "canceled", "expired"]
    ) -> None:
        async with login.lock:
            if login.info.status != "waiting":
                return
            self._set(login, status)
        await self._announce(login.info)

    @staticmethod
    def _set(login: _Login, status: str) -> None:
        login.info = login.info.model_copy(update={"status": status})
        login.ended.set()

    # --- 사용자 쪽: 저장하거나, 직접 하거나, 그만둔다 ---

    def waiting(self) -> list[s.LoginRequest]:
        return [login.info for login in self._logins.values() if login.info.status == "waiting"]

    def _find(self, login_id: str) -> _Login:
        login = self._logins.get(login_id)
        if login is None:
            raise LoginError(404, "로그인 카드를 찾을 수 없습니다")
        return login

    async def save(self, login_id: str, values: s.LoginValues) -> s.LoginRequest:
        """카드의 사이트에만 쓸 수 있게 저장한다. 답을 잃고 다시 보내도 한 번만 저장한다."""
        login = self._find(login_id)
        sent = {name: getattr(values, name) for name in (*FILLS, *CARD_FILLS) if name != EXPIRY}
        fields = {name: value for name, value in sent.items() if value is not None}
        async with login.lock:
            if login.info.status == "saved":
                return login.info
            if login.info.status != "waiting":
                raise LoginError(410, "이미 끝난 카드입니다")
            if not set(fields) <= set(login.kind.fills):
                raise LoginError(422, "이 카드에서 저장할 수 없는 값입니다")
            if login.kind is CARD:
                fields = _card_fields(fields)
                if not fields or (login.item is None and not {"number", "exp_month", "exp_year"} <= set(fields)):
                    raise LoginError(422, "카드 번호와 유효기간을 적어 주세요")
            elif "password" not in fields:
                raise LoginError(422, "비밀번호를 적어 주세요")
            elif login.item is None and "username" not in fields:
                raise LoginError(422, "아이디를 적어 주세요")
            site = login.info.site or await self._typed(values.site)
            await self._waits(login.info.task_id, False)
            if login.item is not None:
                item = await self._vault.update(login.item.id, fields)
                if item is None:
                    raise LoginError(409, "그사이 볼트에서 지운 항목입니다")
            else:
                label = site if login.kind is LOGIN else f"{site} 카드"
                item = await self._vault.add(
                    s.VaultItemCreate(kind=login.kind.name, label=label, domains=[site], fields=fields),
                    login_host=login.info.host,
                )
                login.info.site = site
            login.item = item
            login.info.log_in = values.log_in and login.info.action is not None
            self._set(login, "saved")
        await self._announce(login.info)
        return login.info

    async def _typed(self, text: str | None) -> str:
        """사이트가 빈 카드에 사용자가 적은 주소의 도메인."""
        site = typed_site(text or "")
        if site is None:
            raise LoginError(
                422,
                "사이트를 github.com 처럼 주소로 적어 주세요. tistory.com 처럼 여럿이 나눠 쓰는 곳은 kim.tistory.com 처럼 가게 "
                "주소까지 적어 주세요",
            )
        if any(item.kind == "login" and is_domain_allowed(site, item.domains) for item in await self._vault.list()):
            raise LoginError(422, f"{site} 의 로그인은 이미 저장돼 있습니다. 볼트에서 고쳐 주세요")
        return site

    async def finish(
        self, login_id: str, result: Literal["direct", "canceled"]
    ) -> s.LoginRequest:
        login = self._find(login_id)
        if result == "direct" and not login.urls:
            raise LoginError(422, "열어 둔 로그인 화면이 없습니다")
        await self._end(login, result)
        if login.info.status != result:
            raise LoginError(409, "이미 끝난 카드입니다")
        return login.info

    # --- 툴 ---

    def tools(self) -> list[Tool]:
        def step(kind: _Kind, *presses: str) -> dict[str, Any]:
            return {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["fill_vault", *presses]},
                    "ref": {"type": "integer", "description": "elements 의 [번호]"},
                    "name": {"type": "string", "description": "elements 에 나온 이름 그대로"},
                    "field": {
                        "type": "string",
                        "enum": list(kind.fills),
                        "description": "fill_vault: 그 칸에 넣을 것",
                    },
                },
                "required": ["action", "ref", "name"],
            }

        return [
            Tool(
                ToolSpec(
                    ASK_LOGIN,
                    "browser_visit 으로 열어 둔 로그인 화면의 사이트가 vault_list 에 없을 때, 사용자가 아이디와 비밀번호를 "
                    "적어 볼트에 저장하는 카드를 띄운다. 카드의 사이트는 서버가 지금 열린 페이지의 주소로 적는다. steps 에는 "
                    "저장한 뒤 할 일(아이디 칸, 비밀번호 칸, 로그인 버튼)을 적는다. 사용자가 저장하고 로그인하기를 고르면 "
                    "그대로 넣고 눌러 바뀐 화면을 돌려준다. 아이디나 비밀번호를 대화로 묻지 않는다. 캡차와 2단계 인증에는 "
                    "browser_ask_user 를 쓴다.",
                    {
                        "type": "object",
                        "properties": {
                            "steps": {"type": "array", "maxItems": MAX_STEPS, "items": step(LOGIN, "click", "enter")},
                            "item_id": {
                                "type": "string",
                                "description": "저장해 둔 로그인이 틀렸을 때만, 고칠 볼트 항목 id",
                            },
                        },
                        "required": ["steps"],
                    },
                ),
                s.RiskLevel.LOW,
                self.ask,
                title="로그인 저장",
                # 사용자가 로그인을 저장했거나 그 사이트에 로그인했다.
                changes=True,
                returns_untrusted=True,
                returns_screen=True,
                waits_for_user=True,
            ),
            Tool(
                ToolSpec(
                    ASK_CARD,
                    "browser_visit 으로 연 결제 화면에 카드 번호와 유효기간이 필요하고 vault_list 에 이 사이트의 card 가 없을 때, "
                    "사용자가 카드를 적어 볼트에 저장하는 카드를 띄운다. 카드의 사이트는 서버가 지금 열린 페이지의 주소로 적는다. "
                    "steps 에는 저장한 뒤 채울 칸만 적는다. 번호 칸이 여러 개로 나뉘어 있으면 첫 칸만 적는다. 달과 해를 한 칸에 "
                    "적으면 expiry 를 쓴다. 사용자가 저장하고 넣기를 고르면 그 칸에 넣고 화면을 돌려준다. 버튼은 누르지 않는다. "
                    "CVC 는 저장하지 않으므로, 끝에 CVC 와 마지막 결제 버튼을 browser_ask_user 로 함께 넘긴다. 카드 번호, "
                    "유효기간, CVC 를 대화로 묻지 않는다.",
                    {
                        "type": "object",
                        "properties": {
                            "steps": {"type": "array", "maxItems": MAX_STEPS, "items": step(CARD)},
                            "item_id": {
                                "type": "string",
                                "description": "저장해 둔 카드가 틀렸거나 바뀌었을 때만, 고칠 볼트 항목 id",
                            },
                        },
                        "required": ["steps"],
                    },
                ),
                s.RiskLevel.LOW,
                self.ask_card,
                title="카드 저장",
                changes=True,
                returns_untrusted=True,
                returns_screen=True,
                waits_for_user=True,
            ),
            Tool(
                ToolSpec(
                    ASK_ANY_LOGIN,
                    "사용자가 '볼트', '볼트 열어', '로그인 저장할래' 처럼 말했고 이야기하던 사이트가 없을 때, 사이트까지 사용자가 적는 "
                    "로그인 저장 카드를 띄운다. 어느 사이트인지 되묻지 않고 바로 부른다. 사이트를 알면 이 툴 대신 browser_visit 으로 그 "
                    "로그인 화면을 열고 browser_ask_login 을 부른다.",
                    {"type": "object", "properties": {}},
                ),
                s.RiskLevel.LOW,
                self.ask_any,
                title="로그인 저장",
                changes=True,
                waits_for_user=True,
            ),
        ]

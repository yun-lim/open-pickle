"""로그인이 필요한 사이트에서 멈추고, 사용자가 아이디와 비밀번호만 적는 카드를 띄운다 (browser_ask_login).

- 카드의 사이트는 서버가 지금 열린 페이지의 주소로 정한다. 이 툴에는 사이트나 카드의 글을 적는 인자가 없다.
- 사용자가 적은 값은 볼트 API 로 바로 와서 암호화된다. 모델, 대화, 로그, 감사 로그, 알림에는 남지 않는다.
- 저장하지 않고 직접 로그인하겠다고 하면 같은 화면을 넘긴다(browser_handover).
- 상태는 메모리에만 있다. 서버가 다시 시작하면 띄운 카드는 없던 것이 된다.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

from .. import schemas as s
from ..router import ToolSpec
from ..store import new_id, utcnow
from ..vault import Vault
from .browser_handover import MAX_REMEMBERED, WAIT_SECONDS, BrowserHandovers, not_done
from .browser_session import (
    ASK_USER,
    BrowserSessions,
    Session,
    _host,
    browser_conversation_id,
    browser_task_id,
)
from .registry import Tool, ToolError
from .sites import caution, registrable

ASK_LOGIN = "browser_ask_login"
DIRECT = "로그인 버튼까지 눌러 로그인해 주세요"
SAVED = (
    "사용자가 이 사이트의 로그인을 볼트에 저장했습니다. 아래 화면의 칸에 이 item_id 와 item_label 의 username, password 를 "
    "fill_vault 로 넣고 로그인 버튼을 누르세요. 값은 볼 수 없습니다"
)


class LoginError(Exception):
    """사용자의 요청을 처리할 수 없다. 메시지는 앱에 그대로 보여 준다."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class _Login:
    info: s.LoginRequest
    # 고치거나 새로 저장한 볼트 항목
    item_id: str | None
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class LoginRequests:
    def __init__(
        self,
        sessions: BrowserSessions,
        handovers: BrowserHandovers,
        vault: Vault,
        announce: Callable[[s.LoginRequest], Awaitable[None]],
    ) -> None:
        self._sessions = sessions
        self._handovers = handovers
        self._vault = vault
        # 카드를 띄울 때와 끝날 때 부른다.
        self._announce = announce
        self._logins: dict[str, _Login] = {}

    # --- 모델 쪽: 카드를 띄우고 기다린다 ---

    async def ask(self, arguments: dict[str, Any]) -> str:
        task_id = browser_task_id.get()
        async with self._sessions.lend() as session:
            if session.declined is not None and session.declined[0] == task_id:
                raise not_done(session.declined[1])
            login = await self._card(session, arguments.get("item_id"))
            status = await self._wait(login)
            if status == "direct":
                await self._handovers.hand_over(session, DIRECT)
            elif status != "saved":
                session.declined = (task_id, status)
                raise not_done(status)
        if status == "direct":
            return await self._handovers.read_after()
        item = next(i for i in await self._vault.list() if i.id == login.item_id)
        return await self._handovers.read_after(
            {"login": SAVED, "item_id": item.id, "item_label": item.label}
        )

    async def _card(self, session: Session, item_id: Any) -> _Login:
        """지금 열린 페이지의 주소로 카드를 만든다."""
        url = session.page.url
        host = _host(url)
        if session.stopped_by:
            raise ToolError(f"사람 확인이 먼저 필요합니다 ({session.stopped_by}). {ASK_USER}")
        if host != session.site:
            raise ToolError("그사이 페이지가 바뀌었습니다. browser_look 으로 다시 확인하세요")
        site = registrable(host) if url.startswith("https://") else None
        if site is None:
            raise ToolError(
                "주소가 https 가 아니거나 도메인이 없어 로그인을 저장할 수 없는 페이지입니다. browser_ask_user 로 화면을 넘기세요"
            )
        # 다른 사이트의 프레임에 있는 칸이면 카드의 사이트와 넣을 사이트가 달라진다.
        if not any(
            element.kind in ("field", "password")
            and element.frame.url.startswith("https://")
            and registrable(_host(element.frame.url)) == site
            for element in session.elements.values()
        ):
            raise ToolError(
                "이 화면에는 이 사이트의 아이디나 비밀번호를 쓸 칸이 없습니다. 로그인 화면을 먼저 열고, "
                "다른 사이트의 로그인 창이면 browser_ask_user 로 화면을 넘기세요"
            )
        logins = [item for item in await self._vault.list() if item.kind == "login"]
        here = {
            item.id: item for item in logins if any(registrable(d) == site for d in item.domains)
        }
        if item_id is not None and item_id not in here:
            raise ToolError("item_id 는 이 사이트에 저장한 로그인이어야 합니다. vault_list 로 확인하세요")
        if here and item_id is None:
            saved = ", ".join(f"{item.label} (item_id: {item.id})" for item in here.values())
            raise ToolError(
                f"이 사이트에 저장한 로그인이 있습니다: {saved}. 먼저 fill_vault 로 넣어 보고, 틀렸다고 나오면 그 "
                "item_id 를 적어 다시 부르세요"
            )
        now = utcnow()
        return _Login(
            s.LoginRequest(
                id=new_id("lgn"),
                conversation_id=browser_conversation_id.get() or "",
                task_id=browser_task_id.get() or "",
                site=site,
                host=host,
                caution=caution(host, site, [d for item in logins for d in item.domains]),
                item_label=here[item_id].label if item_id else None,
                status="waiting",
                created_at=now,
                expires_at=now + timedelta(seconds=WAIT_SECONDS),
            ),
            item_id,
        )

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
        fields = {n: v for n, v in (("username", values.username), ("password", values.password)) if v}
        async with login.lock:
            if login.info.status == "saved":
                return login.info
            if login.info.status != "waiting":
                raise LoginError(410, "이미 끝난 카드입니다")
            if login.item_id is not None:
                if await self._vault.update(login.item_id, fields) is None:
                    raise LoginError(409, "그사이 볼트에서 지운 항목입니다")
            elif "username" not in fields:
                raise LoginError(422, "아이디를 적어 주세요")
            else:
                site = login.info.site
                item = await self._vault.add(
                    s.VaultItemCreate(kind="login", label=site, domains=[site], fields=fields)
                )
                login.item_id = item.id
            self._set(login, "saved")
        await self._announce(login.info)
        return login.info

    async def finish(
        self, login_id: str, result: Literal["direct", "canceled"]
    ) -> s.LoginRequest:
        login = self._find(login_id)
        await self._end(login, result)
        if login.info.status != result:
            raise LoginError(409, "이미 끝난 카드입니다")
        return login.info

    # --- 툴 ---

    def tools(self) -> list[Tool]:
        return [
            Tool(
                ToolSpec(
                    ASK_LOGIN,
                    "browser_visit 으로 열어 둔 로그인 화면의 사이트가 vault_list 에 없을 때, 사용자가 아이디와 비밀번호를 "
                    "적어 볼트에 저장하는 카드를 띄운다. 카드의 사이트는 서버가 지금 열린 페이지의 주소로 적는다. 저장하면 "
                    "볼트 항목과 지금 화면을, 사용자가 직접 로그인하면 바뀐 화면을 돌려준다. 아이디나 비밀번호를 대화로 "
                    "묻지 않는다. 캡차와 2단계 인증에는 browser_ask_user 를 쓴다.",
                    {
                        "type": "object",
                        "properties": {
                            "item_id": {
                                "type": "string",
                                "description": "저장해 둔 로그인이 틀렸을 때만, 고칠 볼트 항목 id",
                            }
                        },
                    },
                ),
                s.RiskLevel.LOW,
                self.ask,
                title="로그인 저장 카드 띄우기",
                # 사용자가 로그인을 저장했거나 그 사이트에 로그인했다.
                changes=True,
                returns_untrusted=True,
                returns_screen=True,
                waits_for_user=True,
            )
        ]

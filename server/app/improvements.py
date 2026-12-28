"""개선 요청: 코드를 바꿔야 하는 부탁을 승인받아 적고, 정해 둔 곳으로 보낸다.

받는 쪽은 공개 저장소에 이슈와 PR 을 올린다. 그래서 밖으로 나가는 것은 사용자가 승인 카드에서 본 종류, 제목, 글과
요청의 id 뿐이고, 어느 말에서 나왔는지는 DB 에만 둔다. 어떻게 됐는지는 그 이슈와 PR 에서 읽거나 받는 쪽이 알려 온다.
상태를 적고 사용자에게 알리는 것은 main._update_improvement 이다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import suppress
from contextvars import ContextVar
from datetime import datetime, timedelta
from itertools import count
from typing import Any

import httpx

from . import schemas as s
from .agent import ANSWER_SECONDS, IMPROVE
from .config import Settings
from .jobs import IMPROVEMENT_LABELS, job_origin
from .router import ToolSpec
from .store import Improvement, Store, utcnow
from .tools.registry import Line, Plain, Tool, ToolError, answer_by

logger = logging.getLogger("open_pickle.improvements")

KINDS = ("고장", "기능", "화면", "말투")
TITLE_MAX_CHARS = 80
BODY_MAX_CHARS = 1_000
SEND_SECONDS = 10.0
# 받지 못한 요청을 다시 보내는 간격. 보낼 때마다 두 배로 늘린다.
RETRY_SECONDS = 30.0
RETRY_MAX_SECONDS = 3_600.0
GITHUB_API = "https://api.github.com"
# 진행 중인 요청의 이슈와 PR 을 보는 간격. 토큰 없이는 한 시간에 60번까지 읽을 수 있다.
WATCH_SECONDS = 600.0
# 이보다 오래된 요청은 더 보지 않는다.
WATCH_DAYS = 30
POSTS_PER_PAGE = 100
# 공개 저장소라 누구나 요청의 id 를 적은 이슈와 PR 을 올릴 수 있다. 저장소에 쓸 수 있는 사람의 것만 믿는다.
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")
# 이슈와 PR 에서 본 상태는 이 순서에서 앞으로만 간다.
STEPS = ("requested", "received", "fixing", "reviewing", "merged", "shipped")
# 소식 앞에 남기는 기록의 이름. 등록된 툴이 아니므로 대화는 외부 글을 읽은 것이 된다.
IMPROVEMENT_RECORD = "improvement"
# 폰 자판이 이모지 뒤에 붙이는 글자. 보이지 않고 없어도 되므로, 거절하지 않고 뺀다.
EMOJI_STYLE = "\ufe0f"
# isprintable() 은 지나지만 화면에 보이지 않는 글자. 다른 글을 숨겨 내보낼 수 있다. 유니코드 15.0 의
# Default_Ignorable_Code_Point 가운데 isprintable() 을 지나는 것 모두와 빈 점자(U+2800)이다.
UNSEEN = re.compile(
    r"[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]"
)
# 공개하면 안 되는 것이 분명한 모양. 이름이나 병원처럼 모양으로 알 수 없는 것은 모델이 빼고 사용자가 카드에서 본다.
PRIVATE = {
    "메일 주소": re.compile(r"[\w.+-]@[\w-]+\.\w"),
    "비밀번호나 열쇠": re.compile(
        r"\b(?:sk-|gh[pousr]_|github_pat_|glpat-|npm_|xox[abprs]-|AIza)[\w-]{8,}|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
        r"|\bbearer\s+[\w.~+/=-]{8,}"
        r"|(?:비밀번호|비번|암호|토큰|password|passwd|pwd|secret|token|api[ _-]?(?:key|키))"
        r"(?:\s*[:=]|[은는]|\s)\s*['\"]?[\w.~+/=!@#$%^&*-]{6,}",
        re.IGNORECASE | re.ASCII,
    ),
    "전화나 계좌처럼 긴 번호": re.compile(
        r"(?<!\d)(?!(?:19|20)\d\d[-. ]{1,2}\d{1,2}[-. ]{1,2}\d{1,2}(?!\d))\d(?:[ .()-]{0,2}\d){8,}"
    ),
    "서버 주소": re.compile(r"\.ts\.net\b|(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])", re.IGNORECASE),
}
NOT_FIXED_YET = "아직 고쳐진 것은 없으니 고쳤다고 하지 말고, 무엇을 요청했는지만 짧게 답하세요."
WILL_TELL = "고친 것이 서버에 올라가거나 하지 않기로 하면 이 대화와 알림으로 저절로 알립니다."
# 다시 보내지 않는 까닭
UNSENT = {
    "refused": "받는 쪽이 받지 않아",
    "unreachable": "받는 쪽이 꺼져 있어",
}
# 사용자에게 알리는 상태의 알림 제목과 글
NEWS = {
    **{
        status: ("개선 요청을 보내지 못했어요", f"{why} 말씀하신 개선 요청을 보내지 못했습니다: {{}}")
        for status, why in UNSENT.items()
    },
    "shipped": (
        "개선을 올렸어요",
        "말씀하신 개선을 서버에 올렸습니다: {}\n앱이 바뀌는 것이면 새 앱을 깔아야 보입니다. 되돌리려면 말씀해 주세요.",
    ),
    "declined": ("개선을 하지 않기로 했어요", "말씀하신 개선은 하지 않기로 했습니다: {}"),
}

# 보내는 주소가 로그에 남지 않게, 보내는 동안에는 httpx 와 httpcore 의 로그를 버린다.
_sending: ContextVar[bool] = ContextVar("sending_improvement", default=False)
for _name in ("httpx", *(f"httpcore.{part}" for part in ("connection", "http11", "http2", "proxy"))):
    logging.getLogger(_name).addFilter(lambda _: not _sending.get())


class Improvements:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        redact: Callable[[str], str],
        spawn: Callable[[Coroutine[Any, Any, None]], asyncio.Task[None]],
        update: Callable[..., Awaitable[Improvement | None]],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """update 는 요청의 id 와 바뀐 것(status, issue_url, pr_url)을 받아 적고, 알릴 것이면 사용자에게 알린다."""
        url = settings.improve_webhook_url
        self._url = url.get_secret_value() if url else ""
        self._repository = settings.improve_repository
        # 지금 도는 커밋 (deploy/oci/install.sh). 모르면 서버에 올라갔는지 판단하지 않는다.
        commit = settings.version.partition("+")[2]
        self._commit = commit if re.fullmatch(r"[0-9a-f]{7,40}", commit) else ""
        self._store = store
        self._redact = redact
        self._spawn = spawn
        self._update = update
        self.transport = transport
        self._resending: asyncio.Task[None] | None = None
        self._watching: asyncio.Task[None] | None = None
        # 여기까지는 이슈와 PR 을 다 보았다.
        self._seen: datetime | None = None

    def start(self) -> None:
        """보내지 못한 요청을 보내고, 보낸 요청이 어떻게 되는지 보기 시작한다. 보낼 곳이 없으면 아무것도 하지 않는다."""
        if self._url:
            self.keep_sending()
            self._watching = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._watching is not None:
            self._watching.cancel()
            with suppress(asyncio.CancelledError):
                await self._watching

    # --- 툴 ---

    def _read(self, arguments: dict[str, Any]) -> tuple[str, str, str]:
        kind = arguments.get("kind")
        if kind not in KINDS:
            raise ToolError(f"kind 는 {', '.join(KINDS)} 가운데 하나입니다")
        title = self._public(arguments, "title", TITLE_MAX_CHARS)
        return kind, title, self._public(arguments, "body", BODY_MAX_CHARS)

    def _public(self, arguments: dict[str, Any], name: str, limit: int) -> str:
        """승인 카드에 보이는 그대로 공개해도 되는 글. 이모지에 붙는 글자만 빼고, 안 되면 고치지 않고 다시 적게 한다."""
        text = arguments.get(name)
        text = text.replace(EMOJI_STYLE, "") if isinstance(text, str) else ""
        if not text.strip():
            raise ToolError(f"{name} 을 적어 주세요")
        if len(text) > limit:
            raise ToolError(f"{name} 은 {limit:,}자 이하여야 합니다")
        if text != text.strip() or not text.isprintable() or UNSEEN.search(text):
            raise ToolError(f"{name} 은 앞뒤 빈칸, 줄바꿈, 보이지 않는 글자 없이 한 줄로 적으세요")
        found = [what for what, shape in PRIVATE.items() if shape.search(text)]
        if self._redact(text) != text:
            found.append("볼트 값이나 사용자가 브라우저 화면에 적은 값")
        if found:
            raise ToolError(f"공개되는 글입니다. {name} 에서 {', '.join(found)}을(를) 빼고 다시 적으세요")
        return text

    async def _check(self, arguments: dict[str, Any]) -> None:
        # 카드와 승인 기록에도 나갈 글이 그대로 남게 한다.
        _, arguments["title"], arguments["body"] = self._read(arguments)

    def _describe(self, arguments: dict[str, Any]) -> str:
        kind, title, _ = self._read(arguments)
        head = "공개 저장소에 올릴 개선 요청" if self._url else "적어 둘 개선 요청 (보낼 곳을 정하면 공개 저장소에 올라감)"
        return f"{head} · {kind}: {title}"

    def _plain(self, arguments: dict[str, Any]) -> Plain:
        """공개되는 글이라 접지 않고 다 보인다(Line.long)."""
        kind, title, body = self._read(arguments)
        shown = "공개 저장소에 올라가 누구나 볼 수 있음"
        effects = (shown,) if self._url else ("지금은 적어 두기만 함", f"보낼 곳을 정하면 {shown}")
        lines = Line("종류", kind, ("kind",)), Line("제목", title, ("title",)), Line("내용", body, ("body",))
        return Plain(effects, lines)

    async def _request(self, arguments: dict[str, Any]) -> str:
        kind, title, body = self._read(arguments)
        origin = job_origin.get()
        item = await self._store.add_improvement(
            kind=kind, title=title, body=body, message_id=origin.message_id if origin else None
        )
        if not self._url:
            return (
                f"적어 두었지만 보낼 곳이 설정되지 않아 보내지 않았습니다 (id: {item.id}). 사용자에게 그대로 "
                f"알리세요. {NOT_FIXED_YET}"
            )
        # 답할 시간이 모자라면 기다리지 않고 뒤에서 보낸다. 하다가 끊기면 됐는지 모르는 일이 된다.
        by = answer_by.get()
        outcome = await self._send(item, by and by - ANSWER_SECONDS)
        if outcome in UNSENT:
            await self._store.update_improvement(item.id, status=outcome)
            raise ToolError(f"{UNSENT[outcome]} 보내지 못했습니다. 적어 두었지만 저절로 다시 보내지는 않습니다")
        if outcome == "sent":
            return (
                f"사용자가 승인한 개선 요청을 보냈습니다 (id: {item.id}). 사용자가 더 승인할 것은 없습니다. "
                f"{WILL_TELL} {NOT_FIXED_YET}"
            )
        self.keep_sending(RETRY_SECONDS)
        return (
            f"적어 두었지만 받는 쪽이 답하지 않아 아직 보내지 못했습니다 (id: {item.id}). 저절로 다시 보내니 또 "
            f"요청하지 마세요. {WILL_TELL} {NOT_FIXED_YET}"
        )

    def tool(self) -> Tool:
        return Tool(
            ToolSpec(
                IMPROVE,
                "오픈 피클의 앱이나 서버를 고쳐 달라는 부탁을 개발하는 쪽에 보낸다. '이 버튼이 너무 작아', '알림이 두 번 "
                "와', '○○ 기능 만들어 줘', '이거 안되는거 로그에 남겨', "
                "올린 개선을 되돌려 달라는 말처럼 코드가 바뀌어야 하는 말이면, 할지 묻거나 못 "
                "한다고 하지 말고 부른다. 시스템이 사용자에게 승인을 묻는다. 네 다른 툴로 지금 할 수 있는 일, 이번 답을 "
                "고치는 일, 다른 앱이나 사이트의 문제에는 쓰지 않는다. 누구나 보는 공개 저장소에 올라가므로, 이름, 병원, "
                "일정, 장소, 메일처럼 대화나 네 툴에서 본 것을 옮기지 말고 무엇이 어떻게 달라져야 하는지만 새로 쓴다. "
                "보냈다고 고쳐진 것은 아니다.",
                {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": list(KINDS)},
                        "title": {
                            "type": "string",
                            "maxLength": TITLE_MAX_CHARS,
                            "description": "예: 전송 단추를 더 크게",
                        },
                        "body": {
                            "type": "string",
                            "maxLength": BODY_MAX_CHARS,
                            "description": "지금 어떻고 어떻게 달라져야 하는지. 이 대화를 보지 못한 개발자가 읽는다. "
                            "줄을 바꾸지 않고, 사용자가 말하지 않은 원인이나 방법을 지어내지 않는다. 되돌리는 "
                            "것이면 그 PR 주소를 적는다",
                        },
                    },
                    "required": ["title", "body", "kind"],
                },
            ),
            s.RiskLevel.HIGH,
            self._request,
            title="개선 요청 남기기",
            check=self._check,
            describe=self._describe,
            plain=self._plain,
        )

    # --- 보내기 ---

    async def _send(self, item: Improvement, by: float | None = None) -> str:
        """받는 쪽(Capy 자동화의 웹훅)에 보낸다. sent, 다시 보낼 later, 다시 보내지 않을 UNSENT 가운데 하나를 돌려준다.

        답을 잃으면 또 보내므로, 같은 요청으로 두 번 시작하지 않게 id 를 Idempotency-Key 로 붙인다. by(이벤트 루프 시계)가
        지나면 답을 기다리지 않는다.
        """
        message = {"id": item.id, "kind": item.kind, "title": item.title, "body": item.body}
        outcome = "later"
        quiet = _sending.set(True)
        try:
            async with (
                asyncio.timeout_at(by),
                asyncio.timeout(SEND_SECONDS),
                httpx.AsyncClient(transport=self.transport, timeout=SEND_SECONDS) as client,
            ):
                response = await client.post(
                    self._url, json=message, headers={"Idempotency-Key": item.id}
                )
            problem = str(response.status_code)
            if response.status_code == 404:
                outcome = "unreachable"
            elif response.is_success and "no-match" not in response.text:
                await self._store.update_improvement(item.id, sent_at=utcnow())
                return "sent"
            elif not response.is_server_error:
                outcome = "refused"
        except Exception as exc:
            # 오류의 글에는 보내는 주소가 들어 있을 수 있다.
            problem = type(exc).__name__
        finally:
            _sending.reset(quiet)
        logger.warning("improvement %s was not sent (%s): %s", item.id, outcome, problem)
        return outcome

    def keep_sending(self, wait: float = 0.0) -> None:
        """아직 보내지 못한 요청을 뒤에서 보낸다. 보낼 곳이 없거나 이미 보내고 있으면 아무것도 하지 않는다."""
        if self._url and (self._resending is None or self._resending.done()):
            self._resending = self._spawn(self._send_unsent(wait))

    async def _send_unsent(self, wait: float) -> None:
        while True:
            await asyncio.sleep(wait)
            wait = min(max(wait * 2, RETRY_SECONDS), RETRY_MAX_SECONDS)
            try:
                unsent = [item for item in await self._unfinished() if item.sent_at is None]
                for item in reversed(unsent):
                    outcome = await self._send(item)
                    if outcome in UNSENT:
                        await self._update(item.id, status=outcome)
            except Exception as exc:
                logger.warning("could not send improvements: %s", type(exc).__name__)
                continue
            if not unsent:
                return

    async def _unfinished(self) -> list[Improvement]:
        return await self._store.list_improvements(unfinished=True, limit=100)

    # --- 어떻게 됐는지 보기 ---

    async def _watch(self) -> None:
        while True:
            try:
                await self._look()
            except Exception as exc:
                logger.warning("could not see improvements on GitHub: %s", type(exc).__name__)
            await asyncio.sleep(WATCH_SECONDS)

    async def _waiting(self) -> list[Improvement]:
        oldest = utcnow() - timedelta(days=WATCH_DAYS)
        return [x for x in await self._unfinished() if x.sent_at and x.created_at > oldest]

    async def _look(self) -> None:
        """진행 중인 요청이 있으면 공개 저장소의 이슈와 PR 에서 그 id 를 찾아 상태를 적는다."""
        waiting = await self._waiting()
        if not waiting:
            return
        began, first = utcnow(), min(x.created_at for x in waiting)
        async with httpx.AsyncClient(transport=self.transport, timeout=SEND_SECONDS) as github:
            changed = await self._posts(github, self._seen or first)
            everything = None if self._seen else changed
            # 읽는 사이 받는 쪽이 알려 온 것이 있을 수 있어 다시 읽는다.
            for item in await self._waiting():
                posts = _about(item, changed)
                if any(x["state"] == "closed" for x in posts):
                    # 닫힌 것이 있으면 끝났을 수 있다. 이번에 바뀌지 않은 이슈와 PR 까지 모두 보고 정한다.
                    if everything is None:
                        everything = await self._posts(github, first)
                    posts = _about(item, everything)
                found = self._found(item, posts)
                if any(getattr(item, name) != value for name, value in found.items()):
                    item = await self._update(item.id, **found) or item
                opened, merged = _pulls(posts)
                if item.status == "merged" and merged and not opened:
                    if await self._are_running(github, merged):
                        await self._update(item.id, status="shipped")
        # GitHub 의 시계와 조금 달라도 빠뜨리지 않게 겹쳐 본다.
        self._seen = began - timedelta(minutes=5)

    async def _get(self, github: httpx.AsyncClient, path: str, **params: str | int) -> Any:
        response = await github.get(f"{GITHUB_API}/repos/{self._repository}/{path}", params=params)
        response.raise_for_status()
        return response.json()

    async def _posts(self, github: httpx.AsyncClient, since: datetime) -> list[dict[str, Any]]:
        """그 뒤로 바뀐 이슈와 PR. 이 API 는 둘을 함께 돌려준다."""
        posts: list[dict[str, Any]] = []
        for page in count(1):
            batch = await self._get(
                github,
                "issues",
                state="all",
                sort="updated",
                since=f"{since:%Y-%m-%dT%H:%M:%SZ}",
                per_page=POSTS_PER_PAGE,
                page=page,
            )
            posts += [post for post in batch if post["author_association"] in TRUSTED]
            if len(batch) < POSTS_PER_PAGE:
                break
        return posts

    def _found(self, item: Improvement, posts: list[dict[str, Any]]) -> dict[str, str]:
        """이 요청의 이슈와 PR 로 본 상태와 주소. 새로 볼 것이 없으면 비어 있다.

        남이 쓴 글은 가져오지 않는다. 주소도 번호로 새로 만든다.
        """
        issues = [x for x in posts if "pull_request" not in x]
        opened, merged = _pulls(posts)
        # 중복은 하지 않는다는 뜻이 아니라 다른 이슈에서 한다는 뜻이다.
        wanted = [x for x in issues if x.get("state_reason") != "duplicate"]
        place = f"https://github.com/{self._repository}"
        found: dict[str, str] = {}
        if issues and item.issue_url is None:
            found["issue_url"] = f"{place}/issues/{issues[0]['number']}"
        if merged or opened:
            pull = (opened or merged)[-1]
            status = "merged" if not opened else "fixing" if pull.get("draft") else "reviewing"
            if STEPS.index(status) >= STEPS.index(item.status):
                found |= {"status": status, "pr_url": f"{place}/pull/{pull['number']}"}
        elif (
            item.status != "merged"
            and wanted
            and all(x["state"] == "closed" and x.get("state_reason") == "not_planned" for x in wanted)
        ):
            found["status"] = "declined"
        elif issues and item.status == "requested":
            found["status"] = "received"
        return {"status": item.status, **found} if found else {}

    async def _are_running(self, github: httpx.AsyncClient, merged: list[dict[str, Any]]) -> bool:
        """지금 도는 서버에 그 PR 이 모두 들어 있는지."""
        if not self._commit:
            return False
        for post in merged:
            pull = await self._get(github, f"pulls/{post['number']}")
            try:
                # 둘째 쪽부터는 바뀐 파일을 보내지 않는다.
                compared = await self._get(
                    github, f"compare/{pull['merge_commit_sha']}...{self._commit}", per_page=1, page=2
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    # 지금 도는 커밋이 GitHub 에 없다.
                    return False
                raise
            if compared["status"] not in ("ahead", "identical"):
                return False
        return True


def _about(item: Improvement, posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """본문에 "개선 요청: req_…" 만 적은 줄이 있는 이슈와 PR. id 를 말하기만 한 것은 그 요청의 것이 아니다."""
    line = re.compile(
        rf"^[\s*_-]*개선 요청[\s*_]*:[\s*_`]*{re.escape(item.id)}[\s*_`.]*$", re.MULTILINE
    )
    return sorted((x for x in posts if line.search(x["body"] or "")), key=lambda x: x["number"])


def _pulls(posts: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """열린 PR 과 머지된 PR."""
    pulls = [x for x in posts if "pull_request" in x]
    opened = [x for x in pulls if x["state"] == "open"]
    return opened, [x for x in pulls if x["pull_request"].get("merged_at")]


def improvement_record(item: Improvement) -> str:
    """소식 앞에 남길 기록. 받는 쪽이 쓴 설명은 여기로만 모델에 보인다."""
    told = {
        "title": item.title,
        "status": IMPROVEMENT_LABELS[item.status],
        "note": item.note,
        "issue_url": item.issue_url,
        "pr_url": item.pr_url,
    }
    return f"{IMPROVEMENT_RECORD}: {json.dumps(told, ensure_ascii=False)}"


def improvement_news(item: Improvement) -> str:
    """대화에 남길 소식. 첫 문단만 서버가 쓴 글이고, 나머지는 받는 쪽이 보낸 것이다."""
    said = NEWS[item.status][1].format(item.title)
    note = item.note and f"받는 쪽이 남긴 설명: {item.note}"
    return "\n\n".join(filter(None, [said, note, item.pr_url or item.issue_url]))

"""맡긴 일: 몇 분 걸릴 부탁을 작업용 대화에서 따로 하고, 끝나면 맡긴 대화로 결과를 옮긴다.

실행은 채팅과 같은 길(main._run_chat)을 지나 승인, 외부 글 규칙, 실행 기록이 그대로 적용된다. 여기서는
차례와 취소, 모델이 쓰는 툴만 다룬다. 서버가 다시 시작하면 이어서 하지 않고, 떠 있던 승인 카드만 살린다.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import suppress
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from . import schemas as s
from .agent import ANSWER_CUT, FILE_MADE, IMPROVE, LEARN_TOOLS, MEDIA_TOOLS, RULE_TOOLS, START_JOB
from .answer_check import (
    MAYBE_DONE,
    NO_ALERT,
    NOT_FIXED,
    NOT_SEARCHED,
    NOTHING_DONE,
    NOTHING_MADE,
    NOTHING_NEW,
    NOTHING_RECEIVED,
)
from .approvals import RECEIPT_HEADER, card_note
from .router import ToolSpec
from .store import (
    IMPROVEMENT_FINISHED,
    ApprovalAlreadyDecided,
    ApprovalExpired,
    Improvement,
    Store,
    utcnow,
)
from .tools.addresses import KnownAddresses, find_addresses
from .tools.memory import DISPLAY_ZONE
from .tools.phone import PHONE_TOOLS
from .tools.registry import Tool, ToolError, ToolRegistry
from .tools.schedules import SCHEDULING_TOOLS, asked_at
from .turns import Answer, Said

LIST_JOBS = "list_background_jobs"
JOB_TOOLS = (START_JOB, LIST_JOBS, "cancel_background_job")
# 맡긴 일이 있을 때만 모델에 준다.
CHANGE_JOB = "change_background_job"
ASK_USER = "ask_user"
# 외부 글을 읽은 일의 결과 앞에 남기는 기록의 이름. 등록된 툴이 아니므로 대화는 외부 글을 읽은 것이 된다.
JOB_RECORD = "background_job"
MAX_UNFINISHED = 10
LIST_LIMIT = 20
LISTED_CARD_MAX_CHARS = 2_000
LISTED_ORDER_MAX_CHARS = 300
ENDED_MAX_CHARS = 4_000
# 이미 답을 다 쓰고 확인하는 일이 끝나기를 기다리는 시간. 넘으면 다음 결과를 보고 다시 말해 달라고 한다.
ENDING_SECONDS = 30.0
TITLE_MAX_CHARS = 60
LINE_MAX_CHARS = 200

JOB_RULE = (
    "여러 곳을 하나씩 찾거나 찾아서 표나 문서로 만드는 일은 "
    f"직접 찾지 말고 {START_JOB} 으로 맡기고 바로 답한다. "
    "검색 몇 번이면 될 일은 맡기지 않는다."
)
JOB_NOTE = (
    "[맡긴 일] 사용자가 맡기고 자리를 비운 일이다. 앞선 대화는 보이지 않으므로 아래 지시만 보고 한다. "
    "중간 보고 없이 끝까지 하고, 결과를 바로 쓸 수 있게 정리해 답한다. 마지막 답은 끝나자마자 사용자의 대화와 "
    "폰 알림으로 저절로 가므로 알리는 일은 따로 하지 않는다. 그 답으로 끝나 다시 돌지 않으므로 나중에 확인하거나 알려 주겠다고 "
    "하지 않는다. 그 답만 가므로 거기에 결과를 모두 적고, "
    "파일은 지시에 있을 때만 만든다. 직접 더한 합계는 calculate 로 더한 값만 적는다. 정할 수 있는 것은 무난한 쪽으로 정하고 답에 적는다. 사용자만 아는 것이 없어 더 할 수 없을 때만 ask_user 로 묻는다."
)
JOBS_RULE = (
    "뒤에서 하고 있는 맡긴 일: {}. 사용자가 그 일의 조건을 바꾸거나 더하면 취소하거나 새로 맡기지 말고 "
    f"{CHANGE_JOB} 으로 전한다. 여럿이고 이번 말과 앞 대화로 어느 일인지 분명하지 않으면, 전하지 말고 어느 일인지 묻는다."
)
JOB_CHANGED = (
    "바로 위는 이 일을 맡긴 사용자가 도중에 바꾸거나 더한 조건이다. 앞의 지시와 다르면 이 조건을 따른다. 이미 찾은 것과 "
    "만든 것은 그대로 쓰고, 이 조건 때문에 달라지는 것만 더 찾거나 다시 한다. 이미 등록하거나 보낸 것이 달라져야 하면 새로 "
    "하나 더 만들지 말고 그것을 고친다(승인을 새로 묻는다). 고칠 수 없으면 무엇이 전 조건대로 남았는지 답에 적는다. 이미 "
    "쓴 답은 사용자에게 보이지 않으므로 처음부터 다시 쓰고, 바뀐 조건으로 했다고 첫 문장에 적는다."
)

STATUS_LABELS = {
    s.TaskStatus.QUEUED: "순서를 기다리는 중",
    s.TaskStatus.RUNNING: "하는 중",
    s.TaskStatus.WAITING_APPROVAL: "사용자의 승인을 기다리는 중",
    s.TaskStatus.COMPLETED: "마침",
    s.TaskStatus.FAILED: "끝내지 못함",
    s.TaskStatus.CANCELED: "취소함",
}
IMPROVEMENT_LABELS = {
    "requested": "보냈고 아직 답이 없음",
    "received": "접수됨",
    "fixing": "고치는 중",
    "reviewing": "검토 중",
    "merged": "저장소에 들어갔고 서버에는 아직 올라가지 않음",
    "shipped": "올림",
    "declined": "하지 않기로 함",
    "reverted": "올렸다가 되돌림",
    "refused": "받는 쪽이 받지 않아 보내지 못함",
    "unreachable": "받는 쪽이 꺼져 있어 보내지 못함",
}
ASKED_HEAD = "맡기신 일을 하다가 여쭤볼 것이 있어 멈췄습니다"
CHANGE_MISSED = "도중에 바꾸신 조건은 반영하지 못했습니다"
# 다 했다고 적은 답이라도 그렇지 않으면 서버가 따로 한 줄을 두어 적는 말
NOT_ALL_DONE = (
    NOTHING_DONE,
    NO_ALERT,
    MAYBE_DONE,
    NOTHING_MADE,
    NOTHING_NEW,
    NOTHING_RECEIVED,
    NOT_FIXED,
    NOT_SEARCHED,
    ANSWER_CUT,
    FILE_MADE,
    CHANGE_MISSED,
)
NOT_SENT = "적어 두었지만 아직 보내지 못함"
FINISHED = (s.TaskStatus.COMPLETED, s.TaskStatus.FAILED, s.TaskStatus.CANCELED)


@dataclass
class JobOrigin:
    """지금 답하고 있는 대화. 맡긴 일은 시작할 때의 이 상태를 이어받는다."""

    conversation_id: str
    message_id: str
    known: KnownAddresses
    read_untrusted: bool = False


# 사용자와 대화하며 답하는 동안에만 있다. 예약 실행과 맡긴 일에서는 새 일을 맡길 수 없다.
job_origin: ContextVar[JobOrigin | None] = ContextVar("job_origin", default=None)


@dataclass
class Job:
    # 태스크 id 와 같다.
    id: str
    title: str
    instructions: str
    origin: JobOrigin
    run: asyncio.Task[None] | None = None
    # 승인받은 일을 실행하거나 결과를 저장하는 동안 잡는다. 그 사이에는 취소하지 않는다.
    busy: asyncio.Lock = field(default_factory=asyncio.Lock)
    # 함께 실행할 자리를 얻었는지
    placed: bool = False
    # 사용자의 승인을 기다리느라 그 자리를 내놓았는지
    aside: bool = False
    # 지금 쓰는 툴 (목록에 보인다)
    doing: str = ""
    # 사용자에게 물을 것이 있어 멈췄으면 그 질문
    question: str = ""
    # 모델 없이 결과나 승인을 기다리기만 하는 일이면 할 것. 끝난 뒤 모델이 할 일이 남았으면 instructions 에 적는다.
    work: Callable[[Job], Awaitable[None]] | None = None
    # 취소해도 드는 돈
    still_costs: str = ""
    # 사용자가 멈추라고 했다. 하던 일의 결과가 나오면 끝난다.
    stopping: bool = False
    # 취소하며 닫은 승인 카드의 글
    closed_card: str = ""
    # 도중에 바뀐 조건들
    changes: list[str] = field(default_factory=list)
    # 바뀐 조건을 채팅의 답과 같은 길로 듣는다.
    turn: Answer = field(init=False)

    def __post_init__(self) -> None:
        self.turn = Answer(self.id, self.origin.conversation_id)

    @property
    def prompt(self) -> str:
        return f"{JOB_NOTE}\n\n{self.instructions}"

    def tools(self, registry: ToolRegistry) -> ToolRegistry:
        """맡긴 일이 쓰는 툴. 새 일을 맡기거나 "끝나면 알려 줘" 를 예약하지 못한다.

        대신 ask_user 가 있고, 물은 뒤에는 그것만 남아 답을 쓰고 끝낸다.
        """
        tools = registry.without(
            IMPROVE, *JOB_TOOLS, CHANGE_JOB, *MEDIA_TOOLS, *LEARN_TOOLS, *SCHEDULING_TOOLS, *RULE_TOOLS, *PHONE_TOOLS
        )

        async def ask(arguments: dict[str, Any]) -> str:
            question = _text(arguments, "question")
            if self.turn.has_unheard:
                return (
                    "묻지 않았습니다. 사용자가 방금 조건을 바꿨습니다. 뒤에 나오는 그 말을 보고도 더 할 수 없을 때만 다시 물으세요"
                )
            self.question = question
            tools.keep_only(ASK_USER)
            return "이 질문과 지금까지 확인한 것을 답으로 적고 끝내세요. 사용자가 답하면 새로 이어서 합니다."

        tools.register(self._ask_tool(ask))
        return tools

    @staticmethod
    def _ask_tool(ask: Callable[[dict[str, Any]], Awaitable[str]]) -> Tool:
        return Tool(
            ToolSpec(
                ASK_USER,
                "사용자만 아는 것이 없어 더 할 수 없을 때 물을 것을 남기고 일을 멈춘다. 찾아보면 알 수 있거나 "
                "무난하게 정할 수 있는 것은 묻지 않는다.",
                {
                    "type": "object",
                    "properties": {"question": {"type": "string", "description": "한 번에 물을 것 전부"}},
                    "required": ["question"],
                },
            ),
            s.RiskLevel.LOW,
            ask,
            title="물어보기",
        )

    def record(self, reply: str) -> str:
        """대화에 남길 툴 기록. 결과에 적은, 실제로 본 링크는 다음 답에서 바로 열 수 있다."""
        links = [url for url in find_addresses(reply) if not self.origin.known.made_up(url)]
        page = {"title": self.title, "links": [{"url": url} for url in dict.fromkeys(links)]}
        return f"{JOB_RECORD}: {json.dumps(page, ensure_ascii=False)}"


def job_report(
    title: str, body: str, *, failure: str = "", question: str = "", stopped: bool = False
) -> str:
    """대화에 남길 결과. 다른 이야기를 하는 중에도 무엇의 결과인지 알 수 있게 제목을 붙인다."""
    if failure:
        head, first = "맡기신 일을 끝내지 못했습니다", failure
    elif question:
        head, first = ASKED_HEAD, question
    elif stopped:
        head, first = "맡기신 일을 멈췄습니다", ""
    elif undone_line(f"\n\n{body}"):
        head, first = "맡기신 일이 끝났습니다. 못 한 일이 있습니다", ""
    else:
        head, first = "맡기신 일을 마쳤습니다", ""
    return "\n\n".join(filter(None, [f"{head}: {title}", "" if first in body else first, body]))


def undone_line(result: str) -> str | None:
    """하지 못했거나 됐는지 모르는 일이 있다고 서버가 결과에 적은 줄. 모델은 그래도 다 했다고 적을 수 있다."""
    told = result.partition("\n\n")[2]
    said, header, record = told.rpartition(RECEIPT_HEADER)
    if not header:
        said, record = told, ""
    warned = [line for line in said.splitlines() if line.startswith(NOT_ALL_DONE)]
    return next(iter(warned + [line for line in record.splitlines() if line.startswith("⚠️")]), None)


def job_summary(task: s.Task, message_id: str | None) -> s.JobSummary:
    """목록에 보일 것. 결과의 첫 문단은 무엇의 결과인지 적은 머리라 건너뛰고, 제목과 표보다 문장을 고른다."""
    completed = task.status == s.TaskStatus.COMPLETED
    told = (task.result or "").partition("\n\n")[2] if completed else ""
    if task.status == s.TaskStatus.FAILED:
        told = task.error or ""
    asks = (task.result or "").startswith(ASKED_HEAD)
    undone = undone_line(task.result or "") if completed and not asks else None
    said = [line.strip() for line in told.splitlines() if line.strip(" #*-_|:`")]
    lines = [line for line in said if line != RECEIPT_HEADER]
    line = undone or next((line for line in lines if line[0] not in "#|"), lines[0] if lines else None)
    return s.JobSummary(
        id=task.id,
        title=task.title or "",
        status=task.status,
        asks=asks,
        undone=undone is not None,
        line=line and line[:LINE_MAX_CHARS],
        steps=task.steps,
        message_id=message_id,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


def improvement_lines(items: list[Improvement]) -> list[str]:
    """목록에 보일 개선 요청. 설명은 받는 쪽이 쓴 외부 글이라, 이것을 보여 주는 툴은 returns_untrusted 여야 한다."""
    lines = ["[개선 요청] '올림' 이 아니면 아직 고쳐지지 않았다"] if items else []
    if any(item.sent_at and item.status not in IMPROVEMENT_FINISHED for item in items):
        lines[0] += ". 고친 것이 서버에 올라가거나 하지 않기로 하면 대화와 알림으로 저절로 알린다"
    for item in items:
        unsent = item.status == "requested" and item.sent_at is None
        state = NOT_SENT if unsent else IMPROVEMENT_LABELS[item.status]
        at = f"{item.created_at.astimezone(DISPLAY_ZONE):%m-%d %H:%M}"
        links = "".join(f", {url}" for url in (item.issue_url, item.pr_url) if url)
        note = f". 받는 쪽의 설명: {item.note}" if item.note else ""
        lines.append(f"- {item.id} ({at} 요청): {item.title} → {state}{links}{note}")
    return lines


async def executed_before(store: Store, task_id: str, before: str = "멈추기 전에") -> str:
    """멈추거나 조건이 바뀐 일이 그전에 승인받아 실행한 것. 되돌리지 않으므로 알린다."""
    done = [
        approval.summary
        for approval in await store.list_approvals(s.ApprovalStatus.APPROVED)
        if approval.task_id == task_id and approval.execution == "succeeded"
    ]
    return f"{before} 승인받아 실행한 일: {', '.join(done)}" if done else ""


def _ended_note(task: s.Task | None) -> str:
    """바뀐 조건을 전하기 전에 끝난 일의 결과. 대화에서 이것을 고쳐 답한다."""
    ended = (task.result or task.error or "") if task is not None else ""
    return (
        "그 일이 먼저 끝나 전하지 못했고, 결과는 이미 대화에 올라갔습니다. 이 조건에 맞추려면 이미 찾은 것은 그대로 쓰고 "
        f"달라지는 것만 여기서 고쳐 답하거나, 더 찾을 것이 많으면 아래 결과와 바뀐 조건을 함께 적어 {START_JOB} 으로 "
        f"맡기세요.\n끝난 결과: {ended[:ENDED_MAX_CHARS]}"
    )


def _text(arguments: dict[str, Any], name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{name} 을 적어 주세요")
    return value.strip()


class BackgroundJobs:
    """맡긴 일을 받은 순서대로, 정한 개수까지만 함께 실행한다."""

    def __init__(
        self,
        store: Store,
        publish: Callable[[str, dict[str, Any]], Awaitable[None]],
        spawn: Callable[[Coroutine[Any, Any, None]], asyncio.Task[None]],
        execute: Callable[[Job], Awaitable[None]],
        close_card: Callable[[Answer], Awaitable[None]],
        max_running: int,
    ) -> None:
        self._store = store
        self._publish = publish
        self._spawn = spawn
        self._execute = execute
        self._close_card = close_card
        self._max_running = max_running
        self._slots = asyncio.Semaphore(max_running)
        self._jobs: dict[str, Job] = {}

    async def _run(self, job: Job) -> None:
        try:
            if job.work is not None:
                await job.work(job)
            if job.instructions:
                await self.take_turn(job)
                await self._execute(job)
        finally:
            self.step_aside(job)
            self._jobs.pop(job.id, None)
            job.turn.end()

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    async def take_turn(self, job: Job) -> None:
        """함께 실행할 자리가 날 때까지 기다린다. 이미 있으면 그대로 간다."""
        job.aside = False
        if not job.placed:
            await self._slots.acquire()
            job.placed = True

    def step_aside(self, job: Job) -> None:
        """자리를 내놓는다. 사용자가 몇 시간 뒤에 승인해도 그동안 다른 일을 할 수 있다."""
        job.aside = True
        if job.placed:
            job.placed = False
            self._slots.release()

    def unfinished(self) -> list[Job]:
        return list(self._jobs.values())

    def waiting(self) -> list[Job]:
        """사용자의 승인을 기다리는 일."""
        return [job for job in self._jobs.values() if job.aside]

    def check_room(self) -> None:
        if len(self._jobs) - len(self.waiting()) >= MAX_UNFINISHED:
            raise ToolError(f"끝나지 않은 일이 {MAX_UNFINISHED}개입니다. 끝나거나 취소한 뒤에 맡기세요")

    async def _add(
        self, title: str, origin: JobOrigin, instructions: str = "", **options: Any
    ) -> Job:
        task = await self._store.create_task(
            kind="background", conversation_id=origin.conversation_id, title=title
        )
        job = Job(task.id, title, instructions, deepcopy(origin), **options)
        self._jobs[job.id] = job
        await self._publish("task.updated", {"task": task.model_dump(mode="json")})
        job.run = self._spawn(self._run(job))
        return job

    async def begin(
        self,
        title: str,
        work: Callable[[Job], Awaitable[None]],
        *,
        doing: str,
        still_costs: str = "",
    ) -> Job:
        """지금 대화에서 부탁받은, 모델이 필요 없는 일을 시작한다. 차례를 기다리지 않고 보기와 취소는 같다."""
        origin = job_origin.get()
        if origin is None:
            raise ToolError("여기서는 일을 따로 맡길 수 없습니다")
        return await self._add(title, origin, work=work, doing=doing, still_costs=still_costs)

    def resume(
        self, task: s.Task, work: Callable[[Job], Awaitable[None]], *, doing: str, still_costs: str
    ) -> Job:
        """태스크가 이미 있는, 모델이 필요 없는 일을 한다. 서버가 다시 시작하기 전에 하던 것과 남은 승인 카드이다."""
        origin = JobOrigin(task.conversation_id or "", "", KnownAddresses())
        job = Job(
            task.id, task.title or "", "", origin, work=work, doing=doing, still_costs=still_costs
        )
        self._jobs[job.id] = job
        job.run = self._spawn(self._run(job))
        return job

    async def start(self, arguments: dict[str, Any]) -> str:
        origin = job_origin.get()
        if origin is None:
            raise ToolError("여기서는 일을 따로 맡길 수 없습니다. 직접 하세요")
        title = " ".join(_text(arguments, "title").split())[:TITLE_MAX_CHARS]
        instructions = _text(arguments, "instructions")
        self.check_room()
        job = await self._add(title, origin, instructions)
        ahead = [other for other in self._jobs.values() if other.instructions and not other.aside]
        waits = len(ahead) > self._max_running
        return (
            f"{'앞선 일이 끝나면 시작합니다' if waits else '시작했습니다'} (job_id: {job.id}). "
            "끝나면 결과가 이 대화에 올라오고 알림이 갑니다. 여기서는 더 찾지 말고, 무엇을 맡았는지만 짧게 답하세요."
        )

    async def list(self, _arguments: dict[str, Any]) -> str:
        lines = []
        for task in await self._store.list_tasks(kind="background", limit=LIST_LIMIT):
            state = STATUS_LABELS[task.status]
            job = self._jobs.get(task.id)
            if job is not None and job.doing and task.status == s.TaskStatus.RUNNING:
                state += f", {job.doing}"
            if job is not None and job.instructions:
                order = " ".join(job.instructions.split())[:LISTED_ORDER_MAX_CHARS]
                state += "".join([f". 지시: {order}", *(f". 바뀐 조건: {x}" for x in job.changes)])
            if task.status == s.TaskStatus.FAILED:
                state += f", {task.error}"
            if task.status == s.TaskStatus.WAITING_APPROVAL and task.approval_id:
                card = card_note(await self._store.get_approval(task.approval_id))
                state += f". {card[:LISTED_CARD_MAX_CHARS]}"
            at = f"{task.created_at.astimezone(DISPLAY_ZONE):%m-%d %H:%M}"
            lines.append(f"- {task.id} ({at} 시작): {task.title} → {state}")
        lines += improvement_lines(await self._store.list_improvements(limit=LIST_LIMIT))
        return "\n".join(lines) or "맡은 일이 없습니다"

    def _find(self, arguments: dict[str, Any]) -> Job:
        job = self._jobs.get(_text(arguments, "job_id"))
        if job is None or job.run is None:
            raise ToolError("하고 있는 일 중에 그런 id 가 없습니다. list_background_jobs 로 확인하세요")
        return job

    async def change(self, arguments: dict[str, Any]) -> str:
        """하고 있는 일에 바뀐 조건을 전한다. 일은 하던 단계를 마치고 들어, 그때까지 한 것을 버리지 않는다."""
        origin = job_origin.get()
        if origin is None:
            raise ToolError("여기서는 맡긴 일을 바꿀 수 없습니다")
        job_id, change = _text(arguments, "job_id"), _text(arguments, "change")
        if job_id not in self._jobs:
            # 모델이 고르는 사이에 끝난 일이면 그 결과를 돌려준다.
            task = await self._store.get_task(job_id)
            if task is not None and task.kind == "background" and task.status in (s.TaskStatus.COMPLETED, s.TaskStatus.FAILED):
                return _ended_note(task)
        job = self._find(arguments)
        if not job.instructions:
            if not job.aside:
                raise ToolError(
                    "모델 없이 기다리기만 하는 일이라 도중에 바꿀 수 없습니다. 그림과 영상은 다 된 것을 보고 고치거나, "
                    "취소하고 새로 맡길지 사용자에게 물어보세요"
                )
            return await self.cancel(arguments)
        said = Said(origin.message_id, change, asked_at.get() or utcnow())
        if job.question or job.stopping or not job.turn.give(said):
            return await self._ended_first(job)
        job.changes.append(change)
        job.origin.read_untrusted |= origin.read_untrusted
        job.origin.known.add_known(origin.known)
        card, doing = job.turn.card, job.busy.locked()
        await self._close_card(job.turn)
        if title := " ".join(str(arguments.get("title") or "").split())[:TITLE_MAX_CHARS]:
            job.title = title
            task = await self._store.update_task(job.id, title=title)
            await self._publish("task.updated", {"task": task.model_dump(mode="json")})
        asked = ""
        if card is not None and job.turn.withdrawn == card.id:
            asked = "떠 있던 승인 카드는 닫았습니다. 아직 필요한 일이면 바뀐 내용으로 새 카드를 띄웁니다."
        elif card is not None or doing:
            asked = "사용자가 이미 승인한 일을 하는 중이라 그것은 카드에 적힌 대로 됩니다. 고치려면 승인을 새로 묻는다고 알리세요."
        if done := await executed_before(self._store, job.id, "바꾸기 전에"):
            done += ". 이것은 저절로 바뀌지 않고, 바뀐 조건에 맞춰 고치려면 승인을 새로 묻는다고 알리세요."
        return "\n".join(
            filter(
                None,
                [
                    f"전했습니다: {job.title} (job_id: {job.id}). 하던 단계를 마치거나 순서가 되면 이 조건으로 하고, 결과에 반영합니다.",
                    asked,
                    done,
                    "아직 반영한 것은 아니니 다 됐다고 하지 말고, 무엇을 바꿔 이어서 하는지만 짧게 답하세요.",
                ],
            )
        )

    async def _ended_first(self, job: Job) -> str:
        """답을 다 쓴 일은 조건을 더 듣지 못한다. 곧 끝나므로 그 결과를 돌려준다."""
        job.turn.awaited = True
        await self._close_card(job.turn)
        try:
            async with asyncio.timeout(ENDING_SECONDS):
                await job.turn.ended.wait()
        except TimeoutError:
            return (
                "이미 결과를 정리하는 중이라 전하지 못했습니다. 곧 올라올 결과에는 이 조건이 들어 있지 않으니, 결과를 "
                "받은 뒤 다시 말해 달라고 답하세요"
            )
        return _ended_note(await self._store.get_task(job.id))

    async def cancel(self, arguments: dict[str, Any]) -> str:
        job = self._find(arguments)
        if job.busy.locked():
            raise ToolError("승인받은 일을 실행하거나 결과를 정리하는 중이라 지금은 멈출 수 없습니다")
        if not await self.stop(job):
            raise ToolError("이미 끝났습니다. 결과는 맡긴 대화에 있습니다")
        costs = job.still_costs and f"{job.still_costs}은 취소해도 든다고 짧게 함께 알리세요."
        done = await executed_before(self._store, job.id)
        card = job.closed_card
        again = f"고쳐서 다시 할 것이면 고칠 것만 바꾸고 나머지는 이 글 그대로 부르세요. {card}" if card else ""
        return "\n".join(filter(None, [f"취소했습니다: {job.title}", costs, done, again]))

    async def stop(self, job: Job) -> bool:
        """승인받은 일을 실행하는 중이면 그 결과가 나온 뒤에 멈춘다. 그사이 끝났으면 False."""
        # 카드를 닫지 못하면 물러나 일을 그대로 둔다. 그때까지 일이 스스로 끝나면 안 되므로, 카드를 띄운 일이면 승인받은
        # 일을 실행하는 중일 때만 그 뒤의 일을 시작하지 않고 끝내게 한다. 카드가 없으면 물러날 일이 없어 바로 막는다.
        job.stopping = job.busy.locked() or not job.aside
        async with job.busy:
            try:
                task = await self._store.get_task(job.id)
                if task is None or task.status in FINISHED:
                    return False
                if task.status == s.TaskStatus.WAITING_APPROVAL and task.approval_id:
                    await self._withdraw(job, task.approval_id)
            except Exception:
                job.stopping = False  # 멈추지 못했으므로 하던 일을 이어서 한다
                raise
            job.run.cancel()
            await asyncio.wait({job.run})
            # 멈추는 사이에 띄운 카드도 닫는다. 남으면 몇 시간 뒤까지 누를 수 있다.
            for approval in await self._store.list_approvals(s.ApprovalStatus.PENDING):
                if approval.task_id == job.id:
                    with suppress(ToolError):
                        await self._withdraw(job, approval.id)
            task = await self._store.update_task(
                job.id, status=s.TaskStatus.CANCELED, error="사용자가 취소했습니다"
            )
        await self._publish("task.updated", {"task": task.model_dump(mode="json")})
        return True

    async def _withdraw(self, job: Job, approval_id: str) -> None:
        """기다리던 승인 카드를 닫는다. 나중에 눌러도 실행되지 않는다."""
        try:
            approval = await self._store.decide_approval(
                approval_id, "reject", "맡긴 일을 취소했습니다"
            )
        except ApprovalExpired:
            job.closed_card = card_note(await self._store.get_approval(approval_id))
            return
        except ApprovalAlreadyDecided:
            raise ToolError("방금 사용자가 승인 요청에 답했습니다. 잠시 뒤 다시 확인하세요") from None
        job.closed_card = card_note(approval)
        await self._publish("approval.resolved", {"approval": approval.model_dump(mode="json")})

    def tools(self) -> list[Tool]:
        return [
            Tool(
                ToolSpec(
                    START_JOB,
                    "몇 분 걸릴 일을 뒤에서 시작하고 바로 대화로 돌아온다. 여러 제품, 업체, 장소를 하나씩 찾아 "
                    "견주거나 표로 정리하는 조사, 많은 페이지를 읽고 정리하는 일, 여행 일정처럼 찾아서 문서로 만드는 "
                    "일에 쓴다. 날씨, 뉴스, "
                    "가게 하나의 영업시간처럼 검색 몇 번이면 되는 질문과 일정, 메일, 기억처럼 한 번에 끝나는 일에는 "
                    "쓰지 않는다. 뒤에서는 이 대화를 볼 수 없으므로 필요한 것을 instructions 에 모두 적는다. 맡긴 "
                    "일이 물어본 것에 사용자가 답했으면, 그때까지의 결과와 답을 함께 적어 다시 시작한다.",
                    {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "무슨 일인지 짧게. 예: 무선 청소기 비교"},
                            "instructions": {
                                "type": "string",
                                "description": "부탁받은 일, 사용자가 말한 조건, 견줄 기준이 있으면 그것도 같은 항목으로 찾으라는 말, "
                                "이미 확인한 것과 그 주소, file_id, 원하는 결과의 모양",
                            },
                        },
                        "required": ["title", "instructions"],
                    },
                ),
                s.RiskLevel.LOW,
                self.start,
                title="뒤에서 시작하기",
                changes=True,
            ),
            Tool(
                ToolSpec(
                    LIST_JOBS,
                    "맡아서 뒤에서 하고 있는 일과 최근에 끝난 일의 id, 제목, 상태, 떠 있는 승인 카드의 글, 그리고 남긴 개선 "
                    "요청을 본다. 맡긴 일이나 고쳐 달라고 한 것이 어떻게 됐는지 물으면 짐작하지 말고 여기서 확인한다.",
                    {"type": "object", "properties": {}},
                ),
                s.RiskLevel.LOW,
                self.list,
                title="맡은 일 보기",
                # 승인 카드의 글과 끝내지 못한 까닭에는 모델이 외부 글을 보고 적은 것이 섞인다.
                returns_untrusted=True,
            ),
            Tool(
                ToolSpec(
                    CHANGE_JOB,
                    "뒤에서 하고 있거나 순서나 승인을 기다리는 맡긴 일에, 사용자가 바꾸거나 더한 조건을 전한다. 그때까지 한 것을 "
                    "버리지 않고 이어서 한다. 떠 있던 승인 카드는 닫고 바뀐 내용으로 새로 묻는다. 어느 일의 조건인지 분명하지 "
                    "않으면 부르지 말고 사용자에게 묻는다. 일을 그만두라는 말이면 cancel_background_job 을 쓴다.",
                    {
                        "type": "object",
                        "properties": {
                            "job_id": {"type": "string", "description": "task_ 로 시작하는 id"},
                            "change": {
                                "type": "string",
                                "description": "무엇이 어떻게 바뀌는지. 뒤에서는 이 대화를 볼 수 없으므로 따로 읽어도 알 수 "
                                "있게 적는다. 예: 식당 예약 시간을 저녁 6시가 아니라 7시로 한다",
                            },
                            "title": {
                                "type": "string",
                                "description": "지금 제목이 바뀐 조건과 맞지 않을 때만, 새 제목",
                            },
                        },
                        "required": ["job_id", "change"],
                    },
                ),
                s.RiskLevel.LOW,
                self.change,
                title="맡은 일 바꾸기",
                changes=True,
                # 승인받아 한 일이나 먼저 끝난 결과에는 모델이 외부 글을 보고 적은 것이 섞인다.
                returns_untrusted=True,
            ),
            Tool(
                ToolSpec(
                    "cancel_background_job",
                    "뒤에서 하고 있거나 순서나 승인을 기다리는 일을 멈춘다. 이미 실행한 것은 되돌리지 않는다. 떠 있던 승인 "
                    "카드는 닫고, 거기 적은 글을 돌려준다.",
                    {
                        "type": "object",
                        "properties": {"job_id": {"type": "string", "description": "task_ 로 시작하는 id"}},
                        "required": ["job_id"],
                    },
                ),
                s.RiskLevel.LOW,
                self.cancel,
                title="맡은 일 취소하기",
                changes=True,
                returns_untrusted=True,
            ),
        ]

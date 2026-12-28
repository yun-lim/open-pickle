"""서버가 꺼지며 끊긴 답이 그때까지 한 일을 DB 의 기록에서 되살린다.

다시 켜져 이어서 답할 때 무엇을 다시 하지 않을지는 모델이 아니라 이 기록이 정한다. 승인받은 일은
approvals.execution 에, 승인 없이 바꾸는 일은 감사 로그에 부르기 직전(TOOL_STARTED)과 끝난 뒤에 남는다.
시작한 기록만 있으면 됐는지 모르는 일이고, 그것도 다시 하지 않는다.
"""
from __future__ import annotations

import re
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime

from . import schemas as s
from .agent import DRIVE_ATTACH, FILE_TOOLS, IMPROVE, MEDIA_TOOLS, START_JOB, TOOL_HISTORY_NAME
from .approvals import repeatable
from .jobs import CHANGE_JOB
from .store import Store
from .tools.registry import ToolOutcome, ToolRegistry
from .videos import may_have_paid

# 답을 만들기 시작할 때마다 남긴다. 없으면 TOOL_STARTED 를 남기지 않던 옛 서버가 하던 답이다.
RUN_STARTED = "run.started"
TOOL_STARTED = "tool.started"
TOOL_EXECUTED = "tool.executed"
# 그 툴이 로그인 카드의 답을 기다리는지. 기다리는 동안에는 아무것도 하지 않았다.
TOOL_WAITS = "tool.waits"
# 사용자가 답을 멈추라고 했다.
STOP_ASKED = "run.stop_asked"
# 예약 실행의 태스크가 어느 스케줄의 것인지 남긴다.
SCHEDULE_STARTED = "schedule.started"
# 예약 실행이 기다리지 않고 남긴 승인 카드의 태스크에, 어느 스케줄의 어느 실행이 남겼는지 적는다.
CARD_LEFT = "schedule.card_left"
CARD_NOT_ASKED = "schedule.card_not_asked"

CUT_OFF = "하는 도중에 서버가 꺼져 됐는지 알 수 없습니다"
KEPT = (
    "적어 두었고, 아직 보내지 못했으면 저절로 다시 보냅니다. 또 요청하지 마세요. 아직 고쳐진 것은 없으니 고쳤다고 하지 말고, "
    "무엇을 요청했는지만 짧게 답하세요."
)
_FILE_ID = re.compile(r"\bfile_\w+")
_JOB_ID = re.compile(r"\bjob_id: (task_\w+)")


@dataclass(frozen=True)
class EarlierWork:
    """끊기기 전에 이 부탁으로 한 일."""

    # 바꾼 일, 됐는지 모르는 일, 그 일을 한 툴이 하지 못한 일, 승인받았지만 하지 못한 일, 사용자가 승인하지 않은 일.
    # 읽기만 한 것과, 승인 없이 부른 툴이 하지 못하기만 한 것은 다시 하면 되므로 넣지 않는다.
    outcomes: tuple[ToolOutcome, ...] = ()
    # 이어서 답할 때 부르지 못하게 할 툴
    used: frozenset[str] = frozenset()
    # 승인받은 일의 승인 카드에 보인 글 (승인 id 로 찾는다)
    summaries: dict[str, str] = field(default_factory=dict)
    # 만들었지만 아직 답에 붙이지 못한 파일
    files: tuple[s.FileInfo, ...] = ()
    # 그 가운데 웹사이트에서 내려받은 것의 이름
    downloaded: tuple[str, ...] = ()
    # 맡긴 일이나 그림, 영상이 서버와 함께 멈췄는지
    lost_job: bool = False
    # 받지 못한 영상의 돈이 나갔을 수 있는지
    paid_video: bool = False
    # 웹페이지 같은 외부 글을 읽었는지
    read_untrusted: bool = False
    # 카드의 답을 기다리다 끊겨, 하지 않은 것이 분명한 툴
    waited: str = ""
    # 답을 만들기 시작한 횟수
    runs: int = 0
    # 사용자가 보낸 글, 답을 기다리다 이어서 보내 이 답이 이어받은 글, 저장까지 했지만 끝났다고 적지 못한 답
    request: s.ChatMessage | None = None
    more: tuple[s.ChatMessage, ...] = ()
    answer: s.ChatMessage | None = None
    # 예약 실행이면 스케줄의 id 와, 사용자가 "지금 실행"을 눌렀는지
    schedule: tuple[str, bool] | None = None
    # 조건부 알림의 조건을 확인한 결과로 툴이 돌려준 글
    condition: str = ""

    @property
    def changed(self) -> frozenset[str]:
        return frozenset(o.name for o in self.outcomes if o.ok and o.changed)

    @property
    def unsure(self) -> bool:
        return any(o.changed and not o.ok for o in self.outcomes)

    @property
    def denied(self) -> dict[str, ToolOutcome]:
        """사용자가 승인하지 않은 일. 카드만 남긴 툴로는 다른 일을 또 물을 수 있어 넣지 않는다."""
        return {o.name: o for o in self.outcomes if o.denied and not o.waiting}

    def did(self, tools: ToolRegistry) -> str:
        """한 일의 이름."""
        return _titles(tools, (o for o in self.outcomes if o.ok))

    def doubtful(self, tools: ToolRegistry) -> str:
        """됐는지 모르는 일의 이름."""
        return _titles(tools, (o for o in self.outcomes if o.changed and not o.ok))

    def failed(self, tools: ToolRegistry) -> str:
        """하지 못한 일의 이름."""
        return _titles(tools, (o for o in self.outcomes if not (o.ok or o.changed or o.denied)))

    def note(self, tools: ToolRegistry) -> str:
        """이어서 답할 모델에 서버가 알리는 사실. 툴이 돌려준 글은 넣지 않는다."""
        lines = [
            "[이어서 답하기] 이 부탁에 답하는 도중에 서버가 다시 시작됐다. 처음부터 다시 답한다. 서버 이야기는 답에 "
            "적지 않는다."
        ]
        if did := self.did(tools):
            lines.append(
                f"- 이미 한 일: {did}. 결과는 사용자 메시지 끝의 '{TOOL_HISTORY_NAME}' 에 있다. 다시 하지 않고, 한 "
                "일로 적는다."
            )
        if doubtful := self.doubtful(tools):
            lines.append(
                f"- 됐는지 모르는 일: {doubtful}. 이미 됐을 수 있어 다시 하지 않는다. 됐는지 확인하지 못했으니 직접 "
                "확인해 보고, 안 됐으면 다시 말해 달라고 첫 문장에 적는다."
            )
        if failed := self.failed(tools):
            lines.append(f"- 해 봤지만 하지 못한 일: {failed}. 그 뒤에 다시 해서 된 것이 아니면 못 했다고 적는다.")
        if self.used:
            lines.append(
                "- 위의 일을 한 툴은 이번 답에서 다시 쓸 수 없다. 그 툴로 할 일이 남았으면 그것은 못 했다고 적는다."
            )
        if self.lost_job:
            lines.append(
                "- 뒤에서 하던 일은 서버와 함께 멈췄고 결과가 오지 않는다. 하고 있다고 적지 말고, 멈췄으니 다시 "
                "부탁해 달라고 적는다."
            )
        if self.paid_video:
            lines.append(
                "- 뒤에서 만들던 영상은 받지 못했다. 이미 맡겨져 돈이 나갔을 수 있어 이번 달에 쓴 돈으로 세었다고 적는다. "
                "만들고 있다고 적거나 다시 부탁하라고 하지 않는다."
            )
        return "\n".join(lines)

    def records(self, tools: ToolRegistry) -> list[str]:
        """모델에 참고 자료로 보일, 한 일과 하지 못한 일의 결과."""
        return [
            ": ".join(
                filter(
                    None,
                    [
                        tools.title(o.name) + ("" if o.ok or o.changed else " (하지 못함)"),
                        self.summaries.get(o.approval_id or ""),
                        o.content,
                    ],
                )
            )
            for o in self.outcomes
            if not o.denied
        ]


def _titles(tools: ToolRegistry, outcomes: Iterable[ToolOutcome]) -> str:
    counts: dict[str, int] = {}
    for outcome in outcomes:
        title = tools.title(outcome.name)
        counts[title] = counts.get(title, 0) + 1
    return ", ".join(f"{title} {n}번" if n > 1 else title for title, n in counts.items())


async def earlier_work(
    store: Store, tools: ToolRegistry, task_id: str, *, hidden_until: datetime | None = None
) -> EarlierWork:
    """hidden_until 까지 남긴 툴 결과에는 가릴 수 없게 된 볼트 값이 있을 수 있어 내용을 뺀다."""
    messages = await store.list_task_messages(task_id)
    contents: dict[str, deque[str]] = defaultdict(deque)
    for message in messages:
        if message.role == "tool":
            name, _, content = message.text.partition(": ")
            hidden = hidden_until is not None and message.created_at <= hidden_until
            contents[name].append("" if hidden else content)

    outcomes: list[ToolOutcome] = []
    recorded: set[str | None] = set()
    schedule: tuple[str, bool] | None = None
    condition = ""
    runs = 0
    # 툴은 하나씩 부르므로, 끝난 기록이 없는 것은 서버가 꺼질 때 하던 하나뿐이다.
    running = waited = ""
    waits = False
    # 마지막 실행도 여기서 끊겼다.
    for action, detail in [*await store.task_log(task_id), (RUN_STARTED, {})]:
        name = str(detail.get("tool_name", ""))
        if action == SCHEDULE_STARTED:
            schedule = str(detail["schedule_id"]), bool(detail.get("manual"))
        elif action == TOOL_STARTED:
            running, waits = name, False
        elif action == TOOL_WAITS:
            waits = bool(detail["waits"])
        elif action == RUN_STARTED:
            runs += 1
            waited = running if waits else ""
            # 만들다 만 파일은 사용자에게 보이지 않으므로 다시 만들어도 된다.
            if running and not waits and running not in (*FILE_TOOLS, DRIVE_ATTACH):
                outcomes.append(ToolOutcome(running, False, CUT_OFF, changed=True))
            running = ""
        elif action == TOOL_EXECUTED:
            running, waits = "", False
            if detail.get("unasked"):
                continue  # 하지도 묻지도 않았으므로 이어서 답할 때 다시 부르면 된다
            condition = detail.get("condition", condition)
            ok, approval_id = bool(detail.get("ok")), detail.get("approval_id")
            recorded.add(approval_id)
            outcomes.append(
                ToolOutcome(
                    name,
                    ok,
                    contents[name].popleft() if contents[name] else "",
                    approval_id,
                    denied=bool(detail.get("denied")),
                    waiting=bool(detail.get("waiting")),
                    changed=bool(detail.get("changed", ok and approval_id)),
                    files=tuple(detail.get("files", ())),
                )
            )
    approvals = [a for a in await store.list_approvals() if a.task_id == task_id]
    for approval in approvals:
        # 실행하고 나서 기록하기 전에 꺼졌거나 사용자가 멈췄다.
        if approval.id in recorded or approval.execution is None:
            continue
        kept = await was_kept(store, approval)
        ok, failed = kept or approval.execution == "succeeded", approval.execution == "failed"
        changed = not failed and (not ok or _acts(tools, approval.tool_name))
        content = KEPT if kept else "" if ok or failed else CUT_OFF
        outcomes.append(ToolOutcome(approval.tool_name, ok, content, approval.id, changed=changed))

    files: list[s.FileInfo] = []
    downloaded: tuple[str, ...] = ()
    lost_job = paid_video = False
    for outcome in list(outcomes):
        if outcome.name in FILE_TOOLS and outcome.ok:
            found = _FILE_ID.search(outcome.content)
            file = await store.get_file(found[0]) if found else None
            if file is not None:
                files.append(file.info)
            else:
                # 답에 붙일 수 없으므로 다시 만들게 한다.
                outcomes.remove(outcome)
        elif (tool := tools.get(outcome.name)) is not None and (tool.returns_screen or outcome.name == DRIVE_ATTACH):
            # 웹사이트나 드라이브에서 내려받은 파일. 열어 둔 페이지는 서버와 함께 사라져 다시 받지 못하므로 받은 것을 붙인다.
            received = [file.info for id_ in outcome.files if (file := await store.get_file(id_))]
            files += received
            downloaded += tuple(info.name for info in received)
        if outcome.name in (START_JOB, CHANGE_JOB, *MEDIA_TOOLS) and outcome.ok:
            found = _JOB_ID.search(outcome.content)
            if found is None and outcome.name == CHANGE_JOB:
                continue  # 먼저 끝난 일이라 전하지 않았다
            job = await store.get_task(found[1]) if found else None
            if job is None or job.status is s.TaskStatus.FAILED:
                paid = job is not None and await may_have_paid(store, job.id)
                lost_job, paid_video = lost_job or not paid, paid_video or paid
    used = {
        o.name
        for o in outcomes
        if o.changed or (o.ok and _acts(tools, o.name) and not _only_opened(tools, o))
    }
    kept = [
        # 하려던 것(target)은 적어 두지 않아 알 수 없다.
        replace(o, target="" if o.name in used else None)
        for o in outcomes
        if o.name in used or o.denied or (o.approval_id and not o.ok)
    ]
    return EarlierWork(
        outcomes=tuple(kept),
        used=frozenset(used),
        summaries={a.id: a.summary for a in approvals},
        files=tuple(files),
        downloaded=downloaded,
        lost_job=lost_job,
        paid_video=paid_video,
        read_untrusted=any(tools.returns_untrusted(o.name) for o in outcomes if o.ok),
        waited=waited,
        runs=runs - 1,
        request=next((m for m in messages if m.role == "user" and m.task_id == task_id), None),
        more=tuple(m for m in messages if m.role == "user" and m.task_id != task_id),
        answer=next((m for m in messages if m.role == "assistant"), None),
        schedule=schedule,
        condition=condition,
    )


async def was_kept(store: Store, approval: s.Approval) -> bool:
    """개선 요청을 적은 뒤에 끊겼는지. 적어 둔 것은 서버가 저절로 보내므로 됐는지 모르는 일이 아니다."""
    if approval.tool_name != IMPROVE or approval.execution == "failed":
        return False
    return any(
        item.created_at >= approval.created_at
        and all(getattr(item, name) == approval.arguments.get(name) for name in ("kind", "title", "body"))
        for item in await store.list_improvements()
    )


async def schedule_of(store: Store, task_id: str) -> str | None:
    """예약 실행의 태스크면 그 스케줄의 id."""
    log = await store.task_log(task_id)
    return next((str(d["schedule_id"]) for action, d in log if action == SCHEDULE_STARTED), None)


async def stop_asked(store: Store, task_id: str) -> bool:
    return any(action == STOP_ASKED for action, _ in await store.task_log(task_id))


async def left_by(store: Store, task_id: str) -> dict[str, str] | None:
    """예약 실행이 남긴 승인 카드의 태스크면 그 스케줄(schedule_id)과 실행(run)."""
    return next((d for action, d in await store.task_log(task_id) if action == CARD_LEFT), None)


def _acts(tools: ToolRegistry, name: str) -> bool:
    tool = tools.get(name)
    return tool is not None and not repeatable(tool)


def _only_opened(tools: ToolRegistry, outcome: ToolOutcome) -> bool:
    """승인 없이 페이지를 연 것인지. 서버가 꺼지면 열어 둔 페이지도 닫히므로 다시 열 수 있어야 한다."""
    tool = tools.get(outcome.name)
    return tool is not None and tool.url_argument is not None and outcome.approval_id is None

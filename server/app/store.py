"""런타임 저장소.

`Store` 인터페이스의 구현은 둘이다. `InMemoryStore` 는 개발·데모용이라 재시작하면
데이터가 사라지고, `postgres_store.PostgresStore` 는 db/init.sql 스키마에 영속화한다.
"""
from __future__ import annotations

import re
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import uuid4

from . import schemas as s
from .files import UNSENT_FILE_TTL, FileNotAttachable, FileRecord
from .finding import without_receipt
from .scheduler import compute_next_run_at, ensure_utc

if TYPE_CHECKING:
    from .connectors import ConnectionRecord
    from .vault import VaultRecord


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


def rule_action(before: s.Rule | None, after: s.Rule | None) -> str:
    """규칙 하나를 바꾼 것의 감사 로그 이름."""
    if after is None:
        return "rule.deleted"
    return "rule.updated" if before is not None else "rule.created"


# 대화에 남은 말과 답을 더는 따르지 말라고 알릴 규칙의 수
MAX_ENDED_RULES = 10


def with_ended(
    ended: list[s.Rule], before: dict[str, s.Rule | None], changes: dict[str, s.Rule | None]
) -> list[s.Rule]:
    """ended 에 changes 로 더는 지키지 않게 된 규칙을 더하고, 다시 지키게 된 것을 뺀다. updated_at 은 그만 지키게 된 때이다."""
    kept = {rule.instruction for rule in changes.values() if rule is not None and rule.enabled}
    gone = [
        rule.model_copy(update={"said": "", "enabled": False, "updated_at": utcnow()})
        for rule in before.values()
        if rule is not None and rule.enabled and rule.instruction not in kept
    ]
    known = kept | {rule.instruction for rule in gone}
    return [*gone, *(rule for rule in ended if rule.instruction not in known)][:MAX_ENDED_RULES]


# 대화 목록 제목은 첫 사용자 메시지를 한 줄로 줄여 이 길이까지만 쓴다.
CONVERSATION_TITLE_MAX_CHARS = 60


def conversation_title_from(text: str | None) -> str | None:
    """대화 목록에 보여 줄 제목: 첫 사용자 메시지의 공백을 한 칸으로 줄여 쓴다."""
    if not text:
        return None
    title = " ".join(text.split())
    if not title:
        return None
    return title[:CONVERSATION_TITLE_MAX_CHARS]


@dataclass(frozen=True)
class ChatRequestRecord:
    """(conversation_id, client_message_id) 로 한 번만 접수한 채팅 요청의 기록."""

    conversation_id: str
    client_message_id: str
    message_id: str
    task_id: str
    run_id: str
    created_at: datetime


@dataclass
class _MemoryConversation:
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class ToolUsage:
    name: str
    ok: int
    failed: int
    last_at: datetime


# 사용자와의 대화는 하나로 이어진다. 앱은 늘 이 대화를 연다.
MAIN_CONVERSATION_ID = "conv_main"
# 스케줄이 실행한 태스크의 제목 앞에 붙는다.
SCHEDULE_TITLE = "[스케줄] "


@dataclass(frozen=True)
class ConversationNotes:
    """긴 대화를 줄여 둔 것. 각 시각까지의 메시지는 이미 요약했거나 기억을 골랐다."""

    summary: str = ""
    summarized_until: datetime | None = None
    learned_until: datetime | None = None


DELETED_TITLE = "지운 대화"
# 기억에 적힌 사실과 그때
Dated = tuple[str, datetime]


@dataclass(frozen=True)
class DeletedConversation:
    """delete_conversation 이 지운 메시지·첨부 파일 건수 (감사 로그에는 건수만 남긴다)."""

    messages: int
    files: int


@dataclass(frozen=True)
class Improvement:
    """코드를 바꿔야 하는 개선 요청 하나."""

    id: str
    kind: str
    # 승인 카드에 보인 글. 이것만 밖으로 나간다.
    title: str
    body: str
    # 어느 말에서 나왔는지. 밖으로 보내지 않는다.
    message_id: str | None
    created_at: datetime
    updated_at: datetime
    # requested, 받는 쪽이 알리거나 GitHub 에서 본 상태(schemas.ImprovementUpdate), 보내지 못한 상태(improvements.UNSENT)
    status: str = "requested"
    # 받는 쪽이 요청을 받은 때. 비어 있으면 다시 보낸다.
    sent_at: datetime | None = None
    # 받는 쪽이 지금 상태에 붙인 한 줄. 다른 사람이 쓴 글로 다룬다.
    note: str = ""
    issue_url: str | None = None
    pr_url: str | None = None


# 더 보내거나 볼 것이 없는 상태
IMPROVEMENT_FINISHED = ("refused", "unreachable", "shipped", "declined", "reverted")
# update_improvement 가 바꿀 수 있는 필드
IMPROVEMENT_FIELDS = {"status", "sent_at", "note", "issue_url", "pr_url"}


class ConversationBusy(RuntimeError):
    """끝나지 않은 태스크나 대기 중인 승인이 있어 대화를 지우지 않았다."""


class ApprovalNotFound(KeyError):
    pass


class ApprovalAlreadyDecided(RuntimeError):
    pass


class ApprovalExpired(ApprovalAlreadyDecided):
    """결정 시점에 이미 expires_at 이 지난 승인. 만료로 기록하고 실행하지 않는다."""


class CursorNotFound(ValueError):
    pass


class ScheduleNotFound(KeyError):
    pass


# update_schedule 이 바꿀 수 있는 필드
SCHEDULE_FIELDS = {
    "title",
    "prompt",
    "schedule_type",
    "run_at",
    "interval_seconds",
    "daily_time",
    "weekdays",
    "month_day",
    "timezone",
    "enabled",
    "next_run_at",
    "last_run_at",
    "last_status",
    "last_result",
    "silent_if_unchanged",
    "condition",
    "stop_when_met",
    "condition_met",
    "check_failing",
}

AUDITED_TASK_STATUSES = {
    s.TaskStatus.RUNNING: "task.started",
    s.TaskStatus.COMPLETED: "task.completed",
    s.TaskStatus.FAILED: "task.failed",
    s.TaskStatus.CANCELED: "task.canceled",
}


class Store(Protocol):
    async def open(self) -> None: ...

    async def close(self) -> None: ...

    async def check(self) -> str:
        """연결을 확인하고 상태 설명을 돌려준다. 사용할 수 없으면 예외를 던진다."""
        ...

    def atomic(self) -> AbstractAsyncContextManager[None]:
        """이 안에서 저장한 것은 모두 남거나 하나도 남지 않는다.

        안에서 다른 태스크를 띄우거나 저장소가 아닌 것을 기다리지 않는다.
        """
        ...

    async def ensure_conversation(self, conversation_id: str | None) -> str: ...

    async def merge_conversations(self, conversation_id: str) -> int:
        """다른 대화를 모두 이 대화로 합치고 합친 개수를 돌려준다. 메시지 순서는 보낸 시각을 따른다.

        이 대화가 없으면 만든다. 도중에 실패하면 아무것도 바뀌지 않는다. 스케줄 실행이 만든 대화의 첫 글은
        스케줄이 스스로 보낸 지시, 맡긴 일의 첫 글은 모델이 쓴 지시라서 옮기지 않고, 나머지는 모두 옮긴다.
        """
        ...

    async def was_merged(self, conversation_id: str) -> bool:
        """merge_conversations 가 다른 대화로 합쳐 없앤 대화인지."""
        ...

    async def move_task_messages(self, task_id: str, conversation_id: str) -> None:
        """따로 돌린 작업의 답과 툴 기록을 이 대화로 옮긴다. 작업을 시킨 글은 옮기지 않는다."""
        ...

    async def delete_conversation(
        self, conversation_id: str, *, actor: str = "user", only_idle: bool = False
    ) -> DeletedConversation | None:
        """대화와 메시지·첨부 파일을 지운다. 없는 대화면 None.

        only_idle 이면 끝나지 않은 태스크나 대기 중인 승인이 있을 때 아무것도 지우지 않고
        ConversationBusy 를 던진다. 확인과 지우기 사이에 받은 말이 함께 지워지지 않는다.

        태스크는 남기고 conversation_id 연결만 끊는다. 사용자가 지우면 태스크와 승인에 옮겨 적힌
        질문, 답, 인자를 비우고 그 대화의 알림을 지운다. 종류, 상태, 시각은 이력으로 남는다.
        알릴 것이 없던 예약 실행을 정리할 때(actor="system")는 결과를 남긴다.
        지운 건수는 감사 로그 `conversation.deleted` 에 개인정보 없이 건수만 남긴다.
        """
        ...

    async def export_conversation(self, conversation_id: str) -> list[s.ChatMessage]:
        """한 대화의 모든 메시지를 시간순(오래된 순)으로, 첨부 메타데이터와 함께 돌려준다.

        list_messages 의 페이지 제한과 달리 대화 전체를 돌려준다. 첨부는 FileInfo
        메타데이터만 담고 본문은 담지 않는다.
        """
        ...

    async def list_conversations(self, limit: int = 50) -> list[s.Conversation]:
        """최근에 메시지가 오간 대화부터 (updated_at 내림차순) 돌려준다."""
        ...

    async def get_conversation(self, conversation_id: str) -> s.Conversation | None: ...

    async def claim_chat_request(
        self,
        conversation_id: str,
        client_message_id: str,
        *,
        message_id: str,
        task_id: str,
        run_id: str,
        text: str,
        title: str | None,
        file_ids: list[str] | None = None,
        reply_to_message_id: str | None = None,
    ) -> tuple[ChatRequestRecord, bool]:
        """같은 (conversation_id, client_message_id) 를 한 번만 접수한다.

        처음 보는 id 면 사용자 메시지와 queued 태스크를 함께 만들고 (record, True) 를
        돌려준다. 이미 접수된 id 면 아무것도 만들지 않고 기존 record 와 False 를 돌려준다.
        대화는 먼저 ensure_conversation 으로 만들어 두어야 한다.
        file_ids 중 없거나 이미 붙은 것이 있으면 아무것도 남기지 않고 FileNotAttachable 을 던진다.
        """
        ...

    async def add_file(self, file: FileRecord) -> None:
        """아직 메시지에 붙지 않은 파일을 저장한다. 하루 넘게 보내지 않은 파일은 이때 지운다."""
        ...

    async def get_file(self, file_id: str) -> FileRecord | None: ...

    async def list_message_files(self, message_id: str) -> list[FileRecord]:
        """메시지에 붙은 파일을 붙인 순서로, 내용까지 돌려준다."""
        ...

    async def search_files(
        self, words: list[str], limit: int = 20
    ) -> list[tuple[s.FileInfo, str]]:
        """메시지에 붙은 파일을 최근 것부터, 그때 주고받은 말과 함께 돌려준다.

        words 가 있으면 이름, 파일의 글, 그때의 말 어딘가에 모두 들어 있는 것만 찾는다.
        """
        ...

    async def add_message(
        self,
        conversation_id: str,
        role: str,
        text: str,
        *,
        task_id: str | None = None,
        message_id: str | None = None,
        file_ids: list[str] | None = None,
        reply_to_message_id: str | None = None,
    ) -> s.ChatMessage: ...

    async def get_message(self, message_id: str) -> s.ChatMessage | None:
        """메시지 하나. 첨부는 담지 않는다."""
        ...

    async def answer_with(self, message_id: str, task_id: str) -> None:
        """이 말에는 하던 답(task_id)이 함께 답한다고 적는다."""
        ...

    async def list_messages(
        self,
        conversation_id: str,
        limit: int = 100,
        cursor: str | None = None,
        *,
        after: datetime | None = None,
        oldest: bool = False,
    ) -> tuple[list[s.ChatMessage], str | None]:
        """최신 limit 건을 오래된 순으로 돌려준다. cursor 를 주면 그 메시지보다 오래된 것만 본다.

        after 를 주면 그 시각보다 뒤에 온 것만 본다. oldest 면 최신이 아니라 오래된 쪽 limit 건을 돌려준다.
        """
        ...

    async def list_task_messages(self, task_id: str) -> list[s.ChatMessage]:
        """그 태스크의 사용자 글, 툴 기록, 답을 오래된 순으로 돌려준다. 첨부는 담지 않는다.

        다른 태스크로 온 말이라도 이 태스크가 이어받아 답하는 것이면(answer_with) 함께 돌려준다.
        """
        ...

    async def get_notes(self, conversation_id: str) -> ConversationNotes: ...

    async def save_notes(self, conversation_id: str, **fields: Any) -> None:
        """ConversationNotes 에서 적은 항목만 바꾼다."""
        ...

    async def create_task(
        self, *, kind: str, conversation_id: str | None = None, title: str | None = None
    ) -> s.Task: ...

    async def get_task(self, task_id: str, *, lock: bool = False) -> s.Task | None:
        """lock 이면 atomic() 이 끝날 때까지 다른 곳에서 이 태스크를 바꾸지 못한다."""
        ...

    async def update_task(self, task_id: str, **fields: Any) -> s.Task: ...

    async def list_tasks(
        self, status: s.TaskStatus | None = None, limit: int = 50, *, kind: str | None = None
    ) -> list[s.Task]: ...

    async def list_unfinished_tasks(self) -> list[s.Task]: ...

    async def list_jobs(self, limit: int) -> list[tuple[s.Task, str | None]]:
        """맡긴 일과, 대화에 남긴 그 결과의 글 id. 끝나지 않은 일이 먼저이고, 그 안에서는 최근에 바뀐 것부터다.
        맡긴 대화를 지운 일은 뺀다."""
        ...

    async def create_approval(
        self,
        *,
        approval_id: str,
        task_id: str,
        conversation_id: str | None,
        tool_name: str,
        summary: str,
        risk: s.RiskLevel,
        arguments: dict[str, Any],
        ttl_seconds: int,
        card: s.ApprovalCard | None = None,
    ) -> s.Approval:
        """승인 요청을 만들고 태스크를 waiting_approval 로 함께 바꾼다.

        태스크의 제목은 승인 요약이 된다. 맡긴 일(background)과 스케줄은 무엇의 실행인지 알 수 있게 그대로 둔다.
        """
        ...

    async def get_approval(self, approval_id: str) -> s.Approval: ...

    async def list_approvals(
        self, status: s.ApprovalStatus | None = None, *, execution: str | None = None
    ) -> list[s.Approval]: ...

    async def decide_approval(
        self, approval_id: str, decision: str, note: str | None = None
    ) -> s.Approval: ...

    async def expire_approval(self, approval_id: str) -> s.Approval | None:
        """TTL 만료를 기록한다. 이미 결정된 승인은 건드리지 않고 None을 돌려준다."""
        ...

    async def start_execution(self, approval_id: str) -> s.Approval | None:
        """승인된 작업의 실행 시작을 원자적으로 기록한다. 승인되지 않았거나 이미 시작했으면 None."""
        ...

    async def finish_execution(
        self, approval_id: str, outcome: Literal["succeeded", "failed", "unknown"]
    ) -> None:
        """시작한 실행의 결과를 기록한다. 이미 결과가 있으면 바꾸지 않는다."""
        ...

    async def settle_approval(
        self, approval_id: str, settled: Literal["done", "not_done", "redone"]
    ) -> s.Approval | None:
        """결과를 모르는 일을 매듭짓는다. 모르는 일이 아니거나 이미 매듭지었으면 None."""
        ...

    async def register_device(self, req: s.DeviceRegisterRequest) -> s.DeviceRegisterResponse: ...

    async def list_device_ids(self) -> list[str]: ...

    async def sync_device_notifications(
        self, device_id: str, req: s.DeviceNotificationSyncRequest
    ) -> tuple[int, int, str]:
        """기기에서 올라온 알림을 저장한다. 같은 notification_id는 중복으로 버린다."""
        ...

    async def add_outbox(
        self,
        device_id: str,
        *,
        kind: str,
        title: str,
        body: str,
        approval_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> s.OutboxNotification: ...

    async def list_outbox(
        self, device_id: str, since_id: str | None = None, limit: int = 50
    ) -> tuple[list[s.OutboxNotification], str | None]: ...

    async def add_vault_record(self, record: VaultRecord) -> None: ...

    async def get_vault_record(self, item_id: str) -> VaultRecord | None: ...

    async def list_vault_records(self) -> list[VaultRecord]: ...

    async def update_vault_record(self, record: VaultRecord) -> bool:
        """값과 필드 이름만 바꾼다. 그사이 지웠으면 False."""
        ...

    async def delete_vault_record(self, item_id: str) -> bool: ...

    async def save_connection(self, record: ConnectionRecord) -> None: ...

    async def get_connection(self, name: str) -> ConnectionRecord | None: ...

    async def delete_connection(self, name: str) -> None: ...

    async def add_audit(
        self, actor: str, action: str, target: str, detail: dict[str, Any]
    ) -> None: ...

    async def list_audit(self) -> list[dict[str, Any]]: ...

    async def changed_anything(self, task_id: str) -> bool:
        """그 태스크에서 등록, 전송, 저장처럼 무언가를 바꾼 툴이 성공했는지 감사 로그에서 찾는다."""
        ...

    async def task_log(self, task_id: str) -> list[tuple[str, dict[str, Any]]]:
        """그 태스크의 감사 로그를 (action, detail) 로, 남긴 순서대로 돌려준다."""
        ...

    async def was_recorded(self, action: str) -> bool:
        """감사 로그에 그 일이 한 번이라도 있는지."""
        ...

    async def list_audit_since(
        self, since: datetime, *actions: str
    ) -> list[tuple[str, str, dict[str, Any], datetime]]:
        """그때부터 감사 로그에 남은 그 일들의 (action, target, detail, 남긴 시각). 오래된 것부터."""
        ...

    async def tool_usage(self) -> list[ToolUsage]:
        """툴마다 실행한 횟수. 많이 쓴 순서."""
        ...

    async def list_vault_injections(self) -> list[tuple[str, str, datetime]]:
        """감사 로그에 남은 (볼트 항목 id, 필드, 마지막으로 입력한 시각). 지운 항목도 들어 있다."""
        ...

    # --- 장기 기억 ---

    async def add_memory(
        self, content: str, *, actor: str = "user", said_at: datetime | None = None
    ) -> s.Memory:
        """said_at 은 사용자가 그 말을 한 때이다. 나중에 정리하면서 저장할 때 적는다."""
        ...

    async def list_memories(self) -> list[s.Memory]:
        """최근에 저장하거나 고친 것부터 돌려준다."""
        ...

    async def update_memory(
        self,
        memory_id: str,
        content: str,
        *,
        actor: str = "user",
        said_at: datetime | None = None,
        unchanged_since: datetime | None = None,
        gone: Sequence[Dated] = (),
        still: Sequence[Dated] = (),
        forget_previous: bool = False,
    ) -> s.Memory | None:
        """없는 기억이면 None. unchanged_since 를 주면 updated_at 이 그대로일 때만 고친다.

        gone 은 이제 맞지 않는 옛 사실과 바뀐 때이고 previous 에 더한다. forget_previous 면 전에 남긴 것은 지우고 gone 만
        남긴다. still 은 함께 적혀 있던, 아직 맞는 사실과 그 말을 한 때이고 기억 하나씩으로 남는다. 고치는 것과 한 번에
        저장한다.
        """
        ...

    async def delete_memory(
        self, memory_id: str, *, content: str | None = None, actor: str = "user"
    ) -> bool:
        """content 를 주면 저장된 글이 그것과 같을 때만 지운다. 확인과 삭제는 한 번에 한다."""
        ...

    # --- 답하는 방식의 규칙 ---

    async def list_rules(self) -> list[s.Rule]:
        """켠 것과 끈 것 모두. 최근에 저장하거나 바꾼 것부터 돌려준다."""
        ...

    async def change_rules(
        self, changes: dict[str, s.Rule | None], *, actor: str = "user"
    ) -> None:
        """규칙 id 마다 새 모습으로 바꾸고, None 이면 지운다. 되돌릴 수 있게 바꾸기 전 모습을 남긴다."""
        ...

    async def rules_before(self) -> dict[str, s.Rule | None]:
        """마지막 change_rules 가 바꾸기 전의 모습. 그대로 change_rules 에 넣으면 되돌아간다."""
        ...

    async def ended_rules(self) -> list[s.Rule]:
        """끄거나 지우거나 고쳐서 더는 지키지 않는 규칙의 글. 최근 것부터이고 updated_at 은 그만 지키게 된 때이다."""
        ...

    async def search_messages(
        self, terms: list[str], *, exclude_id: str | None = None, limit: int = 8
    ) -> list[s.ChatMessage]:
        """모든 대화의 사용자·비서 메시지에서 소문자 terms 를 많이 담은 것부터, 최신순으로 찾는다.

        빈 글자는 어디에나 들어 있으므로 terms 가 [""] 이면 모든 메시지를 최신순으로 돌려준다.
        """
        ...

    async def find_messages(
        self, conversation_id: str, patterns: list[str], *, limit: int, cursor: str | None = None
    ) -> tuple[list[s.ChatMessage], str | None]:
        """patterns(finding.patterns)에 모두 맞는 사용자·비서 메시지를 새것부터, 이어 읽을 자리와 함께 돌려준다.

        비서의 글은 실행 기록을 빼고 찾고, 뺀 글로 돌려준다. 첨부는 담지 않는다.
        """
        ...

    async def list_shared_files(
        self,
        conversation_id: str,
        kinds: list[str],
        *,
        limit: int,
        cursor: str | None = None,
    ) -> tuple[list[s.SharedFile], str | None]:
        """대화에서 주고받은 파일을 새것부터, 이어 읽을 자리와 함께 돌려준다. 툴 기록에 붙은 것은 뺀다."""
        ...

    # --- 개선 요청 ---

    async def add_improvement(
        self, *, kind: str, title: str, body: str, message_id: str | None = None
    ) -> Improvement: ...

    async def get_improvement(
        self, improvement_id: str, *, lock: bool = False
    ) -> Improvement | None:
        """lock 이면 atomic() 이 끝날 때까지 다른 곳에서 이 요청을 바꾸지 못한다."""
        ...

    async def list_improvements(
        self, *, unfinished: bool = False, limit: int = 20
    ) -> list[Improvement]:
        """최근에 적은 것부터 돌려준다. unfinished 면 IMPROVEMENT_FINISHED 가 아닌 것만 본다."""
        ...

    async def update_improvement(self, improvement_id: str, **fields: Any) -> Improvement: ...

    # --- 스케줄러 ---

    async def create_schedule(
        self,
        *,
        title: str,
        prompt: str,
        schedule_type: s.ScheduleType,
        run_at: datetime | None = None,
        interval_seconds: int | None = None,
        daily_time: str | None = None,
        weekdays: list[int] | None = None,
        month_day: int | None = None,
        timezone: str = "Asia/Seoul",
        enabled: bool = True,
        silent_if_unchanged: bool = False,
        condition: str | None = None,
        stop_when_met: bool = False,
    ) -> s.Schedule:
        """스케줄을 만든다. 활성이면 지금 기준 다음 실행 시각(next_run_at)을 계산해 둔다."""
        ...

    async def get_schedule(self, schedule_id: str, *, lock: bool = False) -> s.Schedule:
        """lock 이면 atomic() 이 끝날 때까지 다른 곳에서 이 스케줄을 바꾸지 못한다."""
        ...

    async def list_schedules(self) -> list[s.Schedule]: ...

    async def update_schedule(self, schedule_id: str, **fields: Any) -> s.Schedule: ...

    async def delete_schedule(self, schedule_id: str) -> None: ...

    async def claim_due_schedule(self, now: datetime) -> s.Schedule | None:
        """next_run_at <= now 인 활성 스케줄 하나를 원자적으로 클레임하고 다음 실행을 예약한다.

        클레임과 동시에 다음 next_run_at 을 저장하고(once 는 enabled=False, next_run_at=None),
        last_run_at=now, last_status='running' 으로 바꾼다. 실행할 스케줄이 없으면 None.
        """
        ...

    async def finish_schedule_run(
        self,
        schedule_id: str,
        *,
        status: Literal["completed", "failed"],
        result: str | None = None,
        last_run_at: datetime | None = None,
        condition_met: bool | None = None,
        check_failing: bool = False,
        stop: bool = False,
    ) -> s.Schedule | None:
        """실행 결과를 기록한다. 없어진 스케줄은 None.

        result, condition_met 이 None 이면 지난 값을 유지한다. stop 이면 스케줄을 끈다.
        """
        ...


class InMemoryStore:
    def __init__(self) -> None:
        self.conversations: dict[str, _MemoryConversation] = {}
        self.chat_requests: dict[tuple[str, str], ChatRequestRecord] = {}
        self.messages: dict[str, s.ChatMessage] = {}
        self.messages_by_conversation: dict[str, list[str]] = {}
        self.notes: dict[str, ConversationNotes] = {}
        self.tasks: dict[str, s.Task] = {}
        self.approvals: dict[str, s.Approval] = {}
        self.devices: dict[str, s.DeviceRegisterResponse] = {}
        self.device_notifications: dict[str, list[s.DeviceNotificationItem]] = {}
        self.device_notification_ids: dict[str, set[str]] = {}
        self.outbox: list[s.OutboxNotification] = []
        self._outbox_seq = 0
        self.audit_log: list[dict[str, Any]] = []
        self.schedules: dict[str, s.Schedule] = {}
        self.vault: dict[str, VaultRecord] = {}
        self.connections: dict[str, ConnectionRecord] = {}
        self.memories: dict[str, s.Memory] = {}
        self.rules: dict[str, s.Rule] = {}
        self.rule_undo: dict[str, s.Rule | None] = {}
        self.rules_over: list[s.Rule] = []
        self.improvements: dict[str, Improvement] = {}
        self.files: dict[str, FileRecord] = {}

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def check(self) -> str:
        return "in-memory store"

    @asynccontextmanager
    async def atomic(self) -> AsyncIterator[None]:
        before = {name: deepcopy(kept) for name, kept in vars(self).items() if not callable(kept)}
        try:
            yield
        except BaseException:
            vars(self).update(before)
            raise

    def _audit(self, actor: str, action: str, target: str, detail: dict[str, Any]) -> None:
        self.audit_log.append(
            {
                "actor": actor,
                "action": action,
                "target": target,
                "detail": detail,
                "created_at": utcnow(),
            }
        )

    async def add_audit(
        self, actor: str, action: str, target: str, detail: dict[str, Any]
    ) -> None:
        self._audit(actor, action, target, detail)

    async def list_audit(self) -> list[dict[str, Any]]:
        return list(self.audit_log)

    async def changed_anything(self, task_id: str) -> bool:
        return any(
            entry["detail"].get("ok")
            and entry["detail"].get("changed", "approval_id" in entry["detail"])
            for entry in self.audit_log
            if entry["action"] == "tool.executed" and entry["target"] == task_id
        )

    async def task_log(self, task_id: str) -> list[tuple[str, dict[str, Any]]]:
        return [(e["action"], e["detail"]) for e in self.audit_log if e["target"] == task_id]

    async def was_recorded(self, action: str) -> bool:
        return any(entry["action"] == action for entry in self.audit_log)

    async def list_audit_since(
        self, since: datetime, *actions: str
    ) -> list[tuple[str, str, dict[str, Any], datetime]]:
        return [
            (entry["action"], entry["target"], entry["detail"], entry["created_at"])
            for entry in self.audit_log
            if entry["action"] in actions and entry["created_at"] >= since
        ]

    async def tool_usage(self) -> list[ToolUsage]:
        runs: dict[str, list[dict[str, Any]]] = {}
        for entry in self.audit_log:
            if entry["action"] == "tool.executed" and "denied" not in entry["detail"]:
                runs.setdefault(entry["detail"]["tool_name"], []).append(entry)
        usage = [
            ToolUsage(
                name,
                sum(bool(e["detail"].get("ok")) for e in entries),
                sum(not e["detail"].get("ok") for e in entries),
                max(e["created_at"] for e in entries),
            )
            for name, entries in runs.items()
        ]
        return sorted(usage, key=lambda u: (-u.ok - u.failed, u.name))

    async def list_vault_injections(self) -> list[tuple[str, str, datetime]]:
        latest = {
            (entry["target"], entry["detail"]["field"]): entry["created_at"]
            for entry in self.audit_log
            if entry["action"] == "vault.injected"
        }
        return [(item_id, field, at) for (item_id, field), at in sorted(latest.items())]

    async def list_vault_updates(self) -> dict[str, datetime]:
        return {
            entry["target"]: entry["created_at"]
            for entry in self.audit_log
            if entry["action"] == "vault.updated"
        }

    # --- 볼트 ---

    async def add_vault_record(self, record: VaultRecord) -> None:
        self.vault[record.id] = record
        self._audit("user", "vault.created", record.id, {"kind": record.kind})

    async def get_vault_record(self, item_id: str) -> VaultRecord | None:
        return self.vault.get(item_id)

    async def list_vault_records(self) -> list[VaultRecord]:
        return list(self.vault.values())

    async def update_vault_record(self, record: VaultRecord) -> bool:
        if record.id not in self.vault:
            return False
        self.vault[record.id] = record
        self._audit("user", "vault.updated", record.id, {})
        return True

    async def delete_vault_record(self, item_id: str) -> bool:
        if self.vault.pop(item_id, None) is None:
            return False
        self._audit("user", "vault.deleted", item_id, {})
        return True

    async def save_connection(self, record: ConnectionRecord) -> None:
        self.connections[record.name] = record
        self._audit("user", "connector.saved", record.name, {"scopes": record.scopes})

    async def get_connection(self, name: str) -> ConnectionRecord | None:
        return self.connections.get(name)

    async def delete_connection(self, name: str) -> None:
        if self.connections.pop(name, None) is not None:
            self._audit("user", "connector.deleted", name, {})

    # --- 장기 기억 ---

    async def add_memory(
        self, content: str, *, actor: str = "user", said_at: datetime | None = None
    ) -> s.Memory:
        now = said_at or utcnow()
        memory = s.Memory(id=new_id("mem"), content=content, created_at=now, updated_at=now)
        self.memories[memory.id] = memory
        self._audit(actor, "memory.created", memory.id, {})
        return memory

    async def list_memories(self) -> list[s.Memory]:
        return sorted(self.memories.values(), key=lambda m: (m.updated_at, m.id), reverse=True)

    async def update_memory(
        self,
        memory_id: str,
        content: str,
        *,
        actor: str = "user",
        said_at: datetime | None = None,
        unchanged_since: datetime | None = None,
        gone: Sequence[Dated] = (),
        still: Sequence[Dated] = (),
        forget_previous: bool = False,
    ) -> s.Memory | None:
        memory = self.memories.get(memory_id)
        if memory is None or unchanged_since not in (None, memory.updated_at):
            return None
        old = [s.OldFact(content=text, changed_at=at) for text, at in gone]
        memory = memory.model_copy(
            update={
                "content": content,
                "updated_at": said_at or utcnow(),
                "previous": old if forget_previous else [*memory.previous, *old],
            }
        )
        self.memories[memory_id] = memory
        self._audit(actor, "memory.updated", memory_id, {})
        for text, at in still:
            await self.add_memory(text, actor=actor, said_at=at)
        return memory

    async def delete_memory(
        self, memory_id: str, *, content: str | None = None, actor: str = "user"
    ) -> bool:
        memory = self.memories.get(memory_id)
        if memory is None or content not in (None, memory.content):
            return False
        del self.memories[memory_id]
        self._audit(actor, "memory.deleted", memory_id, {})
        return True

    # --- 답하는 방식의 규칙 ---

    async def list_rules(self) -> list[s.Rule]:
        return sorted(self.rules.values(), key=lambda r: (r.updated_at, r.id), reverse=True)

    async def change_rules(
        self, changes: dict[str, s.Rule | None], *, actor: str = "user"
    ) -> None:
        self.rule_undo = {rule_id: self.rules.get(rule_id) for rule_id in changes}
        self.rules_over = with_ended(self.rules_over, self.rule_undo, changes)
        for rule_id, rule in changes.items():
            self.rules.pop(rule_id, None)
            if rule is not None:
                self.rules[rule_id] = rule
            self._audit(actor, rule_action(self.rule_undo[rule_id], rule), rule_id, {})

    async def rules_before(self) -> dict[str, s.Rule | None]:
        return dict(self.rule_undo)

    async def ended_rules(self) -> list[s.Rule]:
        return list(self.rules_over)

    async def search_messages(
        self, terms: list[str], *, exclude_id: str | None = None, limit: int = 8
    ) -> list[s.ChatMessage]:
        scored = [
            (sum(term in m.text.lower() for term in terms), m.created_at, m.id, m)
            for m in self.messages.values()
            if m.role in ("user", "assistant") and m.id != exclude_id
        ]
        scored.sort(key=lambda row: row[:3], reverse=True)
        return [row[3] for row in scored if row[0]][:limit]

    async def find_messages(
        self, conversation_id: str, patterns: list[str], *, limit: int, cursor: str | None = None
    ) -> tuple[list[s.ChatMessage], str | None]:
        ids = self.messages_by_conversation.get(conversation_id, [])
        if cursor is not None:
            if cursor not in ids:
                raise CursorNotFound(cursor)
            ids = ids[: ids.index(cursor)]
        found = []
        for message in (self.messages[i] for i in reversed(ids)):
            if message.role not in ("user", "assistant"):
                continue
            if message.role == "assistant":
                message = message.model_copy(update={"text": without_receipt(message.text)})
            if all(re.search(pattern, message.text, re.IGNORECASE) for pattern in patterns):
                found.append(message)
        return found[:limit], found[limit - 1].id if len(found) > limit else None

    async def list_shared_files(
        self,
        conversation_id: str,
        kinds: list[str],
        *,
        limit: int,
        cursor: str | None = None,
    ) -> tuple[list[s.SharedFile], str | None]:
        order = {i: n for n, i in enumerate(self.messages_by_conversation.get(conversation_id, []))}
        shared = [
            f for f in self.files.values()
            if f.message_id in order and self.messages[f.message_id].role in ("user", "assistant")
        ]
        shared.sort(key=lambda f: order[f.message_id])
        if cursor is not None:
            if cursor not in [f.id for f in shared]:
                raise CursorNotFound(cursor)
            shared = shared[: [f.id for f in shared].index(cursor)]
        found = [f for f in reversed(shared) if f.kind in kinds]
        items = [
            s.SharedFile(
                message_id=f.message_id, sent_at=self.messages[f.message_id].created_at, file=f.info
            )
            for f in found[:limit]
        ]
        return items, items[-1].file.id if len(found) > limit else None

    # --- 개선 요청 ---

    async def add_improvement(
        self, *, kind: str, title: str, body: str, message_id: str | None = None
    ) -> Improvement:
        now = utcnow()
        item = Improvement(new_id(s.IMPROVEMENT_PREFIX), kind, title, body, message_id, now, now)
        self.improvements[item.id] = item
        self._audit("user", "improvement.created", item.id, {"kind": kind})
        return item

    async def get_improvement(
        self, improvement_id: str, *, lock: bool = False
    ) -> Improvement | None:
        return self.improvements.get(improvement_id)

    async def list_improvements(
        self, *, unfinished: bool = False, limit: int = 20
    ) -> list[Improvement]:
        items = [
            x
            for x in self.improvements.values()
            if not (unfinished and x.status in IMPROVEMENT_FINISHED)
        ]
        items.sort(key=lambda x: (x.created_at, x.id), reverse=True)
        return items[:limit]

    async def update_improvement(self, improvement_id: str, **fields: Any) -> Improvement:
        unknown = fields.keys() - IMPROVEMENT_FIELDS
        if unknown:
            raise ValueError(f"unknown improvement fields: {sorted(unknown)}")
        item = replace(self.improvements[improvement_id], **fields, updated_at=utcnow())
        self.improvements[improvement_id] = item
        self._audit("system", "improvement.updated", improvement_id, {"status": item.status})
        return item

    # --- 대화 / 메시지 ---

    async def ensure_conversation(self, conversation_id: str | None) -> str:
        if conversation_id and conversation_id in self.conversations:
            return conversation_id
        new_conversation_id = conversation_id or new_id("conv")
        now = utcnow()
        self.conversations[new_conversation_id] = _MemoryConversation(
            created_at=now, updated_at=now
        )
        self.messages_by_conversation.setdefault(new_conversation_id, [])
        return new_conversation_id

    async def merge_conversations(self, conversation_id: str) -> int:
        await self.ensure_conversation(conversation_id)
        others = [i for i in self.conversations if i != conversation_id]
        scheduled = {
            t.conversation_id
            for t in self.tasks.values()
            if (t.title or "").startswith(SCHEDULE_TITLE)
        }
        jobs = {t.id for t in self.tasks.values() if t.kind == "background"}
        ids = self.messages_by_conversation[conversation_id]
        for other in others:
            moved = self.messages_by_conversation[other]
            first = self.messages[moved[0]] if moved and other in scheduled else None
            orders = [m for m in map(self.messages.get, moved) if m.role == "user" and m.task_id in jobs]
            if first is not None and first.role == "user" and not first.task_id:
                orders.append(first)
            left = [m.id for m in orders]
            ids += [i for i in moved if i not in left]
            self.messages_by_conversation[other] = left
        for message_id in ids:
            self.messages[message_id] = self.messages[message_id].model_copy(
                update={"conversation_id": conversation_id}
            )
        ids.sort(key=lambda i: (self.messages[i].created_at, i))
        self._point_to(conversation_id, lambda item: item.conversation_id in others)
        for other in others:
            await self.delete_conversation(other, actor="system")
            self._audit("system", "conversation.merged", other, {})
        return len(others)

    async def was_merged(self, conversation_id: str) -> bool:
        return any(
            entry["action"] == "conversation.merged" and entry["target"] == conversation_id
            for entry in self.audit_log
        )

    async def move_task_messages(self, task_id: str, conversation_id: str) -> None:
        for source, ids in self.messages_by_conversation.items():
            moved = [
                i
                for i in ids
                if self.messages[i].task_id == task_id and self.messages[i].role != "user"
            ]
            if source == conversation_id or not moved:
                continue
            ids[:] = [i for i in ids if i not in moved]
            for message_id in moved:
                self.messages[message_id] = self.messages[message_id].model_copy(
                    update={"conversation_id": conversation_id}
                )
            self.messages_by_conversation[conversation_id] += moved
        self.messages_by_conversation[conversation_id].sort(
            key=lambda i: (self.messages[i].created_at, i)
        )
        self.conversations[conversation_id].updated_at = utcnow()
        self._point_to(
            conversation_id, lambda item: task_id in (item.id, getattr(item, "task_id", None))
        )

    def _point_to(self, conversation_id: str, chosen: Callable[[Any], bool]) -> None:
        for records in (self.tasks, self.approvals):
            for key, item in records.items():
                if chosen(item):
                    records[key] = item.model_copy(update={"conversation_id": conversation_id})

    async def delete_conversation(
        self, conversation_id: str, *, actor: str = "user", only_idle: bool = False
    ) -> DeletedConversation | None:
        if only_idle and (
            any(t.conversation_id == conversation_id for t in await self.list_unfinished_tasks())
            or any(
                a.conversation_id == conversation_id
                for a in await self.list_approvals(s.ApprovalStatus.PENDING)
            )
        ):
            raise ConversationBusy(conversation_id)
        if self.conversations.pop(conversation_id, None) is None:
            return None
        message_ids = self.messages_by_conversation.pop(conversation_id, [])
        files_deleted = 0
        for message_id in message_ids:
            self.messages.pop(message_id, None)
            for file in [f for f in self.files.values() if f.message_id == message_id]:
                del self.files[file.id]
                files_deleted += 1
        for key in [key for key in self.chat_requests if key[0] == conversation_id]:
            del self.chat_requests[key]
        # 규칙은 남기고 옮겨 적은 사용자의 말만 지운다.
        if any(rule and rule.message_id in message_ids for rule in self.rule_undo.values()):
            self.rule_undo = {}
        self.rules_over = [r for r in self.rules_over if r.message_id not in message_ids]
        for rule in list(self.rules.values()):
            if rule.message_id in message_ids:
                self.rules[rule.id] = rule.model_copy(update={"said": "", "message_id": None})
        self.notes.pop(conversation_id, None)
        task_ids = {t.id for t in self.tasks.values() if t.conversation_id == conversation_id}
        for task in self.tasks.values():
            if task.id in task_ids:
                blank = {"title": DELETED_TITLE, "result": None, "error": None}
                self.tasks[task.id] = task.model_copy(
                    update={"conversation_id": None, **(blank if actor == "user" else {})}
                )
        if actor == "user":
            for approval in self.approvals.values():
                if approval.conversation_id == conversation_id:
                    self.approvals[approval.id] = approval.model_copy(
                        update={
                            "summary": DELETED_TITLE,
                            "arguments": {},
                            "card": None,
                            "decision_note": None,
                        }
                    )
            # 승인 알림에는 대화 id 없이 태스크 id 만 있다.
            self.outbox = [
                item
                for item in self.outbox
                if item.payload.get("conversation_id") != conversation_id
                and item.payload.get("task_id") not in task_ids
            ]
        deleted = DeletedConversation(messages=len(message_ids), files=files_deleted)
        self._audit(
            actor,
            "conversation.deleted",
            conversation_id,
            {"messages": deleted.messages, "files": deleted.files},
        )
        return deleted

    async def export_conversation(self, conversation_id: str) -> list[s.ChatMessage]:
        attached: dict[str, list[s.FileInfo]] = {}
        for file in self.files.values():
            if file.message_id:
                attached.setdefault(file.message_id, []).append(file.info)
        return [
            self.messages[message_id].model_copy(
                update={"attachments": attached.get(message_id, [])}
            )
            for message_id in self.messages_by_conversation.get(conversation_id, [])
        ]

    def _conversation_view(
        self, conversation_id: str, entry: _MemoryConversation
    ) -> s.Conversation:
        first_user_text = next(
            (
                self.messages[message_id].text
                for message_id in self.messages_by_conversation.get(conversation_id, [])
                if self.messages[message_id].role == "user"
            ),
            None,
        )
        return s.Conversation(
            id=conversation_id,
            title=conversation_title_from(first_user_text),
            created_at=entry.created_at,
            updated_at=entry.updated_at,
        )

    async def list_conversations(self, limit: int = 50) -> list[s.Conversation]:
        items = [
            self._conversation_view(conversation_id, entry)
            for conversation_id, entry in self.conversations.items()
        ]
        items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        return items[:limit]

    async def get_conversation(self, conversation_id: str) -> s.Conversation | None:
        entry = self.conversations.get(conversation_id)
        if entry is None:
            return None
        return self._conversation_view(conversation_id, entry)

    async def claim_chat_request(
        self,
        conversation_id: str,
        client_message_id: str,
        *,
        message_id: str,
        task_id: str,
        run_id: str,
        text: str,
        title: str | None,
        file_ids: list[str] | None = None,
        reply_to_message_id: str | None = None,
    ) -> tuple[ChatRequestRecord, bool]:
        # await 가 없으므로 확인과 기록이 한 번에 끝난다 (동시 중복 요청에도 하나만 접수).
        key = (conversation_id, client_message_id)
        existing = self.chat_requests.get(key)
        if existing is not None:
            return existing, False
        self._attach_files(message_id, file_ids)
        now = utcnow()
        entry = self.conversations.get(conversation_id)
        if entry is None:
            entry = _MemoryConversation(created_at=now, updated_at=now)
            self.conversations[conversation_id] = entry
            self.messages_by_conversation.setdefault(conversation_id, [])
        message = s.ChatMessage(
            id=message_id,
            conversation_id=conversation_id,
            role="user",
            text=text,
            task_id=task_id,
            created_at=now,
            reply_to_message_id=reply_to_message_id,
        )
        self.messages[message.id] = message
        self.messages_by_conversation.setdefault(conversation_id, []).append(message.id)
        entry.updated_at = now
        task = s.Task(
            id=task_id,
            kind="chat",
            status=s.TaskStatus.QUEUED,
            conversation_id=conversation_id,
            title=title,
            created_at=now,
            updated_at=now,
        )
        self.tasks[task.id] = task
        record = ChatRequestRecord(
            conversation_id=conversation_id,
            client_message_id=client_message_id,
            message_id=message_id,
            task_id=task_id,
            run_id=run_id,
            created_at=now,
        )
        self.chat_requests[key] = record
        return record, True

    async def add_message(
        self,
        conversation_id: str,
        role: str,
        text: str,
        *,
        task_id: str | None = None,
        message_id: str | None = None,
        file_ids: list[str] | None = None,
        reply_to_message_id: str | None = None,
    ) -> s.ChatMessage:
        message = s.ChatMessage(
            id=message_id or new_id("msg"),
            conversation_id=conversation_id,
            role=role,  # type: ignore[arg-type]
            text=text,
            task_id=task_id,
            created_at=utcnow(),
            reply_to_message_id=reply_to_message_id,
        )
        self._attach_files(message.id, file_ids)
        self.messages[message.id] = message
        self.messages_by_conversation.setdefault(conversation_id, []).append(message.id)
        entry = self.conversations.get(conversation_id)
        if entry is not None:
            entry.updated_at = message.created_at
        return message

    async def get_message(self, message_id: str) -> s.ChatMessage | None:
        return self.messages.get(message_id)

    async def answer_with(self, message_id: str, task_id: str) -> None:
        self.messages[message_id] = self.messages[message_id].model_copy(
            update={"answered_by_task_id": task_id}
        )

    async def list_messages(
        self,
        conversation_id: str,
        limit: int = 100,
        cursor: str | None = None,
        *,
        after: datetime | None = None,
        oldest: bool = False,
    ) -> tuple[list[s.ChatMessage], str | None]:
        ids = self.messages_by_conversation.get(conversation_id, [])
        if cursor is not None:
            if cursor not in ids:
                raise CursorNotFound(cursor)
            ids = ids[: ids.index(cursor)]
        if after is not None:
            ids = [i for i in ids if self.messages[i].created_at > after]
        page = ids[:limit] if oldest else ids[-limit:]
        next_cursor = page[0] if len(ids) > limit and not oldest else None
        attached: dict[str, list[s.FileInfo]] = {}
        for file in self.files.values():
            if file.message_id:
                attached.setdefault(file.message_id, []).append(file.info)
        return [
            self.messages[i].model_copy(update={"attachments": attached.get(i, [])}) for i in page
        ], next_cursor

    async def list_task_messages(self, task_id: str) -> list[s.ChatMessage]:
        found = [
            m for m in self.messages.values() if task_id in (m.task_id, m.answered_by_task_id)
        ]
        return sorted(found, key=lambda m: m.created_at)

    async def get_notes(self, conversation_id: str) -> ConversationNotes:
        return self.notes.get(conversation_id, ConversationNotes())

    async def save_notes(self, conversation_id: str, **fields: Any) -> None:
        self.notes[conversation_id] = replace(await self.get_notes(conversation_id), **fields)

    # --- 파일 ---

    def _attach_files(self, message_id: str, file_ids: list[str] | None) -> None:
        file_ids = list(dict.fromkeys(file_ids or []))
        if any(i not in self.files or self.files[i].message_id for i in file_ids):
            raise FileNotAttachable
        for file_id in file_ids:
            # 다시 넣어 붙인 순서로 둔다.
            self.files[file_id] = replace(self.files.pop(file_id), message_id=message_id)

    async def add_file(self, file: FileRecord) -> None:
        stale = utcnow() - UNSENT_FILE_TTL
        for old in [f for f in self.files.values() if not f.message_id and f.created_at < stale]:
            del self.files[old.id]
        self.files[file.id] = file

    async def get_file(self, file_id: str) -> FileRecord | None:
        return self.files.get(file_id)

    async def list_message_files(self, message_id: str) -> list[FileRecord]:
        return [file for file in self.files.values() if file.message_id == message_id]

    async def search_files(
        self, words: list[str], limit: int = 20
    ) -> list[tuple[s.FileInfo, str]]:
        found = []
        for file in self.files.values():
            if not file.message_id:
                continue
            task_id = self.messages[file.message_id].answer_task_id
            talk = "\n".join(
                m.text
                for m in self.messages.values()
                if m.answer_task_id == task_id and m.role in ("user", "assistant")
            ).strip()
            text = "\n".join([file.name, *file.pages, talk]).lower()
            if all(word.lower() in text for word in words):
                found.append((file.info, talk))
        return sorted(found, key=lambda item: item[0].created_at, reverse=True)[:limit]

    # --- 태스크 ---

    async def create_task(
        self,
        *,
        kind: str,
        conversation_id: str | None = None,
        title: str | None = None,
    ) -> s.Task:
        now = utcnow()
        task = s.Task(
            id=new_id("task"),
            kind=kind,  # type: ignore[arg-type]
            status=s.TaskStatus.QUEUED,
            conversation_id=conversation_id,
            title=title,
            created_at=now,
            updated_at=now,
        )
        self.tasks[task.id] = task
        return task

    async def get_task(self, task_id: str, *, lock: bool = False) -> s.Task | None:
        return self.tasks.get(task_id)

    async def update_task(self, task_id: str, **fields: Any) -> s.Task:
        task = self.tasks[task_id]
        updated = task.model_copy(update={**fields, "updated_at": utcnow()})
        self.tasks[task_id] = updated
        action = AUDITED_TASK_STATUSES.get(updated.status)
        if action and updated.status != task.status:
            self._audit("system", action, task_id, {"kind": task.kind})
        return updated

    async def list_unfinished_tasks(self) -> list[s.Task]:
        done = {s.TaskStatus.COMPLETED, s.TaskStatus.FAILED, s.TaskStatus.CANCELED}
        return [t for t in self.tasks.values() if t.status not in done]

    async def list_tasks(
        self, status: s.TaskStatus | None = None, limit: int = 50, *, kind: str | None = None
    ) -> list[s.Task]:
        items = list(self.tasks.values())
        if status is not None:
            items = [t for t in items if t.status == status]
        if kind is not None:
            items = [t for t in items if t.kind == kind]
        items.sort(key=lambda t: t.created_at, reverse=True)
        return items[:limit]

    async def list_jobs(self, limit: int) -> list[tuple[s.Task, str | None]]:
        ended = {s.TaskStatus.COMPLETED, s.TaskStatus.FAILED, s.TaskStatus.CANCELED}
        tasks = [t for t in self.tasks.values() if t.kind == "background" and t.conversation_id]
        tasks.sort(key=lambda t: t.updated_at, reverse=True)
        tasks.sort(key=lambda t: t.status in ended)
        said = sorted(self.messages.values(), key=lambda m: (m.created_at, m.id))
        told = {m.task_id: m.id for m in said if m.role == "assistant"}
        return [(t, told.get(t.id)) for t in tasks[:limit]]

    # --- 승인 ---

    async def create_approval(
        self,
        *,
        approval_id: str,
        task_id: str,
        conversation_id: str | None,
        tool_name: str,
        summary: str,
        risk: s.RiskLevel,
        arguments: dict[str, Any],
        ttl_seconds: int,
        card: s.ApprovalCard | None = None,
    ) -> s.Approval:
        now = utcnow()
        approval = s.Approval(
            id=approval_id,
            task_id=task_id,
            conversation_id=conversation_id,
            tool_name=tool_name,
            summary=summary,
            risk=risk,
            arguments=arguments,
            status=s.ApprovalStatus.PENDING,
            created_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
            card=card,
        )
        self.approvals[approval.id] = approval
        task = self.tasks[task_id]
        named = task.kind == "background" or (task.title or "").startswith(SCHEDULE_TITLE)
        await self.update_task(
            task_id,
            status=s.TaskStatus.WAITING_APPROVAL,
            approval_id=approval.id,
            title=task.title if named else summary[:60],
        )
        self._audit(
            "system",
            "approval.requested",
            approval.id,
            {"task_id": task_id, "tool_name": tool_name, "risk": risk.value},
        )
        return approval

    async def get_approval(self, approval_id: str) -> s.Approval:
        approval = self.approvals.get(approval_id)
        if approval is None:
            raise ApprovalNotFound(approval_id)
        return approval

    async def list_approvals(
        self, status: s.ApprovalStatus | None = None, *, execution: str | None = None
    ) -> list[s.Approval]:
        items = list(self.approvals.values())
        if status is not None:
            items = [a for a in items if a.status == status]
        if execution is not None:
            items = [a for a in items if a.execution == execution]
        items.sort(key=lambda a: a.created_at, reverse=True)
        return items

    async def decide_approval(self, approval_id: str, decision: str, note: str | None = None) -> s.Approval:
        approval = await self.get_approval(approval_id)
        if approval.status != s.ApprovalStatus.PENDING:
            raise ApprovalAlreadyDecided(
                f"approval {approval_id} is already {approval.status.value}"
            )
        if approval.expires_at <= utcnow():
            # 만료 타이머가 돌지 않았더라도 결정 시점에 만료됐으면 실행하지 않는다 (기본 거절).
            self._mark_expired(approval)
            raise ApprovalExpired(f"approval {approval_id} is expired")
        new_status = (
            s.ApprovalStatus.APPROVED if decision == "approve" else s.ApprovalStatus.REJECTED
        )
        updated = approval.model_copy(
            update={
                "status": new_status,
                "decided_at": utcnow(),
                "decision_note": note,
            }
        )
        self.approvals[approval_id] = updated
        self._audit(
            "user", f"approval.{new_status.value}", approval_id, {"task_id": approval.task_id}
        )
        return updated

    def _mark_expired(self, approval: s.Approval) -> s.Approval:
        updated = approval.model_copy(
            update={
                "status": s.ApprovalStatus.EXPIRED,
                "decided_at": utcnow(),
                "decision_note": "ttl_expired_default_reject",
            }
        )
        self.approvals[approval.id] = updated
        self._audit("system", "approval.expired", approval.id, {"task_id": approval.task_id})
        return updated

    async def expire_approval(self, approval_id: str) -> s.Approval | None:
        approval = self.approvals.get(approval_id)
        if approval is None or approval.status != s.ApprovalStatus.PENDING:
            return None
        return self._mark_expired(approval)

    async def start_execution(self, approval_id: str) -> s.Approval | None:
        approval = await self.get_approval(approval_id)
        if approval.status != s.ApprovalStatus.APPROVED or approval.execution is not None:
            return None
        updated = approval.model_copy(update={"execution": "started"})
        self.approvals[approval_id] = updated
        return updated

    async def finish_execution(
        self, approval_id: str, outcome: Literal["succeeded", "failed", "unknown"]
    ) -> None:
        approval = await self.get_approval(approval_id)
        if approval.execution == "started":
            self.approvals[approval_id] = approval.model_copy(update={"execution": outcome})

    async def settle_approval(
        self, approval_id: str, settled: Literal["done", "not_done", "redone"]
    ) -> s.Approval | None:
        approval = await self.get_approval(approval_id)
        if approval.execution != "unknown" or approval.settled is not None:
            return None
        updated = approval.model_copy(update={"settled": settled})
        self.approvals[approval_id] = updated
        self._audit("system" if settled == "redone" else "user", "approval.settled", approval_id, {"settled": settled})
        return updated

    # --- 기기 / 알림 ---

    async def register_device(self, req: s.DeviceRegisterRequest) -> s.DeviceRegisterResponse:
        record = s.DeviceRegisterResponse(device_id=req.device_id, registered_at=utcnow())
        self.devices[req.device_id] = record
        return record

    async def list_device_ids(self) -> list[str]:
        return list(self.devices)

    async def sync_device_notifications(
        self, device_id: str, req: s.DeviceNotificationSyncRequest
    ) -> tuple[int, int, str]:
        seen = self.device_notification_ids.setdefault(device_id, set())
        stored = self.device_notifications.setdefault(device_id, [])
        accepted = 0
        dropped = 0
        for item in req.items:
            if item.notification_id in seen:
                dropped += 1
                continue
            seen.add(item.notification_id)
            stored.append(item)
            accepted += 1
        # 메모리 상한
        if len(stored) > 1000:
            overflow = len(stored) - 1000
            for old in stored[:overflow]:
                seen.discard(old.notification_id)
            del stored[:overflow]
        return accepted, dropped, f"{device_id}:{len(stored)}"

    async def add_outbox(
        self,
        device_id: str,
        *,
        kind: str,
        title: str,
        body: str,
        approval_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> s.OutboxNotification:
        self._outbox_seq += 1
        item = s.OutboxNotification(
            id=f"ob_{self._outbox_seq:06d}",
            device_id=device_id,
            kind=kind,  # type: ignore[arg-type]
            title=title,
            body=body,
            approval_id=approval_id,
            payload=payload or {},
            created_at=utcnow(),
        )
        self.outbox.append(item)
        if len(self.outbox) > 500:
            del self.outbox[: len(self.outbox) - 500]
        return item

    async def list_outbox(
        self, device_id: str, since_id: str | None = None, limit: int = 50
    ) -> tuple[list[s.OutboxNotification], str | None]:
        since_seq = parse_outbox_seq(since_id)
        items = [
            n
            for n in self.outbox
            if (n.device_id == device_id or n.device_id == "broadcast")
            and parse_outbox_seq(n.id) > since_seq
        ]
        items = items[:limit]
        next_cursor = items[-1].id if items else since_id
        return items, next_cursor

    # --- 스케줄러 ---

    async def create_schedule(
        self,
        *,
        title: str,
        prompt: str,
        schedule_type: s.ScheduleType,
        run_at: datetime | None = None,
        interval_seconds: int | None = None,
        daily_time: str | None = None,
        weekdays: list[int] | None = None,
        month_day: int | None = None,
        timezone: str = "Asia/Seoul",
        enabled: bool = True,
        silent_if_unchanged: bool = False,
        condition: str | None = None,
        stop_when_met: bool = False,
    ) -> s.Schedule:
        now = utcnow()
        schedule = s.Schedule(
            id=new_id("sch"),
            title=title,
            prompt=prompt,
            schedule_type=s.ScheduleType(schedule_type),
            run_at=ensure_utc(run_at) if run_at is not None else None,
            interval_seconds=interval_seconds,
            daily_time=daily_time,
            weekdays=weekdays,
            month_day=month_day,
            timezone=timezone,
            enabled=enabled,
            silent_if_unchanged=silent_if_unchanged,
            condition=condition,
            stop_when_met=stop_when_met,
            created_at=now,
            updated_at=now,
        )
        if enabled:
            next_run_at = compute_next_run_at(schedule, now)
            schedule = schedule.model_copy(update={"next_run_at": next_run_at})
        self.schedules[schedule.id] = schedule
        self._audit(
            "system", "schedule.created", schedule.id, {"schedule_type": schedule.schedule_type.value}
        )
        return schedule

    async def get_schedule(self, schedule_id: str, *, lock: bool = False) -> s.Schedule:
        schedule = self.schedules.get(schedule_id)
        if schedule is None:
            raise ScheduleNotFound(schedule_id)
        return schedule

    async def list_schedules(self) -> list[s.Schedule]:
        items = sorted(
            self.schedules.values(), key=lambda item: (item.created_at, item.id), reverse=True
        )
        return items

    async def update_schedule(self, schedule_id: str, **fields: Any) -> s.Schedule:
        unknown = fields.keys() - SCHEDULE_FIELDS
        if unknown:
            raise ValueError(f"unknown schedule fields: {sorted(unknown)}")
        schedule = self.schedules.get(schedule_id)
        if schedule is None:
            raise ScheduleNotFound(schedule_id)
        if "schedule_type" in fields:
            fields["schedule_type"] = s.ScheduleType(fields["schedule_type"])
        if not fields:
            return schedule
        updated = schedule.model_copy(update={**fields, "updated_at": utcnow()})
        self.schedules[schedule_id] = updated
        return updated

    async def delete_schedule(self, schedule_id: str) -> None:
        if self.schedules.pop(schedule_id, None) is None:
            raise ScheduleNotFound(schedule_id)
        self._audit("system", "schedule.deleted", schedule_id, {})

    async def claim_due_schedule(self, now: datetime) -> s.Schedule | None:
        moment = ensure_utc(now)
        # 이전 실행이 아직 running 이면 다음 실행 시각이 지났어도 다시 가져오지 않는다(중복 실행 방지).
        # 재시작 때 running 스케줄은 failed 로 바뀌므로 복구 후에는 다시 클레임된다.
        due = [
            item
            for item in self.schedules.values()
            if item.enabled
            and item.last_status != "running"
            and item.next_run_at is not None
            and ensure_utc(item.next_run_at) <= moment
        ]
        if not due:
            return None
        due.sort(key=lambda item: (ensure_utc(item.next_run_at), item.id))
        schedule = due[0]
        if schedule.schedule_type is s.ScheduleType.ONCE:
            enabled, next_run_at = False, None
        else:
            enabled, next_run_at = True, compute_next_run_at(schedule, moment)
        updated = schedule.model_copy(
            update={
                "enabled": enabled,
                "next_run_at": next_run_at,
                "last_run_at": moment,
                "last_status": "running",
                "updated_at": moment,
            }
        )
        self.schedules[updated.id] = updated
        self._audit(
            "system", "schedule.claimed", updated.id, {"schedule_type": updated.schedule_type.value}
        )
        return updated

    async def finish_schedule_run(
        self,
        schedule_id: str,
        *,
        status: Literal["completed", "failed"],
        result: str | None = None,
        last_run_at: datetime | None = None,
        condition_met: bool | None = None,
        check_failing: bool = False,
        stop: bool = False,
    ) -> s.Schedule | None:
        schedule = self.schedules.get(schedule_id)
        if schedule is None:
            return None
        fields: dict[str, Any] = {
            "last_status": status,
            "check_failing": check_failing,
            "updated_at": utcnow(),
        }
        if condition_met is not None:
            fields["condition_met"] = condition_met
        if stop:
            fields.update(enabled=False, next_run_at=None)
        if result is not None:
            fields["last_result"] = result
        if last_run_at is not None:
            fields["last_run_at"] = ensure_utc(last_run_at)
        updated = schedule.model_copy(update=fields)
        self.schedules[schedule_id] = updated
        self._audit("system", f"schedule.{status}", schedule_id, {})
        return updated


def parse_outbox_seq(value: str | None) -> int:
    if not value:
        return 0
    try:
        return int(value.rsplit("_", 1)[-1])
    except (ValueError, IndexError):
        return 0

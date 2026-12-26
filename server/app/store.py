"""런타임 저장소.

`Store` 인터페이스의 구현은 둘이다. `InMemoryStore` 는 개발·데모용이라 재시작하면
데이터가 사라지고, `postgres_store.PostgresStore` 는 db/init.sql 스키마에 영속화한다.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import uuid4

from . import schemas as s

if TYPE_CHECKING:
    from .vault import VaultRecord


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


class ApprovalNotFound(KeyError):
    pass


class ApprovalAlreadyDecided(RuntimeError):
    pass


class ApprovalExpired(ApprovalAlreadyDecided):
    """결정 시점에 이미 expires_at 이 지난 승인. 만료로 기록하고 실행하지 않는다."""


class CursorNotFound(ValueError):
    pass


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

    async def ensure_conversation(self, conversation_id: str | None) -> str: ...

    async def add_message(
        self,
        conversation_id: str,
        role: str,
        text: str,
        *,
        task_id: str | None = None,
        message_id: str | None = None,
    ) -> s.ChatMessage: ...

    async def list_messages(
        self, conversation_id: str, limit: int = 100, cursor: str | None = None
    ) -> tuple[list[s.ChatMessage], str | None]:
        """최신 limit 건을 오래된 순으로 돌려준다. cursor 를 주면 그 메시지보다 오래된 것만 본다."""
        ...

    async def create_task(
        self, *, kind: str, conversation_id: str | None = None, title: str | None = None
    ) -> s.Task: ...

    async def get_task(self, task_id: str) -> s.Task | None: ...

    async def update_task(self, task_id: str, **fields: Any) -> s.Task: ...

    async def list_tasks(
        self, status: s.TaskStatus | None = None, limit: int = 50
    ) -> list[s.Task]: ...

    async def list_unfinished_tasks(self) -> list[s.Task]: ...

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
    ) -> s.Approval:
        """승인 요청을 만들고 태스크를 waiting_approval 로 함께 바꾼다."""
        ...

    async def get_approval(self, approval_id: str) -> s.Approval: ...

    async def list_approvals(self, status: s.ApprovalStatus | None = None) -> list[s.Approval]: ...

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

    async def delete_vault_record(self, item_id: str) -> bool: ...

    async def add_audit(
        self, actor: str, action: str, target: str, detail: dict[str, Any]
    ) -> None: ...

    async def list_audit(self) -> list[dict[str, Any]]: ...


class InMemoryStore:
    def __init__(self) -> None:
        self.conversations: dict[str, datetime] = {}
        self.messages: dict[str, s.ChatMessage] = {}
        self.messages_by_conversation: dict[str, list[str]] = {}
        self.tasks: dict[str, s.Task] = {}
        self.approvals: dict[str, s.Approval] = {}
        self.devices: dict[str, s.DeviceRegisterResponse] = {}
        self.device_notifications: dict[str, list[s.DeviceNotificationItem]] = {}
        self.device_notification_ids: dict[str, set[str]] = {}
        self.outbox: list[s.OutboxNotification] = []
        self._outbox_seq = 0
        self.audit_log: list[dict[str, Any]] = []
        self.vault: dict[str, VaultRecord] = {}

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def check(self) -> str:
        return "in-memory store"

    def _audit(self, actor: str, action: str, target: str, detail: dict[str, Any]) -> None:
        self.audit_log.append(
            {"actor": actor, "action": action, "target": target, "detail": detail}
        )

    async def add_audit(
        self, actor: str, action: str, target: str, detail: dict[str, Any]
    ) -> None:
        self._audit(actor, action, target, detail)

    async def list_audit(self) -> list[dict[str, Any]]:
        return list(self.audit_log)

    # --- 볼트 ---

    async def add_vault_record(self, record: VaultRecord) -> None:
        self.vault[record.id] = record
        self._audit("user", "vault.created", record.id, {"kind": record.kind})

    async def get_vault_record(self, item_id: str) -> VaultRecord | None:
        return self.vault.get(item_id)

    async def list_vault_records(self) -> list[VaultRecord]:
        return list(self.vault.values())

    async def delete_vault_record(self, item_id: str) -> bool:
        if self.vault.pop(item_id, None) is None:
            return False
        self._audit("user", "vault.deleted", item_id, {})
        return True

    # --- 대화 / 메시지 ---

    async def ensure_conversation(self, conversation_id: str | None) -> str:
        if conversation_id and conversation_id in self.conversations:
            return conversation_id
        new_conversation_id = conversation_id or new_id("conv")
        self.conversations[new_conversation_id] = utcnow()
        self.messages_by_conversation.setdefault(new_conversation_id, [])
        return new_conversation_id

    async def add_message(
        self,
        conversation_id: str,
        role: str,
        text: str,
        *,
        task_id: str | None = None,
        message_id: str | None = None,
    ) -> s.ChatMessage:
        message = s.ChatMessage(
            id=message_id or new_id("msg"),
            conversation_id=conversation_id,
            role=role,  # type: ignore[arg-type]
            text=text,
            task_id=task_id,
            created_at=utcnow(),
        )
        self.messages[message.id] = message
        self.messages_by_conversation.setdefault(conversation_id, []).append(message.id)
        return message

    async def list_messages(
        self, conversation_id: str, limit: int = 100, cursor: str | None = None
    ) -> tuple[list[s.ChatMessage], str | None]:
        ids = self.messages_by_conversation.get(conversation_id, [])
        if cursor is not None:
            if cursor not in ids:
                raise CursorNotFound(cursor)
            ids = ids[: ids.index(cursor)]
        page = ids[-limit:]
        next_cursor = page[0] if len(ids) > limit else None
        return [self.messages[i] for i in page], next_cursor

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

    async def get_task(self, task_id: str) -> s.Task | None:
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

    async def list_tasks(self, status: s.TaskStatus | None = None, limit: int = 50) -> list[s.Task]:
        items = list(self.tasks.values())
        if status is not None:
            items = [t for t in items if t.status == status]
        items.sort(key=lambda t: t.created_at, reverse=True)
        return items[:limit]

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
        )
        self.approvals[approval.id] = approval
        await self.update_task(
            task_id,
            status=s.TaskStatus.WAITING_APPROVAL,
            approval_id=approval.id,
            title=summary[:60],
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

    async def list_approvals(self, status: s.ApprovalStatus | None = None) -> list[s.Approval]:
        items = list(self.approvals.values())
        if status is not None:
            items = [a for a in items if a.status == status]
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


def parse_outbox_seq(value: str | None) -> int:
    if not value:
        return 0
    try:
        return int(value.rsplit("_", 1)[-1])
    except (ValueError, IndexError):
        return 0

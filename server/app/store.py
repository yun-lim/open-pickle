"""Week 1 인메모리 저장소 스텁.

Day 2에서 PostgreSQL(+pgvector) / Redis 구현으로 교체한다 (db/init.sql 참고).
여기서는 단일 프로세스 개발·데모용으로만 동작하며 재시작 시 데이터가 사라진다.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from . import schemas as s


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


class ApprovalNotFound(KeyError):
    pass


class ApprovalAlreadyDecided(RuntimeError):
    pass


class InMemoryStore:
    def __init__(self) -> None:
        self.conversations: dict[str, datetime] = {}
        self.messages: dict[str, s.ChatMessage] = {}
        self.messages_by_conversation: dict[str, list[str]] = {}
        self.tasks: dict[str, s.Task] = {}
        self.approvals: dict[str, s.Approval] = {}
        # 승인 대기 중인 태스크 코루틴이 기다리는 Future (decision 문자열로 resolve)
        self.approval_waiters: dict[str, asyncio.Future[str]] = {}
        self.devices: dict[str, dict[str, Any]] = {}
        self.device_notifications: dict[str, list[s.DeviceNotificationItem]] = {}
        self.device_notification_ids: dict[str, set[str]] = {}
        self.outbox: list[s.OutboxNotification] = []
        self._outbox_seq = 0
        self.voice_sessions: dict[str, dict[str, Any]] = {}

    # --- 대화 / 메시지 ---

    def ensure_conversation(self, conversation_id: str | None) -> str:
        if conversation_id and conversation_id in self.conversations:
            return conversation_id
        new_conversation_id = conversation_id or new_id("conv")
        self.conversations[new_conversation_id] = utcnow()
        self.messages_by_conversation.setdefault(new_conversation_id, [])
        return new_conversation_id

    def add_message(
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

    def list_messages(self, conversation_id: str, limit: int = 100) -> list[s.ChatMessage]:
        ids = self.messages_by_conversation.get(conversation_id, [])
        return [self.messages[i] for i in ids[-limit:]]

    # --- 태스크 ---

    def create_task(
        self,
        *,
        kind: str,
        conversation_id: str | None = None,
        title: str | None = None,
        approval_id: str | None = None,
    ) -> s.Task:
        now = utcnow()
        task = s.Task(
            id=new_id("task"),
            kind=kind,  # type: ignore[arg-type]
            status=s.TaskStatus.QUEUED,
            conversation_id=conversation_id,
            title=title,
            approval_id=approval_id,
            created_at=now,
            updated_at=now,
        )
        self.tasks[task.id] = task
        return task

    def update_task(self, task_id: str, **fields: Any) -> s.Task:
        task = self.tasks[task_id]
        updated = task.model_copy(update={**fields, "updated_at": utcnow()})
        self.tasks[task_id] = updated
        return updated

    def list_tasks(self, status: s.TaskStatus | None = None, limit: int = 50) -> list[s.Task]:
        items = list(self.tasks.values())
        if status is not None:
            items = [t for t in items if t.status == status]
        items.sort(key=lambda t: t.created_at, reverse=True)
        return items[:limit]

    # --- 승인 ---

    def create_approval(
        self,
        *,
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
            id=new_id("apr"),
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
        try:
            loop = asyncio.get_running_loop()
            self.approval_waiters[approval.id] = loop.create_future()
        except RuntimeError:  # 이벤트 루프 밖에서 호출된 경우 (테스트 등)
            pass
        return approval

    def get_approval(self, approval_id: str) -> s.Approval:
        approval = self.approvals.get(approval_id)
        if approval is None:
            raise ApprovalNotFound(approval_id)
        return approval

    def list_approvals(self, status: s.ApprovalStatus | None = None) -> list[s.Approval]:
        items = list(self.approvals.values())
        if status is not None:
            items = [a for a in items if a.status == status]
        items.sort(key=lambda a: a.created_at, reverse=True)
        return items

    def decide_approval(self, approval_id: str, decision: str, note: str | None = None) -> s.Approval:
        approval = self.get_approval(approval_id)
        if approval.status != s.ApprovalStatus.PENDING:
            raise ApprovalAlreadyDecided(
                f"approval {approval_id} is already {approval.status.value}"
            )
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
        self._resolve_waiter(approval_id, decision)
        return updated

    def expire_approval(self, approval_id: str) -> s.Approval | None:
        """TTL 만료를 기록한다. 이미 결정된 승인은 건드리지 않고 None을 돌려준다."""
        approval = self.approvals.get(approval_id)
        if approval is None or approval.status != s.ApprovalStatus.PENDING:
            return None
        updated = approval.model_copy(
            update={
                "status": s.ApprovalStatus.EXPIRED,
                "decided_at": utcnow(),
                "decision_note": "ttl_expired_default_reject",
            }
        )
        self.approvals[approval_id] = updated
        return updated

    def pop_waiter(self, approval_id: str) -> None:
        self.approval_waiters.pop(approval_id, None)

    def _resolve_waiter(self, approval_id: str, decision: str) -> None:
        waiter = self.approval_waiters.pop(approval_id, None)
        if waiter is not None and not waiter.done():
            waiter.set_result(decision)

    # --- 기기 / 알림 ---

    def register_device(self, req: s.DeviceRegisterRequest) -> dict[str, Any]:
        record = {
            "device_id": req.device_id,
            "name": req.name,
            "platform": req.platform,
            "app_version": req.app_version,
            "registered_at": utcnow(),
        }
        self.devices[req.device_id] = record
        return record

    def sync_device_notifications(
        self, device_id: str, req: s.DeviceNotificationSyncRequest
    ) -> tuple[int, int, str]:
        """기기에서 올라온 알림을 저장한다. 같은 notification_id는 중복으로 버린다."""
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
        # 메모리 상한 (Week 2 Postgres 전환 전까지)
        if len(stored) > 1000:
            overflow = len(stored) - 1000
            for old in stored[:overflow]:
                seen.discard(old.notification_id)
            del stored[:overflow]
        return accepted, dropped, f"{device_id}:{len(stored)}"

    def add_outbox(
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

    def list_outbox(
        self, device_id: str, since_id: str | None = None, limit: int = 50
    ) -> tuple[list[s.OutboxNotification], str | None]:
        since_seq = _parse_outbox_seq(since_id)
        items = [
            n
            for n in self.outbox
            if (n.device_id == device_id or n.device_id == "broadcast")
            and _parse_outbox_seq(n.id) > since_seq
        ]
        items = items[:limit]
        next_cursor = items[-1].id if items else since_id
        return items, next_cursor


def _parse_outbox_seq(value: str | None) -> int:
    if not value:
        return 0
    try:
        return int(value.rsplit("_", 1)[-1])
    except (ValueError, IndexError):
        return 0

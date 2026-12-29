"""db/init.sql 스키마를 쓰는 PostgreSQL 저장소."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import fields as dataclass_fields
from datetime import datetime, timedelta
from typing import Any, Literal

import asyncpg

from . import schemas as s
from .connectors import ConnectionRecord
from .files import UNSENT_FILE_TTL, FileNotAttachable, FileRecord
from .finding import RECEIPT
from .scheduler import compute_next_run_at, ensure_utc
from .store import (
    AUDITED_TASK_STATUSES,
    DELETED_TITLE,
    IMPROVEMENT_FIELDS,
    IMPROVEMENT_FINISHED,
    SCHEDULE_FIELDS,
    SCHEDULE_TITLE,
    ApprovalAlreadyDecided,
    ApprovalExpired,
    ApprovalNotFound,
    ChatRequestRecord,
    ConversationBusy,
    ConversationNotes,
    CursorNotFound,
    Dated,
    DeletedConversation,
    Improvement,
    ScheduleNotFound,
    ToolUsage,
    conversation_title_from,
    new_id,
    parse_outbox_seq,
    rule_action,
    utcnow,
    with_ended,
)
from .vault import VaultRecord

TASK_FIELDS = {"status", "title", "progress", "result", "error", "approval_id"}

# 알림을 저장하는 동안 잡는 advisory lock 의 번호
OUTBOX_LOCK = 20261228

_FILE_INFO = "id, name, mime, kind, size, created_at, width, height, duration_ms, scenes_ms"
# 새 버전이 칸을 더한 DB 도 이전 버전이 읽도록 아는 칸만 읽는다.
_FILE_RECORD = ", ".join(f.name for f in dataclass_fields(FileRecord))
_IMPROVEMENT = ", ".join(f.name for f in dataclass_fields(Improvement))

_VAULT_RECORDS = (
    "SELECT id, kind, label, domains, fields, ciphertext, created_at, host AS login_host "
    "FROM vault_items LEFT JOIN vault_login_hosts ON item_id = id"
)

# db/init.sql 의 schedules 테이블과 같은 정의. init.sql 이 적용되지 않은 DB 에서도
# PostgresStore.open() 이 스스로 만들어 준다 (CREATE TABLE IF NOT EXISTS).
SCHEDULES_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schedules (
    id                   TEXT PRIMARY KEY,
    title                TEXT NOT NULL,
    prompt               TEXT NOT NULL,
    schedule_type        TEXT NOT NULL CHECK (schedule_type IN (
                             'once', 'interval', 'daily', 'weekly', 'monthly')),
    run_at               TIMESTAMPTZ,
    interval_seconds     INTEGER CHECK (interval_seconds IS NULL OR interval_seconds >= 1),
    daily_time           TEXT,
    weekdays             SMALLINT[],
    month_day            SMALLINT,
    timezone             TEXT NOT NULL DEFAULT 'Asia/Seoul',
    enabled              BOOLEAN NOT NULL DEFAULT true,
    next_run_at          TIMESTAMPTZ,
    last_run_at          TIMESTAMPTZ,
    last_status          TEXT CHECK (last_status IS NULL OR last_status IN (
                             'running', 'completed', 'failed')),
    last_result          TEXT,
    silent_if_unchanged  BOOLEAN NOT NULL DEFAULT false,
    condition            TEXT,
    stop_when_met        BOOLEAN NOT NULL DEFAULT false,
    condition_met        BOOLEAN,
    check_failing        BOOLEAN NOT NULL DEFAULT false,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS schedules_due_idx ON schedules (enabled, next_run_at);
ALTER TABLE schedules
    ADD COLUMN IF NOT EXISTS condition TEXT,
    ADD COLUMN IF NOT EXISTS stop_when_met BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS condition_met BOOLEAN,
    ADD COLUMN IF NOT EXISTS check_failing BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS weekdays SMALLINT[],
    ADD COLUMN IF NOT EXISTS month_day SMALLINT,
    DROP CONSTRAINT IF EXISTS schedules_schedule_type_check,
    ADD CONSTRAINT schedules_schedule_type_check CHECK (schedule_type IN (
        'once', 'interval', 'daily', 'weekly', 'monthly'));
"""


# init.sql 은 DB 를 처음 만들 때만 적용되므로 v0.1 에서 만든 DB 에는 시작할 때 추가한다.
MIGRATIONS = """
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS execution TEXT;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS settled TEXT;
ALTER TABLE approvals ADD COLUMN IF NOT EXISTS card JSONB;
CREATE INDEX IF NOT EXISTS audit_log_target_idx ON audit_log (target, action);
CREATE TABLE IF NOT EXISTS vault_items (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    label       TEXT NOT NULL,
    domains     TEXT[] NOT NULL,
    fields      TEXT[] NOT NULL,
    ciphertext  BYTEA NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS vault_login_hosts (
    item_id  TEXT PRIMARY KEY REFERENCES vault_items(id) ON DELETE CASCADE,
    host     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS connections (
    name          TEXT PRIMARY KEY,
    account       TEXT NOT NULL,
    scopes        TEXT[] NOT NULL,
    ciphertext    BYTEA NOT NULL,
    connected_at  TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    id          TEXT PRIMARY KEY,
    message_id  TEXT REFERENCES messages(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    mime        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    size        INTEGER NOT NULL,
    data        BYTEA NOT NULL,
    pages       TEXT[] NOT NULL,
    images      BYTEA[] NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL
);
ALTER TABLE files ADD COLUMN IF NOT EXISTS position INTEGER NOT NULL DEFAULT 0;
ALTER TABLE files ADD COLUMN IF NOT EXISTS width INTEGER;
ALTER TABLE files ADD COLUMN IF NOT EXISTS height INTEGER;
ALTER TABLE files ADD COLUMN IF NOT EXISTS duration_ms INTEGER;
ALTER TABLE files ADD COLUMN IF NOT EXISTS scenes_ms INTEGER[] NOT NULL DEFAULT '{}';
ALTER TABLE files ADD COLUMN IF NOT EXISTS made BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS files_message_idx ON files (message_id);
CREATE TABLE IF NOT EXISTS chat_requests (
    conversation_id   TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    client_message_id TEXT NOT NULL,
    message_id        TEXT NOT NULL,
    task_id           TEXT NOT NULL,
    run_id            TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (conversation_id, client_message_id)
);
CREATE TABLE IF NOT EXISTS conversation_notes (
    conversation_id   TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    summary           TEXT NOT NULL DEFAULT '',
    summarized_until  TIMESTAMPTZ,
    learned_until     TIMESTAMPTZ
);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS reply_to_message_id TEXT;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS answered_by_task_id TEXT;
ALTER TABLE memories ALTER COLUMN id TYPE TEXT;
ALTER TABLE memories ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();
CREATE TABLE IF NOT EXISTS rules (
    id           TEXT PRIMARY KEY,
    instruction  TEXT NOT NULL,
    said         TEXT NOT NULL,
    message_id   TEXT,
    enabled      BOOLEAN NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL,
    updated_at   TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS rule_undo (
    only_row  BOOLEAN PRIMARY KEY DEFAULT true CHECK (only_row),
    before    JSONB NOT NULL
);
ALTER TABLE rule_undo ADD COLUMN IF NOT EXISTS ended JSONB NOT NULL DEFAULT '[]';
ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check
    CHECK (kind IN ('chat', 'tool', 'approval', 'background'));
CREATE TABLE IF NOT EXISTS improvements (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL,
    message_id  TEXT,
    status      TEXT NOT NULL DEFAULT 'requested',
    sent_at     TIMESTAMPTZ,
    note        TEXT NOT NULL DEFAULT '',
    issue_url   TEXT,
    pr_url      TEXT,
    created_at  TIMESTAMPTZ NOT NULL,
    updated_at  TIMESTAMPTZ NOT NULL
);
"""


async def _init_connection(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


async def _audit(
    conn: asyncpg.Connection, actor: str, action: str, target: str, detail: dict[str, Any]
) -> None:
    await conn.execute(
        "INSERT INTO audit_log (actor, action, target, detail) VALUES ($1, $2, $3, $4)",
        actor,
        action,
        target,
        detail,
    )


async def _attach_files(
    conn: asyncpg.Connection, message_id: str, file_ids: list[str] | None
) -> None:
    file_ids = list(dict.fromkeys(file_ids or []))
    if not file_ids:
        return
    attached = await conn.fetch(
        "UPDATE files SET message_id = $1, position = array_position($2::text[], id)"
        " WHERE id = ANY($2) AND message_id IS NULL RETURNING id",
        message_id,
        file_ids,
    )
    if len(attached) != len(file_ids):
        raise FileNotAttachable


def connection_lost(exc: Exception) -> bool:
    """DB 가 돌아오면 다시 해 볼 오류인지. 값이나 질의가 잘못됐으면 다시 해도 같다."""
    lost = (
        OSError,
        asyncpg.PostgresConnectionError,
        asyncpg.OperatorInterventionError,
        asyncpg.TooManyConnectionsError,
        asyncpg.InterfaceError,
    )
    return isinstance(exc, lost)


class _Transaction:
    """열려 있는 트랜잭션의 연결 하나를 풀처럼 쓴다."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[asyncpg.Connection]:
        yield self._conn


class PostgresStore:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._pool: asyncpg.Pool | None = None
        self._transaction: ContextVar[_Transaction | None] = ContextVar("transaction", default=None)

    @property
    def pool(self) -> asyncpg.Pool | _Transaction:
        if self._pool is None:
            raise RuntimeError("PostgresStore is not open")
        return self._transaction.get() or self._pool

    @asynccontextmanager
    async def atomic(self) -> AsyncIterator[None]:
        async with self.pool.acquire() as conn, conn.transaction():
            token = self._transaction.set(_Transaction(conn))
            try:
                yield
            finally:
                self._transaction.reset(token)

    async def open(self) -> None:
        self._pool = await asyncpg.create_pool(
            self._dsn, min_size=1, max_size=10, command_timeout=30, init=_init_connection
        )
        await self._pool.execute(MIGRATIONS)
        await self._pool.execute(SCHEDULES_SCHEMA_SQL)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def check(self) -> str:
        async with asyncio.timeout(3):
            await self.pool.fetchval("SELECT 1")
        return "postgres"

    async def add_audit(
        self, actor: str, action: str, target: str, detail: dict[str, Any]
    ) -> None:
        async with self.pool.acquire() as conn:
            await _audit(conn, actor, action, target, detail)

    async def list_audit(self) -> list[dict[str, Any]]:
        rows = await self.pool.fetch(
            "SELECT actor, action, target, detail FROM audit_log ORDER BY id"
        )
        return [dict(r) for r in rows]

    async def changed_anything(self, task_id: str) -> bool:
        return await self.pool.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM audit_log
                WHERE action = 'tool.executed' AND target = $1 AND detail @> '{"ok": true}'
                    AND COALESCE(detail->'changed', to_jsonb(detail ? 'approval_id')) = 'true'
            )
            """,
            task_id,
        )

    async def task_log(self, task_id: str) -> list[tuple[str, dict[str, Any]]]:
        rows = await self.pool.fetch(
            "SELECT action, detail FROM audit_log WHERE target = $1 ORDER BY id", task_id
        )
        return [(r["action"], r["detail"]) for r in rows]

    async def was_recorded(self, action: str) -> bool:
        return await self.pool.fetchval(
            "SELECT EXISTS (SELECT 1 FROM audit_log WHERE action = $1)", action
        )

    async def list_audit_since(
        self, since: datetime, *actions: str
    ) -> list[tuple[str, str, dict[str, Any], datetime]]:
        rows = await self.pool.fetch(
            """
            SELECT action, target, detail, created_at FROM audit_log
            WHERE action = ANY($2) AND created_at >= $1 ORDER BY id
            """,
            since,
            list(actions),
        )
        return [(r["action"], r["target"], r["detail"], r["created_at"]) for r in rows]

    async def tool_usage(self) -> list[ToolUsage]:
        rows = await self.pool.fetch(
            """
            SELECT detail->>'tool_name' AS name,
                   count(*) FILTER (WHERE detail @> '{"ok": true}') AS ok,
                   count(*) FILTER (WHERE NOT detail @> '{"ok": true}') AS failed,
                   max(created_at) AS last_at
            FROM audit_log WHERE action = 'tool.executed' AND NOT detail ? 'denied'
            GROUP BY 1 ORDER BY count(*) DESC, 1
            """
        )
        return [ToolUsage(**r) for r in rows]

    async def list_vault_injections(self) -> list[tuple[str, str, datetime]]:
        rows = await self.pool.fetch(
            """
            SELECT target, detail->>'field' AS field, max(created_at) AS last_at
            FROM audit_log WHERE action = 'vault.injected'
            GROUP BY 1, 2 ORDER BY 1, 2
            """
        )
        return [(r["target"], r["field"], r["last_at"]) for r in rows]

    async def list_vault_updates(self) -> dict[str, datetime]:
        rows = await self.pool.fetch(
            "SELECT target, max(created_at) AS last_at FROM audit_log "
            "WHERE action = 'vault.updated' GROUP BY 1"
        )
        return {r["target"]: r["last_at"] for r in rows}

    # --- 볼트 ---

    async def add_vault_record(self, record: VaultRecord) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """
                INSERT INTO vault_items (id, kind, label, domains, fields, ciphertext, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                """,
                record.id,
                record.kind,
                record.label,
                record.domains,
                record.fields,
                record.ciphertext,
                record.created_at,
            )
            if record.login_host is not None:
                await conn.execute(
                    "INSERT INTO vault_login_hosts (item_id, host) VALUES ($1, $2)",
                    record.id,
                    record.login_host,
                )
            await _audit(conn, "user", "vault.created", record.id, {"kind": record.kind})

    async def get_vault_record(self, item_id: str) -> VaultRecord | None:
        row = await self.pool.fetchrow(f"{_VAULT_RECORDS} WHERE id = $1", item_id)
        return VaultRecord(**row) if row else None

    async def list_vault_records(self) -> list[VaultRecord]:
        rows = await self.pool.fetch(f"{_VAULT_RECORDS} ORDER BY created_at, id")
        return [VaultRecord(**r) for r in rows]

    async def update_vault_record(self, record: VaultRecord) -> bool:
        async with self.pool.acquire() as conn, conn.transaction():
            changed = await conn.fetchval(
                "UPDATE vault_items SET fields = $2, ciphertext = $3 WHERE id = $1 RETURNING id",
                record.id,
                record.fields,
                record.ciphertext,
            )
            if changed is None:
                return False
            await _audit(conn, "user", "vault.updated", record.id, {})
        return True

    async def delete_vault_record(self, item_id: str) -> bool:
        async with self.pool.acquire() as conn, conn.transaction():
            deleted = await conn.fetchval(
                "DELETE FROM vault_items WHERE id = $1 RETURNING id", item_id
            )
            if deleted is None:
                return False
            await _audit(conn, "user", "vault.deleted", item_id, {})
        return True

    # --- 외부 서비스 연결 ---

    async def save_connection(self, record: ConnectionRecord) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                """
                INSERT INTO connections (name, account, scopes, ciphertext, connected_at)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (name) DO UPDATE SET
                    account = EXCLUDED.account, scopes = EXCLUDED.scopes,
                    ciphertext = EXCLUDED.ciphertext, connected_at = EXCLUDED.connected_at
                """,
                record.name,
                record.account,
                record.scopes,
                record.ciphertext,
                record.connected_at,
            )
            await _audit(conn, "user", "connector.saved", record.name, {"scopes": record.scopes})

    async def get_connection(self, name: str) -> ConnectionRecord | None:
        row = await self.pool.fetchrow("SELECT * FROM connections WHERE name = $1", name)
        return ConnectionRecord(**row) if row else None

    async def delete_connection(self, name: str) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            deleted = await conn.fetchval(
                "DELETE FROM connections WHERE name = $1 RETURNING name", name
            )
            if deleted is not None:
                await _audit(conn, "user", "connector.deleted", name, {})

    # --- 장기 기억 ---

    async def add_memory(
        self, content: str, *, actor: str = "user", said_at: datetime | None = None
    ) -> s.Memory:
        async with self.pool.acquire() as conn, conn.transaction():
            return await _add_memory(conn, content, actor, said_at)

    async def list_memories(self) -> list[s.Memory]:
        rows = await self.pool.fetch("SELECT * FROM memories ORDER BY updated_at DESC, id DESC")
        return [_memory(r) for r in rows]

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
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """
                UPDATE memories
                SET content = $2, embedding = NULL, updated_at = COALESCE($3, now()),
                    metadata = metadata || jsonb_build_object(
                        'previous',
                        CASE WHEN $6 THEN '[]'::jsonb ELSE COALESCE(metadata->'previous', '[]'::jsonb) END
                            || $5::jsonb
                    )
                WHERE id = $1 AND updated_at = COALESCE($4, updated_at) RETURNING *
                """,
                memory_id,
                content,
                said_at,
                unchanged_since,
                [{"content": text, "changed_at": at.isoformat()} for text, at in gone],
                forget_previous,
            )
            if row is None:
                return None
            await _audit(conn, actor, "memory.updated", memory_id, {})
            for text, at in still:
                await _add_memory(conn, text, actor, at)
        return _memory(row)

    async def delete_memory(
        self, memory_id: str, *, content: str | None = None, actor: str = "user"
    ) -> bool:
        async with self.pool.acquire() as conn, conn.transaction():
            deleted = await conn.fetchval(
                """
                DELETE FROM memories
                WHERE id = $1 AND ($2::text IS NULL OR content = $2) RETURNING id
                """,
                memory_id,
                content,
            )
            if deleted is not None:
                await _audit(conn, actor, "memory.deleted", memory_id, {})
        return deleted is not None

    # --- 답하는 방식의 규칙 ---

    async def list_rules(self) -> list[s.Rule]:
        rows = await self.pool.fetch("SELECT * FROM rules ORDER BY updated_at DESC, id DESC")
        return [_rule(r) for r in rows]

    async def change_rules(
        self, changes: dict[str, s.Rule | None], *, actor: str = "user"
    ) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            rows = await conn.fetch(
                "SELECT * FROM rules WHERE id = ANY($1) FOR UPDATE", list(changes)
            )
            old = {row["id"]: _rule(row) for row in rows}
            before = {
                rule_id: old[rule_id].model_dump(mode="json") if rule_id in old else None
                for rule_id in changes
            }
            ended = await conn.fetchval("SELECT ended FROM rule_undo FOR UPDATE")
            over = with_ended(
                [s.Rule.model_validate(rule) for rule in ended or []],
                {rule_id: old.get(rule_id) for rule_id in changes},
                changes,
            )
            await conn.execute(
                """
                INSERT INTO rule_undo (before, ended) VALUES ($1, $2)
                ON CONFLICT (only_row)
                DO UPDATE SET before = excluded.before, ended = excluded.ended
                """,
                before,
                [rule.model_dump(mode="json") for rule in over],
            )
            await conn.execute("DELETE FROM rules WHERE id = ANY($1)", list(changes))
            for rule_id, rule in changes.items():
                if rule is not None:
                    await conn.execute(
                        """
                        INSERT INTO rules
                            (id, instruction, said, message_id, enabled, created_at, updated_at)
                        VALUES ($1, $2, $3, $4, $5, $6, $7)
                        """,
                        *rule.model_dump().values(),
                    )
                await _audit(conn, actor, rule_action(old.get(rule_id), rule), rule_id, {})

    async def rules_before(self) -> dict[str, s.Rule | None]:
        before = await self.pool.fetchval("SELECT before FROM rule_undo")
        return {
            rule_id: s.Rule.model_validate(rule) if rule is not None else None
            for rule_id, rule in (before or {}).items()
        }

    async def ended_rules(self) -> list[s.Rule]:
        ended = await self.pool.fetchval("SELECT ended FROM rule_undo")
        return [s.Rule.model_validate(rule) for rule in ended or []]

    # --- 개선 요청 ---

    async def add_improvement(
        self, *, kind: str, title: str, body: str, message_id: str | None = None
    ) -> Improvement:
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                f"""
                INSERT INTO improvements (id, kind, title, body, message_id, created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, now(), now()) RETURNING {_IMPROVEMENT}
                """,
                new_id(s.IMPROVEMENT_PREFIX),
                kind,
                title,
                body,
                message_id,
            )
            await _audit(conn, "user", "improvement.created", row["id"], {"kind": kind})
        return Improvement(**row)

    async def get_improvement(
        self, improvement_id: str, *, lock: bool = False
    ) -> Improvement | None:
        row = await self.pool.fetchrow(
            f"SELECT {_IMPROVEMENT} FROM improvements WHERE id = $1{' FOR UPDATE' if lock else ''}",
            improvement_id,
        )
        return Improvement(**row) if row else None

    async def list_improvements(
        self, *, unfinished: bool = False, limit: int = 20
    ) -> list[Improvement]:
        rows = await self.pool.fetch(
            f"""
            SELECT {_IMPROVEMENT} FROM improvements WHERE NOT $1 OR status <> ALL($2::text[])
            ORDER BY created_at DESC, id DESC LIMIT $3
            """,
            unfinished,
            list(IMPROVEMENT_FINISHED),
            limit,
        )
        return [Improvement(**r) for r in rows]

    async def update_improvement(self, improvement_id: str, **fields: Any) -> Improvement:
        unknown = fields.keys() - IMPROVEMENT_FIELDS
        if unknown:
            raise ValueError(f"unknown improvement fields: {sorted(unknown)}")
        assignments = "".join(f"{name} = ${i}, " for i, name in enumerate(fields, start=2))
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                f"UPDATE improvements SET {assignments}updated_at = now() WHERE id = $1"
                f" RETURNING {_IMPROVEMENT}",
                improvement_id,
                *fields.values(),
            )
            if row is None:
                raise KeyError(improvement_id)
            await _audit(
                conn, "system", "improvement.updated", improvement_id, {"status": row["status"]}
            )
        return Improvement(**row)

    async def search_messages(
        self, terms: list[str], *, exclude_id: str | None = None, limit: int = 8
    ) -> list[s.ChatMessage]:
        rows = await self.pool.fetch(
            """
            SELECT m.* FROM messages m, LATERAL (
                SELECT count(*) AS score FROM unnest($1::text[]) term
                WHERE strpos(lower(m.text), term) > 0
            ) matched
            WHERE m.role IN ('user', 'assistant') AND m.id IS DISTINCT FROM $2 AND score > 0
            ORDER BY score DESC, m.created_at DESC, m.id DESC
            LIMIT $3
            """,
            terms,
            exclude_id,
            limit,
        )
        return [s.ChatMessage(**r) for r in rows]

    async def find_messages(
        self, conversation_id: str, patterns: list[str], *, limit: int, cursor: str | None = None
    ) -> tuple[list[s.ChatMessage], str | None]:
        rows = await self.pool.fetch(
            """
            SELECT m.id, m.conversation_id, m.role, said AS text, m.task_id, m.created_at
            FROM messages m, LATERAL (
                SELECT CASE m.role WHEN 'assistant' THEN regexp_replace(m.text, $2, '')
                                   ELSE m.text END AS said
            ) shown
            WHERE m.conversation_id = $1 AND m.role IN ('user', 'assistant')
              AND ($3::timestamptz IS NULL OR (m.created_at, m.id) < ($3, $4))
              AND said ~* ALL($5::text[])
            ORDER BY m.created_at DESC, m.id DESC
            LIMIT $6
            """,
            conversation_id,
            RECEIPT,
            await self._sent_at(conversation_id, cursor),
            cursor,
            patterns,
            limit + 1,
        )
        items = [s.ChatMessage(**r) for r in rows[:limit]]
        return items, items[-1].id if len(rows) > limit else None

    async def _sent_at(self, conversation_id: str, cursor: str | None) -> datetime | None:
        """이어 읽을 자리로 준 메시지의 때."""
        if cursor is None:
            return None
        sent_at = await self.pool.fetchval(
            "SELECT created_at FROM messages WHERE id = $1 AND conversation_id = $2",
            cursor,
            conversation_id,
        )
        if sent_at is None:
            raise CursorNotFound(cursor)
        return sent_at

    # --- 대화 / 메시지 ---

    async def ensure_conversation(self, conversation_id: str | None) -> str:
        conversation_id = conversation_id or new_id("conv")
        await self.pool.execute(
            "INSERT INTO conversations (id) VALUES ($1) ON CONFLICT (id) DO NOTHING",
            conversation_id,
        )
        return conversation_id

    async def merge_conversations(self, conversation_id: str) -> int:
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO conversations (id) VALUES ($1) ON CONFLICT (id) DO NOTHING",
                conversation_id,
            )
            await conn.execute(
                """
                WITH first AS (
                    SELECT DISTINCT ON (m.conversation_id) m.id, m.role, m.task_id
                    FROM messages m
                    WHERE m.conversation_id <> $1 AND EXISTS (
                        SELECT 1 FROM tasks t
                        WHERE t.conversation_id = m.conversation_id AND starts_with(t.title, $2)
                    )
                    ORDER BY m.conversation_id, m.created_at, m.id
                )
                DELETE FROM messages USING first
                WHERE messages.id = first.id AND first.role = 'user' AND first.task_id IS NULL
                """,
                conversation_id,
                SCHEDULE_TITLE,
            )
            await conn.execute(
                """
                DELETE FROM messages USING tasks
                WHERE tasks.id = messages.task_id AND tasks.kind = 'background'
                  AND messages.role = 'user' AND messages.conversation_id <> $1
                """,
                conversation_id,
            )
            for table in ("messages", "tasks", "approvals"):
                await conn.execute(
                    f"UPDATE {table} SET conversation_id = $1 WHERE conversation_id <> $1",
                    conversation_id,
                )
            merged = await conn.fetch(
                "DELETE FROM conversations WHERE id <> $1 RETURNING id", conversation_id
            )
            for row in merged:
                await _audit(conn, "system", "conversation.merged", row["id"], {})
        return len(merged)

    async def was_merged(self, conversation_id: str) -> bool:
        return await self.pool.fetchval(
            "SELECT EXISTS (SELECT 1 FROM audit_log WHERE target = $1 AND action = $2)",
            conversation_id,
            "conversation.merged",
        )

    async def move_task_messages(self, task_id: str, conversation_id: str) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "UPDATE messages SET conversation_id = $2 WHERE task_id = $1 AND role <> 'user'",
                task_id,
                conversation_id,
            )
            await conn.execute(
                "UPDATE tasks SET conversation_id = $2 WHERE id = $1", task_id, conversation_id
            )
            await conn.execute(
                "UPDATE approvals SET conversation_id = $2 WHERE task_id = $1",
                task_id,
                conversation_id,
            )
            await conn.execute(
                "UPDATE conversations SET updated_at = now() WHERE id = $1", conversation_id
            )

    async def delete_conversation(
        self, conversation_id: str, *, actor: str = "user", only_idle: bool = False
    ) -> DeletedConversation | None:
        async with self.pool.acquire() as conn, conn.transaction():
            exists = await conn.fetchval(
                "SELECT 1 FROM conversations WHERE id = $1 FOR UPDATE", conversation_id
            )
            if exists is None:
                return None
            # 대화를 잠근 뒤에 본다. 먼저 보면 그사이 받은 말이 함께 지워진다.
            if only_idle and await conn.fetchval(
                """
                SELECT EXISTS (SELECT 1 FROM tasks WHERE conversation_id = $1
                               AND status NOT IN ('completed', 'failed', 'canceled'))
                    OR EXISTS (SELECT 1 FROM approvals WHERE conversation_id = $1
                               AND status = 'pending')
                """,
                conversation_id,
            ):
                raise ConversationBusy(conversation_id)
            # messages·chat_requests 는 conversations 를 따라 CASCADE 로, files 는 messages 를
            # 따라 CASCADE 로 지워진다. tasks.conversation_id 는 SET NULL 로 남는다.
            counts = await conn.fetchrow(
                """
                SELECT
                    (SELECT count(*) FROM messages WHERE conversation_id = $1) AS messages,
                    (SELECT count(*) FROM files f JOIN messages m ON m.id = f.message_id
                      WHERE m.conversation_id = $1) AS files
                """,
                conversation_id,
            )
            if actor == "user":
                # 승인 알림에는 대화 id 없이 태스크 id 만 있다.
                await conn.execute(
                    """
                    DELETE FROM notification_outbox WHERE payload->>'conversation_id' = $1
                        OR payload->>'task_id' IN (SELECT id FROM tasks WHERE conversation_id = $1)
                    """,
                    conversation_id,
                )
                await conn.execute(
                    """
                    UPDATE tasks SET title = $2, result = NULL, error = NULL
                    WHERE conversation_id = $1
                    """,
                    conversation_id,
                    DELETED_TITLE,
                )
                await conn.execute(
                    """
                    UPDATE approvals
                    SET summary = $2, arguments = '{}', card = NULL, decision_note = NULL
                    WHERE conversation_id = $1
                    """,
                    conversation_id,
                    DELETED_TITLE,
                )
            # 규칙은 남기고 옮겨 적은 사용자의 말만 지운다.
            await conn.execute(
                """
                UPDATE rule_undo SET
                    before = CASE WHEN EXISTS (
                        SELECT 1 FROM jsonb_each(before) rule JOIN messages m
                            ON m.id = rule.value->>'message_id' WHERE m.conversation_id = $1)
                        THEN '{}' ELSE before END,
                    ended = (
                        SELECT COALESCE(jsonb_agg(rule ORDER BY place), '[]')
                        FROM jsonb_array_elements(ended) WITH ORDINALITY AS one (rule, place)
                        WHERE NOT EXISTS (
                            SELECT 1 FROM messages m
                            WHERE m.id = rule->>'message_id' AND m.conversation_id = $1))
                """,
                conversation_id,
            )
            await conn.execute(
                """
                UPDATE rules SET said = '', message_id = NULL
                WHERE message_id IN (SELECT id FROM messages WHERE conversation_id = $1)
                """,
                conversation_id,
            )
            await conn.execute("DELETE FROM conversations WHERE id = $1", conversation_id)
            deleted = DeletedConversation(messages=counts["messages"], files=counts["files"])
            await _audit(
                conn,
                actor,
                "conversation.deleted",
                conversation_id,
                {"messages": deleted.messages, "files": deleted.files},
            )
        return deleted

    async def export_conversation(self, conversation_id: str) -> list[s.ChatMessage]:
        rows = await self.pool.fetch(
            "SELECT * FROM messages WHERE conversation_id = $1 ORDER BY created_at, id",
            conversation_id,
        )
        files = await self.pool.fetch(
            f"SELECT message_id, {_FILE_INFO} FROM files WHERE message_id = ANY($1)"
            " ORDER BY position, created_at, id",
            [r["id"] for r in rows],
        )
        attached: dict[str, list[s.FileInfo]] = {}
        for file in map(dict, files):
            attached.setdefault(file.pop("message_id"), []).append(s.FileInfo(**file))
        return [s.ChatMessage(**r, attachments=attached.get(r["id"], [])) for r in rows]

    # 대화 목록은 첫 사용자 메시지를 제목으로 쓰고, 마지막으로 메시지가 오간 순서로 돌려준다.
    _CONVERSATION_SELECT = """
        SELECT c.id, COALESCE(c.title, f.text) AS title_text, c.created_at, c.updated_at
        FROM conversations c
        LEFT JOIN LATERAL (
            SELECT m.text FROM messages m
            WHERE m.conversation_id = c.id AND m.role = 'user'
            ORDER BY m.created_at, m.id
            LIMIT 1
        ) f ON true
    """

    async def list_conversations(self, limit: int = 50) -> list[s.Conversation]:
        rows = await self.pool.fetch(
            self._CONVERSATION_SELECT + " ORDER BY c.updated_at DESC, c.id DESC LIMIT $1",
            limit,
        )
        return [_conversation_item(r) for r in rows]

    async def get_conversation(self, conversation_id: str) -> s.Conversation | None:
        row = await self.pool.fetchrow(
            self._CONVERSATION_SELECT + " WHERE c.id = $1", conversation_id
        )
        return _conversation_item(row) if row is not None else None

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
        now = utcnow()
        async with self.pool.acquire() as conn, conn.transaction():
            # 대화를 모두 지우는 중이면 끝날 때까지 기다렸다가, 새로 만든 대화에서 받는다.
            await conn.execute(
                """
                INSERT INTO conversations (id) VALUES ($1)
                ON CONFLICT (id) DO UPDATE SET updated_at = conversations.updated_at
                """,
                conversation_id,
            )
            row = await conn.fetchrow(
                """
                INSERT INTO chat_requests (conversation_id, client_message_id, message_id,
                                           task_id, run_id, created_at)
                VALUES ($1, $2, $3, $4, $5, $6)
                ON CONFLICT (conversation_id, client_message_id) DO NOTHING
                RETURNING *
                """,
                conversation_id,
                client_message_id,
                message_id,
                task_id,
                run_id,
                now,
            )
            if row is None:
                # 같은 id 가 먼저 접수됐다. 그 쪽 트랜잭션이 끝난 뒤라 기록을 읽을 수 있다.
                row = await conn.fetchrow(
                    """
                    SELECT * FROM chat_requests
                    WHERE conversation_id = $1 AND client_message_id = $2
                    """,
                    conversation_id,
                    client_message_id,
                )
                return ChatRequestRecord(**dict(row)), False
            await conn.execute(
                """
                INSERT INTO messages (id, conversation_id, role, text, task_id, created_at,
                                      reply_to_message_id)
                VALUES ($1, $2, 'user', $3, $4, $5, $6)
                """,
                message_id,
                conversation_id,
                text,
                task_id,
                now,
                reply_to_message_id,
            )
            await _attach_files(conn, message_id, file_ids)
            await conn.execute(
                "UPDATE conversations SET updated_at = now() WHERE id = $1", conversation_id
            )
            await conn.execute(
                """
                INSERT INTO tasks (id, kind, status, conversation_id, title, created_at, updated_at)
                VALUES ($1, 'chat', 'queued', $2, $3, $4, $4)
                """,
                task_id,
                conversation_id,
                title,
                now,
            )
            return ChatRequestRecord(**dict(row)), True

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
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """
                INSERT INTO messages (id, conversation_id, role, text, task_id, created_at,
                                      reply_to_message_id)
                VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING *
                """,
                message_id or new_id("msg"),
                conversation_id,
                role,
                text,
                task_id,
                utcnow(),
                reply_to_message_id,
            )
            await _attach_files(conn, row["id"], file_ids)
            await conn.execute(
                "UPDATE conversations SET updated_at = now() WHERE id = $1", conversation_id
            )
        return s.ChatMessage(**row)

    async def get_message(self, message_id: str) -> s.ChatMessage | None:
        row = await self.pool.fetchrow("SELECT * FROM messages WHERE id = $1", message_id)
        return s.ChatMessage(**row) if row is not None else None

    async def answer_with(self, message_id: str, task_id: str) -> None:
        await self.pool.execute(
            "UPDATE messages SET answered_by_task_id = $2 WHERE id = $1", message_id, task_id
        )

    async def list_task_messages(self, task_id: str) -> list[s.ChatMessage]:
        rows = await self.pool.fetch(
            """
            SELECT * FROM messages WHERE task_id = $1 OR answered_by_task_id = $1
            ORDER BY created_at, id
            """,
            task_id,
        )
        return [s.ChatMessage(**r) for r in rows]

    async def get_notes(self, conversation_id: str) -> ConversationNotes:
        row = await self.pool.fetchrow(
            """
            SELECT summary, summarized_until, learned_until FROM conversation_notes
            WHERE conversation_id = $1
            """,
            conversation_id,
        )
        return ConversationNotes(**row) if row else ConversationNotes()

    async def save_notes(self, conversation_id: str, **fields: Any) -> None:
        names = [f.name for f in dataclass_fields(ConversationNotes) if f.name in fields]
        places = ", ".join(f"${i}" for i in range(2, len(names) + 2))
        updates = ", ".join(f"{name} = EXCLUDED.{name}" for name in names)
        await self.pool.execute(
            f"""
            INSERT INTO conversation_notes (conversation_id, {", ".join(names)})
            VALUES ($1, {places})
            ON CONFLICT (conversation_id) DO UPDATE SET {updates}
            """,
            conversation_id,
            *(fields[name] for name in names),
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
        before = await self._sent_at(conversation_id, cursor)
        order = "ASC" if oldest else "DESC"
        rows = await self.pool.fetch(
            f"""
            SELECT * FROM messages
            WHERE conversation_id = $1
              AND ($2::timestamptz IS NULL OR (created_at, id) < ($2, $3))
              AND ($5::timestamptz IS NULL OR created_at > $5)
            ORDER BY created_at {order}, id {order}
            LIMIT $4
            """,
            conversation_id,
            before,
            cursor,
            limit + 1,
            after,
        )
        files = await self.pool.fetch(
            f"SELECT message_id, {_FILE_INFO} FROM files WHERE message_id = ANY($1)"
            " ORDER BY position, created_at, id",
            [r["id"] for r in rows[:limit]],
        )
        attached: dict[str, list[s.FileInfo]] = {}
        for file in map(dict, files):
            attached.setdefault(file.pop("message_id"), []).append(s.FileInfo(**file))
        items = [
            s.ChatMessage(**r, attachments=attached.get(r["id"], []))
            for r in (rows[:limit] if oldest else reversed(rows[:limit]))
        ]
        return items, items[0].id if len(rows) > limit and not oldest else None

    # --- 파일 ---

    async def add_file(self, file: FileRecord) -> None:
        await self.pool.execute(
            "DELETE FROM files WHERE message_id IS NULL AND created_at < $1",
            utcnow() - UNSENT_FILE_TTL,
        )
        await self.pool.execute(
            """
            INSERT INTO files
                (id, name, mime, kind, size, data, pages, images, created_at, width, height,
                 duration_ms, scenes_ms, made)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
            """,
            file.id,
            file.name,
            file.mime,
            file.kind,
            file.size,
            file.data,
            file.pages,
            file.images,
            file.created_at,
            file.width,
            file.height,
            file.duration_ms,
            file.scenes_ms,
            file.made,
        )

    async def get_file(self, file_id: str) -> FileRecord | None:
        row = await self.pool.fetchrow(f"SELECT {_FILE_RECORD} FROM files WHERE id = $1", file_id)
        return FileRecord(**row) if row is not None else None

    async def list_message_files(self, message_id: str) -> list[FileRecord]:
        rows = await self.pool.fetch(
            f"SELECT {_FILE_RECORD} FROM files WHERE message_id = $1"
            " ORDER BY position, created_at, id",
            message_id,
        )
        return [FileRecord(**row) for row in rows]

    async def search_files(
        self, words: list[str], limit: int = 20
    ) -> list[tuple[s.FileInfo, str]]:
        rows = await self.pool.fetch(
            f"""
            SELECT {_FILE_INFO}, talk FROM files
            JOIN LATERAL (
                SELECT string_agg(m.text, E'\\n' ORDER BY m.created_at) AS talk
                FROM messages asked JOIN messages m
                  ON coalesce(m.answered_by_task_id, m.task_id)
                     = coalesce(asked.answered_by_task_id, asked.task_id)
                 AND m.role IN ('user', 'assistant')
                WHERE asked.id = files.message_id
            ) t ON talk IS NOT NULL
            WHERE NOT EXISTS (
                SELECT 1 FROM unnest($1::text[]) AS word
                WHERE strpos(
                    lower(concat_ws(' ', name, array_to_string(pages, ' '), talk)), lower(word)
                ) = 0
            )
            ORDER BY created_at DESC, id DESC LIMIT $2
            """,
            words,
            limit,
        )
        return [
            (s.FileInfo(**{k: v for k, v in row.items() if k != "talk"}), row["talk"].strip())
            for row in rows
        ]

    async def list_shared_files(
        self,
        conversation_id: str,
        kinds: list[str],
        *,
        limit: int,
        cursor: str | None = None,
    ) -> tuple[list[s.SharedFile], str | None]:
        order = ("m.created_at", "m.id", "f.position", "f.created_at", "f.id")
        joined = """
            FROM files f JOIN messages m ON m.id = f.message_id
            WHERE m.conversation_id = $1 AND m.role IN ('user', 'assistant')
        """
        before = ""
        args: list[Any] = [conversation_id, kinds, limit + 1]
        if cursor is not None:
            last = await self.pool.fetchrow(
                f"SELECT {', '.join(order)} {joined} AND f.id = $2", conversation_id, cursor
            )
            if last is None:
                raise CursorNotFound(cursor)
            before = f"AND ({', '.join(order)}) < ($4, $5, $6, $7, $8)"
            args += last.values()
        rows = await self.pool.fetch(
            f"""
            SELECT m.id AS message_id, m.created_at AS sent_at,
                   {", ".join(f"f.{name}" for name in _FILE_INFO.split(", "))}
            {joined} AND f.kind = ANY($2) {before}
            ORDER BY {", ".join(f"{name} DESC" for name in order)} LIMIT $3
            """,
            *args,
        )
        items = [
            s.SharedFile(
                message_id=row.pop("message_id"), sent_at=row.pop("sent_at"), file=s.FileInfo(**row)
            )
            for row in map(dict, rows[:limit])
        ]
        return items, items[-1].file.id if len(rows) > limit else None

    # --- 태스크 ---

    async def create_task(
        self, *, kind: str, conversation_id: str | None = None, title: str | None = None
    ) -> s.Task:
        row = await self.pool.fetchrow(
            """
            INSERT INTO tasks (id, kind, status, conversation_id, title)
            VALUES ($1, $2, $3, $4, $5) RETURNING *
            """,
            new_id("task"),
            kind,
            s.TaskStatus.QUEUED.value,
            conversation_id,
            title,
        )
        return s.Task(**row)

    async def get_task(self, task_id: str, *, lock: bool = False) -> s.Task | None:
        if lock:
            # delete_conversation 처럼 대화부터 잠근다. 순서가 엇갈리면 서로 기다리다 한쪽이 실패한다.
            await self.pool.execute(
                """
                SELECT 1 FROM conversations
                WHERE id = (SELECT conversation_id FROM tasks WHERE id = $1) FOR UPDATE
                """,
                task_id,
            )
        row = await self.pool.fetchrow(
            f"SELECT * FROM tasks WHERE id = $1{' FOR UPDATE' if lock else ''}", task_id
        )
        return s.Task(**row) if row else None

    async def update_task(self, task_id: str, **fields: Any) -> s.Task:
        unknown = fields.keys() - TASK_FIELDS
        if unknown:
            raise ValueError(f"unknown task fields: {sorted(unknown)}")
        if "status" in fields:
            fields["status"] = s.TaskStatus(fields["status"]).value
        assignments = "".join(f"{name} = ${i}, " for i, name in enumerate(fields, start=2))
        async with self.pool.acquire() as conn, conn.transaction():
            previous = await conn.fetchval(
                "SELECT status FROM tasks WHERE id = $1 FOR UPDATE", task_id
            )
            if previous is None:
                raise KeyError(task_id)
            row = await conn.fetchrow(
                f"UPDATE tasks SET {assignments}updated_at = now() WHERE id = $1 RETURNING *",
                task_id,
                *fields.values(),
            )
            task = s.Task(**row)
            action = AUDITED_TASK_STATUSES.get(task.status)
            if action and task.status.value != previous:
                await _audit(conn, "system", action, task_id, {"kind": task.kind})
        return task

    async def list_tasks(
        self, status: s.TaskStatus | None = None, limit: int = 50, *, kind: str | None = None
    ) -> list[s.Task]:
        rows = await self.pool.fetch(
            """
            SELECT * FROM tasks
            WHERE ($1::text IS NULL OR status = $1) AND ($3::text IS NULL OR kind = $3)
            ORDER BY created_at DESC LIMIT $2
            """,
            status.value if status else None,
            limit,
            kind,
        )
        return [s.Task(**r) for r in rows]

    async def list_unfinished_tasks(self) -> list[s.Task]:
        rows = await self.pool.fetch(
            "SELECT * FROM tasks WHERE status NOT IN ('completed', 'failed', 'canceled')"
        )
        return [s.Task(**r) for r in rows]

    async def list_jobs(self, limit: int) -> list[tuple[s.Task, str | None]]:
        rows = await self.pool.fetch(
            """
            WITH jobs AS (
                SELECT *, status IN ('completed', 'failed', 'canceled') AS ended FROM tasks
                WHERE kind = 'background' AND conversation_id IS NOT NULL
                ORDER BY ended, updated_at DESC LIMIT $1
            ), told AS (
                SELECT DISTINCT ON (task_id) task_id, id FROM messages
                WHERE role = 'assistant' AND task_id IN (SELECT id FROM jobs)
                ORDER BY task_id, created_at DESC, id DESC
            )
            SELECT jobs.*, told.id AS message_id FROM jobs LEFT JOIN told ON told.task_id = jobs.id
            ORDER BY ended, updated_at DESC
            """,
            limit,
        )
        return [(s.Task(**r), r["message_id"]) for r in rows]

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
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """
                INSERT INTO approvals (id, task_id, conversation_id, tool_name, summary, risk,
                                       arguments, status, created_at, expires_at, card)
                VALUES ($1, $2, $3, $4, $5, $6, $7, 'pending', $8, $9, $10) RETURNING *
                """,
                approval_id,
                task_id,
                conversation_id,
                tool_name,
                summary,
                risk.value,
                arguments,
                now,
                now + timedelta(seconds=ttl_seconds),
                card.model_dump(mode="json") if card else None,
            )
            await conn.execute(
                """
                UPDATE tasks SET status = 'waiting_approval', approval_id = $2,
                                 title = CASE WHEN kind = 'background' OR starts_with(title, $4)
                                              THEN title ELSE $3 END,
                                 updated_at = now()
                WHERE id = $1
                """,
                task_id,
                approval_id,
                summary[:60],
                SCHEDULE_TITLE,
            )
            await _audit(
                conn,
                "system",
                "approval.requested",
                row["id"],
                {"task_id": task_id, "tool_name": tool_name, "risk": risk.value},
            )
        return s.Approval(**row)

    async def get_approval(self, approval_id: str) -> s.Approval:
        row = await self.pool.fetchrow("SELECT * FROM approvals WHERE id = $1", approval_id)
        if row is None:
            raise ApprovalNotFound(approval_id)
        return s.Approval(**row)

    async def list_approvals(
        self, status: s.ApprovalStatus | None = None, *, execution: str | None = None
    ) -> list[s.Approval]:
        rows = await self.pool.fetch(
            """
            SELECT * FROM approvals
            WHERE ($1::text IS NULL OR status = $1) AND ($2::text IS NULL OR execution = $2)
            ORDER BY created_at DESC
            """,
            status.value if status else None,
            execution,
        )
        return [s.Approval(**r) for r in rows]

    async def _resolve_approval(
        self,
        approval_id: str,
        status: s.ApprovalStatus,
        note: str | None,
        actor: str,
        *,
        only_before_expiry: bool = False,
    ) -> s.Approval | None:
        expiry_condition = " AND expires_at > now()" if only_before_expiry else ""
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                f"""
                UPDATE approvals SET status = $2, decision_note = $3, decided_at = now()
                WHERE id = $1 AND status = 'pending'{expiry_condition} RETURNING *
                """,
                approval_id,
                status.value,
                note,
            )
            if row is None:
                return None
            await _audit(
                conn, actor, f"approval.{status.value}", approval_id, {"task_id": row["task_id"]}
            )
        return s.Approval(**row)

    async def decide_approval(
        self, approval_id: str, decision: str, note: str | None = None
    ) -> s.Approval:
        status = (
            s.ApprovalStatus.APPROVED if decision == "approve" else s.ApprovalStatus.REJECTED
        )
        approval = await self._resolve_approval(
            approval_id, status, note, "user", only_before_expiry=True
        )
        if approval is not None:
            return approval
        # 결정하지 못했다: 이미 결정됐거나, 결정 시점에 이미 만료됐다.
        expired = await self._resolve_approval(
            approval_id,
            s.ApprovalStatus.EXPIRED,
            "ttl_expired_default_reject",
            "system",
        )
        if expired is not None:
            # 만료 타이머가 돌지 않았더라도 결정 시점에 만료됐으면 실행하지 않는다 (기본 거절).
            raise ApprovalExpired(f"approval {approval_id} is expired")
        current = await self.get_approval(approval_id)
        raise ApprovalAlreadyDecided(
            f"approval {approval_id} is already {current.status.value}"
        )

    async def expire_approval(self, approval_id: str) -> s.Approval | None:
        return await self._resolve_approval(
            approval_id, s.ApprovalStatus.EXPIRED, "ttl_expired_default_reject", "system"
        )

    async def start_execution(self, approval_id: str) -> s.Approval | None:
        row = await self.pool.fetchrow(
            """
            UPDATE approvals SET execution = 'started'
            WHERE id = $1 AND status = 'approved' AND execution IS NULL RETURNING *
            """,
            approval_id,
        )
        return s.Approval(**row) if row else None

    async def finish_execution(
        self, approval_id: str, outcome: Literal["succeeded", "failed", "unknown"]
    ) -> None:
        await self.pool.execute(
            "UPDATE approvals SET execution = $2 WHERE id = $1 AND execution = 'started'",
            approval_id,
            outcome,
        )

    async def settle_approval(
        self, approval_id: str, settled: Literal["done", "not_done", "redone"]
    ) -> s.Approval | None:
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """
                UPDATE approvals SET settled = $2
                WHERE id = $1 AND execution = 'unknown' AND settled IS NULL RETURNING *
                """,
                approval_id,
                settled,
            )
            if row is None:
                return None
            by = "system" if settled == "redone" else "user"
            await _audit(conn, by, "approval.settled", approval_id, {"settled": settled})
        return s.Approval(**row)

    # --- 기기 / 알림 ---

    async def register_device(self, req: s.DeviceRegisterRequest) -> s.DeviceRegisterResponse:
        row = await self.pool.fetchrow(
            """
            INSERT INTO devices (device_id, name, platform, app_version)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (device_id) DO UPDATE SET
                name = EXCLUDED.name, platform = EXCLUDED.platform,
                app_version = EXCLUDED.app_version, registered_at = now()
            RETURNING device_id, registered_at
            """,
            req.device_id,
            req.name,
            req.platform,
            req.app_version,
        )
        return s.DeviceRegisterResponse(**row)

    async def list_device_ids(self) -> list[str]:
        rows = await self.pool.fetch("SELECT device_id FROM devices ORDER BY registered_at")
        return [r["device_id"] for r in rows]

    async def sync_device_notifications(
        self, device_id: str, req: s.DeviceNotificationSyncRequest
    ) -> tuple[int, int, str]:
        accepted = 0
        async with self.pool.acquire() as conn, conn.transaction():
            for item in req.items:
                inserted = await conn.fetchval(
                    """
                    INSERT INTO device_notifications (device_id, notification_id, package_name,
                                                      app_name, title, text, posted_at, is_ongoing)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    ON CONFLICT DO NOTHING RETURNING 1
                    """,
                    device_id,
                    item.notification_id,
                    item.package_name,
                    item.app_name,
                    item.title,
                    item.text,
                    item.posted_at,
                    item.is_ongoing,
                )
                accepted += inserted or 0
            stored = await conn.fetchval(
                "SELECT count(*) FROM device_notifications WHERE device_id = $1", device_id
            )
        return accepted, len(req.items) - accepted, f"{device_id}:{stored}"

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
        """번호 순서대로 보이게 하나씩 저장한다. 폰은 마지막 번호의 뒤만 읽으므로, 앞 번호가 늦게 보이면 놓친다.

        atomic() 이 끝날 때까지 다른 알림이 기다린다. 서로 기다리지 않게, 그 안에서는 잠글 것을 다 잠근 뒤에 부른다.
        """
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", OUTBOX_LOCK)
            row = await conn.fetchrow(
                """
                INSERT INTO notification_outbox (device_id, kind, title, body, approval_id, payload)
                VALUES ($1, $2, $3, $4, $5, $6) RETURNING *
                """,
                device_id,
                kind,
                title,
                body,
                approval_id,
                payload or {},
            )
        return _outbox_item(row)

    async def list_outbox(
        self, device_id: str, since_id: str | None = None, limit: int = 50
    ) -> tuple[list[s.OutboxNotification], str | None]:
        rows = await self.pool.fetch(
            """
            SELECT * FROM notification_outbox
            WHERE device_id IN ($1, 'broadcast') AND seq > $2
            ORDER BY seq LIMIT $3
            """,
            device_id,
            parse_outbox_seq(since_id),
            limit,
        )
        items = [_outbox_item(r) for r in rows]
        return items, items[-1].id if items else since_id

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
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """
                INSERT INTO schedules (id, title, prompt, schedule_type, run_at,
                                       interval_seconds, daily_time, weekdays, month_day,
                                       timezone, enabled, next_run_at, silent_if_unchanged,
                                       condition, stop_when_met, created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15,
                        $16, $17)
                RETURNING *
                """,
                schedule.id,
                schedule.title,
                schedule.prompt,
                schedule.schedule_type.value,
                schedule.run_at,
                schedule.interval_seconds,
                schedule.daily_time,
                schedule.weekdays,
                schedule.month_day,
                schedule.timezone,
                schedule.enabled,
                schedule.next_run_at,
                schedule.silent_if_unchanged,
                schedule.condition,
                schedule.stop_when_met,
                schedule.created_at,
                schedule.updated_at,
            )
            await _audit(
                conn,
                "system",
                "schedule.created",
                schedule.id,
                {"schedule_type": schedule.schedule_type.value},
            )
        return s.Schedule(**row)

    async def get_schedule(self, schedule_id: str, *, lock: bool = False) -> s.Schedule:
        row = await self.pool.fetchrow(
            f"SELECT * FROM schedules WHERE id = $1{' FOR UPDATE' if lock else ''}", schedule_id
        )
        if row is None:
            raise ScheduleNotFound(schedule_id)
        return s.Schedule(**row)

    async def list_schedules(self) -> list[s.Schedule]:
        rows = await self.pool.fetch(
            "SELECT * FROM schedules ORDER BY created_at DESC, id DESC"
        )
        return [s.Schedule(**r) for r in rows]

    async def update_schedule(self, schedule_id: str, **fields: Any) -> s.Schedule:
        unknown = fields.keys() - SCHEDULE_FIELDS
        if unknown:
            raise ValueError(f"unknown schedule fields: {sorted(unknown)}")
        if not fields:
            return await self.get_schedule(schedule_id)
        if "schedule_type" in fields:
            fields["schedule_type"] = s.ScheduleType(fields["schedule_type"]).value
        assignments = "".join(f"{name} = ${i}, " for i, name in enumerate(fields, start=2))
        row = await self.pool.fetchrow(
            f"UPDATE schedules SET {assignments}updated_at = now() WHERE id = $1 RETURNING *",
            schedule_id,
            *fields.values(),
        )
        if row is None:
            raise ScheduleNotFound(schedule_id)
        return s.Schedule(**row)

    async def delete_schedule(self, schedule_id: str) -> None:
        async with self.pool.acquire() as conn, conn.transaction():
            deleted = await conn.fetchval(
                "DELETE FROM schedules WHERE id = $1 RETURNING id", schedule_id
            )
            if deleted is None:
                raise ScheduleNotFound(schedule_id)
            await _audit(conn, "system", "schedule.deleted", schedule_id, {})

    async def claim_due_schedule(self, now: datetime) -> s.Schedule | None:
        moment = ensure_utc(now)
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """
                SELECT * FROM schedules
                WHERE enabled AND next_run_at IS NOT NULL AND next_run_at <= $1
                  AND last_status IS DISTINCT FROM 'running'
                ORDER BY next_run_at, id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """,
                moment,
            )
            if row is None:
                return None
            schedule = s.Schedule(**row)
            is_once = schedule.schedule_type is s.ScheduleType.ONCE
            updated = await conn.fetchrow(
                """
                UPDATE schedules
                   SET enabled = $2, next_run_at = $3, last_run_at = $4,
                       last_status = 'running', updated_at = now()
                 WHERE id = $1 RETURNING *
                """,
                schedule.id,
                False if is_once else True,
                None if is_once else compute_next_run_at(schedule, moment),
                moment,
            )
            await _audit(
                conn,
                "system",
                "schedule.claimed",
                schedule.id,
                {"schedule_type": schedule.schedule_type.value},
            )
        return s.Schedule(**updated)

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
        async with self.pool.acquire() as conn, conn.transaction():
            row = await conn.fetchrow(
                """
                UPDATE schedules
                   SET last_status = $2,
                       last_result = COALESCE($3, last_result),
                       last_run_at = COALESCE($4, last_run_at),
                       condition_met = COALESCE($5, condition_met),
                       check_failing = $6,
                       enabled = enabled AND NOT $7,
                       next_run_at = CASE WHEN $7 THEN NULL ELSE next_run_at END,
                       updated_at = now()
                 WHERE id = $1 RETURNING *
                """,
                schedule_id,
                status,
                result,
                ensure_utc(last_run_at) if last_run_at is not None else None,
                condition_met,
                check_failing,
                stop,
            )
            if row is None:
                return None
            await _audit(conn, "system", f"schedule.{status}", schedule_id, {})
        return s.Schedule(**row)


def _conversation_item(row: asyncpg.Record) -> s.Conversation:
    return s.Conversation(
        id=row["id"],
        title=conversation_title_from(row["title_text"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def _add_memory(
    conn: asyncpg.Connection, content: str, actor: str, said_at: datetime | None
) -> s.Memory:
    row = await conn.fetchrow(
        """
        INSERT INTO memories (id, content, created_at, updated_at)
        VALUES ($1, $2, COALESCE($3, now()), COALESCE($3, now())) RETURNING *
        """,
        new_id("mem"),
        content,
        said_at,
    )
    await _audit(conn, actor, "memory.created", row["id"], {})
    return _memory(row)


def _memory(row: asyncpg.Record) -> s.Memory:
    return s.Memory(
        id=row["id"],
        content=row["content"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        previous=row["metadata"].get("previous", []),
    )


def _rule(row: asyncpg.Record) -> s.Rule:
    return s.Rule(**{name: row[name] for name in s.Rule.model_fields})


def _outbox_item(row: asyncpg.Record) -> s.OutboxNotification:
    fields = dict(row)
    return s.OutboxNotification(id=f"ob_{fields.pop('seq'):06d}", **fields)

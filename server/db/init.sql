-- Open Pickle Runtime — PostgreSQL + pgvector 초기 스키마
-- docker-compose 기동 시 자동 적용되고, app/postgres_store.py 의 PostgresStore 가 사용한다.

CREATE EXTENSION IF NOT EXISTS vector;

-- 대화
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 대화 로그 (SQLite 로도 대체 가능한 단순 구조)
CREATE TABLE IF NOT EXISTS messages (
    id               TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
    text             TEXT NOT NULL,
    task_id          TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_conversation_idx
    ON messages (conversation_id, created_at);
-- 답장한 메시지와, 하던 답이 이 말까지 함께 답했으면 그 답의 태스크. app/postgres_store.py 의 MIGRATIONS 와 같다.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS reply_to_message_id TEXT;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS answered_by_task_id TEXT;

-- 메시지에 붙은 파일. message_id 가 NULL 이면 올리기만 하고 아직 보내지 않은 것이다.
-- pages 와 images 는 모델이 읽도록 뽑아 둔 글과 JPEG 이다.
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
    created_at  TIMESTAMPTZ NOT NULL,
    position    INTEGER NOT NULL DEFAULT 0,
    -- 사진을 바로 세웠을 때의 픽셀 크기
    width       INTEGER,
    height      INTEGER
);
CREATE INDEX IF NOT EXISTS files_message_idx ON files (message_id);

-- 중복 전송 멱등성: 같은 대화 안에서 client_message_id 당 채팅 요청 1건만 접수한다.
-- app/postgres_store.py 의 MIGRATIONS 와 같은 정의를 유지한다.
-- 긴 대화를 줄여 둔 요약과, 어디까지 요약하고 기억을 골랐는지
CREATE TABLE IF NOT EXISTS conversation_notes (
    conversation_id   TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    summary           TEXT NOT NULL DEFAULT '',
    summarized_until  TIMESTAMPTZ,
    learned_until     TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS chat_requests (
    conversation_id   TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    client_message_id TEXT NOT NULL,
    message_id        TEXT NOT NULL,
    task_id           TEXT NOT NULL,
    run_id            TEXT NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (conversation_id, client_message_id)
);

-- 태스크 (채팅 실행, 툴 실행, 승인 대기)
CREATE TABLE IF NOT EXISTS tasks (
    id               TEXT PRIMARY KEY,
    -- background 는 사용자가 뒤에서 하라고 맡긴 일. 이미 있는 DB 는 postgres_store.py 의 MIGRATIONS 가 바꾼다.
    kind             TEXT NOT NULL CHECK (kind IN ('chat', 'tool', 'approval', 'background')),
    status           TEXT NOT NULL CHECK (status IN (
                         'queued', 'running', 'waiting_approval',
                         'completed', 'failed', 'canceled')),
    conversation_id  TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    title            TEXT,
    progress         REAL CHECK (progress IS NULL OR (progress >= 0 AND progress <= 1)),
    result           TEXT,
    error            TEXT,
    approval_id      TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS tasks_status_idx ON tasks (status, created_at DESC);

-- 승인 게이트 (고위험 작업 전 사용자 터치 승인)
CREATE TABLE IF NOT EXISTS approvals (
    id               TEXT PRIMARY KEY,
    task_id          TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    conversation_id  TEXT,
    tool_name        TEXT NOT NULL,
    summary          TEXT NOT NULL,
    risk             TEXT NOT NULL CHECK (risk IN ('low', 'medium', 'high')),
    arguments        JSONB NOT NULL DEFAULT '{}'::jsonb,
    status           TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at       TIMESTAMPTZ NOT NULL,
    decided_at       TIMESTAMPTZ,
    decision_note    TEXT,
    execution        TEXT  -- started, succeeded, failed, unknown (시작 전이면 NULL)
);
CREATE INDEX IF NOT EXISTS approvals_pending_idx ON approvals (status, expires_at);

-- 암호화 볼트 (ciphertext 는 AES-256-GCM. 키는 DB 에 두지 않는다)
CREATE TABLE IF NOT EXISTS vault_items (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    label       TEXT NOT NULL,
    domains     TEXT[] NOT NULL,
    fields      TEXT[] NOT NULL,
    ciphertext  BYTEA NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL
);

-- 외부 서비스 연결 (ciphertext 는 볼트 키에서 만든 키로 암호화한 갱신 토큰)
CREATE TABLE IF NOT EXISTS connections (
    name          TEXT PRIMARY KEY,
    account       TEXT NOT NULL,
    scopes        TEXT[] NOT NULL,
    ciphertext    BYTEA NOT NULL,
    connected_at  TIMESTAMPTZ NOT NULL
);

-- 장기 기억 (일반 Vector DB 방식: 임베딩 + 메타데이터, 사용자별 소유)
CREATE TABLE IF NOT EXISTS memories (
    id          TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    namespace   TEXT NOT NULL DEFAULT 'default',
    content     TEXT NOT NULL,
    embedding   VECTOR(1536),
    metadata    JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS memories_embedding_idx
    ON memories USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS memories_namespace_idx ON memories (namespace, created_at DESC);

-- 감사 로그 (누가/언제/무엇을 승인하고 실행했는지)
CREATE TABLE IF NOT EXISTS audit_log (
    id           BIGSERIAL PRIMARY KEY,
    actor        TEXT NOT NULL,
    action       TEXT NOT NULL,
    target       TEXT,
    detail       JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS audit_log_target_idx ON audit_log (target, action);

-- 기기에서 올라온 알림 (사용자가 허용한 것만)
CREATE TABLE IF NOT EXISTS device_notifications (
    device_id        TEXT NOT NULL,
    notification_id  TEXT NOT NULL,
    package_name     TEXT NOT NULL,
    app_name         TEXT,
    title            TEXT,
    text             TEXT NOT NULL,
    posted_at        TIMESTAMPTZ NOT NULL,
    is_ongoing       BOOLEAN NOT NULL DEFAULT false,
    received_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (device_id, notification_id)
);

-- 런타임 -> 기기 알림 outbox
CREATE TABLE IF NOT EXISTS notification_outbox (
    seq          BIGSERIAL PRIMARY KEY,
    device_id    TEXT NOT NULL,
    kind         TEXT NOT NULL,
    title        TEXT NOT NULL,
    body         TEXT NOT NULL,
    approval_id  TEXT,
    payload      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS notification_outbox_device_idx
    ON notification_outbox (device_id, seq);

-- 등록된 기기
CREATE TABLE IF NOT EXISTS devices (
    device_id     TEXT PRIMARY KEY,
    name          TEXT,
    platform      TEXT NOT NULL DEFAULT 'android',
    app_version   TEXT,
    registered_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 스케줄러 / 크론 (1회·간격 반복·매일 실행 + 조건부 알림)
-- app/postgres_store.py 의 SCHEDULES_SCHEMA_SQL 과 같은 정의를 유지한다.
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

-- 자기개선 루프 (Track A: 즉시 반영 규칙 / Track B: 코드 개선 요청 큐)
-- app/postgres_store.py 의 IMPROVEMENTS_SCHEMA_SQL 과 같은 정의를 유지한다.
CREATE TABLE IF NOT EXISTS improvement_rules (
    id              TEXT PRIMARY KEY,
    scope           TEXT NOT NULL DEFAULT 'user',
    title           TEXT NOT NULL,
    instruction     TEXT NOT NULL,
    source_request  TEXT,
    enabled         BOOLEAN NOT NULL DEFAULT true,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS improvement_rules_enabled_idx
    ON improvement_rules (enabled, created_at DESC);

CREATE TABLE IF NOT EXISTS improvement_requests (
    id                   TEXT PRIMARY KEY,
    title                TEXT NOT NULL,
    kind                 TEXT NOT NULL CHECK (kind IN ('bug', 'feature', 'ux', 'prompt')),
    user_request         TEXT NOT NULL,
    repro_context        TEXT,
    expected_behavior    TEXT,
    status               TEXT NOT NULL CHECK (status IN (
                             'queued', 'issue_opened', 'pr_opened', 'merged', 'rolled_back', 'failed')),
    github_issue_number  INTEGER,
    github_issue_url     TEXT,
    github_pr_url        TEXT,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS improvement_requests_status_idx
    ON improvement_requests (status, created_at DESC);

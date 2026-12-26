"""Open Pickle Runtime API 스키마.

docs/openapi.yaml 의 components.schemas 와 1:1로 대응시킨다.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class APIModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


# --- 오류 ---


class ErrorDetail(APIModel):
    code: str
    message: str
    details: dict[str, Any] | None = None


class ErrorResponse(APIModel):
    error: ErrorDetail


# --- 시스템 ---


class DependencyStatus(APIModel):
    name: str
    ok: bool
    detail: str | None = None


class HealthResponse(APIModel):
    status: Literal["ok", "degraded"]
    service: str
    version: str
    env: str
    time: datetime
    dependencies: list[DependencyStatus]
    providers_configured: list[str]


class ModelInfo(APIModel):
    id: str
    provider: str
    model: str
    capabilities: list[str]
    configured: bool
    is_default: bool = False
    # 런타임이 시작된 뒤의 누적값
    requests: int = 0
    total_tokens: int = 0


class ModelListResponse(APIModel):
    models: list[ModelInfo]


# --- 채팅 ---


class ChatMessageRequest(APIModel):
    conversation_id: str | None = Field(default=None, description="없으면 새 대화를 만든다")
    client_message_id: str | None = Field(default=None, max_length=128)
    text: str = Field(min_length=1, max_length=8000)
    stream: bool = True

    @field_validator("text")
    @classmethod
    def _text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text 는 공백만 있을 수 없습니다")
        return value


class ChatMessageResponse(APIModel):
    message_id: str
    conversation_id: str
    run_id: str
    task_id: str
    status: TaskStatus
    created_at: datetime


class ChatMessage(APIModel):
    id: str
    conversation_id: str
    role: Literal["user", "assistant", "system", "tool"]
    text: str
    task_id: str | None = None
    created_at: datetime


class ChatMessageList(APIModel):
    items: list[ChatMessage]
    next_cursor: str | None = None


# --- 태스크 ---


class Task(APIModel):
    id: str
    kind: Literal["chat", "tool", "approval"]
    status: TaskStatus
    conversation_id: str | None = None
    title: str | None = None
    progress: float | None = Field(default=None, ge=0, le=1)
    result: str | None = None
    error: str | None = None
    approval_id: str | None = None
    created_at: datetime
    updated_at: datetime


class TaskList(APIModel):
    items: list[Task]


# --- 승인 ---


class Approval(APIModel):
    id: str
    task_id: str
    conversation_id: str | None = None
    tool_name: str
    summary: str
    risk: RiskLevel
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: ApprovalStatus
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None = None
    decision_note: str | None = None
    # 승인된 작업의 실행 상태. 아직 시작하지 않았으면 None, 결과를 모르면 unknown.
    execution: Literal["started", "succeeded", "failed", "unknown"] | None = None


class ApprovalList(APIModel):
    items: list[Approval]


class ApprovalDecisionRequest(APIModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=500)


class ApprovalDecisionResponse(APIModel):
    approval: Approval
    task: Task


# --- 기기 / 알림 동기화 ---


class DeviceRegisterRequest(APIModel):
    device_id: str = Field(min_length=1, max_length=128)
    name: str | None = Field(default=None, max_length=100)
    platform: Literal["android"] = "android"
    app_version: str | None = None


class DeviceRegisterResponse(APIModel):
    device_id: str
    registered_at: datetime


class DeviceNotificationItem(APIModel):
    notification_id: str
    package_name: str
    app_name: str | None = None
    title: str | None = None
    text: str
    posted_at: datetime
    is_ongoing: bool = False


class DeviceNotificationSyncRequest(APIModel):
    items: list[DeviceNotificationItem] = Field(min_length=1, max_length=200)
    cursor: str | None = None


class DeviceNotificationSyncResponse(APIModel):
    accepted: int
    dropped: int
    server_cursor: str


class OutboxNotification(APIModel):
    id: str
    device_id: str
    kind: Literal["approval_requested", "task_updated", "chat_completed", "system"]
    title: str
    body: str
    approval_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class OutboxNotificationList(APIModel):
    items: list[OutboxNotification]
    next_cursor: str | None = None


# --- 음성 세션 ---


class VoiceSessionRequest(APIModel):
    conversation_id: str | None = None
    language: str = "ko-KR"


class VoiceAudioConfig(APIModel):
    encoding: Literal["pcm16"] = "pcm16"
    input_sample_rate_hz: int = 16000
    output_sample_rate_hz: int = 24000


class VoiceSession(APIModel):
    session_id: str
    conversation_id: str | None = None
    provider: Literal["gemini_live"] = "gemini_live"
    model: str
    token: str
    expires_at: datetime
    relay_websocket_url: str
    audio: VoiceAudioConfig = Field(default_factory=VoiceAudioConfig)


# --- WebSocket (/ws/chat) ---


class WsClientMessage(APIModel):
    """클라이언트 -> 서버 프레임 (type 으로 구분)."""

    type: Literal["chat.message", "approval.decision", "ping"]
    conversation_id: str | None = None
    client_message_id: str | None = None
    # REST ChatMessageRequest.text 와 같은 상한. 초과는 핸들러가 error 이벤트로 돌려준다.
    text: str | None = Field(default=None, max_length=8000)
    approval_id: str | None = None
    decision: Literal["approve", "reject"] | None = None
    note: str | None = None


class WsServerEvent(APIModel):
    """서버 -> 클라이언트 이벤트 봉투. data 내부는 이벤트별로 다르다."""

    type: Literal[
        "session.ready",
        "chat.accepted",
        "chat.delta",
        "chat.completed",
        "task.updated",
        "approval.requested",
        "approval.resolved",
        "notification.created",
        "pong",
        "error",
    ]
    ts: datetime
    data: dict[str, Any] = Field(default_factory=dict)

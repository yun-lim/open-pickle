"""Open Pickle Runtime API 스키마.

docs/openapi.yaml 의 components.schemas 와 1:1로 대응시킨다.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from enum import Enum
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_core import PydanticCustomError

from .totp import BadKey, read_key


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


# 개선 요청의 id 앞에 붙는다.
IMPROVEMENT_PREFIX = "req"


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


# --- 파일 ---

MAX_MESSAGE_FILES = 5


FileKind = Literal["image", "pdf", "text", "video"]


class FileInfo(APIModel):
    id: str
    name: str
    mime: str
    size: int
    kind: FileKind
    created_at: datetime
    width: int | None = Field(default=None, description="사진을 바로 세웠을 때의 픽셀 크기")
    height: int | None = None
    duration_ms: int | None = Field(default=None, description="붙인 영상의 길이")
    scenes_ms: list[int] = Field(
        default_factory=list,
        description="붙인 영상에서 폰이 뽑은 장면의 시각. 장면은 GET /api/v1/files/{id}/scenes/{순서} 로 받는다",
    )


# --- 채팅 ---


class ChatMessageRequest(APIModel):
    conversation_id: str | None = Field(default=None, description="없으면 하나로 이어지는 대화로 보낸다")
    client_message_id: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "같은 conversation_id 안에서 중복 전송을 가리는 id. 이미 접수된 id 면 "
            "새로 저장·실행하지 않고 처음 응답을 그대로 돌려준다. 메시지마다 겹치지 않는 값(UUID)을 쓴다"
        ),
    )
    text: str = Field(default="", max_length=8000, description="file_ids 가 있으면 비워도 된다")
    file_ids: list[str] = Field(
        default_factory=list,
        max_length=MAX_MESSAGE_FILES,
        description="POST /api/v1/files 로 올린 파일. 한 파일은 한 메시지에만 붙인다",
    )
    reply_to_message_id: str | None = Field(
        default=None, description="답장한 메시지. 그 대화에 없는 메시지면 없는 것으로 본다"
    )
    stream: bool = True

    @model_validator(mode="after")
    def _text_or_files(self) -> ChatMessageRequest:
        if not self.text.strip() and not self.file_ids:
            raise ValueError("text 는 공백만 있을 수 없습니다")
        return self


class ChatMessageResponse(APIModel):
    message_id: str
    conversation_id: str
    run_id: str
    task_id: str
    status: TaskStatus
    created_at: datetime
    reply_to_message_id: str | None = None


class ChatMessage(APIModel):
    id: str
    conversation_id: str
    role: Literal["user", "assistant", "system", "tool"]
    text: str
    task_id: str | None = None
    created_at: datetime
    reply_to_message_id: str | None = None
    # 하던 답이 이 말까지 함께 답했으면 그 답의 태스크
    answered_by_task_id: str | None = None
    attachments: list[FileInfo] = Field(default_factory=list)

    @property
    def answer_task_id(self) -> str | None:
        """이 말에 답한 태스크."""
        return self.answered_by_task_id or self.task_id


    @property
    def is_improvement_news(self) -> bool:
        """개선 요청이 어떻게 됐는지 서버가 남긴 글인지. 태스크 id 자리에 요청의 id 가 있다."""
        return (self.task_id or "").startswith(f"{IMPROVEMENT_PREFIX}_")


class ChatMessageList(APIModel):
    items: list[ChatMessage]
    next_cursor: str | None = Field(default=None, description="이보다 앞의 글을 이어 읽을 자리")
    newer_cursor: str | None = Field(
        default=None, description="from_message_id 나 since 로 읽었을 때, 그 뒤의 글을 이어 읽을 자리"
    )


class MessageSearchRequest(APIModel):
    text: str = Field(max_length=100)
    limit: int = Field(default=30, ge=1, le=100)
    cursor: str | None = Field(default=None, description="이전 응답의 next_cursor")

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text 는 공백만 있을 수 없습니다")
        return value


class FoundMessage(APIModel):
    id: str
    role: Literal["user", "assistant"]
    text: str = Field(description="실행 기록을 뺀 글")
    created_at: datetime
    found: list[str] = Field(description="찾는 말과 맞은 부분. text 에 있는 그대로다")


class FoundMessageList(APIModel):
    items: list[FoundMessage]
    next_cursor: str | None = None


class SharedFile(APIModel):
    message_id: str
    sent_at: datetime
    file: FileInfo


class SharedFileList(APIModel):
    items: list[SharedFile]
    next_cursor: str | None = None


class Conversation(APIModel):
    """대화 목록의 한 항목. title 은 첫 사용자 메시지를 한 줄로 줄인 값이다."""

    id: str
    title: str | None = None
    created_at: datetime
    updated_at: datetime


class ConversationList(APIModel):
    items: list[Conversation]


class ConversationExport(APIModel):
    """대화 하나의 전체 기록(내보내기 파일 내용).

    사용자와 비서의 글을 페이지 제한 없이 시간순(오래된 순) 전부 담는다. 첨부는 FileInfo 메타데이터만
    담고 본문은 담지 않는다 (본문은 `GET /api/v1/files/{id}`).
    """

    format_version: Literal[1] = 1
    exported_at: datetime
    conversation: Conversation
    message_count: int
    messages: list[ChatMessage]


# --- 태스크 ---


class Task(APIModel):
    id: str
    kind: Literal["chat", "tool", "approval", "background"]
    status: TaskStatus
    conversation_id: str | None = None
    title: str | None = None
    progress: float | None = Field(default=None, ge=0, le=1)
    result: str | None = None
    error: str | None = None
    approval_id: str | None = None
    steps: list[str] = Field(
        default_factory=list,
        description="지금까지 한 일과 지금 하는 일(마지막). 하고 있는 태스크를 조회할 때만 있다",
    )
    created_at: datetime
    updated_at: datetime


class TaskList(APIModel):
    items: list[Task]


class JobSummary(APIModel):
    """맡긴 일 하나. 결과 전체는 message_id 의 글에 있다."""

    id: str = Field(description="태스크 id. 멈출 때 쓴다")
    title: str
    status: TaskStatus
    asks: bool = Field(description="사용자에게 물을 것이 있어 멈춘 채 끝났다. status 는 completed 이다")
    undone: bool = Field(description="하지 못했거나 됐는지 모르는 일이 남았다. status 는 completed 이다")
    line: str | None = Field(description="결과의 첫 문장. 끝내지 못했거나 undone 이면 그 까닭")
    steps: list[str] = Field(description="지금까지 한 일과 지금 하는 일(마지막). 하고 있을 때만 있다")
    message_id: str | None = Field(description="대화에 남긴 결과의 글")
    created_at: datetime
    updated_at: datetime = Field(description="끝났으면 끝난 때")


class JobList(APIModel):
    items: list[JobSummary] = Field(description="끝나지 않은 일 다음에 끝난 일을 최근에 끝난 것부터")


# --- 승인 ---


class ApprovalLine(APIModel):
    label: str = Field(description="사람이 아는 이름 (받는 사람). 비었으면 text 만으로 읽히는 문장이다")
    text: str
    long: bool = Field(default=False, description="본문처럼 길 수 있어 앞부분만 보이고 접어도 되는 글")


class ApprovalCard(APIModel):
    """승인 카드에 사람이 읽게 적은 것. 툴이 실제로 할 일을 계산한 값으로 만든다."""

    title: str
    effects: list[str] = Field(description="승인하면 일어나는 일 (메일이 나감, 되돌릴 수 없음)")
    lines: list[ApprovalLine]
    details: list[ApprovalLine] = Field(description="id 처럼 '자세히' 에 접어 두는 것")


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
    # 결과를 모르는 일이 됐는지 사용자가 알려 준 것. 서버가 확인한 것이 아니므로 execution 은 unknown 으로 둔다.
    # redone 은 사용자가 알려 주기 전에 같은 일을 다시 해서 된 것이다.
    settled: Literal["done", "not_done", "redone"] | None = None
    # 없으면 앱은 summary, risk, tool_name, arguments 를 그대로 보인다.
    card: ApprovalCard | None = None


class ApprovalList(APIModel):
    items: list[Approval]


class ApprovalDecisionRequest(APIModel):
    decision: Literal["approve", "reject"]
    note: str | None = Field(default=None, max_length=500)


class ApprovalSettleRequest(APIModel):
    done: bool = Field(description="됐으면 true. false 면 같은 내용으로 다시 할지 새 승인 카드로 묻는다")


class ApprovalDecisionResponse(APIModel):
    approval: Approval
    task: Task


# --- 스케줄러 / 크론 ---


class ScheduleType(str, Enum):
    ONCE = "once"
    INTERVAL = "interval"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


# 종류마다 반드시 있어야 하는 시각 필드. 나머지 시각 필드는 함께 보낼 수 없다.
SCHEDULE_TIMING: dict[ScheduleType, tuple[str, ...]] = {
    ScheduleType.ONCE: ("run_at",),
    ScheduleType.INTERVAL: ("interval_seconds",),
    ScheduleType.DAILY: ("daily_time",),
    ScheduleType.WEEKLY: ("daily_time", "weekdays"),
    ScheduleType.MONTHLY: ("daily_time", "month_day"),
}
SCHEDULE_TIMING_NAMES = ("run_at", "interval_seconds", "daily_time", "weekdays", "month_day")
WEEKDAYS_HELP = "weekly: 실행할 요일 목록 (0=월 … 6=일). 평일은 [0,1,2,3,4]"
MONTH_DAY_HELP = "monthly: 매월 실행할 날 (1~31). 그 달에 없는 날이면 말일에 실행한다"

_DAILY_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_DAILY_TIME_HELP = "daily_time 은 HH:MM 형식이어야 합니다 (예: 09:00)"
# 반복 스케줄 최소 간격(초). LLM 툴(create_schedule)과 REST API 가 같은 값을 쓴다.
MIN_INTERVAL_SECONDS = 60


def _to_utc(value: datetime, zone: ZoneInfo) -> datetime:
    """tz 없는 시각은 스케줄 시간대로 해석하고, 모든 시각은 UTC tz-aware 로 맞춘다."""
    if value.tzinfo is None:
        return value.replace(tzinfo=zone).astimezone(UTC)
    return value.astimezone(UTC)


class ScheduleCreate(APIModel):
    """스케줄 생성 요청. 종류마다 필요한 필드가 다르고, 다른 종류 전용 필드는 함께 보낼 수 없다."""

    title: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=8000, description="실행 시 에이전트에게 보낼 지시")
    schedule_type: ScheduleType
    run_at: datetime | None = Field(
        default=None, description="once: 실행할 시각 (tz 가 없으면 timezone 기준으로 해석)"
    )
    interval_seconds: int | None = Field(
        default=None,
        ge=MIN_INTERVAL_SECONDS,
        le=366 * 24 * 3600,
        description=f"interval: 반복 간격(초, {MIN_INTERVAL_SECONDS} 이상)",
    )
    daily_time: str | None = Field(
        default=None, description="daily·weekly·monthly: 실행할 HH:MM"
    )
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] | None = Field(
        default=None, min_length=1, description=WEEKDAYS_HELP
    )
    month_day: int | None = Field(default=None, ge=1, le=31, description=MONTH_DAY_HELP)
    timezone: str = "Asia/Seoul"
    enabled: bool = True
    silent_if_unchanged: bool = Field(
        default=False,
        description="지난 실행과 같으면 알리지 않는다. condition 이 있으면 조건이 계속 맞는 동안 다시 알리지 않는다",
    )
    condition: str | None = Field(
        default=None, max_length=500, description="실행할 때마다 확인해 맞을 때만 알릴 조건"
    )
    stop_when_met: bool = Field(
        default=False, description="condition 이 맞아 한 번 알리면 스케줄을 끈다"
    )

    @field_validator("title", "prompt", "condition")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("공백만 있을 수 없습니다")
        return value

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError(
                "알 수 없는 시간대입니다. Asia/Seoul 같은 IANA 이름을 쓰세요"
            ) from None
        return value

    @model_validator(mode="after")
    def _check_type_fields(self) -> ScheduleCreate:
        kind, needed = self.schedule_type.value, SCHEDULE_TIMING[self.schedule_type]
        for name in needed:
            if getattr(self, name) is None:
                raise ValueError(f"{kind} 스케줄에는 {name} 이(가) 필요합니다")
        extra = [
            name
            for name in SCHEDULE_TIMING_NAMES
            if name not in needed and getattr(self, name) is not None
        ]
        if extra:
            raise ValueError(f"{kind} 스케줄에는 {'·'.join(extra)} 을(를) 함께 보낼 수 없습니다")
        if self.run_at is not None:
            self.run_at = _to_utc(self.run_at, ZoneInfo(self.timezone))
        if self.daily_time is not None and not _DAILY_TIME_RE.match(self.daily_time):
            raise ValueError(_DAILY_TIME_HELP)
        if self.weekdays is not None:
            self.weekdays = sorted(set(self.weekdays))
        return self


class ScheduleUpdate(APIModel):
    """스케줄 부분 수정 요청. 보낸 필드만 바꾼다 (null 은 해제)."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    prompt: str | None = Field(default=None, min_length=1, max_length=8000)
    schedule_type: ScheduleType | None = None
    run_at: datetime | None = None
    interval_seconds: int | None = Field(
        default=None, ge=MIN_INTERVAL_SECONDS, le=366 * 24 * 3600
    )
    daily_time: str | None = None
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] | None = Field(default=None, min_length=1)
    month_day: int | None = Field(default=None, ge=1, le=31)
    timezone: str | None = None
    enabled: bool | None = None
    silent_if_unchanged: bool | None = None
    condition: str | None = Field(default=None, max_length=500)
    stop_when_met: bool | None = None


class Schedule(APIModel):
    id: str
    title: str
    prompt: str
    schedule_type: ScheduleType
    run_at: datetime | None = None
    interval_seconds: int | None = None
    daily_time: str | None = None
    weekdays: list[int] | None = None
    month_day: int | None = None
    timezone: str = "Asia/Seoul"
    enabled: bool = True
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    last_status: Literal["running", "completed", "failed"] | None = None
    last_result: str | None = None
    silent_if_unchanged: bool = False
    condition: str | None = None
    stop_when_met: bool = False
    condition_met: bool | None = Field(
        default=None, description="마지막으로 확인했을 때 조건이 맞았는지. 확인한 적이 없으면 null"
    )
    check_failing: bool = Field(default=False, description="마지막 조건 확인이 실패했는지")
    created_at: datetime
    updated_at: datetime


class ScheduleList(APIModel):
    items: list[Schedule]


class ScheduleRunResponse(APIModel):
    """수동 즉시 실행 접수 응답. 실행 결과는 태스크와 이벤트·알림으로 받는다."""

    schedule: Schedule
    task_id: str
    conversation_id: str


# --- 암호화 볼트 ---

VaultKind = Literal["login", "card", "address", "secret"]
# 종류별 (필수, 선택) 필드
VAULT_FIELDS: dict[str, tuple[set[str], set[str]]] = {
    # totp 는 인증 앱 설정 키다. 넣을 때는 키가 아니라 그 순간의 코드를 넣는다.
    "login": ({"username", "password"}, {"totp"}),
    "card": ({"number", "exp_month", "exp_year"}, {"holder"}),
    "address": (
        {"name", "line1"},
        {"line2", "city", "region", "postal_code", "country", "phone"},
    ),
    "secret": ({"value"}, set()),
}
HOST_PATTERN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]")
# co.kr 처럼 여러 주인이 나눠 쓰는 도메인. 허용하면 그 아래 모든 사이트에 입력할 수 있게 된다.
SHARED_SUFFIX_PATTERN = re.compile(r"(?:ac|co|com|edu|go|gov|ne|net|or|org|pe|re)\.[a-z]{2}")


def _check_totp(key: SecretStr | None) -> None:
    if key is not None:
        try:
            read_key(key.get_secret_value())
        except BadKey as exc:
            # 앱이 까닭을 보여 줄 수 있게 다른 오류와 나눈다.
            raise PydanticCustomError("totp_key", str(exc)) from None


class VaultItemCreate(APIModel):
    kind: VaultKind
    label: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$")
    domains: list[str] = Field(min_length=1, max_length=20)
    fields: dict[str, SecretStr]

    @field_validator("domains")
    @classmethod
    def _host_names_only(cls, value: list[str]) -> list[str]:
        hosts = []
        for domain in value:
            try:
                host = domain.strip().lower().rstrip(".").encode("idna").decode()
            except UnicodeError:
                host = ""
            if not HOST_PATTERN.fullmatch(host) or SHARED_SUFFIX_PATTERN.fullmatch(host):
                raise ValueError("domains 에는 example.com 같은 호스트 이름만 넣을 수 있습니다")
            hosts.append(host)
        return sorted(set(hosts))

    @model_validator(mode="after")
    def _known_fields(self) -> VaultItemCreate:
        required, optional = VAULT_FIELDS[self.kind]
        names = set(self.fields)
        if not required <= names or not names <= required | optional:
            raise ValueError(
                f"{self.kind} 의 필수 필드는 {sorted(required)}, 선택 필드는 {sorted(optional)} 입니다"
            )
        if any(not 1 <= len(v.get_secret_value()) <= 8000 for v in self.fields.values()):
            raise ValueError("필드 값은 1~8000자여야 합니다")
        _check_totp(self.fields.get("totp"))
        return self


class VaultItem(APIModel):
    """저장된 항목. fields 는 이름만 담고 값은 어떤 응답에도 넣지 않는다."""

    id: str
    kind: VaultKind
    label: str
    domains: list[str]
    fields: list[str]
    # 로그인 카드로 저장했으면 그 화면의 호스트. 다른 호스트에 넣을 때 승인 카드에 알린다.
    login_host: str | None = None
    created_at: datetime


class VaultItemList(APIModel):
    items: list[VaultItem]


class VaultUse(APIModel):
    """볼트 항목을 사이트에 넣은 기록 하나. 값은 없다."""

    item_id: str
    label: str | None = Field(description="항목의 이름. 지운 항목이면 null")
    host: str = Field(description="값을 넣은 칸이 있던 페이지나 프레임의 호스트")
    fields: list[str] = Field(description="넣은 필드의 이름")
    used_at: datetime = Field(description="마지막 칸에 넣은 때")


class VaultUseList(APIModel):
    items: list[VaultUse] = Field(description="최근 것부터")


VaultValue = Annotated[SecretStr, Field(min_length=1, max_length=8000)]


class VaultItemUpdate(APIModel):
    """적은 필드만 바꾼다. 나머지 값과 이름, 도메인은 그대로다."""

    fields: dict[str, VaultValue] = Field(default_factory=dict)
    # 지울 선택 필드
    remove: set[str] = Field(default_factory=set, max_length=20)

    @model_validator(mode="after")
    def _something_to_change(self) -> VaultItemUpdate:
        if not self.fields and not self.remove:
            raise ValueError("바꾸거나 지울 필드를 적어야 합니다")
        _check_totp(self.fields.get("totp"))
        return self


class LoginRequest(APIModel):
    """비서가 로그인이나 결제 화면에서 멈추고 띄운 카드. 사이트는 서버가 지금 열린 페이지의 주소로 정한다.

    이야기하던 사이트 없이 띄운 카드는 site 와 host 가 비어 있고, 사이트도 사용자가 적는다.
    """

    id: str
    # 볼트에 저장할 것. card 는 결제 카드다.
    kind: Literal["login", "card"] = "login"
    conversation_id: str
    task_id: str
    # 저장한 것을 쓸 수 있는 도메인과, 지금 열린 페이지의 호스트 (ASCII)
    site: str | None = None
    host: str | None = None
    # 주소를 다시 봐야 하는 까닭
    caution: str | None = None
    # 저장한 뒤 바로 할 일 ("'아이디', '비밀번호' 칸에 넣고 '로그인' 을(를) 누릅니다"). 없으면 저장만 할 수 있다.
    action: str | None = None
    # 고칠 볼트 항목의 이름. 없으면 새로 저장한다.
    item_label: str | None = None
    # 지금 화면에서 막히는 로그인과 다른 길. 없으면 빈 글이다.
    note: str = ""
    status: Literal["waiting", "saved", "direct", "canceled", "expired"]
    # 저장하면서 action 까지 하라고 했는지
    log_in: bool = False
    created_at: datetime
    expires_at: datetime


class LoginRequestList(APIModel):
    items: list[LoginRequest]


class LoginValues(APIModel):
    """카드에 적은 값. 로그인이면 앞의 넷, 결제 카드면 그다음 넷만 받는다. 저장한 것을 고칠 때 비운 값은 그대로 둔다."""

    # 사이트가 빈 카드에서만 쓴다. 카드에 사이트가 적혀 있으면 바꾸지 못한다.
    site: str | None = Field(default=None, max_length=2000)
    username: VaultValue | None = None
    # 로그인을 고칠 때도 있어야 한다.
    password: VaultValue | None = None
    # 인증 앱 설정 키. 읽을 수 없는 키는 LoginRequests.save 가 까닭과 함께 거절한다.
    totp: VaultValue | None = None
    number: VaultValue | None = None
    exp_month: VaultValue | None = None
    exp_year: VaultValue | None = None
    holder: VaultValue | None = None
    # 카드의 action 까지 승인한다. 거짓이면 저장만 한다.
    log_in: bool = False


class LoginRequestFinish(APIModel):
    # 저장하지 않고 직접 로그인하거나, 그만둔다.
    result: Literal["direct", "canceled"]


# --- 폰에서 찾기 ---


class PhoneLookup(APIModel):
    """앱이 폰 안에서 찾을 것. 연락처는 names 가운데 하나라도 맞는 사람, 일정은 start 부터 end 전까지다."""

    id: str
    kind: Literal["contacts", "calendar"]
    names: list[str] = []
    start: datetime | None = None
    end: datetime | None = None
    # 제목, 장소, 설명에 이 낱말이 있는 일정만. 비어 있으면 모두다.
    query: str = ""
    # 돌려줄 수의 상한
    limit: int


PhoneText = Annotated[str, Field(max_length=500)]


class PhoneNumber(APIModel):
    number: PhoneText
    # 휴대전화, 집, 회사
    label: PhoneText = ""


class PhoneContact(APIModel):
    name: PhoneText
    nickname: PhoneText = ""
    company: PhoneText = ""
    title: PhoneText = ""
    phones: list[PhoneNumber] = Field(default=[], max_length=10)
    emails: list[PhoneText] = Field(default=[], max_length=10)


class PhoneEvent(APIModel):
    title: PhoneText
    # 2027-01-18T10:00+09:00. 종일 일정은 2027-01-18 이고 end 는 마지막 날이다.
    start: PhoneText
    end: PhoneText
    location: PhoneText = ""
    description: PhoneText = ""
    # 일정이 들어 있는 캘린더의 이름
    calendar: PhoneText = ""


class PhoneAnswer(APIModel):
    """앱의 답. asking 은 폰에 권한 창을 띄웠다는 뜻이고, 앱은 사용자가 고른 뒤 다시 답한다.

    denied 는 권한을 거절함, off 는 앱 설정에서 끔, closed 는 권한을 물어야 하는데 앱이 화면에 없음이다.
    """

    status: Literal["found", "asking", "denied", "off", "closed", "failed"]
    contacts: list[PhoneContact] = Field(default=[], max_length=10)
    events: list[PhoneEvent] = Field(default=[], max_length=50)
    # 상한 때문에 돌려주지 못한 것까지 센 수
    total: int = Field(default=0, ge=0)


# --- 외부 서비스 연결 ---


class Connector(APIModel):
    """연결 상태. 토큰은 어떤 응답에도 넣지 않는다."""

    name: str
    title: str
    # 서버에 OAuth 클라이언트가 설정돼 있는지
    configured: bool
    connected: bool
    account: str | None = None
    # 사용자가 동의 화면에서 빼 놓은 권한
    missing_scopes: list[str] = Field(default_factory=list)
    connected_at: datetime | None = None


class ConnectorList(APIModel):
    items: list[Connector]


class ConnectorLink(APIModel):
    """브라우저에서 열 연결 링크. 한 번만 쓸 수 있다."""

    url: str
    expires_at: datetime


class ConnectorDisconnected(APIModel):
    # 서비스 쪽에서도 권한을 취소했는지. False 면 서버의 토큰만 지웠다.
    revoked: bool


# --- 브라우저 넘겨받기 ---


class BrowserHandover(APIModel):
    """비서가 멈추고 사용자에게 넘긴 브라우저 화면."""

    id: str
    conversation_id: str
    task_id: str
    site: str
    title: str
    reason: str
    status: Literal["waiting", "done", "canceled", "expired"]
    # 화면 그림의 크기 (CSS 픽셀)
    width: int
    height: int
    # 지금 화면에서 막히는 길과 다른 길. 없으면 빈 글이다.
    note: str = ""
    created_at: datetime
    expires_at: datetime


class BrowserHandoverList(APIModel):
    items: list[BrowserHandover]


class BrowserHandoverFinish(APIModel):
    result: Literal["done", "canceled"]


# 화면 너비·높이에 대한 비율
Ratio = Annotated[float, Field(ge=0, le=1)]


class BrowserTap(APIModel):
    type: Literal["tap"]
    x: Ratio
    y: Ratio


class BrowserDrag(APIModel):
    type: Literal["drag"]
    x: Ratio
    y: Ratio
    to_x: Ratio
    to_y: Ratio


class BrowserText(APIModel):
    """지금 커서가 있는 칸에 쓴다. 비밀번호일 수 있어 어디에도 남기지 않는다."""

    type: Literal["text"]
    text: SecretStr = Field(min_length=1, max_length=2000)


class BrowserKey(APIModel):
    type: Literal["key"]
    key: Literal["Enter", "Backspace", "Tab"]


class BrowserScroll(APIModel):
    type: Literal["scroll"]
    # 화면 높이에 대한 비율. 음수는 위로
    dy: float = Field(ge=-5, le=5)


class BrowserBack(APIModel):
    type: Literal["back"]


BrowserInput = Annotated[
    BrowserTap | BrowserDrag | BrowserText | BrowserKey | BrowserScroll | BrowserBack,
    Field(discriminator="type"),
]


# --- 장기 기억 ---

MEMORY_MAX_CHARS = 500


class MemoryWrite(APIModel):
    """사용자에 대해 기억할 사실 하나. 줄바꿈과 연속 공백은 한 칸으로 줄인다."""

    content: str = Field(min_length=1, max_length=MEMORY_MAX_CHARS)

    @field_validator("content")
    @classmethod
    def _single_line(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("content 는 공백만 보낼 수 없습니다")
        return value


class OldFact(APIModel):
    """사용자의 말로 바뀌어 이제 맞지 않는 사실. 비서가 잘못 바꿨을 때 볼 수 있게 남긴다."""

    content: str
    changed_at: datetime


class Memory(APIModel):
    id: str
    content: str
    created_at: datetime
    updated_at: datetime
    # 비서가 이 기억을 바꾸기 전에 적혀 있던 것. 오래된 것부터. 기억을 지우면 함께 지워진다.
    previous: list[OldFact] = Field(default_factory=list)


class MemoryList(APIModel):
    items: list[Memory]


# --- 답하는 방식의 규칙 ---

RULE_MAX_CHARS = 300


class Rule(APIModel):
    """앞으로의 모든 답에서 지킬 방식 하나.

    said 는 근거가 된 사용자의 말이고 message_id 는 그 메시지이다. 그 대화를 지우면 함께 지워진다.
    """

    id: str
    instruction: str
    said: str = ""
    message_id: str | None = None
    enabled: bool = True
    created_at: datetime
    # 고치거나 켜고 끈 때. 규칙이나 기억과 어긋나면 늦은 쪽이 맞다.
    updated_at: datetime


class RuleList(APIModel):
    items: list[Rule]


class RuleEdit(APIModel):
    """앱에서 사용자가 직접 고친 것. 적은 것만 바꾼다."""

    instruction: str | None = Field(default=None, min_length=1, max_length=RULE_MAX_CHARS)
    enabled: bool | None = None

    @field_validator("instruction")
    @classmethod
    def _single_line(cls, value: str | None) -> str | None:
        value = " ".join(value.split()) if value is not None else None
        if value == "":
            raise ValueError("instruction 은 공백만 보낼 수 없습니다")
        return value


# --- 개선 요청 ---


class ImprovementUpdate(APIModel):
    """받는 쪽이 알리는 상태. 보내지 않은 이슈와 PR 주소는 그대로 둔다."""

    status: Literal[
        "received", "fixing", "reviewing", "merged", "shipped", "declined", "reverted"
    ]
    # 지금 상태에 붙이는 한 줄. 대화에 그대로 보이므로 주소를 넣지 못한다.
    note: str | None = Field(default=None, max_length=200)
    issue_url: str | None = Field(default=None, max_length=200)
    pr_url: str | None = Field(default=None, max_length=200)

    @field_validator("note")
    @classmethod
    def _plain_line(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not all(char.isprintable() or char.isspace() for char in value):
            raise ValueError("note 에는 보이지 않는 글자를 넣을 수 없습니다")
        if re.search(r"://|www\.|\]\(", value, re.IGNORECASE):
            raise ValueError("note 에는 주소를 넣을 수 없습니다. issue_url 과 pr_url 에 넣으세요")
        return " ".join(value.split())


class ImprovementState(APIModel):
    id: str
    status: str
    note: str
    issue_url: str | None = None
    pr_url: str | None = None
    updated_at: datetime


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
    kind: Literal[
        "approval_requested",
        "task_updated",
        "chat_completed",
        "browser_handover",
        "vault_login",
        "system",
    ]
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
    client_message_id: str | None = Field(default=None, max_length=128)
    # REST ChatMessageRequest.text 와 같은 상한. 초과는 핸들러가 error 이벤트로 돌려준다.
    text: str | None = Field(default=None, max_length=8000)
    file_ids: list[str] = Field(default_factory=list, max_length=MAX_MESSAGE_FILES)
    reply_to_message_id: str | None = None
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
        "chat.merged",
        "task.updated",
        "tool.started",
        "approval.requested",
        "approval.resolved",
        "approval.updated",
        "notification.created",
        "schedule.run_requested",
        "schedule.updated",
        "browser.handover.requested",
        "browser.handover.updated",
        "vault.login.requested",
        "vault.login.updated",
        "pong",
        "error",
    ]
    ts: datetime
    data: dict[str, Any] = Field(default_factory=dict)

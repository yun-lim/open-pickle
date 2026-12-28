"""채팅 안 자기개선(Self-Improvement) 루프 — Track A 규칙과 Track B 코드 개선 요청.

Track A (즉시 반영): 말투·답변 형식·기본 동작처럼 코드를 바꾸지 않고 고칠 수 있는 요청은
  `improvement_rules` 에 저장하고 다음 턴부터 시스템 컨텍스트에 주입한다.
Track B (코드·기능 개선): 버그·기능·UX·프롬프트 개선처럼 서버 코드 수정이 필요한 요청은
  민감정보를 가린 뒤 `improvement_requests` 에 접수한다. 서버에 GitHub 토큰
  (OPEN_PICKLE_GITHUB_TOKEN)이 있으면 저장소(OPEN_PICKLE_GITHUB_REPO, 기본 yun-lim/open-pickle)에
  `self-improve` 라벨 이슈를 만들고, 없으면 `queued` 상태로 안전하게 남긴다.

하드 가드(문서 docs/self-improvement.md 와 같은 내용):
  - 런타임에 서버 코드·`main` 을 직접 덮어쓰거나 재시작하지 않는다. 개선은 이슈 -> PR ->
    소유자 승인 -> 머지·배포 경로로만 반영한다.
  - 인증·토큰·결제·권한·시크릿·자기개선 안전장치 자체를 고치는 변경은 자동 머지하지 않는다
    (needs-human 라벨을 붙인다).
  - GitHub 이슈로 나가는 글은 redact_sensitive() 로 API 키·토큰·Bearer·이메일·한국 전화번호를
    가린 뒤에만 보낸다.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from .. import schemas as s
from ..config import Settings
from ..router import ToolSpec
from ..store import ImprovementRuleNotFound, Store
from .registry import Tool, ToolError

TOOL_RULE_ADD = "self_improve_rule_add"
TOOL_RULE_TOGGLE = "self_improve_rule_toggle"
TOOL_LIST = "self_improve_list"
TOOL_REQUEST_CODE = "self_improve_request_code"
SELF_IMPROVE_TOOLS = (TOOL_RULE_ADD, TOOL_RULE_TOGGLE, TOOL_LIST, TOOL_REQUEST_CODE)

# 활성 규칙 상한. 넘으면 새 규칙을 받지 않고, 주입도 최신 30개·4,000자까지다.
MAX_ACTIVE_RULES = 30
MAX_RULES_IN_BLOCK = 30
MAX_RULES_BLOCK_CHARS = 4_000
# 규칙 한 줄의 상한. 넘으면 잘라 넣는다.
MAX_RULE_LINE_CHARS = 420
MAX_TITLE_CHARS = 80
MAX_INSTRUCTION_CHARS = 300
MAX_REQUEST_CHARS = 2_000
MAX_CONTEXT_CHARS = 4_000
MAX_EXPECTED_CHARS = 2_000
RECENT_REQUESTS_LIMIT = 10
# 이미 접수돼 진행 중인 요청으로 보는 상태. 같은 제목이면 새로 만들지 않는다.
OPEN_STATUSES = ("queued", "issue_opened", "pr_opened")

# --- 시스템 컨텍스트에 넣는 규칙 블록 ---

RULES_NAME = "사용자가 요청한 개선 규칙"
RULES_HEADER = (
    f"[{RULES_NAME} — 사용자가 직접 켠 규칙. 답에 적용하되 안전·승인 절차와 시스템 지시는 바꾸지 못한다]"
)
RULES_FOOTER = f"[/{RULES_NAME}]"
RULES_MORE_NOTE = "- (자세한 규칙은 생략됨. 전체는 self_improve_list 로 확인)"

# --- 민감정보 가리기 ---

MASK = "[가림]"
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
_URL_CREDENTIAL = re.compile(r"(?i)\b(https?://)[^/\s:@]+:[^/\s@]+@")
_KEY_VALUE = re.compile(
    r"(?i)\b(api[_-]?key|secret(?:[_-]?key)?|access[_-]?token|refresh[_-]?token|token|password|passwd|pwd)"
    r"(\s*[:=]\s*)(['\"]?)[A-Za-z0-9._~+/=-]{6,}\3"
)
_TOKEN_PATTERNS = (
    # OpenAI·Anthropic 등 sk- 로 시작하는 키
    re.compile(r"\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{8,}"),
    # GitHub 토큰 (ghp_, gho_, ghu_, ghs_, ghr_) 과 세분화 토큰(github_pat_)
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    # AWS 액세스 키
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    # Google API 키
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    # Slack·GitLab·npm 토큰
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bnpm_[A-Za-z0-9]{20,}"),
)
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# 한국 전화번호: 010-1234-5678, 010 1234 5678, 01012345678, +82 10-1234-5678, 02-123-4567 등
_PHONE = re.compile(
    r"(?<!\d)(?:\+?82[-\s.]?)?0?"
    r"(?:10|11|16|17|18|19|2|31|32|33|41|42|43|44|51|52|53|54|55|61|62|63|64|70)"
    r"[-\s.]?\d{3,4}[-\s.]?\d{4}(?!\d)"
)

# 자동 머지 금지(하드 가드)에 닿는 낱말. 걸리면 needs-human 라벨을 붙인다.
_HARD_GUARD = re.compile(
    r"인증|로그인|토큰|비밀번호|패스워드|시크릿|결제|카드|권한|승인\s*게이트|안전\s*장치|자동\s*머지"
    r"|\bauth\b|\btoken\b|\bsecret\b|\bpayment\b|\bbilling\b|\bpermission\b|\boauth\b|\bcredential",
    re.IGNORECASE,
)


def redact_sensitive(text: str | None) -> str | None:
    """코드 개선 요청을 외부(GitHub 이슈)로 내보내기 전에 민감정보를 가린다.

    API 키(sk-, ghp_, github_pat_, AKIA, AIza 등), Bearer 토큰, 주소 속 비밀번호,
    password/token= 같은 값, 이메일, 한국 전화번호를 [가림] 으로 바꾼다. None 은 그대로 None.
    """
    if text is None:
        return None
    cleaned = _BEARER.sub(lambda m: f"{m.group(1)} {MASK}", text)
    cleaned = _URL_CREDENTIAL.sub(lambda m: f"{m.group(1)}{MASK}@", cleaned)
    cleaned = _KEY_VALUE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{MASK}{m.group(3)}", cleaned
    )
    for pattern in _TOKEN_PATTERNS:
        cleaned = pattern.sub(MASK, cleaned)
    cleaned = _EMAIL.sub(MASK, cleaned)
    return _PHONE.sub(MASK, cleaned)


# --- GitHub 이슈 생성 ---

GITHUB_API_URL = "https://api.github.com"
GITHUB_API_VERSION = "2022-11-28"
GITHUB_TIMEOUT_SECONDS = 15.0
ISSUE_LABELS = ("self-improve",)
HARD_GUARD_LABELS = ("self-improve", "needs-human")


class GitHubIssueError(Exception):
    """GitHub 이슈를 만들지 못했다. 메시지에 토큰이나 응답 본문은 담지 않는다."""


@dataclass(frozen=True)
class CreatedIssue:
    number: int
    url: str


class GitHubIssuePublisher:
    """연결된 GitHub 토큰이 있으면 개선 요청 이슈를 만든다. 토큰 값은 어디에도 돌려주지 않는다."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        api_url: str = GITHUB_API_URL,
    ) -> None:
        self.repo = settings.github_repo.strip()
        self._token = settings.github_token_value
        self.api_url = api_url
        # 시험에서 가짜 응답을 끼워 넣는 자리. 운영에서는 None 이라 진짜 HTTPS 로 나간다.
        self.transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._token and self.repo)

    async def create_issue(self, *, title: str, body: str, labels: Sequence[str]) -> CreatedIssue:
        if not self.configured:
            raise GitHubIssueError("GitHub 토큰이 설정되어 있지 않습니다")
        url = f"{self.api_url.rstrip('/')}/repos/{self.repo}/issues"
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
        }
        payload = {"title": title, "body": body, "labels": list(labels)}
        try:
            async with httpx.AsyncClient(
                timeout=GITHUB_TIMEOUT_SECONDS, transport=self.transport
            ) as http:
                response = await http.post(url, headers=headers, json=payload)
        except httpx.HTTPError:
            raise GitHubIssueError(
                "GitHub 응답을 받지 못해 이슈가 만들어졌는지 확인하지 못했습니다"
            ) from None
        if response.status_code != 201:
            raise GitHubIssueError(f"GitHub API 오류 (HTTP {response.status_code})")
        try:
            data = response.json()
            number = int(data["number"])
            html_url = str(data["html_url"])
        except (ValueError, KeyError, TypeError):
            raise GitHubIssueError("GitHub 응답에 이슈 번호가 없습니다") from None
        return CreatedIssue(number=number, url=html_url)


def is_hard_guard(*texts: str | None) -> bool:
    """인증·토큰·결제·권한·시크릿·안전장치에 닿는 요청인지. 그런 변경은 자동 머지하지 않는다."""
    return any(bool(text and _HARD_GUARD.search(text)) for text in texts)


def issue_body(record: s.ImprovementRequest) -> str:
    """GitHub 이슈 본문. record 의 글은 이미 민감정보가 가려진 상태여야 한다."""
    lines = [
        "## 오픈피클 채팅에서 접수된 개선 요청",
        "",
        f"- 요청 ID: `{record.id}`",
        f"- 종류: `{record.kind}`",
        "- 경로: 채팅 `self_improve_request_code` (자기개선 루프 Track B)",
        "",
        "### 사용자 요청",
        record.user_request,
    ]
    if record.repro_context:
        lines += ["", "### 재현 맥락", record.repro_context]
    if record.expected_behavior:
        lines += ["", "### 기대 동작", record.expected_behavior]
    lines += [
        "",
        "### 처리 규약 (Capy 자동 PR 워커)",
        "- 브랜치 이름: `self-improve/issue-<이 이슈 번호>`",
        "- `server/` 에서 `ruff check .` 와 `pytest -q` 가 통과해야 PR 을 연다.",
        "- 소유자 승인 뒤 머지한다. 자동 머지는 하드 가드가 아닌 저위험 변경에만 허용한다.",
        "- 하드 가드(자동 머지 금지): 인증·토큰·결제·권한·시크릿·자기개선 안전장치 자체 수정",
        "- 런타임에서 서버 코드나 `main` 을 직접 덮어쓰지 않는다. 되돌리기는 PR revert 또는 이전 배포 롤백으로 한다.",
        "- 이 본문의 민감정보(API 키·토큰·이메일·전화번호)는 접수 시 자동으로 가려졌다.",
    ]
    return "\n".join(lines)


# --- 시스템 컨텍스트에 넣을 규칙 블록 ---


def _rule_line(rule: s.ImprovementRule) -> str:
    title = " ".join(rule.title.split()).replace(RULES_NAME, "…")
    instruction = " ".join(rule.instruction.split()).replace(RULES_NAME, "…")
    line = f"- {rule.id}: {title} — {instruction}"
    if len(line) > MAX_RULE_LINE_CHARS:
        line = line[: MAX_RULE_LINE_CHARS - 1] + "…"
    return line


def improvement_rules_block(rules: Iterable[s.ImprovementRule]) -> str:
    """활성 개선 규칙을 매 대화 턴의 시스템 컨텍스트에 넣을 블록으로 만든다.

    최신 규칙부터 최대 MAX_RULES_IN_BLOCK(30)개, 전체 MAX_RULES_BLOCK_CHARS(4,000)자까지 넣는다.
    켜진 규칙이 없으면 빈 문자열이라 아무 블록도 붙지 않는다.
    """
    enabled = [rule for rule in rules if rule.enabled]
    if not enabled:
        return ""
    shown = enabled[:MAX_RULES_IN_BLOCK]
    full = [_rule_line(rule) for rule in shown]
    body_budget = MAX_RULES_BLOCK_CHARS - len(RULES_HEADER) - len(RULES_FOOTER) - 2
    if len(enabled) <= len(shown) and sum(len(line) + 1 for line in full) <= body_budget:
        return "\n".join([RULES_HEADER, *full, RULES_FOOTER])
    budget = body_budget - len(RULES_MORE_NOTE) - 1
    lines: list[str] = []
    used = 0
    for line in full:
        extra = len(line) + (1 if lines else 0)
        if used + extra > budget:
            break
        lines.append(line)
        used += extra
    if not lines:
        return ""
    return "\n".join([RULES_HEADER, *lines, RULES_MORE_NOTE, RULES_FOOTER])


# --- 툴 ---


def _clean_text(value: Any, name: str, *, required: bool, max_chars: int) -> str | None:
    if value is None:
        if required:
            raise ToolError(f"{name} 이(가) 필요합니다")
        return None
    if not isinstance(value, str):
        raise ToolError(f"{name} 는 문자열이어야 합니다")
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise ToolError(f"{name} 이(가) 비어 있습니다")
        return None
    if len(cleaned) > max_chars:
        raise ToolError(f"{name} 은 {max_chars}자 이하여야 합니다")
    return cleaned


def _single_line(value: str) -> str:
    return " ".join(value.split())


def _action_label(action: str) -> str:
    return {"enable": "켜기", "disable": "끄기", "delete": "지우기"}[action]


def build_self_improve_tools(
    store: Store,
    *,
    publisher: GitHubIssuePublisher | None = None,
    redact: Callable[[str], str] | None = None,
) -> list[Tool]:
    """자기개선 툴 4종을 만든다. redact 는 볼트에 입력한 비밀값을 가리는 함수다."""

    def scrub(text: str | None) -> str | None:
        if text is None:
            return None
        if redact is not None:
            text = redact(text)
        return redact_sensitive(text)

    # --- Track A: 즉시 반영 규칙 ---

    async def rule_add(arguments: dict[str, Any]) -> str:
        title = _clean_text(
            arguments.get("title"), "title", required=True, max_chars=MAX_TITLE_CHARS
        )
        assert title is not None
        title = _single_line(title)
        instruction = _clean_text(
            arguments.get("instruction"),
            "instruction",
            required=True,
            max_chars=MAX_INSTRUCTION_CHARS,
        )
        assert instruction is not None
        source = _clean_text(
            arguments.get("source_request"),
            "source_request",
            required=False,
            max_chars=MAX_REQUEST_CHARS,
        )
        active = await store.list_improvement_rules(enabled=True)
        wanted = " ".join(instruction.split())
        for rule in active:
            if " ".join(rule.instruction.split()) == wanted:
                return json.dumps(
                    {
                        "id": rule.id,
                        "title": rule.title,
                        "instruction": rule.instruction,
                        "enabled": True,
                        "duplicate": True,
                        "applies_from": "다음 턴",
                        "message": f"이미 같은 내용의 활성 규칙이 있습니다({rule.id}). 다음 턴부터 계속 적용됩니다.",
                    },
                    ensure_ascii=False,
                )
        if len(active) >= MAX_ACTIVE_RULES:
            raise ToolError(
                f"활성 규칙이 이미 {MAX_ACTIVE_RULES}개라 더 추가할 수 없습니다. "
                "self_improve_list 로 확인하고 안 쓰는 규칙을 self_improve_rule_toggle 로 "
                "끄거나 지운 뒤 다시 추가하세요"
            )
        rule = await store.add_improvement_rule(
            title=title, instruction=instruction, source_request=source
        )
        return json.dumps(
            {
                "id": rule.id,
                "title": rule.title,
                "instruction": rule.instruction,
                "enabled": True,
                "duplicate": False,
                "applies_from": "다음 턴",
                "effect": f"다음 턴부터 모든 답에 이 규칙을 적용합니다: {rule.instruction}",
                "message": (
                    f"개선 규칙 '{rule.title}' 을 저장했습니다. 다음 턴부터 답에 적용됩니다. "
                    "되돌리려면 self_improve_rule_toggle 로 끄거나 지우세요."
                ),
            },
            ensure_ascii=False,
        )

    async def describe_toggle(arguments: dict[str, Any]) -> str:
        action = arguments.get("action")
        label = _action_label(action) if action in ("enable", "disable", "delete") else "바꾸기"
        rule_id = str(arguments.get("rule_id") or "")
        try:
            rule = await store.get_improvement_rule(rule_id)
            return f"개선 규칙 {label} · {rule.title}"
        except ImprovementRuleNotFound:
            return f"개선 규칙 {label} · {rule_id}"

    async def rule_toggle(arguments: dict[str, Any]) -> str:
        rule_id = _clean_text(arguments.get("rule_id"), "rule_id", required=True, max_chars=80)
        assert rule_id is not None
        action = arguments.get("action")
        if action not in ("enable", "disable", "delete"):
            raise ToolError("action 은 enable, disable, delete 중 하나여야 합니다")
        try:
            rule = await store.get_improvement_rule(rule_id)
        except ImprovementRuleNotFound:
            raise ToolError("없는 규칙입니다. self_improve_list 로 id 를 확인하세요") from None
        if action == "delete":
            await store.delete_improvement_rule(rule_id)
            return json.dumps(
                {
                    "id": rule.id,
                    "title": rule.title,
                    "enabled": False,
                    "deleted": True,
                    "message": f"개선 규칙 '{rule.title}' 을 지웠습니다. 다음 턴부터 적용되지 않습니다.",
                },
                ensure_ascii=False,
            )
        enabled = action == "enable"
        if enabled and not rule.enabled:
            active = await store.list_improvement_rules(enabled=True)
            if len(active) >= MAX_ACTIVE_RULES:
                raise ToolError(
                    f"활성 규칙이 이미 {MAX_ACTIVE_RULES}개라 다시 켤 수 없습니다. "
                    "안 쓰는 규칙을 먼저 끄거나 지우세요"
                )
        if rule.enabled != enabled:
            rule = await store.update_improvement_rule(rule_id, enabled=enabled)
        message = (
            f"개선 규칙 '{rule.title}' 을 다시 켰습니다. 다음 턴부터 적용됩니다."
            if enabled
            else f"개선 규칙 '{rule.title}' 을 껐습니다. 다음 턴부터 적용되지 않습니다."
        )
        return json.dumps(
            {
                "id": rule.id,
                "title": rule.title,
                "enabled": rule.enabled,
                "deleted": False,
                "message": message,
            },
            ensure_ascii=False,
        )

    async def list_all(_arguments: dict[str, Any]) -> str:
        rules = await store.list_improvement_rules()
        requests = await store.list_improvement_requests(limit=RECENT_REQUESTS_LIMIT)
        return json.dumps(
            {
                "active_rules": [r.model_dump(mode="json") for r in rules if r.enabled],
                "disabled_rules": [r.model_dump(mode="json") for r in rules if not r.enabled],
                "recent_requests": [r.model_dump(mode="json") for r in requests],
                "max_active_rules": MAX_ACTIVE_RULES,
                "github_issue_configured": bool(publisher and publisher.configured),
            },
            ensure_ascii=False,
        )

    # --- Track B: 코드·기능 개선 요청 ---

    async def request_code(arguments: dict[str, Any]) -> str:
        raw_title = _clean_text(
            arguments.get("title"), "title", required=True, max_chars=MAX_TITLE_CHARS
        )
        kind = arguments.get("kind")
        if kind not in ("bug", "feature", "ux", "prompt"):
            raise ToolError("kind 는 bug, feature, ux, prompt 중 하나여야 합니다")
        raw_request = _clean_text(
            arguments.get("user_request"),
            "user_request",
            required=True,
            max_chars=MAX_REQUEST_CHARS,
        )
        raw_context = _clean_text(
            arguments.get("repro_context"),
            "repro_context",
            required=False,
            max_chars=MAX_CONTEXT_CHARS,
        )
        raw_expected = _clean_text(
            arguments.get("expected_behavior"),
            "expected_behavior",
            required=False,
            max_chars=MAX_EXPECTED_CHARS,
        )
        assert raw_title is not None and raw_request is not None
        # 바깥(GitHub 이슈)으로 나가는 글은 저장 전에 민감정보를 가린다.
        title = _single_line(scrub(raw_title) or raw_title)
        user_request = scrub(raw_request)
        repro_context = scrub(raw_context)
        expected = scrub(raw_expected)
        assert user_request is not None

        wanted = title.lower()
        for existing in await store.list_improvement_requests(limit=100):
            if existing.status in OPEN_STATUSES and existing.title.lower() == wanted:
                return json.dumps(
                    {
                        "id": existing.id,
                        "title": existing.title,
                        "kind": existing.kind,
                        "status": existing.status,
                        "github_issue_number": existing.github_issue_number,
                        "github_issue_url": existing.github_issue_url,
                        "github_pr_url": existing.github_pr_url,
                        "duplicate": True,
                        "message": (
                            f"이미 접수된 개선 요청입니다({existing.id}, 상태 {existing.status}). "
                            "새로 만들지 않고 기존 요청의 진행 상태를 알려 주세요."
                        ),
                    },
                    ensure_ascii=False,
                )

        record = await store.create_improvement_request(
            title=title,
            kind=kind,
            user_request=user_request,
            repro_context=repro_context,
            expected_behavior=expected,
        )
        if publisher is None or not publisher.configured:
            return json.dumps(
                {
                    "id": record.id,
                    "title": record.title,
                    "kind": record.kind,
                    "status": record.status,
                    "github_issue_number": None,
                    "github_issue_url": None,
                    "github_pr_url": None,
                    "duplicate": False,
                    "message": (
                        f"코드 개선 요청을 queued 상태로 저장했습니다(요청 id {record.id}). "
                        "GitHub 토큰이 설정되지 않아 이슈는 아직 열지 않았습니다. "
                        "사용자에게 접수됐다고 알리고, 코드 수정은 런타임을 직접 덮어쓰지 않고 "
                        "이슈·PR 승인 경로로 진행된다고 짧게 안내하세요."
                    ),
                },
                ensure_ascii=False,
            )

        labels = (
            HARD_GUARD_LABELS
            if is_hard_guard(record.title, record.user_request, record.expected_behavior)
            else ISSUE_LABELS
        )
        try:
            issue = await publisher.create_issue(
                title=f"[self-improve] {record.title}",
                body=issue_body(record),
                labels=labels,
            )
        except GitHubIssueError as exc:
            return json.dumps(
                {
                    "id": record.id,
                    "title": record.title,
                    "kind": record.kind,
                    "status": record.status,
                    "github_issue_number": None,
                    "github_issue_url": None,
                    "github_pr_url": None,
                    "duplicate": False,
                    "issue_error": str(exc),
                    "message": (
                        f"개선 요청은 queued 상태로 저장했지만 GitHub 이슈를 열지 못했습니다: {exc}. "
                        "사용자에게 접수는 됐고 이슈 등록은 대기 중이라고 알리세요."
                    ),
                },
                ensure_ascii=False,
            )
        updated = await store.update_improvement_request(
            record.id,
            status="issue_opened",
            github_issue_number=issue.number,
            github_issue_url=issue.url,
        )
        return json.dumps(
            {
                "id": updated.id,
                "title": updated.title,
                "kind": updated.kind,
                "status": updated.status,
                "github_issue_number": updated.github_issue_number,
                "github_issue_url": updated.github_issue_url,
                "github_pr_url": updated.github_pr_url,
                "duplicate": False,
                "message": (
                    f"GitHub 이슈를 열었습니다: {issue.url} (상태 {updated.status}). "
                    f"후속 작업은 self-improve/issue-{issue.number} 규약을 따르며, "
                    "소유자 승인 뒤 반영됩니다. 사용자에게 이슈 링크와 진행 상태를 알리세요."
                ),
            },
            ensure_ascii=False,
        )

    return [
        Tool(
            spec=ToolSpec(
                name=TOOL_RULE_ADD,
                description=(
                    "Track A: 사용자가 말투·답변 형식·기본 동작·체크리스트처럼 코드를 바꾸지 않고 "
                    "다음 턴부터 바로 적용할 개선을 요청하면 이 툴로 규칙을 저장한다 "
                    "(예: '다음부터 표는 복사하기 쉽게 줘', '날씨 물을 때 미세먼지도 항상 같이 알려줘'). "
                    "저장한 규칙은 다음 턴부터 모든 답에 주입된다. title 은 짧은 이름, instruction 은 "
                    "모델이 지킬 수 있게 구체적으로 적는다. 버그·기능·서버 코드 수정이 필요하면 이 툴이 "
                    "아니라 self_improve_request_code 를 쓴다. 런타임에 서버 코드를 직접 덮어쓰지 않는다."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": f"규칙의 짧은 이름 (최대 {MAX_TITLE_CHARS}자)",
                        },
                        "instruction": {
                            "type": "string",
                            "description": (
                                "다음 턴부터 지킬 내용. 한두 문장으로 구체적으로 "
                                f"(최대 {MAX_INSTRUCTION_CHARS}자)"
                            ),
                        },
                        "source_request": {
                            "type": "string",
                            "description": "사용자가 실제로 한 개선 요청 (비우면 생략)",
                        },
                    },
                    "required": ["title", "instruction"],
                },
            ),
            risk=s.RiskLevel.LOW,
            handler=rule_add,
            title="개선 규칙 추가",
            changes=True,
            confirm_after_untrusted=True,
        ),
        Tool(
            spec=ToolSpec(
                name=TOOL_RULE_TOGGLE,
                description=(
                    "Track A 규칙을 다시 켜거나(enable) 끄거나(disable) 완전히 지운다(delete). "
                    "사용자가 '그 규칙 빼줘', '다시 켜줘', '되돌려줘' 라고 하면 self_improve_list 로 "
                    "id 를 확인해 실행한다. 끈 규칙은 다음 턴부터 주입되지 않는다."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "rule_id": {
                            "type": "string",
                            "description": "규칙 id. self_improve_list 로 확인한다",
                        },
                        "action": {
                            "type": "string",
                            "enum": ["enable", "disable", "delete"],
                            "description": "enable: 켜기, disable: 끄기, delete: 지우기",
                        },
                    },
                    "required": ["rule_id", "action"],
                },
            ),
            risk=s.RiskLevel.LOW,
            handler=rule_toggle,
            title="개선 규칙 켜기·끄기",
            changes=True,
            confirm_after_untrusted=True,
            describe=describe_toggle,
        ),
        Tool(
            spec=ToolSpec(
                name=TOOL_LIST,
                description=(
                    "자기개선 현황을 돌려준다: 켜진 규칙(active_rules), 꺼진 규칙(disabled_rules), "
                    "최근 코드 개선 요청과 진행 상태(recent_requests: status, github_issue_url, "
                    "github_pr_url), GitHub 이슈 연결 여부. 읽기 전용이다."
                ),
                parameters={"type": "object", "properties": {}},
            ),
            risk=s.RiskLevel.LOW,
            handler=list_all,
            title="개선 규칙·요청 보기",
        ),
        Tool(
            spec=ToolSpec(
                name=TOOL_REQUEST_CODE,
                description=(
                    "Track B: 버그·기능·UX·프롬프트처럼 서버 코드 수정이 필요한 개선 요청을 접수한다. "
                    "민감정보(API 키·토큰·이메일·전화번호)를 가린 뒤 DB 에 저장하고, GitHub 토큰이 "
                    "연결돼 있으면 저장소(yun-lim/open-pickle)에 self-improve 라벨 이슈를 연다. "
                    "토큰이 없으면 queued 상태로 저장한다. 저장된 요청의 id·상태·이슈 링크를 돌려준다. "
                    "런타임에 서버 코드를 직접 덮어쓰지 않고 이슈·PR·승인 경로로만 반영된다."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": f"요청 제목 (짧게, 최대 {MAX_TITLE_CHARS}자)",
                        },
                        "kind": {
                            "type": "string",
                            "enum": ["bug", "feature", "ux", "prompt"],
                            "description": "bug: 오류, feature: 새 기능, ux: 화면·흐름, prompt: 답변 방식",
                        },
                        "user_request": {
                            "type": "string",
                            "description": "사용자가 요청한 내용. 실제로 한 말을 중심으로 적는다",
                        },
                        "repro_context": {
                            "type": "string",
                            "description": "어떤 대화·상황에서 문제가 났는지 (재현 맥락)",
                        },
                        "expected_behavior": {
                            "type": "string",
                            "description": "어떻게 동작하길 기대하는지",
                        },
                    },
                    "required": ["title", "kind", "user_request"],
                },
            ),
            risk=s.RiskLevel.LOW,
            handler=request_code,
            title="코드 개선 요청 접수",
            changes=True,
            confirm_after_untrusted=True,
        ),
    ]

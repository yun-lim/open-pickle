"""Google 툴이 함께 쓰는 오류 풀이."""
from __future__ import annotations

import httpx


def reason_of(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        return str((error.get("errors") or [{}])[0].get("reason") or error.get("status") or "")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        return ""


def error_text(response: httpx.Response, title: str, library: str) -> str:
    """모델과 사용자에게 보일 실패 이유. library 는 Google Cloud 콘솔의 API 이름이다."""
    reason = reason_of(response)
    if reason in ("accessNotConfigured", "SERVICE_DISABLED"):
        return (
            f"Google Cloud 프로젝트에서 {title} API 가 꺼져 있습니다. 사용자가 "
            f"https://console.cloud.google.com/apis/library/{library} 에서 켜야 합니다"
        )
    if reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
        return (
            f"Google 연결에 {title} 권한이 없습니다. 새 링크로 다시 연결하면서 모든 항목에 체크해야 합니다 "
            "(연결 링크: connect_google)"
        )
    if response.status_code == 429 or "imitExceeded" in reason:
        return "Google 이 요청을 잠시 막았습니다. 조금 뒤 다시 시도하세요"
    return f"{title} 이 요청을 받지 않았습니다 ({response.status_code} {reason})".strip()

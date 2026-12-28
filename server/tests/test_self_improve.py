"""채팅 안 자기개선 루프(#192): Track A 규칙 주입·되돌리기, Track B 코드 개선 요청·GitHub 이슈·민감정보 가리기."""
from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from app.agent import SYSTEM_PROMPT
from app.schemas import ImprovementRule
from app.tools.registry import ToolError
from app.tools.self_improve import (
    MASK,
    MAX_ACTIVE_RULES,
    MAX_RULES_BLOCK_CHARS,
    MAX_RULES_IN_BLOCK,
    RULES_FOOTER,
    RULES_HEADER,
    improvement_rules_block,
    redact_sensitive,
)

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import wait_for_task


def call_tool(client, name, arguments):
    """TestClient 의 앱 이벤트 루프에서 툴 핸들러를 직접 실행한다."""
    tool = client.app.state.runtime.tools.get(name)
    assert tool is not None, name
    return client.portal.call(tool.handler, arguments)


def rule_payload(**overrides):
    body = {
        "title": "미세먼지 함께",
        "instruction": "날씨를 물으면 미세먼지도 함께 알려준다",
        "source_request": "날씨 물을 때 미세먼지도 항상 같이 알려줘",
    }
    body.update(overrides)
    return json.dumps(body, ensure_ascii=False)


# --- 민감정보 가리기 ---


@pytest.mark.parametrize(
    "secret",
    [
        "sk-proj-AbCdEf1234567890",
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "github_pat_11ABCDEF0123456789_abcdefghijklmnopqrstuvwxyz",
        "AKIAIOSFODNN7EXAMPLE",
        "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
        "peter@example.com",
        "010-1234-5678",
        "+82 10-9876-5432",
        "02-123-4567",
    ],
)
def test_sensitive_values_are_masked(secret):
    masked = redact_sensitive(f"앞 {secret} 뒤")
    assert masked is not None
    assert secret not in masked
    assert MASK in masked


def test_ordinary_text_is_left_alone():
    text = "표로 정리해 줘. 2026-12-28 13:34, 3번째 항목"
    assert redact_sensitive(text) == text
    assert redact_sensitive(None) is None


# --- Track A: 즉시 반영 규칙 ---


def test_rule_added_in_chat_is_injected_from_the_next_turn(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("self_improve_rule_add", rule_payload()),
            text_reply("다음부터 날씨를 물으면 미세먼지도 함께 알려드릴게요."),
            text_reply("네."),
        ]
    )
    first = chat(client, "날씨 물을 때 미세먼지도 항상 같이 알려줘")
    wait_for_task(client, first["task_id"], "completed")

    # 첫 턴의 시스템 프롬프트에는 아직 규칙이 없다.
    assert RULES_HEADER not in sent[0]["messages"][0]["content"]
    tool_result = sent[1]["messages"][-1]
    assert tool_result["role"] == "tool"
    assert "다음 턴부터" in tool_result["content"]
    assert "미세먼지도 함께 알려준다" in tool_result["content"]

    second = chat(client, "오늘 날씨 어때?")
    wait_for_task(client, second["task_id"], "completed")
    system = sent[-1]["messages"][0]["content"]
    assert system.startswith(SYSTEM_PROMPT)
    assert RULES_HEADER in system
    assert "미세먼지도 함께 알려준다" in system
    # 규칙 글은 시스템 프롬프트 본문이 아니라 별도 블록으로 들어간다.
    assert "미세먼지도 함께 알려준다" not in SYSTEM_PROMPT


def test_rule_toggle_disables_enables_and_deletes_with_immediate_effect(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네.")])
    added = json.loads(
        call_tool(
            client,
            "self_improve_rule_add",
            {
                "title": "표 형식",
                "instruction": "표는 복사하기 쉬운 마크다운으로 준다",
            },
        )
    )
    assert added["enabled"] is True and added["applies_from"] == "다음 턴"
    rule_id = added["id"]

    wait_for_task(client, chat(client, "오늘 일정 정리해 줘")["task_id"], "completed")
    assert "표는 복사하기 쉬운 마크다운으로 준다" in sent[-1]["messages"][0]["content"]

    off = json.loads(
        call_tool(
            client, "self_improve_rule_toggle", {"rule_id": rule_id, "action": "disable"}
        )
    )
    assert off["enabled"] is False and "껐습니다" in off["message"]
    wait_for_task(client, chat(client, "오늘 일정 정리해 줘")["task_id"], "completed")
    assert "표는 복사하기 쉬운 마크다운으로 준다" not in sent[-1]["messages"][0]["content"]

    on = json.loads(
        call_tool(client, "self_improve_rule_toggle", {"rule_id": rule_id, "action": "enable"})
    )
    assert on["enabled"] is True

    listing = json.loads(call_tool(client, "self_improve_list", {}))
    assert [r["id"] for r in listing["active_rules"]] == [rule_id]
    assert listing["disabled_rules"] == []

    deleted = json.loads(
        call_tool(client, "self_improve_rule_toggle", {"rule_id": rule_id, "action": "delete"})
    )
    assert deleted["deleted"] is True and deleted["enabled"] is False
    wait_for_task(client, chat(client, "오늘 일정 정리해 줘")["task_id"], "completed")
    assert "표는 복사하기 쉬운 마크다운으로 준다" not in sent[-1]["messages"][0]["content"]
    listing = json.loads(call_tool(client, "self_improve_list", {}))
    assert listing["active_rules"] == [] and listing["disabled_rules"] == []
    with pytest.raises(ToolError):
        call_tool(client, "self_improve_rule_toggle", {"rule_id": rule_id, "action": "disable"})


def test_rules_block_respects_count_and_char_limits():
    now = datetime(2026, 12, 28, 4, 0, tzinfo=UTC)
    rules = [
        ImprovementRule(
            id=f"imp_rule_{i:02d}",
            title=f"규칙 {i}",
            instruction="가" * 280,
            created_at=now,
            updated_at=now,
        )
        for i in range(40)
    ]
    block = improvement_rules_block(rules)
    assert block.startswith(RULES_HEADER) and block.endswith(RULES_FOOTER)
    assert len(block) <= MAX_RULES_BLOCK_CHARS
    assert block.count("\n- ") <= MAX_RULES_IN_BLOCK
    assert "생략" in block
    assert improvement_rules_block([]) == ""
    disabled = [rule.model_copy(update={"enabled": False}) for rule in rules[:2]]
    assert improvement_rules_block(disabled) == ""


def test_active_rule_cap_is_enforced(make_client):
    client = make_client()
    for i in range(MAX_ACTIVE_RULES):
        call_tool(
            client,
            "self_improve_rule_add",
            {"title": f"규칙 {i}", "instruction": f"항상 규칙 {i} 를 지킨다"},
        )
    with pytest.raises(ToolError):
        call_tool(
            client,
            "self_improve_rule_add",
            {"title": "하나 더", "instruction": "규칙을 하나 더 지킨다"},
        )


# --- Track B: 코드 개선 요청 ---


def code_request_payload(**overrides):
    body = {
        "title": "메일 발송 실패",
        "kind": "bug",
        "user_request": (
            "peter@example.com 에게 보내면 실패해요. 전화 010-1234-5678, "
            "키 ghp_abcdefghijklmnopqrstuvwxyz0123456789"
        ),
        "repro_context": "Bearer abcdefgh12345678 로 호출하면 500",
        "expected_behavior": "메일이 정상 발송된다",
    }
    body.update(overrides)
    return body


def test_code_request_without_github_token_is_queued_and_redacted(make_client):
    client = make_client()
    out = json.loads(call_tool(client, "self_improve_request_code", code_request_payload()))
    assert out["status"] == "queued"
    assert out["github_issue_url"] is None
    assert out["duplicate"] is False

    store = client.app.state.runtime.store
    record = client.portal.call(store.get_improvement_request, out["id"])
    assert record.status == "queued"
    assert "peter@example.com" not in record.user_request
    assert "010-1234-5678" not in record.user_request
    assert "ghp_" not in record.user_request
    assert "abcdefgh12345678" not in (record.repro_context or "")
    assert MASK in record.user_request

    listing = json.loads(call_tool(client, "self_improve_list", {}))
    assert listing["github_issue_configured"] is False
    assert [r["id"] for r in listing["recent_requests"]] == [out["id"]]
    assert listing["recent_requests"][0]["status"] == "queued"

    # 같은 제목으로 다시 접수하면 새로 만들지 않고 기존 요청을 돌려준다.
    again = json.loads(call_tool(client, "self_improve_request_code", code_request_payload()))
    assert again["duplicate"] is True and again["id"] == out["id"]
    assert len(client.portal.call(store.list_improvement_requests)) == 1


def test_code_request_opens_github_issue_when_token_is_configured(make_client):
    client = make_client(
        github_token="ghp_testtoken0123456789abcdefghij", github_repo="yun-lim/open-pickle"
    )
    runtime = client.app.state.runtime
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201,
            json={
                "number": 196,
                "html_url": "https://github.com/yun-lim/open-pickle/issues/196",
            },
        )

    runtime.self_improve.transport = httpx.MockTransport(handle)
    out = json.loads(call_tool(client, "self_improve_request_code", code_request_payload()))
    assert out["status"] == "issue_opened"
    assert out["github_issue_number"] == 196
    assert out["github_issue_url"] == "https://github.com/yun-lim/open-pickle/issues/196"
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "https://api.github.com/repos/yun-lim/open-pickle/issues"
    assert request.headers["authorization"] == "Bearer ghp_testtoken0123456789abcdefghij"
    body = json.loads(request.content)
    assert body["title"] == "[self-improve] 메일 발송 실패"
    assert body["labels"] == ["self-improve"]
    for secret in ("peter@example.com", "010-1234-5678", "ghp_", "abcdefgh12345678"):
        assert secret not in body["body"]
    assert MASK in body["body"]
    assert "self-improve/issue-" in body["body"]

    record = client.portal.call(runtime.store.get_improvement_request, out["id"])
    assert (
        record.status,
        record.github_issue_number,
        record.github_issue_url,
    ) == ("issue_opened", 196, "https://github.com/yun-lim/open-pickle/issues/196")


def test_hard_guard_request_gets_needs_human_label(make_client):
    client = make_client(github_token="ghp_testtoken0123456789abcdefghij")
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201,
            json={"number": 197, "html_url": "https://github.com/yun-lim/open-pickle/issues/197"},
        )

    client.app.state.runtime.self_improve.transport = httpx.MockTransport(handle)
    out = json.loads(
        call_tool(
            client,
            "self_improve_request_code",
            {
                "title": "로그인 토큰 자동 갱신",
                "kind": "feature",
                "user_request": "액세스 토큰이 만료되면 자동으로 다시 로그인하게 해 줘",
                "expected_behavior": "토큰 만료 시 자동 갱신",
            },
        )
    )
    assert out["status"] == "issue_opened"
    assert json.loads(seen[0].content)["labels"] == ["self-improve", "needs-human"]


def test_github_failure_keeps_request_queued_and_hides_token(make_client):
    client = make_client(github_token="ghp_secretvalue0123456789abcdefghij")
    client.app.state.runtime.self_improve.transport = httpx.MockTransport(
        lambda request: httpx.Response(500, json={"message": "boom"})
    )
    out = json.loads(
        call_tool(
            client,
            "self_improve_request_code",
            {"title": "표 정렬", "kind": "ux", "user_request": "표가 안 맞아요"},
        )
    )
    assert out["status"] == "queued"
    assert out["github_issue_url"] is None
    assert "500" in out["issue_error"]
    assert "ghp_secretvalue" not in json.dumps(out, ensure_ascii=False)
    record = client.portal.call(client.app.state.runtime.store.get_improvement_request, out["id"])
    assert record.status == "queued"


def test_code_request_through_chat_is_accepted_and_reported(deepseek):  # noqa: F811
    payload = json.dumps(
        {
            "title": "표 정렬 개선",
            "kind": "ux",
            "user_request": "표를 복사하면 깨져요",
            "expected_behavior": "복사하기 쉬운 표",
        },
        ensure_ascii=False,
    )
    client, sent = deepseek(
        [tool_reply("self_improve_request_code", payload), text_reply("요청을 접수했어요.")]
    )
    accepted = chat(client, "표를 복사하면 깨져요. 개선해 줘")
    wait_for_task(client, accepted["task_id"], "completed")
    tool_result = sent[1]["messages"][-1]
    assert tool_result["role"] == "tool"
    assert "queued" in tool_result["content"]
    assert "표 정렬 개선" in tool_result["content"]


# --- 프롬프트와 안전장치 ---


def test_system_prompt_explains_the_two_tracks():
    assert "self_improve_rule_add" in SYSTEM_PROMPT
    assert "self_improve_request_code" in SYSTEM_PROMPT
    assert "self_improve_rule_toggle" in SYSTEM_PROMPT
    assert "런타임에 서버 코드나 저장소를 직접 덮어쓰지 않는다" in SYSTEM_PROMPT


def test_mutating_tools_are_low_risk_but_confirm_after_untrusted_content(make_client):
    client = make_client()
    tools = client.app.state.runtime.tools
    for name in ("self_improve_rule_add", "self_improve_rule_toggle", "self_improve_request_code"):
        tool = tools.get(name)
        assert tool is not None, name
        assert tool.risk.value == "low"
        assert tool.changes and tool.confirm_after_untrusted
    listing = tools.get("self_improve_list")
    assert listing is not None and not listing.changes

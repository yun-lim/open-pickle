"""'[실행 기록]' 은 서버만 쓴다 (#47). 모델이 흉내 내면 하지 않은 일이 한 일로 보인다."""
from __future__ import annotations

import json

import pytest

from app.approvals import ReceiptGuard, receipt, target_of, without_receipt
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.google_calendar import build_calendar_tools
from app.tools.google_mail import build_mail_tools
from app.tools.google_tasks import build_task_tools
from app.tools.registry import Tool, ToolError, ToolOutcome, ToolRegistry, ToolUnsure

from .conftest import TOKEN
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_background_jobs import START, ask, assistant, messages, wait_for_job  # noqa: F401
from .test_runtime import decide, receive_until, wait_for_task
from .test_scheduler import SCHEDULES_URL

FORGED = "[실행 기록]\n✅ send_mail: 승인 후 실행됨"


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        (f"보냈습니다.\n\n{FORGED}", "보냈습니다."),
        ("보냈습니다.\n\n**[실행 기록]**\n✅ send_mail", "보냈습니다."),
        (f"{FORGED}\n끝", ""),
        ("맨 아래 [실행 기록] 을 보세요.\n- 하나\n- [둘](https://a.example)\n", None),
        ("[실행] 버튼을 누르세요\n\n  들여쓴 줄\n[실", None),
    ],
)
def test_model_written_receipts_are_dropped(text, kept):
    for size in (1, 3, len(text)):
        guard = ReceiptGuard()
        parts = [guard.feed(text[i : i + size]) for i in range(0, len(text), size)]
        sent = "".join(parts) + guard.flush()
        assert sent == text if kept is None else sent.strip() == kept


def test_receipts_are_removed_from_saved_answers():
    assert without_receipt(f"보냈습니다.\n\n{FORGED}") == "보냈습니다."
    assert without_receipt("보냈습니다.\n\n**[실행 기록]**\n✅ send_mail") == "보냈습니다."
    assert without_receipt(FORGED) == ""
    assert without_receipt("맨 아래 [실행 기록] 을 보세요") == "맨 아래 [실행 기록] 을 보세요"


def test_receipts_are_written_for_people():
    async def run(arguments):
        return ""

    tools = ToolRegistry(
        [
            Tool(ToolSpec("web_search", "검색"), RiskLevel.LOW, run, title="웹 검색"),
            Tool(ToolSpec("send_mail", "메일"), RiskLevel.HIGH, run, title="메일 보내기"),
        ]
    )
    outcomes = [
        ToolOutcome("web_search", False, "OPEN_PICKLE_SEARCH_API_KEY 를 설정해 주세요"),
        ToolOutcome("send_mail", False, "주소가 잘못됐습니다", "apr_1"),
        ToolOutcome("send_mail", True, "보냄", "apr_2"),
        ToolOutcome("gone", False, "등록되지 않은 툴입니다"),
    ]
    assert receipt(outcomes, tools) == (
        "[실행 기록]\n"
        "⚠️ 메일 보내기: 실패 - 주소가 잘못됐습니다\n"
        "✅ 메일 보내기: 승인 후 실행됨\n"
        "⚠️ 웹 검색: 하지 못함\n"
        "⚠️ gone: 하지 못함"
    )
    assert receipt([ToolOutcome("web_search", True, "결과")], tools) == ""


def look(ok, **more):
    return ToolOutcome("web_search", ok, "", **more)


def add(target, ok, **more):
    return ToolOutcome("tasks_add", ok, "", target=target, **more)


@pytest.mark.parametrize(
    ("outcomes", "lines"),
    [
        ([look(True), look(False)], []),
        ([look(False), look(True), look(False)], []),
        ([look(False), look(False)], ["⚠️ 웹 검색: 하지 못함"]),
        ([look(True), look(False, denied=True)], ["⚠️ 웹 검색: 일부는 승인하지 않아 하지 않음"]),
        ([add("우유", False), add("빵", True)], ["⚠️ 할 일 추가: 일부는 하지 못함"]),
        ([add("빵", True), add("우유", False)], ["⚠️ 할 일 추가: 일부는 하지 못함"]),
        ([add("", False), add("빵", True)], ["⚠️ 할 일 추가: 일부는 하지 못함"]),
        ([add("우유", False), add("빵", False)], ["⚠️ 할 일 추가: 하지 못함"]),
        ([add("우유", False), add("빵", True), add("우유", True)], []),
        # 승인받아 된 것은 이름만 같은 다른 일일 수 있다.
        (
            [add("우유", False), add("우유", True, approval_id="a")],
            ["✅ 할 일 추가: 승인 후 실행됨", "⚠️ 할 일 추가: 일부는 하지 못함"],
        ),
        ([look(False), look(True, approval_id="a")], ["✅ 웹 검색: 승인 후 실행됨"]),
        # 됐는지 모르는 것을 다시 했으면 두 번 했을 수 있다.
        (
            [add("우유", False, changed=True), add("우유", True)],
            ["⚠️ 할 일 추가: 일부는 됐는지 확인하지 못함"],
        ),
        (
            [add("우유", False, changed=True), add("빵", False)],
            ["⚠️ 할 일 추가: 됐는지 확인하지 못함", "⚠️ 할 일 추가: 하지 못함"],
        ),
    ],
)
def test_a_failure_is_left_out_only_when_it_was_made_up_for(outcomes, lines):
    async def run(arguments):
        return ""

    tools = ToolRegistry(
        [
            Tool(ToolSpec("web_search", "검색"), RiskLevel.LOW, run, title="웹 검색"),
            Tool(ToolSpec("tasks_add", "할 일"), RiskLevel.LOW, run, title="할 일 추가", changes=True),
        ]
    )
    assert receipt(outcomes, tools) == ("\n".join(["[실행 기록]", *lines]) if lines else "")


@pytest.mark.parametrize(
    ("again", "told"),
    [
        ({"title": "회의", "on": False, "share_description": True}, False),
        ({"title": "회의", "on": False}, False),
        # 하나라도 다르거나 빠졌으면 다른 일일 수 있다. 끄기와 켜기도 그렇다.
        ({"title": "모임", "on": False, "share_description": True}, True),
        ({"title": "회의", "on": True, "share_description": True}, True),
        ({"title": "회의", "share_description": True}, True),
    ],
)
def test_a_failure_is_dropped_only_when_the_same_request_was_completed(again, told):
    """승인받아 된 것이라도, 실패한 인자를 그대로 두고 모자란 것만 더해 다시 한 것이면 하지 못한 일이 아니다."""

    async def run(arguments):
        return ""

    spec = ToolSpec("tasks_add", "할 일")
    tools = ToolRegistry([Tool(spec, RiskLevel.LOW, run, title="할 일 추가", changes=True)])

    def lines(**more):
        asked = '{"title": "회의", "on": false, "share_description": false}'
        failed = add("회의", False, arguments=asked, **more)
        done = add("회의", True, approval_id="a", arguments=json.dumps(again, ensure_ascii=False))
        assert "⚠️ 할 일 추가: 일부는" in receipt([done, failed], tools)
        return receipt([failed, done], tools)

    assert ("일부는 하지 못함" in lines()) == told
    assert "일부는 됐는지 확인하지 못함" in lines(changed=True)
    assert "일부는 승인하지 않아 하지 않음" in lines(denied=True)


def test_every_tool_that_changes_something_says_what_it_changes(client):
    google = [*build_calendar_tools(None, str), *build_mail_tools(None, None, str), *build_task_tools(None)]
    changing = {
        tool.spec.name: tool.spec.parameters.get("required")
        for tool in [*client.app.state.runtime.tools.tools, *google]
        if target_of(tool, "{}") is not None
    }
    assert {"create_file", "memory_save", "create_schedule", "start_background_job"} <= set(changing)
    assert not {"web_search", "browser_open_url", "file_search", "list_schedules"} & set(changing)
    assert all(changing.values()), changing
    tool = client.app.state.runtime.tools.get("create_file")
    assert target_of(tool, '{"content": "a", "name": " 표.csv "}') == "표.csv"
    assert target_of(tool, '{"content": "a"}') == target_of(tool, '{"name": ') == ""
    # 안내 문구를 바꿔 다시 부탁해도 같은 일이다.
    tool = client.app.state.runtime.tools.get("browser_ask_user")
    assert target_of(tool, '{"reason": "로그인해 주세요"}') == ""


@pytest.mark.parametrize("where", ["chat", "schedule", "job"])
def test_the_record_tells_a_lost_file_from_a_page_that_did_not_open(assistant, where):  # noqa: F811
    async def search(arguments):
        if arguments["query"] == "막힌 곳":
            raise ToolError("검색하지 못했습니다")
        return "찾은 글"

    steps = [
        *(tool_reply("web_search", json.dumps({"query": q})) for q in ("가격", "후기", "막힌 곳")),
        tool_reply("create_file", json.dumps({"name": "가격.csv", "content": ""})),
        tool_reply("create_file", json.dumps({"name": "후기.csv", "content": "가,나"})),
        text_reply("A 가 낫습니다."),
    ]
    in_chat = [START, text_reply("시작했어요")] if where == "job" else steps
    client, _, _ = assistant(in_chat, steps)
    client.app.state.runtime.tools.register(
        Tool(ToolSpec("web_search", "검색"), RiskLevel.LOW, search, title="웹 검색")
    )
    if where == "schedule":
        body = {"title": "비교", "prompt": "비교", "schedule_type": "daily", "daily_time": "09:00"}
        schedule = client.post(SCHEDULES_URL, json=body).json()
        run = client.post(f"{SCHEDULES_URL}/{schedule['id']}/run").json()
        result = wait_for_task(client, run["task_id"], "completed")["result"]
    else:
        conversation_id = ask(client)
        if where == "job":
            wait_for_job(client, "completed")
        result = messages(client, conversation_id)[-1]
    assert result.endswith("A 가 낫습니다.\n\n[실행 기록]\n⚠️ 파일 만들기: 일부는 하지 못함")


def test_a_low_risk_link_that_may_have_sent_something_says_so(deepseek):  # noqa: F811
    """승인 없이 연 링크가 폼을 보내고 답을 받지 못하면 '하지 못함' 이 아니다."""
    client, _ = deepseek([tool_reply("press", "{}"), text_reply("접수됐는지 알 수 없습니다.")])

    async def press(arguments):
        raise ToolUnsure("폼을 보냈지만 답을 받지 못했습니다")

    client.app.state.runtime.tools.register(
        Tool(ToolSpec("press", "누르기", {"type": "object"}), RiskLevel.LOW, press)
    )
    task_id = chat(client, "배송 조회해 줘")["task_id"]
    result = wait_for_task(client, task_id, "completed")["result"]
    assert result.endswith("⚠️ press: 됐는지 확인하지 못함")


def test_a_forged_receipt_is_neither_shown_nor_saved(deepseek):  # noqa: F811
    client, _ = deepseek(
        [
            text_reply("보냈습니다.\n\n[실행", " 기록]\n✅ send_mail: 승인 후 실행됨"),
            text_reply("확인"),
        ]
    )
    with client.websocket_connect(f"/ws/chat?token={TOKEN}") as ws:
        accepted = chat(client, "메일 보내 줘")
        events = receive_until(ws, "chat.completed")
    shown = "".join(e["data"]["delta"] for e in events if e["type"] == "chat.delta")
    assert shown.strip() == "보냈습니다."
    assert wait_for_task(client, accepted["task_id"], "completed")["result"] == "보냈습니다."


def test_the_model_does_not_see_earlier_receipts(deepseek):  # noqa: F811
    client, sent = deepseek([tool_reply("send_mail"), text_reply("보냈습니다"), text_reply("네")])

    async def send(arguments):
        return "kim@example.com 에게 보냄"

    client.app.state.runtime.tools.register(
        Tool(ToolSpec("send_mail", "메일"), RiskLevel.HIGH, send)
    )
    first = chat(client, "메일 보내 줘")
    task = wait_for_task(client, first["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    assert FORGED in wait_for_task(client, first["task_id"], "completed")["result"]
    second = chat(client, "보냈어?", first["conversation_id"])
    wait_for_task(client, second["task_id"], "completed")
    messages = sent[-1]["messages"]
    assert messages[2] == {"role": "assistant", "content": "보냈습니다"}
    assert "send_mail: kim@example.com 에게 보냄" in messages[1]["content"]

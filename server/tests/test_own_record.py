"""비서가 자기가 한 일을 짐작하지 않고 기록에서 답하는지."""
from __future__ import annotations

import pytest

from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.record import RECORD_NOW
from app.tools.registry import Tool

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import decide, wait_for_task


def record(client):
    tool = client.app.state.runtime.tools.get("my_record")
    return client.portal.call(tool.handler, {})


def test_an_unused_assistant_says_it_did_nothing(make_client):
    text = record(make_client())
    assert "[지금까지 성공하거나 실패한 실행]\n- 없음" in text
    assert "저장한 기억 0개" in text and "켜진 스케줄 0개, 꺼진 스케줄 0개" in text
    assert "볼트 항목 0개" in text
    assert "Google" not in text, "설정하지 않은 연결은 말하지 않는다"


def test_runs_are_counted_by_tool_and_result(deepseek):  # noqa: F811
    client, _ = deepseek(
        [
            tool_reply("get_current_time"),
            text_reply("지금은 아홉 시입니다."),
            tool_reply("get_current_time", '{"timezone": "없는/곳"}'),
            tool_reply("made_up_tool"),
            text_reply("그 시간대는 찾지 못했습니다."),
            tool_reply("my_record"),
            text_reply("시각을 한 번 확인했습니다."),
        ]
    )
    title = client.app.state.runtime.tools.title("get_current_time")
    for text in ("몇 시야?", "없는 곳은?", "너 지금까지 뭐 했어?"):
        wait_for_task(client, chat(client, text)["task_id"], "completed")
    text = record(client)
    assert f"- {title}: 1번 성공, 1번 실패 (마지막 " in text
    assert "made_up_tool" not in text
    unused = next(line for line in text.splitlines() if line.startswith("[기능은 있지만"))
    assert title not in unused and "내 기록 확인" not in text


def test_the_saved_state_is_counted(make_client):
    client = make_client()
    schedule = {"title": "물", "prompt": "물 마시기", "schedule_type": "daily", "daily_time": "09:00"}
    first = client.post("/api/v1/schedules", json=schedule).json()
    client.post("/api/v1/schedules", json=schedule)
    client.patch(f"/api/v1/schedules/{first['id']}", json={"enabled": False})
    client.post("/api/v1/memories", json={"content": "땅콩 알레르기가 있다"})
    text = record(client)
    assert "켜진 스케줄 1개, 꺼진 스케줄 1개" in text and "저장한 기억 1개" in text
    assert "땅콩" not in text


def test_the_record_read_now_comes_after_the_old_answer(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("켜진 스케줄이 0개입니다."), text_reply("하나 있습니다.")])
    wait_for_task(client, chat(client, "너 뭘 잘해?")["task_id"], "completed")
    schedule = {"title": "브리핑", "prompt": "브리핑", "schedule_type": "daily", "daily_time": "07:00"}
    client.post("/api/v1/schedules", json=schedule)
    wait_for_task(client, chat(client, "너 부족한 건 뭐야?")["task_id"], "completed")
    old, now, asked = sent[1]["messages"][-3:]
    assert [m["role"] for m in (old, now, asked)] == ["assistant", "system", "user"]
    assert "- 켜진 스케줄 1개" in now["content"] and "이쪽이 맞다" in now["content"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("너 피클보다 뭘 잘해?", True),
        ("네가 부족한 게 뭐야", True),
        ("넌 뭐 할 수 있어?", True),
        ("넌 뭐가 달라?", True),
        ("너랑 피클 비교해 줘", True),
        ("오픈 피클 단점이 뭐야", True),
        ("너 지금까지 한 일 알려 줘", True),
        ("너 이 메일 영어로 번역할 수 있어?", False),
        ("내일 파주 날씨 알려 줘", False),
        ("피클 만드는 법", False),
        ("우리 애가 수학을 못해", False),
        ("너무 비싼 데 말고 잘하는 집 찾아 줘", False),
    ],
)
def test_the_record_is_shown_only_when_asked_about_itself(deepseek, text, expected):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    wait_for_task(client, chat(client, text)["task_id"], "completed")
    assert (sent[0]["messages"][-2]["content"].startswith(RECORD_NOW)) is expected


def test_the_record_read_beforehand_counts_as_a_tool_that_ran(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("일정을 등록했습니다."), text_reply("한 일이 없습니다.")])
    wait_for_task(client, chat(client, "너 지금까지 한 일 알려 줘")["task_id"], "completed")
    assert "실행된 툴: 내 기록 확인" in sent[1]["messages"][-1]["content"]


def test_an_unreadable_record_does_not_stop_the_answer(deepseek, monkeypatch):  # noqa: F811
    client, sent = deepseek([text_reply("네")])

    async def broken():
        raise RuntimeError("broken")

    monkeypatch.setattr(client.app.state.runtime.store, "tool_usage", broken)
    wait_for_task(client, chat(client, "너 뭘 잘해?")["task_id"], "completed")
    assert RECORD_NOW not in str(sent[0]["messages"])


def add_tool(client, handler, **options):
    tool = Tool(ToolSpec("send_mail", "메일을 보낸다"), RiskLevel.HIGH, handler, **options)
    client.app.state.runtime.tools.register(tool)


def test_a_run_that_was_cut_off_is_not_called_never_done(deepseek):  # noqa: F811
    async def cut_off(_arguments):
        raise ConnectionError

    client, _ = deepseek([tool_reply("send_mail", "{}")])
    add_tool(client, cut_off, title="메일 보내기")
    task_id = chat(client, "메일 보내 줘")["task_id"]
    decide(client, wait_for_task(client, task_id, "waiting_approval")["approval_id"], "approve")
    wait_for_task(client, task_id, "failed")
    text = record(client)
    assert "- 메일 보내기: 결과 미확인 1번" in text
    unused = next(line for line in text.splitlines() if line.startswith("[기능은 있지만"))
    assert "메일 보내기" not in unused


def test_what_the_user_turned_down_is_not_a_failure(deepseek):  # noqa: F811
    async def never(_arguments):
        raise AssertionError

    client, _ = deepseek([tool_reply("send_mail", "{}"), text_reply("보내지 않았습니다.")])
    add_tool(client, never, title="메일 보내기", optional=True)
    task_id = chat(client, "메일 보내 줘")["task_id"]
    decide(client, wait_for_task(client, task_id, "waiting_approval")["approval_id"], "reject")
    wait_for_task(client, task_id, "completed")
    assert "메일 보내기: " not in record(client)

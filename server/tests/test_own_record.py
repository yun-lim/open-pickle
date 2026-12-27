"""비서가 자기가 한 일을 짐작하지 않고 기록에서 답하는지."""
from __future__ import annotations

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import wait_for_task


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

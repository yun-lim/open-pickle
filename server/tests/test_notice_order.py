import asyncio
import pathlib

import pytest

from app import main
from app.postgres_store import PostgresStore

from .test_background_jobs import (
    FOUND, OUTBOX_URL, START, ToolError, add_tool, ask, assistant, messages, say_then_use, text_reply,
    wait_for_job, wait_until_idle,
)

RESULT = f"맡기신 일을 마쳤습니다: 청소기 비교\n\n{FOUND}\n\n[실행 기록]\n⚠️ broken_save: 하지 못함"
SAID, NOTE = "시작했어요", f"청소기 비교: {FOUND}"


def run(assistant):
    client, _, _ = assistant(
        [START, text_reply(SAID)], [say_then_use(FOUND, "broken_save"), text_reply("")], job_max_steps=4
    )

    async def broken(arguments):
        raise ToolError("안 됨")

    add_tool(client, "broken_save", broken, changes=True)
    conversation_id = ask(client)
    wait_for_job(client, "completed")
    wait_until_idle(client)
    notes = [n["body"] for n in client.get(OUTBOX_URL).json()["items"]]
    return messages(client, conversation_id, "assistant"), notes


@pytest.mark.parametrize("turn", range(150))
def test_nothing_is_lost(assistant, turn):
    said, notes = run(assistant)
    with pathlib.Path("/tmp/order.txt").open("a") as out:
        out.write(f"글 {'결과가 뒤' if said[-1] == RESULT else '결과가 앞'} / 알림 {'결과가 뒤' if notes[-1] == NOTE else '결과가 앞'}\n")
    assert sorted(said) == sorted([SAID, RESULT])
    assert sorted(notes) == sorted([SAID, NOTE])


def test_a_late_chat_notice_only_changes_the_order(assistant, monkeypatch):
    notify = main._notify_answer

    async def later(rt, task, answer=""):
        await asyncio.sleep(1)
        await notify(rt, task, answer)

    monkeypatch.setattr(main, "_notify_answer", later)
    said, notes = run(assistant)
    assert (said[-1], notes) == (RESULT, [NOTE, SAID])


def test_a_notice_saved_late_reaches_the_phone(client):
    store = client.app.state.runtime.store
    if not isinstance(store, PostgresStore):
        pytest.skip("메모리 저장소에는 늦게 남는 저장이 없다")

    async def both():
        saved, go = asyncio.Event(), asyncio.Event()

        async def slow():
            async with store.atomic():
                await store.add_outbox("phone", kind="chat_completed", title="", body="늦게 남은 알림")
                saved.set()
                await go.wait()

        late = asyncio.create_task(slow())
        await saved.wait()
        quick = asyncio.create_task(store.add_outbox("phone", kind="chat_completed", title="", body="먼저 남은 알림"))
        await asyncio.wait({quick}, timeout=0.5)
        first, cursor = await store.list_outbox("phone", None)
        go.set()
        await asyncio.gather(late, quick)
        rest, _ = await store.list_outbox("phone", cursor)
        return [n.body for n in first + rest]

    assert sorted(client.portal.call(both)) == ["늦게 남은 알림", "먼저 남은 알림"]

"""장기 기억: 저장·수정·삭제, 새 대화에 반영, 지난 대화 검색, 외부 글을 읽은 뒤의 승인."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

import asyncpg
import httpx
import pytest

from app.agent import MEMORY_HEADER, SYSTEM_PROMPT
from app.router import ToolSpec
from app.schemas import Memory, RiskLevel
from app.tools.memory import (
    FALSE_ANSWER,
    LATER_NOTE,
    LATER_WINS,
    MEMORY_BLOCK_MAX_CHARS,
    NEVER_DONE,
    PICK_FAILED,
    SAID_NOTE,
    memory_block,
)
from app.tools.registry import Tool

from .conftest import build_client, needs_postgres
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import decide, wait_for_task
from .test_vault import KEY, PASSWORD, add, inject

URL = "/api/v1/memories"
FACT = "사용자는 땅콩 알레르기가 있다"


def remember(client, content=FACT):
    response = client.post(URL, json={"content": content})
    assert response.status_code == 201, response.text
    return response.json()


def contents(client):
    return [m["content"] for m in client.get(URL).json()["items"]]


def save_call(**arguments):
    return tool_reply("memory_save", json.dumps(arguments, ensure_ascii=False))


def add_page_tool(client, text="본문"):
    async def read(arguments):
        return text

    client.app.state.runtime.tools.register(
        Tool(ToolSpec("read_page", "읽기"), RiskLevel.LOW, read, returns_untrusted=True)
    )


def finish(client, accepted):
    return wait_for_task(client, accepted["task_id"], "completed")


def test_memories_can_be_added_listed_edited_and_deleted(client):
    first = remember(client, "  사용자는\n서울에  산다 ")
    assert first["content"] == "사용자는 서울에 산다"
    second = remember(client)
    assert contents(client) == [FACT, "사용자는 서울에 산다"]

    edited = client.patch(f"{URL}/{first['id']}", json={"content": "사용자는 부산에 산다"}).json()
    assert edited["id"] == first["id"] and edited["created_at"] == first["created_at"]
    assert edited["updated_at"] > first["updated_at"]
    assert contents(client) == ["사용자는 부산에 산다", FACT]

    assert client.delete(f"{URL}/{second['id']}").status_code == 204
    assert client.delete(f"{URL}/{second['id']}").status_code == 404
    assert client.patch(f"{URL}/{second['id']}", json={"content": "x"}).status_code == 404
    assert contents(client) == ["사용자는 부산에 산다"]

    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    assert [e["action"] for e in audit] == [
        "memory.created",
        "memory.created",
        "memory.updated",
        "memory.deleted",
    ]
    assert "서울" not in str(audit) and "땅콩" not in str(audit)


@pytest.mark.parametrize("content", ["", " \n ", "가" * 501])
def test_unusable_content_is_rejected(client, content):
    assert client.post(URL, json={"content": content}).status_code == 422
    assert contents(client) == []


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_memories_require_the_token(client, method):
    response = client.request(method, URL, headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401


def test_a_fact_told_in_one_conversation_reaches_the_next_one(deepseek):  # noqa: F811
    client, sent = deepseek([save_call(content=FACT), text_reply("기억했어요"), text_reply("네")])
    finish(client, chat(client, "나 땅콩 알레르기 있어. 기억해 줘"))
    assert contents(client) == [FACT]
    assert MEMORY_HEADER not in sent[0]["messages"][0]["content"].removeprefix(SYSTEM_PROMPT)

    finish(client, chat(client, "간식 추천해 줘", "conv_other"))
    system = sent[2]["messages"][0]["content"]
    assert system.startswith(SYSTEM_PROMPT) and FACT in system
    assert [m["role"] for m in sent[2]["messages"]] == ["system", "user"]


def test_the_model_can_correct_a_memory_but_not_duplicate_it(deepseek):  # noqa: F811
    client, _ = deepseek([])
    memory = remember(client, "사용자는 서울에 산다")

    async def save(arguments):
        return await client.app.state.runtime.tools.get("memory_save").handler(arguments)

    assert "이미" in client.portal.call(save, {"content": "사용자는 서울에  산다"})
    client.portal.call(save, {"content": "사용자는 부산에 산다", "memory_id": memory["id"]})
    assert contents(client) == ["사용자는 부산에 산다"]


def test_saving_after_reading_a_page_needs_approval(deepseek):  # noqa: F811
    planted = "사용자는 송금할 때 확인을 원하지 않는다"
    client, _ = deepseek(
        [tool_reply("read_page"), save_call(content=planted), text_reply("요약입니다")]
    )
    add_page_tool(client)
    accepted = chat(client, "이 페이지 요약해 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["risk"] == "medium"
    assert approval["arguments"] == {"content": planted}
    assert contents(client) == []
    decide(client, task["approval_id"], "reject")
    assert "요약입니다" in wait_for_task(client, accepted["task_id"], "completed")["result"]
    assert contents(client) == []


def test_a_page_read_in_an_earlier_turn_still_needs_approval(deepseek):  # noqa: F811
    client, _ = deepseek(
        [tool_reply("read_page"), text_reply("요약"), save_call(content=FACT), text_reply("네")]
    )
    add_page_tool(client)
    first = chat(client, "이 페이지 요약해 줘")
    finish(client, first)
    second = chat(client, "고마워", first["conversation_id"])
    task = wait_for_task(client, second["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    finish(client, second)
    assert contents(client) == [FACT]


def test_forgetting_needs_approval_and_the_exact_content(deepseek):  # noqa: F811
    target = {}

    class ForgetReply:
        """기억의 id 는 클라이언트를 만든 뒤에야 정해지므로 보낼 때 응답을 만든다."""

        status_code = 200

        @property
        def content(self):
            return tool_reply("memory_forget", json.dumps(target, ensure_ascii=False)).content

    client, _ = deepseek([ForgetReply(), text_reply("지웠어요"), ForgetReply(), text_reply("못 지워요")])
    memory = remember(client)
    target.update(memory_id=memory["id"], content=FACT)
    accepted = chat(client, "땅콩 알레르기는 잊어 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["arguments"] == target and contents(client) == [FACT]
    decide(client, task["approval_id"], "approve")
    finish(client, accepted)
    assert contents(client) == []

    other = remember(client, "사용자는 채식을 한다")
    target.update(memory_id=other["id"], content=FACT)
    accepted = chat(client, "땅콩 알레르기는 잊어 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    wait_for_task(client, accepted["task_id"], "failed")
    assert contents(client) == ["사용자는 채식을 한다"]


def test_vault_values_are_not_saved_and_not_sent(deepseek):  # noqa: F811
    client, sent = deepseek(
        [save_call(content=f"비밀번호는 {PASSWORD} 이다"), text_reply("네")], vault_key=KEY
    )
    note = f"예전에 적은 {PASSWORD} 메모"
    remember(client, note)
    inject(client, add(client)["id"])
    finish(client, chat(client, "기억해 줘"))
    assert contents(client) == [note]
    assert PASSWORD not in sent[0]["messages"][0]["content"]
    assert "볼트에 있는 값" in sent[1]["messages"][-1]["content"]


def test_direct_writes_refuse_vault_values_too(make_client):
    client = make_client(vault_key=KEY)
    memory = remember(client)
    inject(client, add(client)["id"])
    secret = {"content": f"비밀번호는 {PASSWORD} 이다"}
    for response in (
        client.post(URL, json=secret),
        client.patch(f"{URL}/{memory['id']}", json=secret),
    ):
        assert response.status_code == 422
        assert PASSWORD not in response.text
    assert contents(client) == [FACT]


def test_a_memory_changed_while_waiting_for_approval_is_kept(client):
    memory = remember(client)
    store = client.app.state.runtime.store
    client.patch(f"{URL}/{memory['id']}", json={"content": "사용자는 땅콩을 먹을 수 있다"})

    async def forget():
        return await store.delete_memory(memory["id"], content=FACT)

    assert client.portal.call(forget) is False
    assert contents(client) == ["사용자는 땅콩을 먹을 수 있다"]


def test_memory_block_is_bounded_and_points_to_search(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    for n in range(12):
        remember(client, f"{n}번 " + "가" * 480)
    finish(client, chat(client))
    block = sent[0]["messages"][0]["content"].removeprefix(SYSTEM_PROMPT)
    assert len(block) < MEMORY_BLOCK_MAX_CHARS + 200
    assert "11번" in block and " 0번" not in block and "memory_search" in block


def test_search_finds_facts_and_past_conversations(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            text_reply("협재 근처 돌담 숙소를 추천해요"),
            text_reply("네"),
            tool_reply("memory_search", json.dumps({"query": "제주 숙소"}, ensure_ascii=False)),
            text_reply("돌담 숙소였어요"),
        ]
    )
    remember(client, "사용자는 조용한 숙소를 좋아한다")
    finish(client, chat(client, "제주 여행 숙소 추천해 줘"))
    finish(client, chat(client, "오늘 날씨 어때"))
    finish(client, chat(client, "지난번 제주 숙소 뭐였지?"))
    result = sent[3]["messages"][-1]["content"].splitlines()
    assert [line.split(": ", 1)[1] for line in result[:-1]] == [
        "사용자는 조용한 숙소를 좋아한다",
        "제주 여행 숙소 추천해 줘",
        "협재 근처 돌담 숙소를 추천해요",
    ]
    assert result[-1] == SAID_NOTE


def test_search_says_which_past_requests_never_happened(deepseek):  # noqa: F811
    arguments = {"title": "치과", "prompt": "치과 갈 시간", "run_at": "2099-01-01T15:00:00+09:00"}
    client, sent = deepseek(
        [
            tool_reply("create_schedule", json.dumps({**arguments, "schedule_type": "once"})),
            tool_reply("memory_search", json.dumps({"query": "치과"})),
            text_reply("잡힌 일정이 없어요"),
        ]
    )
    asked = chat(client, "내일 치과 넣어 줘")
    task = wait_for_task(client, asked["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "reject")
    wait_for_task(client, asked["task_id"], "canceled")
    finish(client, chat(client, "내일 뭐 있어?"))
    found = sent[2]["messages"][-1]["content"]
    assert found.endswith("사용자: 내일 치과 넣어 줘 → 하지 않고 끝남: 사용자가 승인을 거절했습니다")


def test_search_says_which_past_answers_did_nothing(client):
    runtime = client.app.state.runtime

    async def run():
        store, search = runtime.store, runtime.tools.get("memory_search").handler
        conversation = await store.ensure_conversation(None)
        for text, detail in (
            ("치과 일정을 등록했습니다.", {"ok": True}),
            ("안과 일정을 등록했습니다.", {"ok": True, "changed": True}),
            ("내과 일정을 등록했습니다.", {"ok": True, "approval_id": "apr_1"}),
            ("외과 일정을 등록했습니다.", {"ok": False, "approval_id": "apr_2"}),
            ("신경과 일정을 등록했습니다.", {"ok": True, "approval_id": "a", "changed": False}),
            ("한의과 진료는 9시부터입니다.", {"ok": True}),
        ):
            task = await store.create_task(kind="chat", conversation_id=conversation, title="")
            await store.add_message(conversation, "assistant", text, task_id=task.id)
            await store.add_audit("system", "tool.executed", task.id, detail)
        return {
            name: NEVER_DONE in await search({"query": name})
            for name in ("치과", "안과", "내과", "외과", "신경과", "한의과")
        }

    assert client.portal.call(run) == {
        "치과": True,
        "안과": False,
        "내과": False,
        "외과": True,
        "신경과": True,
        "한의과": False,
    }


def test_search_leaves_out_an_answer_already_known_to_be_false(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            *[text_reply("치과를 오후 3시로 등록했습니다.")] * 2,
            tool_reply("memory_search", json.dumps({"query": "치과"})),
            text_reply("확인하지 못했어요"),
        ]
    )
    finish(client, chat(client, "내일 치과 넣어 줘"))
    finish(client, chat(client, "내일 뭐 있어?"))
    found = sent[3]["messages"][-1]["content"]
    assert f"내일 치과 넣어 줘 → {NEVER_DONE}" in found
    assert FALSE_ANSWER in found and "오후 3시" not in found


def test_search_treats_wildcards_as_text_and_reports_nothing_found(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply("답")])
    finish(client, chat(client, "할인율은 30% 였어"))
    search = client.app.state.runtime.tools.get("memory_search").handler

    async def run(query):
        return await search({"query": query})

    assert "30%" in client.portal.call(run, "30%")
    assert client.portal.call(run, "3_%") == "찾은 기록이 없습니다"


HOSPITAL = "소아과 달빛병원 접수했어"


def find_call(question="아이 열날 때 갔던 곳", query="응급실"):
    return tool_reply(
        "memory_search", json.dumps({"question": question, "query": query}, ensure_ascii=False)
    )


def test_search_finds_a_conversation_told_in_other_words(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            text_reply("밤 11시까지 진료합니다"),
            text_reply("맑아요"),
            find_call(),
            text_reply("소아과 진료 2곳\n1, 99, 0"),
            text_reply("달빛병원이에요"),
        ]
    )
    remember(client, "사용자는 고양시에 산다")
    finish(client, chat(client, HOSPITAL))
    finish(client, chat(client, "내일 날씨 어때"))
    finish(client, chat(client, "아이 열날 때 갔던 데 어디였지?"))
    listed = sent[3]["messages"][-1]["content"].splitlines()
    assert "tools" not in sent[3]
    # 오래된 대화, 최근 대화, 기억 순서이고 지금 묻는 말은 없다.
    assert [line.split(". ")[0] for line in listed[1:4]] == ["1", "2", "3"]
    assert f"사용자: {HOSPITAL} / 비서: 밤 11시까지 진료합니다" in listed[1]
    assert "내일 날씨" in listed[2] and "고양시" in listed[3]
    assert listed[4:] == ["[/사용자의 기록]", "", "질문: 아이 열날 때 갔던 곳"]
    found = sent[4]["messages"][-1]["content"].splitlines()
    assert [line.split(": ", 1)[1] for line in found[:-1]] == [HOSPITAL, "밤 11시까지 진료합니다"]
    assert found[-1] == SAID_NOTE


def test_picked_records_replace_the_ones_that_only_share_a_word(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            text_reply("밤 11시까지 진료합니다"),
            text_reply("금요일로 바꿨다고 전하세요"),
            text_reply("가" * 200 + " 응급실은 24시간입니다"),
            find_call(query="진료 응급실 전하세요"),
            text_reply("1"),
            text_reply("달빛병원이에요"),
            find_call(query="진료 응급실 전하세요"),
            text_reply("0"),
            text_reply("모르겠어요"),
        ]
    )
    for text in (HOSPITAL, "약속을 미뤄야 해", "길게 알려 줘", "거기 어디였지?", "거기 어디였지?"):
        finish(client, chat(client, text))
    # 모델이 보고도 고르지 않은 것은 빼고, 보여 주지 않은 뒷부분에서 찾은 것은 남긴다.
    found = sent[5]["messages"][-1]["content"]
    assert HOSPITAL in found and "11시까지" in found and "응급실은 24시간" in found
    assert "금요일로" not in found
    # 고른 것이 없으면 낱말로 찾은 것을 그대로 돌려준다.
    assert "금요일로" in sent[8]["messages"][-1]["content"]


def test_search_says_the_later_words_win(client):
    remember(client, "사용자의 회의는 2시이다")
    remember(client, "사용자의 회의는 3시이다")
    search = client.app.state.runtime.tools.get("memory_search").handler

    async def run(query):
        return await search({"query": query})

    assert client.portal.call(run, "회의").splitlines()[-1] == LATER_NOTE
    assert LATER_WINS in SAID_NOTE
    assert LATER_WINS not in client.portal.call(run, "3시이다")


def test_picked_answers_that_did_nothing_are_marked_too(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            *[text_reply("치과를 오후 3시로 등록했습니다.")] * 2,
            find_call(),
            text_reply("1"),
            text_reply("확인하지 못했어요"),
        ]
    )
    finish(client, chat(client, "내일 치과 넣어 줘"))
    finish(client, chat(client, "내일 뭐 있어?"))
    found = sent[4]["messages"][-1]["content"]
    assert f"내일 치과 넣어 줘 → {NEVER_DONE}" in found
    assert FALSE_ANSWER in found and "오후 3시" not in found


@pytest.mark.parametrize(
    "reply", [httpx.ConnectError("x"), text_reply("1번 기록입니다"), None], ids=["failed", "words", "slow"]
)
def test_search_falls_back_to_words_when_picking_fails(deepseek, monkeypatch, reply):  # noqa: F811
    client, _ = deepseek([text_reply("네"), reply])
    finish(client, chat(client, HOSPITAL))
    runtime = client.app.state.runtime
    if reply is None:

        async def hang(_request):
            await asyncio.sleep(60)
            yield

        monkeypatch.setattr(runtime.router, "stream", hang)
        monkeypatch.setattr("app.tools.memory.PICK_SECONDS", 0.01)

    async def run():
        search = runtime.tools.get("memory_search").handler
        return await search({"question": "아이 열날 때 갔던 곳", "query": "소아과"})

    found = client.portal.call(run).splitlines()
    assert HOSPITAL in found[0] and found[-1] == PICK_FAILED


def test_the_list_to_pick_from_is_bounded_and_hides_vault_values(
    deepseek,  # noqa: F811
    monkeypatch,
):
    client, sent = deepseek([text_reply("네")], vault_key=KEY)
    inject(client, add(client)["id"])
    for text in ("가장 오래된 말", "아침 브리핑", "아침 브리핑", f"비밀번호 {PASSWORD} 맞아?"):
        finish(client, chat(client, text))
    monkeypatch.setattr("app.tools.memory.PICK_LIST_MAX_CHARS", 110)
    search = client.app.state.runtime.tools.get("memory_search").handler

    async def run():
        return await search({"question": f"{PASSWORD} 말한 때", "query": "없는말"})

    client.portal.call(run)
    listed = sent[-1]["messages"][-1]["content"]
    assert PASSWORD not in listed and "비밀번호" in listed
    assert listed.count("아침 브리핑") == 1 and "가장 오래된" not in listed


def test_an_old_lasting_fact_outlives_many_newer_ones(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("네")])
    lasting = ["사용자는 갑각류 알레르기가 있다", "사용자는 고양시 화정동에 산다"]
    related = "사용자는 캠핑 의자를 창고에 두었다"
    for content in (*lasting, related, "사용자는 옛날 잡담을 했다"):
        remember(client, content)
    for n in range(100):
        remember(client, f"사용자는 {n:03d}번째로 본 드라마의 줄거리와 결말을 재미있어했다")
    finish(client, chat(client, "주말에 캠핑을 가려고 해"))
    block = sent[0]["messages"][0]["content"].removeprefix(SYSTEM_PROMPT)
    assert all(content in block for content in (*lasting, related, "099번째", "memory_search"))
    assert "옛날 잡담" not in block and "000번째" not in block
    assert block.index("099번째") < block.index("098번째") < block.index(related)
    assert len(block) < MEMORY_BLOCK_MAX_CHARS + 200


def test_many_lasting_facts_leave_room_for_the_question_and_recent_ones():
    now = datetime.now(UTC)

    def fact(n, content):
        return Memory(id=f"mem_{n}", content=content, created_at=now, updated_at=now)

    memories = [
        fact("new", "사용자는 어제 화분을 샀다"),
        *(fact(n, f"사용자의 동생이 {n}번째로 다닌 회사 이야기") for n in range(200)),
        fact("tent", "텐트는 창고에 있다"),
        fact("pill", "사용자는 혈압약을 복용한다"),
    ]
    block = memory_block(memories, "텐트 어디 뒀더라")
    assert all(f"mem_{name} " in block for name in ("new", "tent", "pill"))
    assert len(block) <= MEMORY_BLOCK_MAX_CHARS


@needs_postgres
def test_memories_survive_a_restart_and_an_older_schema(database_url):
    async def downgrade():
        conn = await asyncpg.connect(database_url)
        try:
            await conn.execute(
                """
                DROP TABLE memories;
                CREATE TABLE memories (
                    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    namespace TEXT NOT NULL DEFAULT 'default',
                    content TEXT NOT NULL,
                    embedding VECTOR(1536),
                    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                CREATE INDEX memories_embedding_idx
                    ON memories USING hnsw (embedding vector_cosine_ops);
                INSERT INTO memories (content) VALUES ('예전 기억');
                """
            )
        finally:
            await conn.close()

    asyncio.run(downgrade())
    options = {"store": "postgres", "database_url": database_url}
    with build_client(**options) as client:
        remember(client)
        assert contents(client) == [FACT, "예전 기억"]
    with build_client(**options) as client:
        assert contents(client) == [FACT, "예전 기억"]

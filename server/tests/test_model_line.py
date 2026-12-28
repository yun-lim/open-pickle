"""모델 서버가 한 번에 요청 하나만 받아도 채팅, 예약 실행, 맡긴 일, 기억 정리가 서로 막지 않는다."""
from __future__ import annotations

import asyncio
import functools
import json
import selectors
from contextlib import aclosing

import httpx
import pytest

from app import notes as notes_module
from app.config import Settings
from app.router import (
    Capability,
    ModelRequest,
    ProviderError,
    ToolSpec,
    Work,
    answering,
    build_default_router,
    line,
    working_on,
)
from app.schemas import RiskLevel
from app.store import MAIN_CONVERSATION_ID, InMemoryStore
from app.tools.memory import PICK_FAILED, build_memory_tools
from app.tools.registry import Tool, answer_by

from .test_agent import KEY, chat, text_reply, tool_reply
from .test_runtime import decide, wait_for_task, wait_until_idle


def event(**choice):
    return f"data: {json.dumps({'choices': [choice]})}\n\n".encode()


def text_of(body):
    """마지막 메시지에서 시각과 시스템이 붙인 설명을 뺀 글."""
    content = body["messages"][-1]["content"]
    return content.rpartition("보냄)\n")[2].rpartition("\n\n")[2]


class Reply(httpx.AsyncByteStream):
    def __init__(self, server, asked, parts):
        self.server, self.asked, self.parts, self.closed = server, asked, parts, False

    async def __aiter__(self):
        yield self.parts[0]
        for _ in range(self.server.flows.get(self.asked, 0)):
            await asyncio.sleep(1)
            yield self.server.piece
        await asyncio.sleep(self.server.takes.get(self.asked, 0.001))
        if self.asked in self.server.held:
            await self.server.held[self.asked].wait()
        for part in self.parts[1:]:
            yield part

    async def aclose(self):
        if not self.closed:
            self.closed = True
            self.server.open -= 1


class OneAtATime(httpx.AsyncBaseTransport):
    """앞의 답을 다 보내기 전에 또 물으면 429 를 주는 모델 서버.

    hold 에 넣은 말에는 앞부분만 답하고 let_go 할 때까지 붙잡아 둔다. replies 에 없는 말은 되풀이해 답한다.
    flows 에 넣은 말에는 그 초만큼 1초에 한 조각씩 보내며 답한다.
    """

    piece = event(delta={"content": "…"})

    def __init__(self, limit=1):
        self.limit, self.open, self.refused = limit, 0, 0
        self.asked, self.bodies, self.held, self.replies = [], [], {}, {}
        self.takes, self.flows = {}, {}

    def hold(self, *texts):
        self.held.update({text: asyncio.Event() for text in texts})

    def let_go(self, *texts):
        for text in texts:
            self.held.pop(text).set()

    async def handle_async_request(self, request):
        body = json.loads(await request.aread())
        text = text_of(body)
        if self.open >= self.limit:
            self.refused += 1
            return httpx.Response(429, json={"error": "allows 1 request at a time on this key"})
        self.asked.append(text)
        self.bodies.append(body)
        reply = self.replies.get(text)
        if isinstance(reply, httpx.Response) and reply.status_code != 200:
            return reply
        self.open += 1
        parts = (
            [reply.content]
            if reply is not None
            else [
                event(delta={"content": f"{text}에 "}),
                event(delta={"content": "답함"}, finish_reason="stop") + b"data: [DONE]\n\n",
            ]
        )
        return httpx.Response(200, stream=Reply(self, text, parts))


def model(limit=1, **settings):
    server = OneAtATime(limit)
    options = {"force_stub_models": False, "DEEPSEEK_API_KEY": KEY, **settings}
    return server, build_default_router(Settings(_env_file=None, **options), server)


def request(text, **extra):
    return ModelRequest(
        capability=Capability.REASONING, messages=[{"role": "user", "content": text}], **extra
    )


async def ask(router, text, **extra):
    async with aclosing(router.stream(request(text, **extra))) as chunks:
        return "".join([chunk.text async for chunk in chunks])


async def until(ready):
    async with asyncio.timeout(3):
        while not ready():
            await asyncio.sleep(0.001)


def start(router, text, work=None):
    """work 가 없으면 표시하지 않은 요청이다."""

    async def run():
        if work is not None:
            working_on.set(work)
        return await ask(router, text)

    return asyncio.create_task(run())


class SkipWaiting(selectors.DefaultSelector):
    """기다릴 일만 남으면 기다리지 않고 시계를 그만큼 앞으로 돌린다. 그래서 180초짜리 일도 바로 끝난다."""

    now = 0.0

    def select(self, timeout=None):
        ready = super().select(0)
        if not ready and timeout:
            self.now += timeout
        return ready


def run_fast(scene):
    def make_loop():
        clock = SkipWaiting()
        loop = asyncio.SelectorEventLoop(clock)
        loop.time = lambda: clock.now
        return loop

    async def ends():
        # 끝나지 않는 일은 시계가 앞으로만 돌아 시험이 멈추지 않으므로 한 시간에서 끊는다.
        async with asyncio.timeout(3600):
            return await scene

    with asyncio.Runner(loop_factory=make_loop) as runner:
        return runner.run(ends())


def fast(test):
    """시간을 재는 시험을 앞으로 돌리는 시계로 돌린다. 진짜 시계로 재면 기계가 바쁠 때 어긋난다."""

    @functools.wraps(test)
    def run(*args, **kwargs):
        return run_fast(test(*args, **kwargs))

    return run


async def test_requests_that_overlap_are_sent_one_at_a_time():
    server, router = model()
    texts = ["채팅", "정리", "예약"]
    assert await asyncio.gather(*(ask(router, t) for t in texts)) == [f"{t}에 답함" for t in texts]
    assert server.refused == 0


async def test_what_the_user_waits_for_goes_first():
    server, router = model()
    server.hold("먼저")
    first = start(router, "먼저", Work.SCHEDULE)
    await until(lambda: server.asked)
    works = [("정리", Work.TIDY), ("맡긴 일", Work.JOB), ("예약", Work.SCHEDULE), ("채팅", None)]
    later = [start(router, text, work) for text, work in [*works, ("다음 채팅", Work.CHAT)]]
    await asyncio.sleep(0.02)
    assert server.asked == ["먼저"]
    server.let_go("먼저")
    await asyncio.gather(first, *later)
    assert server.asked == ["먼저", "채팅", "다음 채팅", "예약", "맡긴 일", "정리"]
    assert server.refused == 0


@pytest.mark.parametrize("work", [Work.JOB, Work.TIDY])
async def test_a_chat_cuts_work_behind_it_and_only_that_request_is_sent_again(work):
    server, router = model()
    server.hold("뒤에서 하는 일", "채팅")
    behind = start(router, "뒤에서 하는 일", work)
    await until(lambda: server.asked)
    asking = start(router, "채팅")
    await until(lambda: len(server.asked) == 2)
    assert server.asked[1] == "채팅" and server.open == 1
    server.let_go("뒤에서 하는 일", "채팅")
    # 끊기기 전에 받은 앞부분이 두 번 나오지 않는다.
    assert await asking == "채팅에 답함" and await behind == "뒤에서 하는 일에 답함"
    assert server.asked == ["뒤에서 하는 일", "채팅", "뒤에서 하는 일"]
    assert server.bodies[0] == server.bodies[2] and server.refused == 0


async def test_a_chat_waits_for_a_schedule_to_finish_its_request():
    server, router = model()
    server.hold("예약")
    running = start(router, "예약", Work.SCHEDULE)
    await until(lambda: server.asked)
    asking = start(router, "채팅")
    await asyncio.sleep(0.02)
    assert server.asked == ["예약"]
    server.let_go("예약")
    assert await running == "예약에 답함" and await asking == "채팅에 답함"


async def test_work_that_was_cut_often_is_finished_before_the_next_chat():
    server, router = model()
    server.hold("정리")
    tidying = start(router, "정리", Work.TIDY)
    for number in range(line.MAX_CUTS):
        await until(lambda: server.asked.count("정리") == number + 1)
        assert await ask(router, f"채팅 {number}") == f"채팅 {number}에 답함"
    await until(lambda: server.asked.count("정리") == line.MAX_CUTS + 1)
    last = start(router, "마지막 채팅")
    await asyncio.sleep(0.02)
    assert "마지막 채팅" not in server.asked
    server.let_go("정리")
    assert await tidying == "정리에 답함" and await last == "마지막 채팅에 답함"
    assert server.refused == 0


@pytest.mark.parametrize("work", [Work.SCHEDULE, Work.JOB, Work.TIDY])
async def test_work_waiting_for_a_busy_server_lets_others_go_ahead(work, monkeypatch):
    server, router = model()
    rest = asyncio.Event()

    async def sleep(seconds):
        await rest.wait()

    monkeypatch.setattr("app.router.model_router._sleep", sleep)
    server.replies["뒤에서 하는 일"] = httpx.Response(503)
    behind = start(router, "뒤에서 하는 일", work)
    await until(lambda: server.asked)
    for number in range(line.MAX_CUTS + 1):
        assert await ask(router, f"채팅 {number}") == f"채팅 {number}에 답함"
    assert await start(router, "예약", Work.SCHEDULE) == "예약에 답함"
    # 쉬고 나면 다시 줄을 선다.
    del server.replies["뒤에서 하는 일"]
    server.hold("다른 채팅")
    asking = start(router, "다른 채팅")
    await until(lambda: "다른 채팅" in server.asked)
    rest.set()
    await asyncio.sleep(0.02)
    assert server.asked.count("뒤에서 하는 일") == 1
    server.let_go("다른 채팅")
    assert await asking == "다른 채팅에 답함" and await behind == "뒤에서 하는 일에 답함"
    assert server.refused == 0


async def test_work_behind_a_chat_waits_for_the_next_step_of_the_answer():
    server, router = model()
    async with answering():
        await ask(router, "첫 단계")
        tidying = start(router, "정리", Work.TIDY)
        await asyncio.sleep(0.02)
        await ask(router, "다음 단계")
    assert await tidying == "정리에 답함"
    assert server.asked == ["첫 단계", "다음 단계", "정리"]


async def test_an_answer_keeps_only_one_place_for_its_next_step():
    server, router = model(limit=2, model_max_concurrent=2)
    async with answering():
        await ask(router, "첫 단계")
        server.hold("맡긴 일")
        jobs = [start(router, "맡긴 일", Work.JOB) for _ in range(2)]
        await asyncio.sleep(0.02)
        assert server.asked == ["첫 단계", "맡긴 일"]
        await ask(router, "다음 단계")
    # 답이 끝나면 남겨 둔 자리도 쓴다.
    await until(lambda: server.asked.count("맡긴 일") == 2)
    server.let_go("맡긴 일")
    assert await asyncio.gather(*jobs) == ["맡긴 일에 답함"] * 2
    assert server.refused == 0


@pytest.mark.parametrize("work", [Work.SCHEDULE, Work.JOB, Work.TIDY])
@fast
async def test_a_chat_that_waited_long_cuts_anything_but_a_chat(work, monkeypatch):
    monkeypatch.setattr(line, "MAX_CUTS", 0)
    monkeypatch.setattr(line, "SILENT_SECONDS", 0.1)
    server, router = model()
    loop = asyncio.get_running_loop()
    server.hold("멈춘 일")
    began = loop.time()
    stuck = start(router, "멈춘 일", work)
    await until(lambda: server.asked)
    assert await ask(router, "채팅") == "채팅에 답함"
    assert 0.1 <= loop.time() - began < 0.5
    server.let_go("멈춘 일")
    assert await stuck == "멈춘 일에 답함"
    assert server.asked == ["멈춘 일", "채팅", "멈춘 일"] and server.refused == 0


async def keep_chatting(router, work):
    """work 가 끝날 때까지 채팅이 쉬지 않고 이어진다. 가장 오래 기다린 채팅의 시간을 돌려준다."""
    loop = asyncio.get_running_loop()
    longest = 0.0
    async with asyncio.timeout(5):
        while not work.done():
            began = loop.time()
            async with answering():
                assert await ask(router, "채팅") == "채팅에 답함"
            longest = max(longest, loop.time() - began)
    return longest


@pytest.mark.parametrize("work", [Work.SCHEDULE, Work.JOB, Work.TIDY])
@fast
async def test_work_is_finished_even_if_chats_never_stop(work, monkeypatch):
    monkeypatch.setattr(line, "SILENT_SECONDS", 0.5)
    server, router = model()
    server.takes["뒤에서 하는 일"] = 0.1
    behind = start(router, "뒤에서 하는 일", work)
    await until(lambda: server.asked)
    longest = await keep_chatting(router, behind)
    assert await behind == "뒤에서 하는 일에 답함"
    assert server.asked.count("뒤에서 하는 일") <= line.MAX_CUTS + 1
    assert longest < 0.4 and server.refused == 0


@pytest.mark.parametrize("work", [Work.SCHEDULE, Work.JOB, Work.TIDY])
@fast
async def test_work_that_hangs_ends_at_its_own_limit_even_if_chats_keep_cutting_it(
    work, monkeypatch
):
    monkeypatch.setattr(line, "SILENT_SECONDS", 0.1)
    server, router = model()
    server.hold("멈춘 일")

    async def run():
        working_on.set(work)
        async with asyncio.timeout(0.35) as clock:
            await ask(router, "멈춘 일", clock=clock)

    stuck = asyncio.create_task(run())
    await until(lambda: server.asked)
    longest = await keep_chatting(router, stuck)
    with pytest.raises(TimeoutError):
        await stuck
    assert server.asked.count("멈춘 일") <= line.MAX_CUTS + 4
    assert longest < 0.3 and server.refused == 0
    assert await ask(router, "다음") == "다음에 답함"


async def overlap(work, looks, answer, limit, chat_steps, gap, piece=OneAtATime.piece):
    """뒤에서 하는 일(6초짜리 요청 looks 번 뒤에 answer 초짜리 답)과 이어지는 채팅(3초짜리 요청 chat_steps 번)을 겹친다.

    툴은 2초 걸리고 채팅은 gap 초 쉬고 이어진다. 일이 끝난 시각, 답을 보낸 횟수, 가장 오래 걸린 채팅을 돌려준다.
    """
    server, router = model()
    server.piece = piece
    server.flows = {"찾기": 6, "긴 답": answer, "채팅": 3}
    loop = asyncio.get_running_loop()

    async def run():
        working_on.set(work)
        async with asyncio.timeout(limit) as clock:
            for _ in range(looks):
                await ask(router, "찾기", clock=clock)
                await asyncio.sleep(2)
            await ask(router, "긴 답", clock=clock)
        return loop.time()

    behind = asyncio.create_task(run())
    await asyncio.sleep(1)
    longest = 0.0
    while not behind.done():
        began = loop.time()
        async with answering():
            for step in range(chat_steps):
                await asyncio.sleep(2 if step else 0)
                await ask(router, "채팅")
        longest = max(longest, loop.time() - began)
        await asyncio.wait({behind}, timeout=gap)
    assert server.refused == 0
    return await behind, server.asked.count("긴 답"), longest


# ended_before, chat_before 는 15초 규칙이 없던 #123 의 줄에서 같은 겹침을 돌린 값(초)이다.
@pytest.mark.parametrize(
    ("answer", "chat_steps", "gap", "ended_before", "chat_before"),
    [(20, 5, 10, 38, 50), (25, 6, 5, 43, 60), (30, 4, 10, 48, 55), (30, 2, 5, 48, 33), (40, 3, 20, 58, 60)],
)
def test_a_long_answer_that_keeps_coming_is_not_cut(
    answer, chat_steps, gap, ended_before, chat_before
):
    ended, sent, longest = run_fast(overlap(Work.SCHEDULE, 2, answer, 180, chat_steps, gap))
    assert sent == 1
    assert ended <= ended_before + 0.1 and longest <= chat_before + 0.1


@pytest.mark.parametrize(("work", "limit"), [(Work.JOB, 900), (Work.TIDY, 60)])
def test_a_long_request_behind_chats_is_finished_within_its_limit(work, limit):
    ended, sent, longest = run_fast(overlap(work, 0, 30, limit, 3, 10))
    assert sent <= line.MAX_CUTS + 1
    # #123 의 줄에서는 93초에 끝났고 가장 오래 걸린 채팅은 36초였다.
    assert ended <= 93.1 and longest <= 36.1


def test_pieces_that_are_not_shown_count_too():
    """툴 인자는 다 모은 뒤에 넘기므로 받는 쪽에는 오래 아무것도 오지 않는다."""
    piece = event(delta={"tool_calls": [{"index": 0, "function": {"arguments": " "}}]})
    _, sent, _ = run_fast(overlap(Work.SCHEDULE, 0, 40, 180, 3, 10, piece))
    assert sent == 1


@pytest.mark.parametrize("work", list(Work))
@pytest.mark.parametrize("ending", ["closed", "canceled", "canceled-in-line", "failed", "left-open"])
async def test_the_place_is_always_given_back(ending, work):
    server, router = model()
    working_on.set(work)
    server.hold("그만둘 일")
    if ending == "failed":
        server.replies["그만둘 일"] = httpx.Response(401)
        with pytest.raises(ProviderError):
            await ask(router, "그만둘 일")
    elif ending in ("closed", "left-open"):
        server.let_go("그만둘 일")
        chunks = router.stream(request("그만둘 일"))
        assert (await anext(chunks)).text == "그만둘 일에 "
        if ending == "closed":
            await chunks.aclose()
            assert server.open == 0
    else:
        running = start(router, "그만둘 일", Work.SCHEDULE)
        await until(lambda: server.asked)
        stopped = running
        if ending == "canceled-in-line":
            stopped = start(router, "기다리는 일", work)
            await asyncio.sleep(0.01)
        stopped.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stopped
        if ending == "canceled-in-line":
            server.let_go("그만둘 일")
            await running
    async with asyncio.timeout(1):
        assert await ask(router, "다음") == "다음에 답함"
    assert "기다리는 일" not in server.asked and server.refused == 0


async def test_asking_again_while_reading_an_answer_does_not_hang():
    server, router = model()
    async with asyncio.timeout(1), aclosing(router.stream(request("바깥"))) as chunks:
        heard = [(chunk.text, await ask(router, "안쪽")) async for chunk in chunks if chunk.text]
    assert heard == [("바깥에 ", "안쪽에 답함"), ("답함", "안쪽에 답함")]
    assert server.refused == 0


@pytest.mark.parametrize("work", [Work.CHAT, Work.TIDY])
async def test_waiting_in_line_does_not_use_up_the_time_limit(work):
    server, router = model()
    server.hold("먼저")
    first = start(router, "먼저", Work.SCHEDULE)
    await until(lambda: server.asked)
    asyncio.get_running_loop().call_later(0.3, server.let_go, "먼저")
    working_on.set(work)
    async with asyncio.timeout(0.15) as clock:
        assert await ask(router, "나중", clock=clock) == "나중에 답함"
        assert clock.when() - asyncio.get_running_loop().time() < 0.15
    await first
    # 보낸 뒤부터는 다시 잰다.
    server.hold("늦은 답")
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05) as clock:
            await ask(router, "늦은 답", clock=clock)


async def search_behind_a_schedule(seconds):
    """예약 실행이 자리를 seconds 초 쓰는 동안 뜻으로 찾는다."""
    server, router = model()
    store = InMemoryStore()
    await store.add_memory("아이는 행복소아과에 다닌다", actor="user")
    (search,) = [
        tool
        for tool in build_memory_tools(store, str, router.stream)
        if tool.spec.name == "memory_search"
    ]
    server.replies["질문: 병원 이름"] = text_reply("1")
    server.hold("예약")
    schedule = start(router, "예약", Work.SCHEDULE)
    await until(lambda: server.asked)
    loop = asyncio.get_running_loop()
    loop.call_later(seconds, server.let_go, "예약")
    began = loop.time()
    found = await search.handler({"query": "어디", "question": "병원 이름"})
    took = loop.time() - began
    await schedule
    assert await ask(router, "다음") == "다음에 답함"
    return found, took, server


async def test_waiting_in_line_does_not_use_up_the_time_to_pick(monkeypatch):
    monkeypatch.setattr("app.tools.memory.PICK_SECONDS", 0.2)
    found, took, _ = await search_behind_a_schedule(0.5)
    assert "행복소아과" in found and PICK_FAILED not in found
    assert took >= 0.5


async def test_picking_stops_waiting_in_line_while_there_is_time_to_answer(monkeypatch):
    monkeypatch.setattr("app.tools.memory.ANSWER_SECONDS", 0.5)
    answer_by.set(asyncio.get_running_loop().time() + 0.7)
    found, took, server = await search_behind_a_schedule(1)
    assert found.endswith(PICK_FAILED)
    assert took < 0.4
    assert server.asked == ["예약", "다음"]


@pytest.mark.parametrize(("setting", "together"), [(0, 3), (2, 2)])
async def test_the_number_sent_at_once_is_a_setting(setting, together):
    server, router = model(limit=3, model_max_concurrent=setting)
    texts = ["하나", "둘", "셋"]
    server.hold(*texts)
    asking = [start(router, text) for text in texts]
    await until(lambda: len(server.asked) == together)
    await asyncio.sleep(0.02)
    assert server.open == together
    server.let_go(*texts)
    await asyncio.gather(*asking)


# --- 앱에서 ---


@pytest.fixture
def one_at_a_time(make_client):
    def start_app(**overrides):
        client = make_client(force_stub_models=False, DEEPSEEK_API_KEY=KEY, **overrides)
        runtime = client.app.state.runtime
        server = OneAtATime()
        runtime.router = build_default_router(runtime.settings, server)
        return client, server

    return start_app


def test_a_question_with_many_slow_steps_cuts_a_job_once(one_at_a_time):
    client, server = one_at_a_time()
    looked = []

    async def handler(arguments):
        looked.append(arguments)
        await asyncio.sleep(0.05)
        return f"결과 {len(looked)}"

    client.app.state.runtime.tools.register(
        Tool(ToolSpec("look", "보기"), RiskLevel.LOW, handler, title="보기")
    )
    for asked in ["다섯 곳 봐 줘", "결과 1", "결과 2", "결과 3", "결과 4"]:
        server.replies[asked] = tool_reply("look")

    async def job():
        server.hold("맡긴 일")
        running = start(client.app.state.runtime.router, "맡긴 일", Work.JOB)
        await until(lambda: server.asked)
        return running

    async def finish(running):
        await until(lambda: server.asked[-1] == "맡긴 일")
        server.let_go("맡긴 일")
        return await running

    running = client.portal.call(job)
    wait_for_task(client, chat(client, "다섯 곳 봐 줘")["task_id"], "completed")
    assert client.portal.call(finish, running) == "맡긴 일에 답함"
    steps = ["다섯 곳 봐 줘", *(f"결과 {number}" for number in range(1, 6))]
    assert server.asked == ["맡긴 일", *steps, "맡긴 일"]
    assert server.refused == 0


def test_a_job_does_not_start_while_a_false_answer_is_checked_and_done_again(one_at_a_time):
    client, server = one_at_a_time()
    runtime = client.app.state.runtime

    async def add(arguments):
        await asyncio.sleep(0.05)
        return "추가함"

    runtime.tools.register(
        Tool(ToolSpec("add_event", "일정 추가"), RiskLevel.LOW, add, title="일정 추가", changes=True)
    )
    said = text_reply("일정을 등록했습니다.")
    chat_replies = iter([said, said, tool_reply("add_event"), said])

    class Replies(dict):
        def get(self, asked):
            return None if asked == "맡긴 일" else next(chat_replies)

    server.replies = Replies()

    async def job():
        server.hold("맡긴 일")
        running = start(runtime.router, "맡긴 일", Work.JOB)
        await until(lambda: server.asked)
        return running

    async def finish(running):
        await until(lambda: len(server.asked) > 1 and server.asked[-1] == "맡긴 일")
        server.let_go("맡긴 일")
        return await running

    running = client.portal.call(job)
    done = wait_for_task(client, chat(client, "치과 넣어 줘")["task_id"], "completed")
    assert done["result"] == "일정을 등록했습니다."
    assert client.portal.call(finish, running) == "맡긴 일에 답함"
    assert [asked == "맡긴 일" for asked in server.asked] == [True, *[False] * 4, True]
    forced = [body.get("tool_choice") for body in server.bodies]
    assert forced == [None, None, None, "required", None, None]
    assert server.refused == 0


@pytest.mark.parametrize("waiting", ["approval", "handover"])
def test_a_chat_that_waits_for_the_user_does_not_hold_up_a_job(one_at_a_time, waiting):
    client, server = one_at_a_time()
    runtime = client.app.state.runtime
    done = asyncio.Event()

    async def handler(arguments):
        if waiting == "handover":
            await done.wait()
        return "사용자가 마침"

    risk = RiskLevel.HIGH if waiting == "approval" else RiskLevel.LOW
    runtime.tools.register(
        Tool(ToolSpec("ask", "묻기"), risk, handler, title="묻기", waits_for_user=risk != "high")
    )
    server.replies["물어봐 줘"] = tool_reply("ask")

    async def job():
        return await start(runtime.router, "맡긴 일", Work.JOB)

    async def finish():
        done.set()

    accepted = chat(client, "물어봐 줘")
    if waiting == "approval":
        wait_for_task(client, accepted["task_id"], "waiting_approval")
    else:
        client.portal.call(until, lambda: "물어봐 줘" in server.asked)
    assert client.portal.call(job) == "맡긴 일에 답함"
    assert server.asked == ["물어봐 줘", "맡긴 일"]
    if waiting == "approval":
        (approval,) = client.get("/api/v1/approvals?status=pending").json()["items"]
        decide(client, approval["id"], "approve")
    client.portal.call(finish)
    wait_for_task(client, accepted["task_id"], "completed")
    assert server.asked[2:] == ["사용자가 마침"] and server.refused == 0


def test_tools_see_the_deadline_moved_by_waiting_in_line(one_at_a_time):
    client, server = one_at_a_time(agent_max_seconds=1)
    router = client.app.state.runtime.router
    left = []

    async def handler(arguments):
        left.append(answer_by.get() - asyncio.get_running_loop().time())
        return "툴 결과"

    client.app.state.runtime.tools.register(
        Tool(ToolSpec("look", "보기"), RiskLevel.LOW, handler, title="보기")
    )
    server.replies["찾아 줘"] = tool_reply("look")

    async def schedule():
        server.hold("예약")
        running = start(router, "예약", Work.SCHEDULE)
        await until(lambda: server.asked)
        return running

    async def finish(running):
        await asyncio.sleep(0.7)
        server.let_go("예약")
        await running

    running = client.portal.call(schedule)
    accepted = chat(client, "찾아 줘")
    client.portal.call(finish, running)
    wait_for_task(client, accepted["task_id"], "completed")
    assert 0.6 < left[0] <= 1


def test_a_job_cut_by_a_chat_does_not_run_its_tools_again(one_at_a_time):
    client, server = one_at_a_time()
    ran = []

    async def handler(arguments):
        ran.append(arguments)
        return "툴 결과"

    client.app.state.runtime.tools.register(
        Tool(ToolSpec("look", "보기"), RiskLevel.LOW, handler, title="보기")
    )
    order = {"title": "비교", "instructions": "세 곳을 비교해"}
    server.replies["비교해 줘"] = tool_reply("start_background_job", json.dumps(order))
    server.replies["세 곳을 비교해"] = tool_reply("look")

    async def on_the_server(act, *texts):
        act(*texts)

    client.portal.call(on_the_server, server.hold, "툴 결과")
    wait_for_task(client, chat(client, "비교해 줘")["task_id"], "completed")
    client.portal.call(until, lambda: "툴 결과" in server.asked)
    answer = wait_for_task(client, chat(client, "지금 몇 시야?")["task_id"], "completed")
    assert answer["result"] == "지금 몇 시야?에 답함"
    client.portal.call(on_the_server, server.let_go, "툴 결과")
    wait_until_idle(client)
    (job,) = [
        t for t in client.get("/api/v1/tasks").json()["items"] if t["kind"] == "background"
    ]
    assert job["status"] == "completed" and "툴 결과에 답함" in job["result"]
    assert len(ran) == 1 and server.refused == 0
    first = server.asked.index("툴 결과")
    assert server.asked[first:] == ["툴 결과", "지금 몇 시야?", "툴 결과"]


def test_schedules_jobs_and_tidying_say_what_they_are(one_at_a_time, monkeypatch):
    client, server = one_at_a_time()
    runtime = client.app.state.runtime
    works = []
    stream = runtime.router.stream

    def watch(request):
        works.append(working_on.get())
        return stream(request)

    monkeypatch.setattr(runtime.router, "stream", watch)
    monkeypatch.setattr(notes_module, "SUMMARIZE_AT_CHARS", 0)
    monkeypatch.setattr(notes_module, "KEEP_MESSAGES", 1)
    for text in ("첫 말", "다음 말"):
        wait_for_task(client, chat(client, text)["task_id"], "completed")
    assert works == [Work.CHAT, Work.CHAT]
    client.portal.call(runtime.notes.tidy, MAIN_CONVERSATION_ID)
    assert set(works[2:]) == {Work.TIDY}
    works.clear()
    schedule = client.post(
        "/api/v1/schedules",
        json={
            "title": "날씨",
            "prompt": "날씨 알려 줘",
            "schedule_type": "interval",
            "interval_seconds": 3600,
        },
    ).json()
    assert client.post(f"/api/v1/schedules/{schedule['id']}/run").is_success
    wait_until_idle(client)
    assert set(works) == {Work.SCHEDULE}
    works.clear()
    order = {"title": "비교", "instructions": "세 곳을 비교해"}
    server.replies["비교해 줘"] = tool_reply("start_background_job", json.dumps(order))
    wait_for_task(client, chat(client, "비교해 줘")["task_id"], "completed")
    wait_until_idle(client)
    assert sorted(works) == [Work.CHAT, Work.CHAT, Work.JOB]
    # 표시는 그 일에만 남는다.
    wait_for_task(client, chat(client, "마지막 말")["task_id"], "completed")
    assert works[-1] is Work.CHAT

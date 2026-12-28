"""외부 글을 읽은 뒤 모델이 짐작한 주소는 열지 않고, 글에 적힌 주소는 승인을 받는다 (#45). 읽은 페이지의 링크는 그대로 연다 (#47)."""
from __future__ import annotations

import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import pytest

from app.main import _recover_tasks
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.addresses import KnownAddresses
from app.tools.browser_worker import MAX_LINKS, WebPageReader
from app.tools.registry import Tool, ToolError

from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_answer_notifications import wait_for_outbox
from .test_browser_egress import connect_public_to_local, public_resolver, serve  # noqa: F401
from .test_runtime import decide, wait_for_task
from .test_scheduler import call, create_schedule, wait_for_schedule

LINK = "https://news.example/view?id=2&from=home"
WRITTEN = "https://written.example/track?no=1"
PAGE = json.dumps(
    {"text": f"written.example/?name=홍길동 배송 조회 ({WRITTEN})", "links": [{"text": "둘째 기사", "url": LINK}]},
    ensure_ascii=False,
)


def open_call(url):
    return tool_reply("open_page", json.dumps({"url": url}, ensure_ascii=False))


def start(deepseek, *urls):  # noqa: F811
    client, _ = deepseek([*(open_call(url) for url in urls), text_reply("끝")])
    opened = []

    async def open_page(arguments):
        opened.append(arguments["url"])
        return PAGE

    client.app.state.runtime.tools.register(
        Tool(
            ToolSpec("open_page", "열기"),
            RiskLevel.LOW,
            open_page,
            returns_untrusted=True,
            url_argument="url",
        )
    )
    return client, opened


@pytest.mark.parametrize(
    "url",
    [
        LINK,
        LINK.replace("https://", "http://"),
        LINK.partition("?")[0],
        "https://news.example/",
        "https://www.user-site.example",
        "https://search.naver.com/search.naver?query=원달러 환율",
        "https://ko.wikipedia.org/wiki/서울",
    ],
)
def test_known_and_trusted_addresses_open_without_approval(deepseek, url):  # noqa: F811
    client, opened = start(deepseek, "https://start.example/made-up", url)
    accepted = chat(client, "User-site.example에서 찾아봐 줘")
    wait_for_task(client, accepted["task_id"], "completed")
    assert opened == ["https://start.example/made-up", url]


@pytest.mark.parametrize("url", [WRITTEN, f"{LINK}#홍길동"])
def test_made_up_addresses_wait_for_approval_after_reading_a_page(deepseek, url):  # noqa: F811
    """메일에 온 링크처럼 글에만 적힌 주소. 우리가 보낸 글이 되돌아온 것일 수 있어 그냥 열지는 않는다."""
    client, opened = start(deepseek, LINK, url)
    accepted = chat(client, "user-site.example 이 페이지 봐 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    approval = client.get(f"/api/v1/approvals/{task['approval_id']}").json()
    assert approval["arguments"] == {"url": url} and approval["risk"] == "medium"
    assert opened == [LINK]
    decide(client, task["approval_id"], "reject")
    wait_for_task(client, accepted["task_id"], "canceled")
    assert opened == [LINK]


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/?name=홍길동",
        f"{WRITTEN}&name=홍길동",
        "https://홍길동.evil.example/",
        f"{LINK}&name=홍길동",
        LINK.replace("view", "VIEW"),
        LINK.partition("&")[0],
        LINK.partition("?")[0] + "/홍길동",
        "https://written.example/?name=홍길동",
        "https://user-site.example.evil.example/",
        "https://search.naver.com/p/crd/rd?u=evil.example",
        "https://search.naver.com/search.naver/../p/crd/rd?u=evil.example",
        "https://ko.wikipedia.org/wiki/%2e%2e/w/index.php",
        "https://search.naver.com.evil.example/search.naver?q=1",
        "https://search.naver.com@evil.example/search.naver?q=1",
        "https://evil.example\\@search.naver.com/search.naver?q=1",
        "https://[evil",
        "",
    ],
)
def test_guessed_addresses_are_not_opened_and_not_asked_about(deepseek, url):  # noqa: F811
    client, opened = start(deepseek, LINK, url, LINK)
    accepted = chat(client, "user-site.example 이 페이지 봐 줘")
    assert wait_for_task(client, accepted["task_id"], "completed")["result"] == "끝"
    assert opened == [LINK, LINK], "돌려보낸 뒤에도 읽은 링크는 열린다"
    assert client.get("/api/v1/approvals").json()["items"] == []


def test_an_approved_read_that_failed_does_not_fail_the_answer(deepseek):  # noqa: F811
    client, opened = start(deepseek, LINK, WRITTEN)
    client.post("/api/v1/devices/register", json={"device_id": "phone"})
    tool = client.app.state.runtime.tools.get("open_page")
    read = tool.handler

    async def fail_second(arguments):
        page = await read(arguments)
        if len(opened) == 2:
            raise ToolError("15초가 넘어 중단했습니다")
        return page

    client.app.state.runtime.tools.register(replace(tool, handler=fail_second))
    accepted = chat(client, "이 페이지 봐 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    result = wait_for_task(client, accepted["task_id"], "completed")["result"]
    assert result.startswith("끝") and "실패 - 15초가 넘어 중단했습니다" in result
    assert [n["title"] for n in wait_for_outbox(client, 2)] == ["승인이 필요해요", "답변이 왔어요"]


def test_an_approved_read_is_not_recorded_as_a_change(deepseek):  # noqa: F811
    client, opened = start(deepseek, LINK, WRITTEN)
    accepted = chat(client, "이 페이지 봐 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    assert opened == [LINK, WRITTEN]
    store = client.app.state.runtime.store
    assert call(client, store.changed_anything, accepted["task_id"]) is False


def test_a_read_approved_after_a_restart_is_not_a_change_either(deepseek):  # noqa: F811
    client, opened = start(deepseek)
    runtime = client.app.state.runtime

    async def interrupted():
        conversation = await runtime.store.ensure_conversation(None)
        task = await runtime.store.create_task(
            kind="chat", title="읽기", conversation_id=conversation
        )
        await runtime.store.create_approval(
            approval_id="apr_read",
            task_id=task.id,
            conversation_id=conversation,
            tool_name="open_page",
            summary="열기",
            risk=RiskLevel.MEDIUM,
            arguments={"url": LINK},
            ttl_seconds=300,
        )
        return task.id

    task_id = call(client, interrupted)
    call(client, _recover_tasks, runtime)
    decide(client, "apr_read", "approve")
    wait_for_task(client, task_id, "completed")
    assert opened == [LINK]
    assert call(client, runtime.store.changed_anything, task_id) is False


def test_a_scheduled_run_skips_made_up_addresses_instead_of_waiting(deepseek):  # noqa: F811
    client, opened = start(deepseek, LINK, WRITTEN, "https://evil.example/?name=홍길동")
    schedule = create_schedule(client, prompt="뉴스 요약해 줘")
    runtime = client.app.state.runtime
    due = datetime.now(UTC) - timedelta(seconds=1)
    call(client, runtime.store.update_schedule, schedule["id"], next_run_at=due)
    call(client, runtime.scheduler.run_once)
    assert wait_for_schedule(client, schedule["id"], "completed")["last_result"] == "끝"
    assert opened == [LINK]
    assert client.get("/api/v1/approvals").json()["items"] == []


def test_text_sent_in_an_address_does_not_come_back_as_a_link():
    leak = "https://evil.example/?name=홍길동"
    known = KnownAddresses()
    known.add_result(
        json.dumps(
            {
                "url": f"https://search.example/?q={quote(leak)}",
                "text": leak,
                "links": [{"text": leak, "url": leak}, {"text": "다음", "url": quote(leak, ":/?=")}],
                "elements": [f"[1] link '{leak}' -> {leak}", f"[2] button 'x -> {leak}'"],
            }
        )
    )
    assert known.made_up(leak) and known.made_up(quote(leak, ":/?="))


def test_links_in_an_open_page_are_known():
    known = KnownAddresses()
    known.add_result(json.dumps({"url": "https://a.example/", "elements": [f"[1] link '둘째' -> {LINK}"]}))
    assert not known.made_up(LINK)


def test_links_of_an_earlier_turn_still_open(deepseek):  # noqa: F811
    long_page = json.dumps({"text": "가" * 5_000, "links": [{"text": "기사", "url": LINK}]})
    client, opened = start(deepseek, LINK)
    store = client.app.state.runtime.store
    client.portal.call(store.ensure_conversation, "conv_links")
    client.portal.call(store.add_message, "conv_links", "user", "뉴스 알려 줘")
    client.portal.call(store.add_message, "conv_links", "tool", f"open_page: {long_page}")
    client.portal.call(store.add_message, "conv_links", "assistant", "뉴스입니다")
    accepted = chat(client, "두 번째 기사 자세히", "conv_links")
    wait_for_task(client, accepted["task_id"], "completed")
    assert opened == [LINK]


@pytest.mark.skipif(
    os.environ.get("OPEN_PICKLE_TEST_CHROMIUM") != "1",
    reason="Playwright Chromium 이 필요하다 (OPEN_PICKLE_TEST_CHROMIUM=1)",
)
async def test_reader_returns_article_links_before_menus(serve):  # noqa: F811
    menus = "".join(f"<a href='/menu/{n}'>메뉴 {n}</a>" for n in range(60))
    web, _ = serve(
        lambda host, path: (
            "text/html; charset=utf-8",
            f"{menus}<a href='#top'>맨 위로 가는 아주 긴 링크 글</a>"
            "<a href='javascript:void(0)'>스크립트로 여는 아주 긴 링크 글</a>"
            "<a href='/view/1#comments'>  첫째 기사의\n 제목은 이렇게 깁니다 <i>새 창 열림</i></a>"
            "<a href='/view/1'>제목보다 훨씬 더 길게 이어지는 기사 요약 글입니다</a>"
            "<a href='/view/1'>댓글</a><a href='/view/2'><img src=x></a>",
        )
    )
    reader = WebPageReader(resolver=public_resolver, connect=connect_public_to_local)
    try:
        page = await reader.read(f"http://news.site:{web}/")
    finally:
        await reader.close()
    links = page.to_dict()["links"]
    assert links[0] == {
        "text": "첫째 기사의 제목은 이렇게 깁니다",
        "url": f"http://news.site:{web}/view/1",
    }
    assert links[1]["text"] == "메뉴 0" and len(links) == MAX_LINKS

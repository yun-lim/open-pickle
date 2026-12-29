"""구글 계정을 연결하면 부탁하지 않아도 아침 브리핑이 켜진다."""
from __future__ import annotations

from hashlib import sha256

import pytest

from app.briefing import (
    ASK,
    BRIEFING,
    CONNECT_HINT,
    OLD_PROMPTS,
    WITHOUT_GOOGLE,
    offer_briefing_once,
    renew_briefing,
)
from app.timed import asks_to_set

from .conftest import build_client
from .test_agent import chat, deepseek, text_reply  # noqa: F401
from .test_conditional_schedules import run_due
from .test_google_calendar import (  # noqa: F401
    ACCOUNT,
    SETTINGS,
    attach,
    client,
    google,
    open_link,
)
from .test_runtime import wait_for_task
from .test_turns import messages


def schedules(client):  # noqa: F811
    return client.get("/api/v1/schedules").json()["items"]


def test_connecting_google_turns_the_briefing_on_once(client, google):  # noqa: F811
    assert schedules(client) == []
    page = open_link(client, google)[1]
    [briefing] = schedules(client)
    assert (briefing["title"], briefing["daily_time"]) == (BRIEFING.title, "07:00")
    assert briefing["timezone"] == "Asia/Seoul" and briefing["enabled"] is True
    assert "매일 아침 07:00" in page.text and ACCOUNT in page.text

    page = open_link(client, google)[1]
    assert len(schedules(client)) == 1 and "매일 아침" not in page.text


def test_a_deleted_briefing_stays_deleted(client, google):  # noqa: F811
    open_link(client, google)
    [briefing] = schedules(client)
    assert client.delete(f"/api/v1/schedules/{briefing['id']}").status_code < 300
    open_link(client, google)
    assert schedules(client) == []


def test_no_briefing_when_a_permission_is_missing(client, google):  # noqa: F811
    google.scope = "openid email"
    open_link(client, google)
    assert schedules(client) == []


def test_an_account_connected_before_the_update_gets_the_briefing(client, google, monkeypatch):  # noqa: F811
    open_link(client, google)
    store = client.app.state.runtime.store
    record = client.portal.call(store.get_connection, "google")

    async def connection(_self, _name):
        return record

    monkeypatch.setattr("app.store.InMemoryStore.get_connection", connection)
    with build_client(**SETTINGS) as restarted:
        assert [x["title"] for x in schedules(restarted)] == [BRIEFING.title]


def test_a_restart_does_not_add_a_briefing_while_a_permission_is_missing(
    client, google, monkeypatch  # noqa: F811
):
    google.scope = "openid email"
    open_link(client, google)
    record = client.portal.call(client.app.state.runtime.store.get_connection, "google")

    async def connection(_self, _name):
        return record

    monkeypatch.setattr("app.store.InMemoryStore.get_connection", connection)
    with build_client(**SETTINGS) as restarted:
        assert schedules(restarted) == []


def test_a_server_that_runs_no_schedules_offers_no_briefing(make_client):
    assert schedules(make_client()) == []


@pytest.fixture
def offered(make_client, google):  # noqa: F811
    """구글을 연결하지 않은 서버. 목록에는 꺼진 브리핑이 하나 있다."""
    client = make_client(scheduler_enabled=True, **SETTINGS)  # noqa: F811
    attach(client, google)
    [briefing] = schedules(client)
    return client, f"/api/v1/schedules/{briefing['id']}"


def test_without_google_the_briefing_waits_turned_off(offered):
    client, path = offered  # noqa: F811
    [briefing] = schedules(client)
    assert (briefing["title"], briefing["daily_time"]) == (BRIEFING.title, "07:00")
    assert (briefing["enabled"], briefing["next_run_at"]) == (False, None)
    turned_on = client.patch(path, json={"enabled": True}).json()
    assert turned_on["enabled"] and turned_on["next_run_at"]


def test_a_restart_does_not_offer_the_briefing_again(offered):
    client, path = offered  # noqa: F811
    store = client.app.state.runtime.store
    client.portal.call(offer_briefing_once, store)
    assert len(schedules(client)) == 1
    client.delete(path)
    client.portal.call(offer_briefing_once, store)
    assert schedules(client) == []


@pytest.mark.parametrize(
    ("before", "enabled", "told"),
    [
        ([], True, "매일 아침 07:00 에"),
        ([{"enabled": True, "daily_time": "06:30"}], True, "매일 아침 06:30 에"),
        ([{"enabled": True, "schedule_type": "weekly", "weekdays": [0]}], True, "이제 일정과 메일도 넣습니다"),
        (
            [{"enabled": True, "schedule_type": "interval", "interval_seconds": 7200}],
            True,
            "이제 일정과 메일도 넣습니다",
        ),
        ([{"enabled": True}, {"enabled": False}], False, "아침 브리핑은 꺼져 있습니다"),
    ],
    ids=["never touched", "turned on", "one weekday", "every two hours", "turned off again"],
)
def test_connecting_google_later_changes_the_same_briefing(
    offered, google, before, enabled, told  # noqa: F811
):
    client, path = offered  # noqa: F811
    for change in before:
        client.patch(path, json=change)
    [old] = schedules(client)
    page = open_link(client, google)[1]
    [briefing] = schedules(client)
    assert (briefing["id"], briefing["prompt"]) == (old["id"], BRIEFING.prompt)
    assert (briefing["enabled"], briefing["daily_time"]) == (enabled, old["daily_time"])
    assert (briefing["next_run_at"] is not None) is enabled
    assert told in page.text and "None" not in page.text


def test_connecting_google_leaves_a_deleted_or_rewritten_briefing_alone(offered, google):  # noqa: F811
    client, path = offered  # noqa: F811
    client.patch(path, json={"prompt": "주식만 알려 줘", "enabled": True})
    page = open_link(client, google)[1]
    [briefing] = schedules(client)
    assert (briefing["prompt"], "매일 아침" in page.text) == ("주식만 알려 줘", False)
    assert "고치신 &#x27;아침 브리핑&#x27; 스케줄은 그대로 두었습니다" in page.text
    client.delete(path)
    open_link(client, google)
    assert schedules(client) == []


def test_a_briefing_deleted_before_connecting_google_stays_deleted(offered, google):  # noqa: F811
    client, path = offered  # noqa: F811
    client.delete(path)
    assert "매일 아침" not in open_link(client, google)[1].text
    assert schedules(client) == []


def turned_on(deepseek):  # noqa: F811
    client, sent = deepseek([text_reply("오늘은 맑아요")])  # noqa: F811
    client.portal.call(offer_briefing_once, client.app.state.runtime.store)
    path = f"/api/v1/schedules/{schedules(client)[0]['id']}"
    client.patch(path, json={"enabled": True})
    return client, sent, path


def test_only_the_first_briefing_without_google_tells_about_connecting(deepseek):  # noqa: F811
    client, sent, path = turned_on(deepseek)  # noqa: F811
    run_due(client, path.rpartition("/")[2], times=2)
    first, second = (body["messages"][-1]["content"] for body in sent)
    assert WITHOUT_GOOGLE in first and WITHOUT_GOOGLE in second
    assert CONNECT_HINT in first and CONNECT_HINT not in second


def test_only_the_briefing_without_google_sees_the_background_jobs(deepseek):  # noqa: F811
    client, sent, path = turned_on(deepseek)  # noqa: F811
    for prompt in (WITHOUT_GOOGLE, f"{WITHOUT_GOOGLE} 주가도 넣어 줘", BRIEFING.prompt):
        client.patch(path, json={"prompt": prompt})
        run_due(client, path.rpartition("/")[2])
    plain, longer, full = ({tool["function"]["name"] for tool in body["tools"]} for body in sent)
    assert plain == longer and plain - full == {"list_background_jobs"} and "list_schedules" in full


ASKED = ASK.format(BRIEFING)
SUNNY = "오늘 수원은 맑고 최고 3도입니다."


def offer(client, home="사용자는 경기 수원시 영통구에 산다"):  # noqa: F811
    store = client.app.state.runtime.store
    client.portal.call(offer_briefing_once, store)
    client.portal.call(store.add_memory, home)


def told(client, said):  # noqa: F811
    return wait_for_task(client, chat(client, said)["task_id"], "completed")["result"]


def test_the_waiting_briefing_is_suggested_once(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply(SUNNY)])  # noqa: F811
    offer(client)
    assert told(client, "김치찌개 어떻게 끓여?") == SUNNY
    assert told(client, "오늘 날씨 어때?") == f"{SUNNY}\n\n{ASKED}"
    assert messages(client)[-1]["text"].endswith(ASKED)
    assert told(client, "내일은 비 와?") == told(client, "오늘 날씨 어때?") == SUNNY
    assert [x["enabled"] for x in schedules(client)] == [False]


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ("오늘 날씨 어때?", "어디 날씨를 볼까요?"),
        ("오늘 일정 뭐 있어?", "일정을 보려면 설정에서 구글을 연결해 주세요."),
        ("노트북 추천해 줘. " + "가볍고 오래가는 것으로 부탁해. " * 3 + "그리고 오늘 날씨도", SUNNY),
        ("비용이 얼마야?", "3만 원입니다."),
        ("오늘 날씨 어때?", "서울은 맑습니다. 어느 동네(예: 파주 운정)인지 알려 주시면 다시 찾아 드릴게요.\n\n출처: 네이버"),
        ("오늘 날씨 어때?", "수원은 맑습니다. 동네 이름을 알려 주시면 더 정확히 찾아 드릴게요."),
        ("오늘 날씨 어때?", "수원 날씨를 확인하지 못했습니다. 잠시 뒤 다시 물어봐 주세요."),
        ("발리 날씨 어때?", "발리는 지금 비가 옵니다."),
        ("내일은 비 와?", "내일 발리는 소나기가 옵니다."),
        ("주말에 제주도 날씨 알려 줘", "제주는 토요일에 맑습니다."),
        ("내일 하와이 비 와?", "내일 하와이는 맑습니다."),
    ],
)
def test_the_briefing_is_not_suggested_when_it_does_not_fit(deepseek, said, answer):  # noqa: F811
    client, _ = deepseek([text_reply(answer)])  # noqa: F811
    offer(client)
    assert told(client, said) == answer


@pytest.mark.parametrize(
    "changes",
    [
        [{"enabled": True}],
        [{"enabled": True}, {"enabled": False}],
        [{"daily_time": "08:00"}],
        [{"prompt": "주식만 알려 줘"}],
        [None],
    ],
    ids=["on", "off again", "another time", "rewritten", "deleted"],
)
def test_a_briefing_the_user_touched_is_not_suggested(deepseek, changes):  # noqa: F811
    client, _ = deepseek([text_reply(SUNNY)])  # noqa: F811
    offer(client)
    path = f"/api/v1/schedules/{schedules(client)[0]['id']}"
    for change in changes:
        client.patch(path, json=change) if change else client.delete(path)
    assert told(client, "오늘 날씨 어때?") == SUNNY


def test_the_briefing_is_not_suggested_to_someone_who_gets_the_weather(deepseek):  # noqa: F811
    client, _ = deepseek([text_reply(SUNNY)])  # noqa: F811
    offer(client)
    mine = {"title": "출근 날씨", "prompt": "날씨 알려 줘", "schedule_type": "daily", "daily_time": "08:00"}
    assert client.post("/api/v1/schedules", json=mine).status_code < 300
    assert told(client, "오늘 날씨 어때?") == SUNNY


@pytest.mark.parametrize(
    "said",
    ["수원 날씨 어때?", "수원은 내일 비 와?", "영통구 미세먼지 어때", "내일 아침에 우산 챙겨야 해?", "오늘 할 일 뭐 있지?"],
)
def test_the_briefing_is_suggested_when_asked_about_home(deepseek, said):  # noqa: F811
    client, _ = deepseek([text_reply(f"{SUNNY} 출처: https://a.example/?q=1")])  # noqa: F811
    offer(client)
    assert told(client, said).endswith(ASKED)


@pytest.mark.parametrize(
    "known",
    [
        "사용자는 땅콩 알레르기가 있다",
        "사용자의 부모님은 수원에 산다",
        "사용자가 좋아하는 맛집 목록에 수원 갈비가 있다",
        "사용자는 매달 수원에서 커피 원두를 산다",
    ],
)
def test_the_suggestion_waits_until_the_home_is_known(deepseek, known):  # noqa: F811
    client, _ = deepseek([text_reply(SUNNY)])  # noqa: F811
    offer(client, known)
    assert told(client, "오늘 날씨 어때?") == SUNNY
    client.portal.call(client.app.state.runtime.store.add_memory, "사용자의 집은 수원이다. 집은 영통구")
    assert told(client, "오늘 날씨 어때?").endswith(ASKED)


def test_connecting_google_ends_the_suggestion(offered, google):  # noqa: F811
    client, _ = offered  # noqa: F811
    open_link(client, google)
    assert ASKED not in told(client, "오늘 날씨 어때?")


def test_a_yes_to_the_suggestion_is_a_request_and_another_question_is_not():
    answered = f"{SUNNY}\n\n{ASKED}"
    for said in ("응", "네 보내 주세요", "좋아", "8시에"):
        assert asks_to_set(said, "오늘 날씨 어때?", answered), said
    for said in ("아니 괜찮아", "내일은?", "주말 날씨는 어때?", "고마워"):
        assert not asks_to_set(said, "오늘 날씨 어때?", answered), said


def test_only_a_default_prompt_the_user_did_not_touch_is_renewed(client, google, monkeypatch):  # noqa: F811
    old = "예전 기본 지시문"
    monkeypatch.setattr("app.briefing.OLD_PROMPTS", {sha256(old.encode()).hexdigest()})
    open_link(client, google)
    [briefing] = schedules(client)
    path = f"/api/v1/schedules/{briefing['id']}"
    store = client.app.state.runtime.store

    client.patch(path, json={"prompt": old, "daily_time": "06:30", "enabled": False})
    client.portal.call(renew_briefing, store)
    [renewed] = schedules(client)
    assert renewed["prompt"] == BRIEFING.prompt
    assert (renewed["daily_time"], renewed["enabled"]) == ("06:30", False)

    client.patch(path, json={"prompt": old + " 주식도 알려 줘"})
    client.portal.call(renew_briefing, store)
    assert schedules(client)[0]["prompt"] == old + " 주식도 알려 줘"


def test_a_restart_renews_the_briefing(client, google, monkeypatch):  # noqa: F811
    renewed = []

    async def renew(store):
        renewed.append(store)

    monkeypatch.setattr("app.main.renew_briefing", renew)
    with build_client(**SETTINGS) as restarted:
        assert renewed == [restarted.app.state.runtime.store]


def test_a_changed_prompt_leaves_the_one_before_it_in_the_old_list():
    """기본 지시문을 고쳤으면 고치기 전 값을 OLD_PROMPTS 에 더하고 아래 값을 새것으로 바꾼다."""
    now = sha256(BRIEFING.prompt.encode()).hexdigest()
    assert now == "b1bd9141c2afbcd2a397940479debe76baf9cbacc3fe85d9dc101ae8b0e969dd"
    assert now not in OLD_PROMPTS

"""구글 계정을 연결하면 부탁하지 않아도 아침 브리핑이 켜진다."""
from __future__ import annotations

from hashlib import sha256

from app.briefing import BRIEFING, OLD_PROMPTS, renew_briefing

from .conftest import build_client
from .test_google_calendar import (  # noqa: F401
    ACCOUNT,
    SETTINGS,
    client,
    google,
    open_link,
)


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


def test_without_google_there_is_no_briefing(make_client):
    assert schedules(make_client()) == []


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
    assert now == "127381958d5c2cb55c56a9d36b2719b132700be3718440c804f9677c9dc3fc8e"
    assert now not in OLD_PROMPTS

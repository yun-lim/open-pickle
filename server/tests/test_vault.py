from __future__ import annotations

import json
import traceback
from dataclasses import replace

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.router import ToolSpec
from app.schemas import RiskLevel
from app.tools.registry import Tool, ToolError, ToolRegistry
from app.vault import REDACTED, Vault

from .conftest import build_client, needs_postgres
from .test_agent import chat, deepseek, text_reply, tool_reply  # noqa: F401
from .test_runtime import decide, wait_for_task

KEY = "ab" * 32
PASSWORD = "S3cret! 비밀/번호"
LOGIN = {
    "kind": "login",
    "label": "네이버",
    "domains": ["Naver.com"],
    "fields": {"username": "kim-user", "password": PASSWORD},
}
URL = "/api/v1/vault/items"
PAGE = "https://nid.naver.com/login"


@pytest.fixture
def client(make_client):
    return make_client(vault_key=KEY)


def add(client, **changes):
    response = client.post(URL, json={**LOGIN, **changes})
    assert response.status_code == 201, response.text
    return response.json()


def inject(client, item_id, field="password", url=PAGE, write=None):
    written = []

    async def remember(value):
        written.append(value)

    async def run():
        await client.app.state.runtime.vault.inject(
            item_id, field, url=url, write=write or remember
        )

    client.portal.call(run)
    return written


def test_values_are_stored_encrypted_and_never_returned(client):
    created = client.post(URL, json=LOGIN)
    item = created.json()
    assert item["domains"] == ["naver.com"]
    assert item["fields"] == ["password", "username"]
    listed = client.get(URL)
    assert listed.json()["items"] == [item]
    store = client.app.state.runtime.store
    record = client.portal.call(store.get_vault_record, item["id"])
    audit = client.portal.call(store.list_audit)
    for text in (created.text, listed.text, repr(record), str(audit)):
        assert PASSWORD not in text and "kim-user" not in text
    assert PASSWORD.encode() not in record.ciphertext
    assert client.delete(f"{URL}/{item['id']}").status_code == 204
    assert client.delete(f"{URL}/{item['id']}").status_code == 404
    assert client.get(URL).json()["items"] == []


@pytest.mark.parametrize("method", ["get", "post"])
def test_vault_requires_the_token(client, method):
    response = client.request(method, URL, headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401


@pytest.mark.parametrize(
    "changes",
    [
        {"fields": {"password": PASSWORD}},
        {"fields": {**LOGIN["fields"], "pin": PASSWORD}},
        {"fields": {**LOGIN["fields"], "password": [PASSWORD]}},
        {"fields": {**LOGIN["fields"], "password": PASSWORD * 1000}},
        {
            "kind": "card",
            "fields": {"number": PASSWORD, "exp_month": "1", "exp_year": "2030", "cvc": "123"},
        },
        {"domains": []},
        {"domains": ["https://naver.com/"]},
        {"domains": ["com"]},
        {"domains": ["co.kr"]},
        {"domains": ["127.0.0.1"]},
        {"label": "a\nb"},
    ],
)
def test_invalid_items_are_rejected_without_echoing_values(client, changes):
    response = client.post(URL, json={**LOGIN, **changes})
    assert response.status_code == 422
    assert PASSWORD not in json.dumps(response.json(), ensure_ascii=False)
    assert client.get(URL).json()["items"] == []


def test_inject_writes_only_to_registered_https_domains(client):
    item = add(client)
    assert inject(client, item["id"]) == [PASSWORD]
    for url in (
        "http://naver.com/",
        "https://evil.com/?naver.com",
        "https://notnaver.com/",
        "https://naver.com.evil.com/",
        "https://naver.com@evil.com/",
        "about:blank",
    ):
        with pytest.raises(ToolError):
            inject(client, item["id"], url=url)
    with pytest.raises(ToolError):
        inject(client, item["id"], field="cvc")
    with pytest.raises(ToolError):
        inject(client, "vlt_none")
    audit = client.portal.call(client.app.state.runtime.store.list_audit)
    assert [e["detail"] for e in audit if e["action"] == "vault.injected"] == [
        {"field": "password", "host": "nid.naver.com"}
    ]


def test_write_errors_do_not_leak_the_value(client):
    item = add(client)

    async def broken(value):
        raise ValueError(f'fill("{value}") failed')

    with pytest.raises(RuntimeError) as caught:
        inject(client, item["id"], write=broken)
    assert PASSWORD not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__context__ is None


def test_tampered_record_or_other_key_cannot_be_opened(client, make_client):
    item = add(client)
    store = client.app.state.runtime.store
    record = client.portal.call(store.get_vault_record, item["id"])

    async def swap(changed):
        await store.delete_vault_record(changed.id)
        await store.add_vault_record(changed)

    client.portal.call(swap, replace(record, domains=["evil.com"]))
    with pytest.raises(ToolError):
        inject(client, item["id"], url="https://evil.com/")

    client.portal.call(swap, record)
    assert inject(client, item["id"]) == [PASSWORD]
    other = make_client(vault_key="cd" * 32)
    other.portal.call(other.app.state.runtime.store.delete_vault_record, item["id"])
    other.portal.call(other.app.state.runtime.store.add_vault_record, record)
    with pytest.raises(ToolError):
        inject(other, item["id"])


def test_injected_values_are_redacted(client):
    item = add(client)
    card = add(
        client,
        kind="card",
        fields={"number": "4111111111111111", "exp_month": "12", "exp_year": "2030"},
    )
    redact = client.app.state.runtime.vault.redact
    page = f"{PASSWORD} | S3cret%21%20%EB%B9%84%EB%B0%80%2F%EB%B2%88%ED%98%B8 | 4111 1111-11111111 | 2030"
    assert redact(page) == page
    inject(client, item["id"])
    inject(client, card["id"], field="number")
    inject(client, card["id"], field="exp_year")
    assert redact(page) == f"{REDACTED} | {REDACTED} | {REDACTED} | 2030"


@needs_postgres
def test_injected_values_stay_redacted_after_a_restart(database_url):
    options = {"store": "postgres", "database_url": database_url, "vault_key": KEY}
    with build_client(**options) as client:
        used = add(client)
        inject(client, used["id"])
        add(client, fields={"username": "other-user", "password": "never-injected"})

    with build_client(**options) as client:
        redact = client.app.state.runtime.vault.redact
        assert redact(f"{PASSWORD} kim-user never-injected") == f"{REDACTED} kim-user never-injected"


def test_restoring_redactions_skips_items_it_cannot_open(client, caplog):
    store = client.app.state.runtime.store
    kept, broken, deleted = (add(client, label=name) for name in ("유지", "변조", "삭제"))
    for item in (kept, broken, deleted):
        inject(client, item["id"], field="username")
    inject(client, kept["id"])

    async def restart():
        await store.delete_vault_record(deleted["id"])
        record = await store.get_vault_record(broken["id"])
        await store.delete_vault_record(record.id)
        await store.add_vault_record(replace(record, domains=["evil.com"]))
        vault = Vault(store, bytes.fromhex(KEY))
        await vault.restore_redactions()
        return vault

    vault = client.portal.call(restart)
    assert vault.redact(f"{PASSWORD} kim-user") == f"{REDACTED} {REDACTED}"
    assert broken["id"] in caplog.text and kept["id"] not in caplog.text
    assert PASSWORD not in caplog.text and "kim-user" not in caplog.text


def test_runtime_warns_when_the_vault_key_is_gone(client, caplog):
    item = add(client)
    inject(client, item["id"])
    keyless = Vault(client.app.state.runtime.store, None)
    client.portal.call(keyless.restore_redactions)
    assert item["id"] in caplog.text


def test_model_never_sees_the_value(deepseek):  # noqa: F811
    client, sent = deepseek(
        [
            tool_reply("vault_list"),
            tool_reply("fill_secret"),
            tool_reply("read_page"),
            text_reply("로그인했습니다"),
        ],
        vault_key=KEY,
    )
    item = add(client)
    runtime = client.app.state.runtime
    page = []

    async def write(value):
        page.append(value)

    async def fill(arguments):
        await runtime.vault.inject(item["id"], "password", url=PAGE, write=write)
        return "입력했습니다"

    async def read(arguments):
        return f"입력한 비밀번호: {page[0]}"

    runtime.tools = ToolRegistry(
        [
            runtime.tools.get("vault_list"),
            Tool(ToolSpec("fill_secret", "입력"), RiskLevel.HIGH, fill),
            Tool(ToolSpec("read_page", "읽기"), RiskLevel.LOW, read),
        ]
    )
    accepted = chat(client, "로그인해 줘")
    task = wait_for_task(client, accepted["task_id"], "waiting_approval")
    decide(client, task["approval_id"], "approve")
    wait_for_task(client, accepted["task_id"], "completed")
    assert page == [PASSWORD]
    model_view = json.dumps(sent, ensure_ascii=False)
    assert item["id"] in model_view and REDACTED in model_view
    history = client.get(
        "/api/v1/chat/messages", params={"conversation_id": accepted["conversation_id"]}
    ).text
    for text in (model_view, history, client.get("/api/v1/approvals?status=approved").text):
        assert PASSWORD not in text and "kim-user" not in text


def test_vault_is_off_without_a_key(make_client):
    client = make_client(vault_key="")
    response = client.post(URL, json=LOGIN)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "vault_disabled"
    assert client.app.state.runtime.tools.get("vault_list") is None


def test_malformed_key_is_rejected_without_showing_it():
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None, vault_key="short-key")
    assert "short-key" not in str(caught.value)
    assert KEY not in repr(Settings(_env_file=None, vault_key=KEY))

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import DEFAULT_API_TOKEN, Settings
from app.main import create_app

PROD = {"_env_file": None, "env": "prod", "api_token": "x" * 32}
REPO = Path(__file__).parents[2]
# 숫자 설정은 모두 상한이나 주기다. 컨테이너 안의 포트만 compose 가 고정한다.
LIMITS = {
    f"OPEN_PICKLE_{name.upper()}": name
    for name, field in Settings.model_fields.items()
    if field.annotation in (int, float) and name != "port"
} | {"OPEN_PICKLE_TIDY_ENABLED": "tidy_enabled"}


@pytest.mark.parametrize("token", [DEFAULT_API_TOKEN, "short", ""])
def test_prod_refuses_guessable_tokens(token):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, env="prod", api_token=token)


def test_prod_accepts_a_long_token_and_dev_keeps_the_default():
    assert Settings(_env_file=None, env="prod", api_token="x" * 32).is_prod
    assert not Settings(_env_file=None).is_prod


@pytest.mark.parametrize(
    "origins",
    [
        "*",
        "https://app.example.com,*",
        "https://*.example.com",
        "null",
        "app.example.com",
        "https://app.example.com/",
        "https://App.example.com",
    ],
)
def test_prod_refuses_wildcard_or_unusable_cors_origins(origins):
    with pytest.raises(ValidationError):
        Settings(**PROD, cors_origins=origins)


def test_cors_defaults_are_open_in_dev_and_closed_in_prod():
    assert Settings(_env_file=None).cors_origin_list == ["*"]
    assert Settings(_env_file=None, cors_origins="*").cors_origin_list == ["*"]
    assert Settings(**PROD).cors_origin_list == []


@pytest.mark.parametrize(
    ("origins", "origin", "allowed"),
    [
        ("", "https://app.example.com", None),
        ("https://app.example.com, http://localhost:3000", "http://localhost:3000", "http://localhost:3000"),
        ("https://app.example.com", "https://app.example.com.evil.com", None),
        ("https://app.example.com", "http://app.example.com", None),
    ],
)
def test_prod_answers_only_listed_origins(origins, origin, allowed):
    app = create_app(
        Settings(**PROD, cors_origins=origins, force_stub_models=True, scheduler_enabled=False)
    )
    preflight = {
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
    }
    with TestClient(app) as client:
        for response in (
            client.get("/health", headers={"Origin": origin}),
            client.options("/api/v1/chat/messages", headers=preflight),
        ):
            assert response.headers.get("access-control-allow-origin") == allowed
        assert client.get("/health").status_code == 200


def test_deploy_passes_every_limit_without_repeating_its_default():
    compose = (REPO / "deploy/oci/docker-compose.yml").read_text(encoding="utf-8")
    passed = dict(re.findall(r"^ +(OPEN_PICKLE_\w+):(.*)$", compose, re.MULTILINE))
    assert {name: passed.get(name, "빠짐").strip() for name in LIMITS} == dict.fromkeys(LIMITS, "")


def test_example_env_shows_the_real_defaults():
    example = REPO / "server/.env.example"
    shown = dict(re.findall(r"^(\w+)=(.*)$", example.read_text(encoding="utf-8"), re.MULTILINE))
    assert LIMITS.keys() <= shown.keys()
    settings, defaults = Settings(_env_file=example), Settings(_env_file=None)
    for name in LIMITS.values():
        assert getattr(settings, name) == getattr(defaults, name), name


@pytest.mark.parametrize("blank", ["", " "])
def test_blank_limits_fall_back_to_the_defaults(monkeypatch, blank):
    for name in LIMITS:
        monkeypatch.delenv(name, raising=False)
    defaults = Settings(_env_file=None)
    for name in LIMITS:
        monkeypatch.setenv(name, blank)
    assert Settings(_env_file=None) == defaults


def test_every_limit_is_read_from_its_name(monkeypatch):
    halves = {name: Settings.model_fields[field].default // 2 for name, field in LIMITS.items()}
    for name, half in halves.items():
        monkeypatch.setenv(name, str(half))
    settings = Settings(_env_file=None)
    assert {name: getattr(settings, field) for name, field in LIMITS.items()} == halves


def test_blank_text_settings_keep_their_meaning(monkeypatch):
    monkeypatch.setenv("OPEN_PICKLE_BROWSER_TRUSTED_PAGES", "")
    assert Settings(_env_file=None).trusted_pages == ()


def test_wrong_limits_still_stop_the_server(monkeypatch):
    monkeypatch.setenv("OPEN_PICKLE_AGENT_MAX_STEPS", "많이")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)

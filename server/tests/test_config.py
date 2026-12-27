from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import DEFAULT_API_TOKEN, Settings
from app.main import create_app

PROD = {"_env_file": None, "env": "prod", "api_token": "x" * 32}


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

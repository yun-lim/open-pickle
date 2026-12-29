"""Open Pickle Runtime 설정.

모든 값은 환경 변수(.env)로 주입한다. BYOK 모델 API 키는 이 서버에만 보관하며
Android 앱에는 절대 전달하지 않는다.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import (
    AliasChoices,
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_API_TOKEN = "dev-token-change-me"
# 브라우저의 Origin 헤더와 글자 그대로 비교하므로 소문자 스킴://호스트[:포트] 만 뜻이 있다.
CORS_ORIGIN = re.compile(r"https?://[a-z0-9.-]+(:\d+)?")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "server/.env"),
        env_file_encoding="utf-8",
        env_prefix="OPEN_PICKLE_",
        extra="ignore",
        hide_input_in_errors=True,
    )

    # --- 코어 ---
    app_name: str = "Open Pickle Runtime"
    version: str = "0.1.0-week1"
    env: Literal["dev", "prod"] = "dev"
    host: str = "0.0.0.0"
    port: int = 8000
    # 앱이 접속하는 런타임 주소 (로컬이면 http://10.0.2.2:8000, Tailscale이면 https://<host>.ts.net)
    public_base_url: str = "http://localhost:8000"

    # --- 인증 (앱 <-> 런타임 공유 페어링 토큰) ---
    api_token: str = Field(
        default=DEFAULT_API_TOKEN,
        description="Android 앱이 Authorization: Bearer 로 보내는 개인 페어링 토큰",
    )

    # --- 저장소 ---
    # memory 는 재시작하면 데이터가 사라진다. postgres 는 db/init.sql 이 적용된 DB 가 필요하다.
    store: Literal["memory", "postgres"] = "memory"
    database_url: str = "postgresql://openpickle:openpickle@localhost:5432/openpickle"
    redis_url: str = "redis://localhost:6379/0"
    # 이벤트 버스: memory(기본, 인프로세스) | redis(Redis Streams — 여러 워커·프로세스가 같은 이벤트 수신)
    event_bus: Literal["memory", "redis"] = "memory"

    # --- BYOK 모델 프로바이더 ---
    gemini_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GEMINI_API_KEY", "OPEN_PICKLE_GEMINI_API_KEY"),
    )
    deepseek_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("DEEPSEEK_API_KEY", "OPEN_PICKLE_DEEPSEEK_API_KEY"),
    )
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"
    gemini_live_model: str = "gemini-live"
    # True면 API 키가 설정되어 있어도 항상 StubProvider를 사용한다 (오프라인 개발/CI).
    force_stub_models: bool = False
    request_timeout_seconds: float = 60.0
    # 한 모델 서버에 한 번에 보내는 요청 수. 넘으면 채팅, 예약 실행, 맡긴 일, 기억 정리 순서로 기다린다. 0 이면 제한하지 않는다.
    model_max_concurrent: int = Field(default=1, ge=0)
    # 답하기 전에 모델이 따로 생각하게 한다. 느려지고 토큰을 더 쓰지만 답이 낫다. 기억 고르기와 대화 정리에는 쓰지 않고,
    # 채팅의 짧은 인사 같은 말(quick.py)은 끈 채 시작한다.
    model_thinking: bool = True

    # --- 실행 상한 (메시지 하나를 처리하는 동안) ---
    # 70% 를 쓰면 더 찾지 않고 답을 마치게 한다. 토큰은 단계마다 다시 보내는 대화까지 더한 값이다.
    agent_max_steps: int = Field(default=12, ge=1)
    # 웹페이지를 한 번이라도 누른 답의 단계. agent_max_steps 보다 작으면 쓰지 않는다.
    agent_press_steps: int = Field(default=20, ge=1)
    agent_max_seconds: float = Field(default=300.0, gt=0)
    agent_max_tokens: int = Field(default=450_000, ge=1)
    agent_max_same_failures: int = Field(default=3, ge=1)
    # 뒤에서 하는 일 하나의 상한과, 함께 실행할 개수. 넘는 일은 순서를 기다린다.
    job_max_steps: int = Field(default=40, ge=1)
    job_max_seconds: float = Field(default=1800.0, gt=0)
    job_max_tokens: int = Field(default=4_000_000, ge=1)
    job_max_running: int = Field(default=2, ge=1)

    # 서버를 끌 때 하던 답이 끝나기를 기다리는 시간(초). 못 끝낸 답은 다시 켜질 때 이어서 한다.
    # deploy/oci/docker-compose.yml 의 stop_grace_period 보다 짧아야 한다.
    shutdown_wait_seconds: float = Field(default=20.0, ge=0)

    # --- 승인 게이트 ---
    # 사용자가 앞에 있는 채팅과 "지금 실행"의 카드가 기다리는 시간(초)
    approval_ttl_seconds: int = 3600
    # 저절로 도는 예약 실행과 맡긴 일의 카드가 기다리는 시간(초)
    background_approval_ttl_seconds: int = 12 * 3600
    # TTL이 지나도록 응답이 없으면 어떤 결정을 기록할지 (기본: 거절)
    approval_expired_decision: Literal["reject"] = "reject"
    # 이 위험도까지는 승인 없이 실행한다. high 는 항상 승인을 받아야 하므로 고를 수 없다.
    auto_approve_max_risk: Literal["low", "medium"] = "low"

    # --- 암호화 볼트 ---
    # 32바이트 키를 16진수 64자로 넣는다 (openssl rand -hex 32). 비어 있으면 볼트를 끈다.
    # 키를 잃으면 저장한 값은 복구할 수 없다.
    vault_key: SecretStr | None = None

    # --- 외부 서비스 연결 (Google 캘린더, Gmail, 할 일) ---
    # Google Cloud 의 웹 애플리케이션 OAuth 클라이언트. 비워 두면 Google 툴을 넣지 않는다.
    # 승인된 리디렉션 URI 는 <PUBLIC_BASE_URL>/api/v1/connectors/google/callback 이다.
    google_client_id: str = ""
    google_client_secret: SecretStr | None = None

    # --- 그림과 영상 만들기 (사용자의 AWS) ---
    # deploy/aws 의 준비 스크립트가 만든 IAM 사용자의 열쇠와 버킷. 비워 두면 그림과 영상 툴을 넣지 않는다.
    # 다른 일에 쓰는 열쇠를 집어 오지 않게 AWS_ACCESS_KEY_ID 같은 흔한 이름은 읽지 않는다.
    aws_access_key_id: SecretStr | None = None
    aws_secret_access_key: SecretStr | None = None
    image_bucket: str = ""
    # 준비 스크립트가 올린 모델과, 그림 하나를 다듬는 횟수. FLUX.2 [klein] 은 4번이고 0 이면 모델의 기본값을 쓴다.
    image_model: str = "black-forest-labs/FLUX.2-klein-4B"
    image_steps: int = Field(default=4, ge=0)
    # 하루(한국 시각)에 맡길 장수와, 그림 서버(GPU)를 켜 둘 시간(분)
    image_daily_count: int = Field(default=20, ge=1)
    image_daily_minutes: int = Field(default=120, ge=1)
    # 꺼진 서버가 켜지는 데 걸린다고 말할 시간(분)
    image_warm_up_minutes: int = Field(default=10, ge=1)
    # 마지막 그림 뒤에 켜 두는 시간(분). 끄는 일은 AWS 가 하므로 준비 스크립트의 --keep-warm 과 같아야 한다.
    image_keep_warm_minutes: int = Field(default=15, ge=1)
    # 영상은 같은 AWS 의 Bedrock 이 만든다. 하루(한국 시각)에 맡길 개수(0 이면 영상 툴을 넣지 않는다)와 한 달에 쓸 돈(달러)
    video_daily_count: int = Field(default=3, ge=0)
    video_monthly_usd: int = Field(default=40, ge=1)

    # --- 개선 요청 ---
    # 채팅에서 승인한 개선 요청을 보낼 https 주소. 주소를 알면 누구나 보낼 수 있으므로 비밀 값이다. 비워 두면 적어 두기만 한다.
    improve_webhook_url: SecretStr | None = None
    # 받는 쪽이 어떻게 됐는지 알릴 때 쓰는 열쇠. 다른 API 는 열지 못한다. 비워 두면 그 API 를 닫는다.
    improve_token: SecretStr | None = None
    # 이슈와 PR 이 올라가는 GitHub 저장소. 다른 곳의 주소는 받지 않는다.
    improve_repository: str = "yun-lim/open-pickle"

    # --- 브라우저 워커 ---
    # 읽기 전용 웹 읽기 툴(browser_open_url)은 서버에서 헤드리스 Chromium(Playwright)을 직접 쓴다.
    # 아래 mode·cdp_url 은 사용자 맥북 Chrome 세션에 CDP 로 붙는 BrowserWorker 용(향후)이다.
    browser_mode: Literal["local_cdp", "profile"] = "local_cdp"
    browser_cdp_url: str = "http://127.0.0.1:9222"
    # 쉼표로 구분한 허용 도메인. 비어 있으면 허용목록 없이 SSRF 가드(로컬·사설 IP 차단)만 거치고
    # 공개 http/https 읽기를 허용한다. 값이 있으면 그 도메인과 서브도메인만 연다.
    browser_allowed_domains: str = ""
    # 외부 글을 읽은 대화에서도 모델이 만든 주소를 승인 없이 여는 페이지 (쉼표로 구분). 끝이 / 이면
    # 그 아래 전체, 아니면 그 페이지만 연다. 주소에 실린 내용을 다른 사람이 볼 수 있거나 다른 사이트로
    # 넘겨 주는 페이지(폼, 짧은 주소, 개인 사이트, 이동 링크)는 넣지 않는다.
    browser_trusted_pages: str = (
        "www.naver.com,search.naver.com/search.naver,news.naver.com,news.naver.com/section/,"
        "finance.naver.com,finance.naver.com/marketindex/,finance.naver.com/item/,"
        "weather.naver.com,weather.naver.com/today/,map.naver.com/p/search/,"
        "map.naver.com/p/entry/place/,pcmap.place.naver.com/,www.yna.co.kr,wttr.in/,"
        "ko.wikipedia.org/wiki/,en.wikipedia.org/wiki/"
    )
    # 별도 컨테이너의 브라우저 주소. 비어 있으면 이 서버에서 Chromium 을 직접 띄운다.
    browser_server_url: str | None = None
    # 그 브라우저가 이 런타임의 검사 프록시에 접속할 주소. browser_server_url 과 함께 정한다.
    browser_proxy_url: str | None = None
    # 페이지 열기 제한 시간(ms). 기본·최대 15000.
    browser_navigation_timeout_ms: int = Field(default=15_000, ge=1_000, le=15_000)
    # 툴 결과로 돌려주는 본문 최대 글자 수.
    browser_max_text_chars: int = Field(default=8_000, ge=500, le=50_000)

    # --- 웹 검색 툴 (web_search) ---
    # auto: API 키가 있으면 brave 부터, 없으면 키 없이 읽는 폴백 체인
    #   (duckduckgo HTML → duckduckgo_lite → naver → yahoo → bing)을 차례대로 시도한다.
    # brave | tavily | serper 는 OPEN_PICKLE_SEARCH_API_KEY 가 필요하다.
    search_provider: Literal[
        "auto",
        "brave",
        "tavily",
        "serper",
        "duckduckgo",
        "duckduckgo_lite",
        "naver",
        "yahoo",
        "bing",
    ] = "auto"
    search_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("OPEN_PICKLE_SEARCH_API_KEY", "SEARCH_API_KEY"),
    )
    # 검색 요청 하나의 전체 제한 시간(초). 기본 8, 최대 20.
    search_timeout_seconds: float = Field(default=8.0, ge=1.0, le=20.0)
    # 모델이 max_results 를 생략했을 때 돌려줄 결과 수. 최대 10.
    search_max_results: int = Field(default=5, ge=1, le=10)
    # 검색 프로바이더 응답 본문의 최대 바이트. 넘으면 중단한다.
    search_max_response_bytes: int = Field(default=512_000, ge=10_000, le=2_000_000)

    # --- 음성 세션 ---
    voice_session_ttl_seconds: int = 300
    voice_relay_path: str = "/ws/voice"

    # --- 스케줄러 / 크론 ---
    # 백그라운드 스케줄러 루프. 끄면 예약 실행은 멈추지만 수동 실행(POST /run)과 API 는 남는다.
    # 환경 변수는 OPEN_PICKLE_SCHEDULER_ENABLED 또는 SCHEDULER_ENABLED.
    scheduler_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("OPEN_PICKLE_SCHEDULER_ENABLED", "SCHEDULER_ENABLED"),
    )
    # 루프가 next_run_at <= now 인 스케줄을 확인하는 주기(초)
    scheduler_poll_seconds: float = Field(default=5.0, ge=0.01, le=3600)

    # 답을 마치고 이만큼 지난 뒤(초) 새로 한 말에서 기억을 고르고 길어진 대화를 요약한다.
    tidy_enabled: bool = True
    tidy_delay_seconds: float = Field(default=20.0, ge=0)

    # --- CORS ---
    # 브라우저에서 이 API 를 부를 수 있는 웹 주소를 쉼표로 구분해 적는다. Android 앱에는 필요 없다.
    # 비어 있으면 dev 는 모두 허용하고, prod 는 모두 막는다. prod 에서는 * 를 쓸 수 없다.
    cors_origins: str = ""

    # .env 에 이름만 있고 값이 비어 있으면 빈 글자가 온다. 숫자와 켜고 끄는 설정은 기본값으로 읽는다.
    # 글자 설정은 비운 것에 뜻이 있어(예: BROWSER_TRUSTED_PAGES) 그대로 둔다.
    @field_validator("*", mode="before")
    @classmethod
    def _blank_means_default(cls, value: object, info: ValidationInfo) -> object:
        field = cls.model_fields[info.field_name]
        if isinstance(value, str) and not value.strip() and field.annotation in (int, float, bool):
            return field.default
        return value

    @field_validator("vault_key")
    @classmethod
    def _valid_vault_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value():
            return None
        if not re.fullmatch(r"[0-9a-fA-F]{64}", value.get_secret_value()):
            raise ValueError("OPEN_PICKLE_VAULT_KEY 는 16진수 64자여야 합니다 (openssl rand -hex 32)")
        return value

    @field_validator("improve_webhook_url")
    @classmethod
    def _webhook_is_https(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value().strip():
            return None
        url = value.get_secret_value().strip()
        try:
            parts = urlsplit(url)
            # 포트가 숫자가 아니면 읽을 때 ValueError 가 난다.
            usable = parts.scheme == "https" and bool(parts.hostname) and parts.port != 0
        except ValueError:
            usable = False
        if not usable or re.search(r"\s", url):
            raise ValueError("OPEN_PICKLE_IMPROVE_WEBHOOK_URL 은 https:// 로 시작하는 주소여야 합니다")
        return SecretStr(url)

    @field_validator("improve_repository")
    @classmethod
    def _is_repository(cls, value: str) -> str:
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", value, re.ASCII):
            raise ValueError("OPEN_PICKLE_IMPROVE_REPOSITORY 는 owner/repo 모양이어야 합니다")
        return value

    @field_validator("improve_token")
    @classmethod
    def _blank_token_means_none(cls, value: SecretStr | None) -> SecretStr | None:
        return value if value is not None and value.get_secret_value().strip() else None

    @model_validator(mode="after")
    def _improve_token_opens_nothing_else(self) -> Settings:
        token = self.improve_token.get_secret_value() if self.improve_token else None
        if token is not None and (len(token) < 32 or token == self.api_token):
            raise ValueError(
                "OPEN_PICKLE_IMPROVE_TOKEN 은 OPEN_PICKLE_API_TOKEN 과 다른 32자 이상의 임의 값이어야 합니다"
            )
        return self

    @model_validator(mode="after")
    def _require_private_token(self) -> Settings:
        if self.is_prod and (self.api_token == DEFAULT_API_TOKEN or len(self.api_token) < 32):
            raise ValueError("env=prod 에서는 OPEN_PICKLE_API_TOKEN 을 32자 이상의 임의 값으로 바꿔야 합니다")
        return self

    @model_validator(mode="after")
    def _require_explicit_cors_origins(self) -> Settings:
        if self.is_prod and not all(CORS_ORIGIN.fullmatch(o) for o in self.cors_origin_list):
            raise ValueError(
                "env=prod 에서는 OPEN_PICKLE_CORS_ORIGINS 에 * 를 쓸 수 없습니다. "
                "https://app.example.com 처럼 경로와 끝의 / 없이 적거나 비워 두세요"
            )
        return self

    @model_validator(mode="after")
    def _google_needs_secret_and_vault(self) -> Settings:
        if not self.google_client_id:
            return self
        if not self.google_client_secret or not self.google_client_secret.get_secret_value():
            raise ValueError("GOOGLE_CLIENT_ID 를 쓰려면 GOOGLE_CLIENT_SECRET 도 정해야 합니다")
        if self.vault_key is None:
            raise ValueError("Google 연결은 토큰을 암호화하므로 OPEN_PICKLE_VAULT_KEY 가 필요합니다")
        return self

    @model_validator(mode="after")
    def _image_settings_go_together(self) -> Settings:
        if any(self._image_settings) and not all(self._image_settings):
            raise ValueError(
                "AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, IMAGE_BUCKET 은 함께 정해야 합니다"
            )
        return self

    @model_validator(mode="after")
    def _browser_urls_go_together(self) -> Settings:
        if bool(self.browser_server_url) != bool(self.browser_proxy_url):
            raise ValueError("BROWSER_SERVER_URL 과 BROWSER_PROXY_URL 은 함께 정해야 합니다")
        return self

    @property
    def _image_settings(self) -> tuple[str, ...]:
        keys = (self.aws_access_key_id, self.aws_secret_access_key)
        return (*(key.get_secret_value() if key else "" for key in keys), self.image_bucket)

    @property
    def can_make_images(self) -> bool:
        return all(self._image_settings)

    @property
    def can_make_videos(self) -> bool:
        return self.can_make_images and self.video_daily_count > 0

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"

    @property
    def provider_keys_present(self) -> dict[str, bool]:
        return {
            "gemini_live": bool(self.gemini_api_key),
            "deepseek": bool(self.deepseek_api_key),
        }

    @property
    def allowed_domains(self) -> list[str]:
        return [d.strip().lower() for d in self.browser_allowed_domains.split(",") if d.strip()]

    @property
    def trusted_pages(self) -> tuple[str, ...]:
        return tuple(p.strip() for p in self.browser_trusted_pages.split(",") if p.strip())

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        return origins or ([] if self.is_prod else ["*"])

    @property
    def ws_base_url(self) -> str:
        base = self.public_base_url.rstrip("/")
        if base.startswith("https://"):
            return "wss://" + base[len("https://") :]
        if base.startswith("http://"):
            return "ws://" + base[len("http://") :]
        return base


@lru_cache
def get_settings() -> Settings:
    return Settings()

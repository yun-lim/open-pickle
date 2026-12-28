"""외부 서비스 연결 (OAuth 2.0 인가 코드 + PKCE).

- DB 에는 암호화한 갱신 토큰만 둔다. 접근 토큰은 메모리에만 있다. 토큰을 돌려주는 함수나 API 는 없고,
  툴은 request() 로 호출만 한다.
- 연결 링크의 state 는 10분 안에 한 번만 쓸 수 있다. 토큰으로 인증한 앱이나 대화만 만들 수 있다.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import schemas as s
from .config import Settings
from .store import Store, utcnow
from .tools.registry import ToolError

logger = logging.getLogger("open_pickle.connectors")

FORMAT_VERSION = b"\x01"
NONCE_BYTES = 12
LINK_TTL = timedelta(minutes=10)
MAX_PENDING_LINKS = 20
# 만료 직전의 접근 토큰으로 요청하지 않는다.
EXPIRY_MARGIN = timedelta(seconds=60)
HTTP_TIMEOUT_SECONDS = 15.0


class ConnectError(Exception):
    """연결을 끝내지 못했다. 메시지는 사용자에게 그대로 보여 준다."""


@dataclass(frozen=True)
class OAuthService:
    name: str
    title: str
    authorize_url: str
    token_url: str
    revoke_url: str
    # 툴이 쓰는 권한과 그 이름. 사용자가 동의 화면에서 일부만 고를 수 있고 나중에 더한 권한은 옛 연결에 없어, 받은 권한과 비교한다.
    scopes: dict[str, str]
    # 어느 계정인지 알기 위한 권한
    identity_scopes: tuple[str, ...]
    authorize_params: dict[str, str]


CALENDAR_EVENTS = "https://www.googleapis.com/auth/calendar.events"
CALENDAR_LIST = "https://www.googleapis.com/auth/calendar.calendarlist.readonly"
GMAIL_READ = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
TASKS = "https://www.googleapis.com/auth/tasks"
# 더 좁은 drive.file 은 사용자가 하나씩 고른 파일만 보이고, drive.metadata.readonly 로는 내용을 받지 못한다.
DRIVE_READ = "https://www.googleapis.com/auth/drive.readonly"

GOOGLE = OAuthService(
    name="google",
    title="Google",
    authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
    token_url="https://oauth2.googleapis.com/token",
    revoke_url="https://oauth2.googleapis.com/revoke",
    scopes={
        CALENDAR_EVENTS: "일정 보기와 고치기",
        CALENDAR_LIST: "캘린더 목록 보기",
        GMAIL_READ: "메일 읽기",
        GMAIL_COMPOSE: "메일 쓰기와 보내기",
        TASKS: "할 일 보기와 고치기",
        DRIVE_READ: "드라이브 파일 보기",
    },
    identity_scopes=("openid", "email"),
    # 갱신 토큰은 offline 으로 요청하고 매번 동의를 받아야 빠짐없이 온다.
    authorize_params={
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    },
)


@dataclass(frozen=True)
class ConnectionRecord:
    name: str
    account: str
    scopes: list[str]
    ciphertext: bytes
    connected_at: datetime

    @property
    def aad(self) -> bytes:
        return json.dumps([self.name, self.account, self.scopes], ensure_ascii=False).encode()


@dataclass(frozen=True)
class _PendingLink:
    verifier: str
    expires_at: datetime


@dataclass(frozen=True)
class _AccessToken:
    value: str
    expires_at: datetime


def _account_from(id_token: Any) -> str:
    """토큰 주소에서 TLS 로 직접 받은 ID 토큰이므로 서명은 따로 확인하지 않는다."""
    try:
        payload = str(id_token).split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return str(claims["email"])
    except (IndexError, KeyError, TypeError, ValueError):
        return ""


class Connector:
    def __init__(
        self,
        service: OAuthService,
        store: Store,
        *,
        client_id: str,
        client_secret: str,
        vault_key: bytes | None,
        base_url: str,
    ) -> None:
        self.service = service
        self._store = store
        self._client_id = client_id
        self._client_secret = client_secret
        self._cipher = (
            AESGCM(
                HKDF(SHA256(), 32, salt=None, info=b"open-pickle connector tokens").derive(vault_key)
            )
            if vault_key
            else None
        )
        self._url = f"{base_url.rstrip('/')}/api/v1/connectors/{service.name}"
        self._links: dict[str, _PendingLink] = {}
        self._access: _AccessToken | None = None
        self._lock = asyncio.Lock()
        self.http = httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS)

    @property
    def configured(self) -> bool:
        return bool(self._client_id and self._cipher)

    async def close(self) -> None:
        await self.http.aclose()

    async def status(self) -> s.Connector:
        record = await self._store.get_connection(self.service.name) if self.configured else None
        return s.Connector(
            name=self.service.name,
            title=self.service.title,
            configured=self.configured,
            connected=record is not None,
            account=record.account if record else None,
            missing_scopes=[x for x in self.service.scopes if x not in record.scopes]
            if record
            else [],
            connected_at=record.connected_at if record else None,
        )

    # --- 연결 ---

    def start(self) -> s.ConnectorLink:
        """사용자가 누를 링크를 만든다. 누르면 서비스의 동의 화면으로 넘어간다."""
        now = utcnow()
        self._links = {k: v for k, v in self._links.items() if v.expires_at > now}
        while len(self._links) >= MAX_PENDING_LINKS:
            del self._links[next(iter(self._links))]
        state = secrets.token_urlsafe(16)
        link = _PendingLink(secrets.token_urlsafe(48), now + LINK_TTL)
        self._links[state] = link
        return s.ConnectorLink(url=f"{self._url}/start?state={state}", expires_at=link.expires_at)

    def _pending(self, state: str) -> _PendingLink:
        link = self._links.get(state)
        if link is None or link.expires_at <= utcnow():
            raise ConnectError(
                "링크의 시간이 지났거나 이미 사용한 링크입니다. 오픈 피클에게 새 링크를 달라고 해 주세요."
            )
        return link

    def consent_url(self, state: str) -> str:
        digest = hashlib.sha256(self._pending(state).verifier.encode()).digest()
        query = {
            "client_id": self._client_id,
            "redirect_uri": f"{self._url}/callback",
            "response_type": "code",
            "scope": " ".join((*self.service.identity_scopes, *self.service.scopes)),
            "state": state,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            **self.service.authorize_params,
        }
        return f"{self.service.authorize_url}?{urlencode(query)}"

    async def finish(self, state: str, code: str | None) -> s.Connector:
        """동의 화면에서 돌아온 코드를 토큰으로 바꿔 저장한다. state 는 결과와 상관없이 다시 쓸 수 없다."""
        link = self._pending(state)
        del self._links[state]
        if not code:
            raise ConnectError("동의하지 않아 연결하지 않았습니다. 다시 하려면 새 링크를 받아 주세요.")
        try:
            response = await self._token_request(
                grant_type="authorization_code",
                code=code,
                redirect_uri=f"{self._url}/callback",
                code_verifier=link.verifier,
            )
        except httpx.HTTPError:
            raise ConnectError(
                f"{self.service.title} 에 연결하지 못했습니다. 잠시 뒤 새 링크로 다시 해 주세요."
            ) from None
        data = _json(response)
        if response.status_code != 200 or not data.get("refresh_token"):
            logger.warning(
                "connector %s: code exchange failed: %s %s",
                self.service.name,
                response.status_code,
                data.get("error"),
            )
            raise ConnectError(
                f"{self.service.title} 이 연결을 받아 주지 않았습니다"
                f"({data.get('error') or response.status_code}). 서버의 클라이언트 ID 와 비밀번호, "
                "승인된 리디렉션 URI 를 확인해 주세요."
            )
        record = ConnectionRecord(
            name=self.service.name,
            account=_account_from(data.get("id_token")),
            scopes=sorted(str(data.get("scope") or "").split()),
            ciphertext=b"",
            connected_at=utcnow(),
        )
        async with self._lock:
            await self._store.save_connection(self._seal(record, data["refresh_token"]))
            self._access = _access_token(data)
        return await self.status()

    async def disconnect(self) -> bool | None:
        """저장한 토큰을 지운다. 서비스에서도 취소했으면 True, 못 했으면 False, 연결이 없으면 None."""
        async with self._lock:
            record = await self._store.get_connection(self.service.name)
            if record is None:
                return None
            try:
                token = self._open(record)
            except ToolError:
                token = None
            await self._store.delete_connection(self.service.name)
            self._access = None
        if token is None:
            return False
        try:
            response = await self.http.post(self.service.revoke_url, data={"token": token})
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    # --- 호출 ---

    async def request(self, scope: str, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """사용자의 권한으로 호출한다. 연결이나 권한이 없으면 보내지 않고 ToolError 를 던진다.

        보낸 뒤의 통신 오류(httpx.HTTPError)는 결과를 알 수 없으므로 부른 쪽이 판단한다.
        """
        token = await self._token(scope)
        response = await self._send(token, method, url, **kwargs)
        if response.status_code == 401:
            token = await self._token(scope, rejected=token)
            response = await self._send(token, method, url, **kwargs)
        return response

    async def require(self, scope: str) -> None:
        await self._token(scope)

    async def _send(self, token: str, method: str, url: str, **kwargs: Any) -> httpx.Response:
        return await self.http.request(
            method,
            url,
            headers={**kwargs.pop("headers", {}), "Authorization": f"Bearer {token}"},
            **kwargs,
        )

    async def _token(self, scope: str, *, rejected: str | None = None) -> str:
        async with self._lock:
            record = await self._store.get_connection(self.service.name)
            if record is None:
                raise ToolError(
                    f"{self.service.title} 계정이 아직 연결되지 않았습니다 "
                    f"(연결 링크: connect_{self.service.name})"
                )
            if scope not in record.scopes:
                raise ToolError(
                    f"{self.service.title} 연결에 필요한 권한이 빠졌습니다: {self.service.scopes[scope]}. 이 권한을 쓰지 "
                    "않는 일은 지금도 됩니다. 새 링크로 다시 연결하면서 모든 항목에 체크해야 합니다 "
                    f"(연결 링크: connect_{self.service.name})"
                )
            access = self._access
            if (
                access is not None
                and access.value != rejected
                and access.expires_at > utcnow() + EXPIRY_MARGIN
            ):
                return access.value
            refresh_token = self._open(record)
            try:
                response = await self._token_request(
                    grant_type="refresh_token", refresh_token=refresh_token
                )
            except httpx.HTTPError:
                raise ToolError(
                    f"{self.service.title} 에 연결하지 못했습니다. 잠시 뒤 다시 시도하세요"
                ) from None
            data = _json(response)
            if data.get("error") == "invalid_grant":
                # 사용자가 권한을 취소했거나 토큰이 만료됐다. 다시 동의받기 전에는 쓸 수 없다.
                await self._store.delete_connection(self.service.name)
                self._access = None
                raise ToolError(
                    f"{self.service.title} 연결이 끊어져 다시 연결해야 합니다 "
                    f"(연결 링크: connect_{self.service.name})"
                )
            if response.status_code != 200 or not data.get("access_token"):
                logger.warning(
                    "connector %s: refresh failed: %s %s",
                    self.service.name,
                    response.status_code,
                    data.get("error"),
                )
                raise ToolError(
                    f"{self.service.title} 로그인을 갱신하지 못했습니다"
                    f"({data.get('error') or response.status_code})"
                )
            if data.get("refresh_token"):
                await self._store.save_connection(self._seal(record, data["refresh_token"]))
            self._access = _access_token(data)
            return self._access.value

    async def _token_request(self, **form: str) -> httpx.Response:
        return await self.http.post(
            self.service.token_url,
            data={**form, "client_id": self._client_id, "client_secret": self._client_secret},
        )

    def _seal(self, record: ConnectionRecord, refresh_token: str) -> ConnectionRecord:
        assert self._cipher is not None
        nonce = os.urandom(NONCE_BYTES)
        sealed = self._cipher.encrypt(nonce, refresh_token.encode(), record.aad)
        return replace(record, ciphertext=FORMAT_VERSION + nonce + sealed)

    def _open(self, record: ConnectionRecord) -> str:
        assert self._cipher is not None
        body = record.ciphertext[len(FORMAT_VERSION) :]
        try:
            return self._cipher.decrypt(body[:NONCE_BYTES], body[NONCE_BYTES:], record.aad).decode()
        except InvalidTag:
            raise ToolError(
                f"서버의 볼트 키가 바뀌어 저장된 {self.service.title} 연결을 열 수 없습니다. 다시 연결해야 "
                f"합니다 (연결 링크: connect_{self.service.name})"
            ) from None


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _access_token(data: dict[str, Any]) -> _AccessToken:
    return _AccessToken(
        str(data["access_token"]), utcnow() + timedelta(seconds=float(data.get("expires_in") or 0))
    )


def build_connectors(settings: Settings, store: Store) -> dict[str, Connector]:
    secret = settings.google_client_secret
    google = Connector(
        GOOGLE,
        store,
        client_id=settings.google_client_id,
        client_secret=secret.get_secret_value() if secret else "",
        vault_key=bytes.fromhex(settings.vault_key.get_secret_value())
        if settings.vault_key
        else None,
        base_url=settings.public_base_url,
    )
    return {google.service.name: google}

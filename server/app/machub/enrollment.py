"""맥헙 등록에 오가는 값의 확인: 맥의 config.json 과 폰이 서명한 등록 문장."""
from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import status

from . import crypto, jcs

CONFIG_TIMEOUT_SECONDS = 10
CONFIG_MAX_BYTES = 64 * 1024
CP_URL = re.compile(r"wss://[a-z0-9.-]{1,253}(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]{0,256})?")
ORIGIN = re.compile(r"https://[a-z0-9.-]{1,253}(:[0-9]{1,5})?")
ENROLL_ID = re.compile(r"enr_[0-9a-f]{32}")
STATEMENT_FIELDS = {
    "v", "enroll_id", "executor_node_id", "executor_key_id", "device_label", "device_key",
    "agent_key", "signed_at_ms",
}


class MacHubError(Exception):
    """앱에 그대로 보여 줄 수 있는 실패. 토큰이나 키는 넣지 않는다."""

    def __init__(self, code: str, message: str, http_status: int) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def _mismatch(message: str) -> MacHubError:
    return MacHubError("machub_mismatch", message, status.HTTP_422_UNPROCESSABLE_ENTITY)


def _unreachable(message: str) -> MacHubError:
    return MacHubError("machub_unreachable", message, status.HTTP_502_BAD_GATEWAY)


def _host_and_port(url: str) -> tuple[str, int | None]:
    try:
        parts = urlsplit(url)
        return parts.hostname or "", parts.port
    except ValueError:
        return "", None


def check_origin(origin: str, allowed_hosts: tuple[str, ...]) -> str:
    """서버가 접속해도 되는 주소인지 보고 호스트 이름을 돌려준다."""
    host, _ = _host_and_port(origin) if ORIGIN.fullmatch(origin) else ("", None)
    allowed = any(
        host.endswith(name) and host != name if name.startswith(".") else host == name
        for name in allowed_hosts
    )
    if not host or not allowed:
        raise MacHubError(
            "machub_origin_not_allowed",
            "연결할 수 없는 맥헙 주소입니다. QR 의 주소가 맞는지, 서버의 "
            "OPEN_PICKLE_MACHUB_ALLOWED_HOSTS 에 들어 있는지 확인해 주세요",
            status.HTTP_422_UNPROCESSABLE_ENTITY,
        )
    return host


async def fetch_config(
    origin: str, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, Any]:
    """맥이 내놓은 연결 정보를 읽는다. 다른 주소로 넘어가지 않고, 크기와 시간을 제한한다."""
    body = b""
    try:
        async with (
            asyncio.timeout(CONFIG_TIMEOUT_SECONDS),
            httpx.AsyncClient(
                transport=transport, follow_redirects=False, trust_env=False
            ) as http,
            http.stream("GET", f"{origin}/config.json") as response,
        ):
            if response.status_code != status.HTTP_200_OK:
                raise _unreachable(f"맥헙이 연결 정보를 주지 않았습니다 ({response.status_code})")
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > CONFIG_MAX_BYTES:
                    raise _unreachable("맥헙의 연결 정보가 너무 큽니다")
    except (httpx.HTTPError, TimeoutError):
        raise _unreachable("맥헙에 접속하지 못했습니다. 맥과 서버의 네트워크를 확인해 주세요") from None
    try:
        config = jcs.parse(body.decode())
    except ValueError:
        config = None
    if not isinstance(config, dict):
        raise _unreachable("맥헙의 연결 정보를 읽을 수 없습니다")
    return config


def _public_key(value: Any, prefix: str) -> dict[str, str]:
    """{key_id, public_key_x963_b64u}. key_id 는 받은 값을 믿지 않고 공개키에서 다시 계산한다."""
    if isinstance(value, dict) and set(value) == {"key_id", "public_key_x963_b64u"}:
        public = value["public_key_x963_b64u"]
        try:
            crypto.load_public(public)
            if value["key_id"] == crypto.key_id(prefix, crypto.b64u_decode(public)):
                return value
        except (ValueError, TypeError):
            pass
    raise _mismatch("공개키와 키 번호가 맞지 않습니다")


def check_config(
    config: dict[str, Any], *, host: str, executor_node_id: str, executor_key_id: str
) -> tuple[str, dict[str, str]]:
    """QR 에 적힌 실행기와 같은지 보고 (cp_url, 실행기 공개키)를 돌려준다."""
    cp_url = config.get("cp_url")
    if not isinstance(cp_url, str) or not CP_URL.fullmatch(cp_url):
        raise _mismatch("맥헙의 접속 주소가 올바르지 않습니다")
    if _host_and_port(cp_url)[0] != host:
        raise _mismatch("맥헙의 접속 주소가 QR 의 주소와 다릅니다")
    executor_key = _public_key(config.get("executor_key"), "xk")
    if (
        config.get("v") != 1
        or config.get("executor_node_id") != executor_node_id
        or executor_key["key_id"] != executor_key_id
    ):
        raise _mismatch("맥의 신원이 QR 과 다릅니다. 연결을 멈췄습니다")
    return cp_url, executor_key


def check_statement(
    canonical: str,
    device_sig: str,
    *,
    executor_node_id: str,
    executor_key_id: str,
    agent_public_key: str,
) -> dict[str, Any]:
    """폰이 만든 등록 문장이 이 서버와 이 맥에 대한 것인지 본다."""
    try:
        statement = jcs.parse(canonical)
        is_canonical = jcs.canonicalize(statement) == canonical
    except jcs.JcsError:
        raise _mismatch("등록 문장을 읽을 수 없습니다") from None
    if not is_canonical or not isinstance(statement, dict) or set(statement) != STATEMENT_FIELDS:
        raise _mismatch("등록 문장의 형식이 올바르지 않습니다")
    device_key = _public_key(statement["device_key"], "ck")
    agent_key = _public_key(statement["agent_key"], "ck")
    enroll_id = statement["enroll_id"]
    if (
        statement["v"] != 3
        or not isinstance(enroll_id, str)
        or not ENROLL_ID.fullmatch(enroll_id)
        or statement["executor_node_id"] != executor_node_id
        or statement["executor_key_id"] != executor_key_id
        or agent_key["public_key_x963_b64u"] != agent_public_key
        or device_key == agent_key
    ):
        raise _mismatch("등록 문장이 이 연결의 것이 아닙니다. QR 을 다시 스캔해 주세요")
    preimage = crypto.enroll_preimage(canonical)
    if not crypto.verify(device_key["public_key_x963_b64u"], device_sig, preimage):
        raise _mismatch("폰의 서명이 등록 문장과 맞지 않습니다")
    return statement

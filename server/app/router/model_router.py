"""BYOK 모델 라우터 (Week 1 스캐폴딩).

핵심 아이디어
- 모든 모델 호출은 `ModelProvider` 인터페이스 뒤에 있다.
- 사용자는 자기 API 키(BYOK)만 `.env`에 넣고, 작업 성격(능력, capability)에 따라
  프로바이더를 갈아 끼운다.
    * voice_realtime  -> Gemini Live  (실시간 음성 I/O)
    * reasoning / vision / tool_calling -> DeepSeek Flash 계열 등 OpenAI 호환 모델
    * embedding       -> (Week 3) 로컬 임베딩 모델
- API 키가 없거나 `OPEN_PICKLE_FORCE_STUB_MODELS=true` 이면 `StubProvider`가 응답하므로
  서버는 키 없이도 부팅·데모가 가능하다. 키가 있는데 실패하면 스텁으로 가리지 않고 오류를 알린다.

프로바이더 추가 방법
    class MyProvider(ModelProvider):
        name = "my_provider"
        capabilities = frozenset({Capability.REASONING})
        model = "my-model"
        def configured(self) -> bool: ...
        async def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]: ...
    -> build_default_router() 의 providers 목록과 DEFAULT_ROUTING 에 추가.
"""
from __future__ import annotations

import asyncio
import json
import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing, suppress
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import partial
from typing import Any

import httpx

from ..config import Settings
from .line import ModelLine, heard, stepped_aside

logger = logging.getLogger("open_pickle.router")

# 모델 서버가 잠깐 바쁠 때 다시 보내기까지 기다리는 시간(초)
BUSY_STATUSES = frozenset({429, 500, 502, 503, 504, 529})
RETRY_DELAYS = (2.0, 5.0, 10.0, 20.0, 20.0)
# 처음 바쁘다고 한 때부터 이만큼(초)이 지난 뒤에는 다시 보내지 않는다. 바쁘다는 응답도 몇 초 뒤에야 온다.
BUSY_MAX_SECONDS = 60.0
# 뒤에서 하는 일은 몇 분 알아본 것을 버리지 않도록 5분쯤 더 기다린다.
PATIENT_DELAYS = (30.0, 60.0, 60.0, 60.0, 60.0, 60.0)
RETRY_MAX_SECONDS = 20.0
_sleep = asyncio.sleep


class Capability(str, Enum):
    VOICE_REALTIME = "voice_realtime"
    REASONING = "reasoning"
    VISION = "vision"
    TOOL_CALLING = "tool_calling"
    EMBEDDING = "embedding"


class ProviderError(RuntimeError):
    """모델 호출 실패. 메시지는 사용자에게 그대로 보여 주므로 비밀 값이나 내부 주소를 넣지 않는다."""


class ProviderNotConfigured(ProviderError):
    """API 키가 없거나 비활성화된 프로바이더를 호출했을 때."""


@dataclass(frozen=True)
class ToolSpec:
    """모델에 노출하는 툴 정의 (JSON Schema)."""

    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolCall:
    """모델이 요청한 툴 호출. arguments 는 모델이 쓴 JSON 문자열 그대로다."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class ModelRequest:
    capability: Capability
    # OpenAI Chat Completions 형식의 메시지 (system/user/assistant/tool)
    messages: list[dict[str, Any]]
    tools: list[ToolSpec] = field(default_factory=list)
    max_tokens: int | None = None
    # 모델 서버가 바쁘면 더 오래 기다린다.
    patient: bool = False
    # 글로만 답하지 않고 tools 가운데 하나를 꼭 부르게 한다.
    must_call_tool: bool = False
    # 설정(model_thinking)이 켜져 있으면 답하기 전에 생각하게 한다.
    may_think: bool = False
    # 바쁜 모델 서버를 기다리기 시작할 때 한 번 부른다.
    on_busy: Callable[[], Awaitable[None]] | None = None
    # 보내기 전에 줄에서 기다리는 동안 멈출 시간 상한
    clock: asyncio.Timeout | None = None
    # 채팅이 아니면 답을 다 받은 뒤에 넘긴다. 그 전에 멈췄으면 그때까지 받은 조각이 여기 있다.
    received: list[ModelChunk] = field(default_factory=list)


@dataclass
class ModelChunk:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage | None = None
    truncated: bool = False
    # 답하기 전에 생각한 글. 다음 요청에 돌려줄 때만 쓰고 사용자에게 보이거나 남기지 않는다.
    reasoning: str = field(default="", repr=False)


class ModelProvider(ABC):
    name: str = "base"
    model: str = ""
    capabilities: frozenset[Capability] = frozenset()

    @abstractmethod
    def configured(self) -> bool:
        """호출 가능한 상태인가 (키 존재 + 스텁 강제 아님)."""

    @abstractmethod
    def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        """토큰/청크 스트림. async generator 로 구현한다."""
        raise NotImplementedError

    async def close(self) -> None:
        """열어 둔 연결을 닫는다."""


class StubProvider(ModelProvider):
    """키 없이도 동작하는 결정적 더미 프로바이더 (개발·데모·CI용)."""

    name = "stub"
    model = "stub-echo"
    capabilities = frozenset(Capability)

    def __init__(self, chunk_size: int = 24, delay_seconds: float = 0.03) -> None:
        self._chunk_size = chunk_size
        self._delay = delay_seconds

    def configured(self) -> bool:
        return True

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        prompt = next(
            (m["content"] for m in reversed(request.messages) if m["role"] == "user"), ""
        )
        if isinstance(prompt, list):
            prompt = " ".join(part.get("text", "") for part in prompt)
        preview = prompt.strip().replace("\n", " ")[:120]
        reply = (
            "[스텁 응답] 아직 실제 모델이 연결되지 않았어요. "
            f"요청을 받았습니다: \"{preview}\". "
            "실제 모델을 쓰려면 .env 에 DEEPSEEK_API_KEY 같은 BYOK 키를 넣어 주세요."
        )
        for i in range(0, len(reply), self._chunk_size):
            if self._delay:
                await asyncio.sleep(self._delay)
            yield ModelChunk(text=reply[i : i + self._chunk_size])


class DeepSeekProvider(ModelProvider):
    """OpenAI 호환 Chat Completions 스트리밍 프로바이더 (DeepSeek 등)."""

    name = "deepseek"
    capabilities = frozenset(
        {Capability.REASONING, Capability.VISION, Capability.TOOL_CALLING}
    )

    def __init__(
        self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._settings = settings
        self.model = settings.deepseek_model
        # 질문 하나에 모델을 여러 번 부른다. 연결을 다시 맺는 시간이 매번 붙지 않게 이어서 쓴다.
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.request_timeout_seconds, connect=10.0),
            transport=transport,
            limits=httpx.Limits(keepalive_expiry=120),
        )

    async def close(self) -> None:
        await self._client.aclose()

    def configured(self) -> bool:
        return bool(self._settings.deepseek_api_key) and not self._settings.force_stub_models

    def _payload(self, request: ModelRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "thinking": {
                "type": "enabled" if request.may_think and self._settings.model_thinking else "disabled"
            },
            "messages": request.messages,
        }
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.parameters or {"type": "object", "properties": {}},
                    },
                }
                for tool in request.tools
            ]
            if request.must_call_tool:
                payload["tool_choice"] = "required"
        return payload

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        """생각하게 한 요청을 거절하거나 생각만 하고 끝내면, 생각을 끄고 한 번 다시 보낸다."""
        if not self.configured():
            raise ProviderNotConfigured(self.name)
        payload = self._payload(request)
        thinks = payload["thinking"]["type"] == "enabled"
        url = f"{self._settings.deepseek_base_url.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {self._settings.deepseek_api_key}"}
        http_request = self._client.build_request("POST", url, headers=headers, json=payload)
        busy_since: float | None = None
        loop = asyncio.get_running_loop()
        try:
            for delay in (*RETRY_DELAYS, *(PATIENT_DELAYS if request.patient else ()), None):
                try:
                    response = await self._client.send(http_request, stream=True)
                except (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError):
                    # 쉬는 동안 상대가 끊은 연결을 골랐을 수 있다. 응답이 시작되기 전이라 한 번만 다시 보낸다.
                    response = await self._client.send(http_request, stream=True)
                if delay is None or response.status_code not in BUSY_STATUSES:
                    break
                wait = _retry_after(response, delay)
                if busy_since is None:
                    busy_since = loop.time()
                    if request.on_busy is not None:
                        await request.on_busy()
                elif not request.patient and loop.time() + wait > busy_since + BUSY_MAX_SECONDS:
                    break
                await response.aclose()
                logger.warning("model is busy: HTTP %s", response.status_code)
                async with stepped_aside():
                    await _sleep(wait)
            again, blank = thinks and response.status_code == 400, True
            async with aclosing(response):
                if response.status_code != 200 and not again:
                    raise ProviderError(_describe_status(response.status_code))
                if not again:
                    lines = response.aiter_lines()
                    async for chunk in _parse_stream(lines):
                        blank = blank and not (
                            chunk.text.strip() or chunk.tool_calls or chunk.truncated
                        )
                        again = thinks and blank and bool(chunk.reasoning)
                        yield replace(chunk, reasoning="") if again else chunk
                    # [DONE] 뒤의 끝 표시까지 읽어야 이 연결을 다시 쓸 수 있다.
                    with suppress(TimeoutError, httpx.HTTPError):
                        async with asyncio.timeout(1):
                            async for _ in lines:
                                pass
            if again:
                logger.warning("no answer with thinking on: HTTP %s", response.status_code)
                async with aclosing(self.stream(_without_thinking(request))) as chunks:
                    async for chunk in chunks:
                        yield chunk
        except httpx.TimeoutException as exc:
            raise ProviderError("모델 응답이 너무 늦어 중단했습니다") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("모델 서버에 연결하지 못했습니다") from exc


def _without_thinking(request: ModelRequest) -> ModelRequest:
    messages = [
        {name: value for name, value in message.items() if name != "reasoning_content"}
        for message in request.messages
    ]
    return replace(request, messages=messages, may_think=False)


def _retry_after(response: httpx.Response, delay: float) -> float:
    """상대가 기다릴 시간을 알려 주면 그만큼, 아니면 delay 초."""
    asked = response.headers.get("retry-after", "")
    return min(float(asked), RETRY_MAX_SECONDS) if asked.isdecimal() else delay


def _describe_status(status: int) -> str:
    if status in (401, 403):
        return "모델 API 키가 올바르지 않습니다. 서버의 DEEPSEEK_API_KEY 를 확인해 주세요"
    if status == 402:
        return "모델 계정의 잔액이 부족합니다"
    if status == 429:
        return "모델 요청이 너무 많습니다. 잠시 뒤 다시 시도해 주세요"
    if status >= 500:
        return "모델 서버에 문제가 있습니다. 잠시 뒤 다시 시도해 주세요"
    return f"모델 서버가 요청을 거부했습니다 (HTTP {status})"


async def _parse_stream(lines: AsyncIterator[str]) -> AsyncIterator[ModelChunk]:
    """SSE 를 읽는다. 조각으로 오는 툴 호출과 생각한 글은 모두 모은 뒤 마지막에 한 번 내보낸다."""
    calls: dict[int, dict[str, str]] = {}
    reasoning: list[str] = []
    usage: Usage | None = None
    finish_reason: str | None = None
    async for line in lines:
        if not line.startswith("data:"):
            continue
        heard()
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            break
        try:
            event = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ProviderError("모델 응답을 해석하지 못했습니다") from exc
        if event.get("error"):
            raise ProviderError("모델 서버가 응답 중 오류를 보냈습니다")
        if event.get("usage"):
            usage = Usage(
                input_tokens=event["usage"].get("prompt_tokens") or 0,
                output_tokens=event["usage"].get("completion_tokens") or 0,
            )
        for choice in event.get("choices") or []:
            finish_reason = choice.get("finish_reason") or finish_reason
            delta = choice.get("delta") or {}
            reasoning.append(delta.get("reasoning_content") or "")
            if delta.get("content"):
                yield ModelChunk(text=delta["content"])
            for part in delta.get("tool_calls") or []:
                call = calls.setdefault(
                    part.get("index", 0), {"id": "", "name": "", "arguments": ""}
                )
                function = part.get("function") or {}
                call["id"] = part.get("id") or call["id"]
                call["name"] = function.get("name") or call["name"]
                call["arguments"] += function.get("arguments") or ""
    if finish_reason not in ("stop", "tool_calls", "length"):
        raise ProviderError("모델 응답이 중간에 끊겼습니다")
    truncated = finish_reason == "length"
    yield ModelChunk(
        tool_calls=[] if truncated else [ToolCall(**calls[i]) for i in sorted(calls)],
        usage=usage,
        truncated=truncated,
        reasoning="".join(reasoning),
    )


class GeminiLiveProvider(ModelProvider):
    """실시간 음성 세션용 프로바이더 스텁 (Gemini Live 계열).

    Week 1 Day 5에서 `POST /api/v1/voice/sessions` + `/ws/voice` 릴레이로
    실제 세션 토큰 발급·오디오 브리지를 연결한다.
    """

    name = "gemini_live"
    capabilities = frozenset({Capability.VOICE_REALTIME})

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.model = settings.gemini_live_model

    def configured(self) -> bool:
        return bool(self._settings.gemini_api_key) and not self._settings.force_stub_models

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        if not self.configured():
            raise ProviderNotConfigured(self.name)
        raise ProviderError(
            "Gemini Live 실시간 스트리밍은 Week 1 Day 5에 연결합니다 (/ws/voice 참고)."
        )
        yield ModelChunk()  # pragma: no cover - async generator 표식


# 능력(capability)별 기본 프로바이더 우선순위. stub 은 설정된 프로바이더가 없을 때만 쓴다.
DEFAULT_ROUTING: dict[Capability, tuple[str, ...]] = {
    Capability.VOICE_REALTIME: ("gemini_live", "stub"),
    Capability.REASONING: ("deepseek", "stub"),
    Capability.VISION: ("deepseek", "stub"),
    Capability.TOOL_CALLING: ("deepseek", "stub"),
    Capability.EMBEDDING: ("stub",),
}


class ModelRouter:
    def __init__(
        self,
        settings: Settings,
        providers: list[ModelProvider],
        routing: dict[Capability, tuple[str, ...]] | None = None,
    ) -> None:
        self._settings = settings
        self._providers = {p.name: p for p in providers}
        self._routing = routing or DEFAULT_ROUTING
        self._usage = {p.name: {"requests": 0, "total_tokens": 0} for p in providers}
        limit = settings.model_max_concurrent
        self._lines = {p.name: ModelLine(limit) for p in providers if limit and p.name != "stub"}

    @property
    def providers(self) -> list[ModelProvider]:
        return list(self._providers.values())

    async def close(self) -> None:
        for provider in self._providers.values():
            await provider.close()

    @property
    def is_stub_only(self) -> bool:
        return self._settings.force_stub_models or not any(
            p.configured() for p in self._providers.values() if p.name != "stub"
        )

    def resolve(self, capability: Capability) -> list[ModelProvider]:
        """쓸 수 있는 프로바이더를 우선순위대로 돌려준다.

        stub 은 설정된 실제 프로바이더가 하나도 없을 때만 쓴다. 키가 틀렸거나 서버가
        실패했는데 스텁 응답으로 가리면 사용자가 문제를 알 수 없기 때문이다.
        """
        real = [
            self._providers[name]
            for name in self._routing.get(capability, ())
            if name != "stub" and name in self._providers and self._providers[name].configured()
        ]
        if real:
            return real
        stub = self._providers.get("stub")
        if stub is not None:
            return [stub]
        raise ProviderNotConfigured(
            "사용할 수 있는 모델이 없습니다. 서버 .env 에 모델 API 키를 넣어 주세요"
        )

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        """첫 청크가 나오기 전에 실패하면 다음 실제 프로바이더로 넘어간다."""
        error: ProviderError | None = None
        for provider in self.resolve(request.capability):
            usage = self._usage[provider.name]
            usage["requests"] += 1
            started = False
            try:
                line = self._lines.get(provider.name)
                stream = (
                    line.stream(
                        partial(provider.stream, request), request.clock, request.received
                    )
                    if line is not None
                    else provider.stream(request)
                )
                async with aclosing(stream) as chunks:
                    async for chunk in chunks:
                        started = True
                        if chunk.usage:
                            usage["total_tokens"] += chunk.usage.total
                        yield chunk
                return
            except ProviderError as exc:
                logger.warning("provider %s failed: %s", provider.name, exc)
                if started:
                    raise
                error = exc
        assert error is not None
        raise error

    def list_models(self) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        for provider in self._providers.values():
            models.append(
                {
                    "id": provider.name,
                    "provider": provider.name,
                    "model": provider.model,
                    "capabilities": sorted(c.value for c in provider.capabilities),
                    "configured": provider.configured(),
                    "is_default": provider.name
                    in {names[0] for names in self._routing.values() if names},
                    **self._usage[provider.name],
                }
            )
        return models


def build_default_router(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> ModelRouter:
    providers: list[ModelProvider] = [
        GeminiLiveProvider(settings),
        DeepSeekProvider(settings, transport),
        StubProvider(),
    ]
    return ModelRouter(settings, providers)

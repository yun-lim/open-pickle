"""BYOK 모델 라우터 (Week 1 스캐폴딩).

핵심 아이디어
- 모든 모델 호출은 `ModelProvider` 인터페이스 뒤에 있다.
- 사용자는 자기 API 키(BYOK)만 `.env`에 넣고, 작업 성격(능력, capability)에 따라
  프로바이더를 갈아 끼운다.
    * voice_realtime  -> Gemini Live  (실시간 음성 I/O)
    * reasoning / vision / tool_calling -> DeepSeek Flash 계열 등 OpenAI 호환 모델
    * embedding       -> (Week 3) 로컬 임베딩 모델
- API 키가 없거나 `OPEN_PICKLE_FORCE_STUB_MODELS=true` 이면 항상 `StubProvider`가
  마지막 폴백으로 응답하므로 서버는 키 없이도 부팅·데모가 가능하다.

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
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, AsyncIterator

from ..config import Settings

logger = logging.getLogger("open_pickle.router")


class Capability(str, Enum):
    VOICE_REALTIME = "voice_realtime"
    REASONING = "reasoning"
    VISION = "vision"
    TOOL_CALLING = "tool_calling"
    EMBEDDING = "embedding"


class ProviderNotConfigured(RuntimeError):
    """API 키가 없거나 비활성화된 프로바이더를 호출했을 때."""


@dataclass(frozen=True)
class ToolSpec:
    """모델에 노출하는 툴 정의 (JSON Schema)."""

    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelRequest:
    capability: Capability
    prompt: str
    system: str | None = None
    tools: list[ToolSpec] = field(default_factory=list)
    conversation_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ModelChunk:
    text: str = ""
    done: bool = False
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] | None = None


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
        preview = request.prompt.strip().replace("\n", " ")[:120]
        reply = (
            "[스텁 응답] 아직 실제 모델이 연결되지 않았어요. "
            f"요청을 받았습니다: \"{preview}\". "
            "실제 모델을 쓰려면 .env 에 DEEPSEEK_API_KEY 같은 BYOK 키를 넣어 주세요."
        )
        for i in range(0, len(reply), self._chunk_size):
            if self._delay:
                await asyncio.sleep(self._delay)
            yield ModelChunk(text=reply[i : i + self._chunk_size])
        yield ModelChunk(text="", done=True, usage={"stub": True})


class DeepSeekProvider(ModelProvider):
    """OpenAI 호환 Chat Completions 스트리밍 프로바이더 (DeepSeek 등).

    Week 1: 기본 스캐폴딩 구현. 키가 없으면 라우터가 StubProvider로 폴백한다.
    """

    name = "deepseek"
    capabilities = frozenset(
        {Capability.REASONING, Capability.VISION, Capability.TOOL_CALLING}
    )

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.model = settings.deepseek_model

    def configured(self) -> bool:
        return bool(self._settings.deepseek_api_key) and not self._settings.force_stub_models

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        if not self.configured():
            raise ProviderNotConfigured(self.name)
        try:
            import httpx
        except ImportError as exc:  # pragma: no cover
            raise ProviderNotConfigured("httpx is not installed") from exc

        messages: list[dict[str, Any]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages.append({"role": "user", "content": request.prompt})

        payload: dict[str, Any] = {
            "model": self.model,
            "stream": True,
            "messages": messages,
        }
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

        url = f"{self._settings.deepseek_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        timeout = httpx.Timeout(self._settings.request_timeout_seconds, connect=10.0)

        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[len("data:") :].strip()
                    if data == "[DONE]":
                        break
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    choices = event.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content") or ""
                    tool_calls = delta.get("tool_calls") or []
                    if content or tool_calls:
                        yield ModelChunk(text=content, tool_calls=tool_calls)
        yield ModelChunk(text="", done=True)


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
        raise NotImplementedError(
            "Gemini Live 실시간 스트리밍은 Week 1 Day 5에 연결합니다 (/ws/voice 참고)."
        )
        yield ModelChunk(text="", done=True)  # pragma: no cover - async generator 표식


# 능력(capability)별 기본 프로바이더 우선순위. 마지막에는 항상 stub이 폴백으로 붙는다.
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

    @property
    def providers(self) -> list[ModelProvider]:
        return list(self._providers.values())

    @property
    def is_stub_only(self) -> bool:
        return self._settings.force_stub_models or not any(
            p.configured() for p in self._providers.values() if p.name != "stub"
        )

    def resolve(self, capability: Capability) -> list[ModelProvider]:
        """능력에 맞는 프로바이더를 우선순위대로 반환한다 (stub은 항상 마지막)."""
        order = self._routing.get(capability, ("stub",))
        resolved: list[ModelProvider] = []
        for name in order:
            provider = self._providers.get(name)
            if provider is not None and provider not in resolved:
                resolved.append(provider)
        stub = self._providers.get("stub")
        if stub is not None and stub not in resolved:
            resolved.append(stub)
        return resolved

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelChunk]:
        """첫 청크가 나오기 전에 실패하면 다음 프로바이더로 폴백한다."""
        errors: list[str] = []
        for provider in self.resolve(request.capability):
            if not provider.configured():
                errors.append(f"{provider.name}: not configured")
                continue
            started = False
            try:
                async for chunk in provider.stream(request):
                    started = True
                    yield chunk
                return
            except (ProviderNotConfigured, NotImplementedError) as exc:
                if started:
                    raise
                logger.warning("provider %s skipped: %s", provider.name, exc)
                errors.append(f"{provider.name}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001 - 폴백 판단을 위해 넓게 잡는다
                if started:
                    raise
                logger.warning("provider %s failed before first chunk: %s", provider.name, exc)
                errors.append(f"{provider.name}: {exc}")
                continue
        raise RuntimeError("no model provider available: " + "; ".join(errors))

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
                }
            )
        return models


def build_default_router(settings: Settings) -> ModelRouter:
    providers: list[ModelProvider] = [
        GeminiLiveProvider(settings),
        DeepSeekProvider(settings),
        StubProvider(),
    ]
    return ModelRouter(settings, providers)

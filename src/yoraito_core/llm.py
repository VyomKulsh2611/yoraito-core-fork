"""A small, provider-agnostic model client.

One interface for OpenAI-compatible endpoints (OpenAI, Ollama, LiteLLM, vLLM, OpenRouter) and for
Anthropic's Messages API. No vendor SDK, no hidden retries, no framework. The caller sees the
request, the response, the usage and the cost.

What it does:

- normalises messages and tool calls across providers;
- retries 429, 5xx and transport errors with backoff;
- opens a per-provider circuit after repeated failures;
- reports usage and a configurable cost;
- can return JSON when asked.

Streaming is not here yet. The agent loop works step by step, and token streaming is a later adapter.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping



class LLMError(RuntimeError):
    pass


class LLMResponseError(LLMError):
    pass


class LLMServerError(LLMError):
    pass


class LLMRateLimit(LLMError):
    pass


class LLMTimeout(LLMError):
    pass


class LLMCircuitOpen(LLMError):
    pass


def _now() -> float:
    return time.monotonic()


@dataclass(frozen=True)
class ProviderConfig:
    name: str = "openai"
    model: str = ""
    base_url: str = ""
    api_key: str | None = None
    timeout: float = 60.0
    max_retries: int = 2
    failure_threshold: int = 3
    cooldown_seconds: float = 30.0
    version: str = "2023-06-01"
    headers: Mapping[str, str] = field(default_factory=dict)

    def endpoint(self) -> str:
        base = (self.base_url or _default_base(self.name)).rstrip("/")
        if self.name == "anthropic":
            return base + ("/messages" if base.endswith("/v1") else "/v1/messages")
        if base.endswith("/v1"):
            return base + "/chat/completions"
        return base + "/v1/chat/completions"

    def auth_headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json", **dict(self.headers)}
        if self.name == "anthropic":
            if self.api_key:
                headers["x-api-key"] = self.api_key
            headers["anthropic-version"] = self.version
        elif self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        return headers


def _default_base(name: str) -> str:
    return {
        "openai": "https://api.openai.com",
        "anthropic": "https://api.anthropic.com",
        "ollama": "http://localhost:11434",
    }.get(name, "")


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, other: "Usage") -> "Usage":
        return Usage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
            self.total_tokens + other.total_tokens,
            round(self.cost_usd + other.cost_usd, 8),
        )


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: dict


@dataclass
class ChatMessage:
    role: str
    content: str | None = None
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None

    @classmethod
    def from_any(cls, value: "ChatMessage | Mapping[str, Any]") -> "ChatMessage":
        if isinstance(value, ChatMessage):
            return value
        return cls(
            role=str(value.get("role", "user")),
            content=value.get("content"),
            tool_calls=[
                ToolCallRequest(id=str(c.get("id", "")), name=str(c.get("name", "")), arguments=c.get("arguments") or {})
                for c in (value.get("tool_calls") or [])
            ],
            tool_call_id=value.get("tool_call_id"),
            name=value.get("name"),
        )


@dataclass
class ChatResult:
    message: ChatMessage
    usage: Usage
    model: str
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def text(self) -> str:
        return self.message.content or ""

    @property
    def tool_calls(self) -> list[ToolCallRequest]:
        return self.message.tool_calls


# A transport takes one request and returns (status, json). Injected in tests.
Transport = Callable[[str, str, dict, dict | None, float], tuple[int, dict]]


def _httpx_transport(method: str, url: str, headers: dict, body: dict | None, timeout: float) -> tuple[int, dict]:
    import httpx

    response = httpx.request(method, url, headers=headers, json=body, timeout=timeout)
    try:
        data = response.json()
    except Exception:
        data = {"text": response.text}
    return response.status_code, data


class LLM:
    def __init__(self, config: ProviderConfig, transport: Transport | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = _now,
                 prices: Mapping[str, tuple[float, float]] | None = None,
                 boundary=None) -> None:
        self.config = config
        self.transport = transport or _httpx_transport
        self._sleep = sleep
        self._clock = clock
        self.prices = dict(prices or {})
        self.boundary = boundary
        self._failures = 0
        self._opened_at: float | None = None

    @classmethod
    def from_env(cls, prefix: str = "YORAITO", **kwargs) -> "LLM":
        provider = os.getenv(f"{prefix}_LLM_PROVIDER", "openai")
        return cls(ProviderConfig(
            name=provider,
            model=os.getenv(f"{prefix}_LLM_MODEL", ""),
            base_url=os.getenv(f"{prefix}_LLM_BASE_URL", ""),
            api_key=os.getenv(f"{prefix}_LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("ANTHROPIC_API_KEY"),
        ), **kwargs)

    # -- circuit ---------------------------------------------------------------------------------

    def _check_circuit(self) -> None:
        if self._opened_at is None:
            return
        if self._clock() - self._opened_at >= self.config.cooldown_seconds:
            self._opened_at = None
            self._failures = 0
            return
        raise LLMCircuitOpen(f"{self.config.name} is in cooldown after {self._failures} failures")

    def _record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.config.failure_threshold:
            self._opened_at = self._clock()

    # -- payloads --------------------------------------------------------------------------------

    def _messages_openai(self, messages: Iterable[ChatMessage]) -> list[dict]:
        out = []
        for message in messages:
            item: dict[str, Any] = {"role": message.role}
            if message.content is not None:
                item["content"] = message.content
            if message.tool_calls:
                item["tool_calls"] = [
                    {"id": call.id, "type": "function",
                     "function": {"name": call.name, "arguments": json.dumps(call.arguments)}}
                    for call in message.tool_calls
                ]
            if message.tool_call_id:
                item["tool_call_id"] = message.tool_call_id
            if message.name:
                item["name"] = message.name
            out.append(item)
        return out

    def _messages_anthropic(self, messages: Iterable[ChatMessage]) -> tuple[str | None, list[dict]]:
        system_parts, out = [], []
        for message in messages:
            if message.role == "system":
                if message.content:
                    system_parts.append(message.content)
                continue
            if message.role == "tool":
                out.append({"role": "user", "content": [{
                    "type": "tool_result", "tool_use_id": message.tool_call_id or "",
                    "content": message.content or ""}]})
                continue
            blocks: list[dict] = []
            if message.content:
                blocks.append({"type": "text", "text": message.content})
            for call in message.tool_calls:
                blocks.append({"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments})
            out.append({"role": message.role, "content": blocks or (message.content or "")})
        return ("\n\n".join(system_parts) or None), out

    def _payload(self, messages: list[ChatMessage], tools, json_mode: bool,
                 temperature: float, max_tokens: int | None) -> dict:
        max_tokens = max_tokens or (self.boundary.policy.max_tokens if self.boundary else None)
        if self.config.name == "anthropic":
            system, converted = self._messages_anthropic(messages)
            body: dict[str, Any] = {
                "model": self.config.model,
                "messages": converted,
                "max_tokens": max_tokens or 1024,
                "temperature": temperature,
            }
            if system:
                body["system"] = system
            if tools:
                body["tools"] = [{
                    "name": tool["function"]["name"],
                    "description": tool["function"].get("description", ""),
                    "input_schema": tool["function"].get("parameters", {"type": "object", "properties": {}}),
                } for tool in tools]
            return body

        body = {
            "model": self.config.model,
            "messages": self._messages_openai(messages),
            "temperature": temperature,
        }
        if max_tokens:
            body["max_tokens"] = max_tokens
        if tools:
            body["tools"] = tools
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        return body

    def _parse(self, status: int, data: dict) -> ChatResult:
        if status == 429:
            raise LLMRateLimit(data.get("error", {}).get("message", "rate limited") if isinstance(data.get("error"), dict) else "rate limited")
        if status >= 500:
            raise LLMServerError(f"provider returned {status}")
        if status >= 400:
            error = data.get("error")
            message = error.get("message") if isinstance(error, dict) else str(error or data.get("text", ""))[:300]
            raise LLMResponseError(f"provider returned {status}: {message}")

        if self.config.name == "anthropic":
            text_parts, calls = [], []
            for block in data.get("content", []):
                if block.get("type") == "text":
                    text_parts.append(block.get("text", ""))
                elif block.get("type") == "tool_use":
                    calls.append(ToolCallRequest(id=block.get("id", ""), name=block.get("name", ""),
                                                 arguments=block.get("input") or {}))
            usage = data.get("usage", {})
            prompt, completion = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
            message = ChatMessage(role="assistant", content="\n".join(p for p in text_parts if p) or None, tool_calls=calls)
        else:
            choice = (data.get("choices") or [{}])[0].get("message", {})
            calls = []
            for call in choice.get("tool_calls") or []:
                function = call.get("function", {})
                raw = function.get("arguments") or "{}"
                try:
                    arguments = json.loads(raw) if isinstance(raw, str) else (raw or {})
                except json.JSONDecodeError as error:
                    raise LLMResponseError(f"tool arguments are not JSON: {raw!r}") from error
                calls.append(ToolCallRequest(id=call.get("id", ""), name=function.get("name", ""), arguments=arguments))
            usage = data.get("usage", {})
            prompt, completion = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
            message = ChatMessage(role="assistant", content=choice.get("content"), tool_calls=calls)

        total = prompt + completion
        cost = 0.0
        if self.config.model in self.prices:
            input_price, output_price = self.prices[self.config.model]
            cost = round((prompt / 1_000_000) * input_price + (completion / 1_000_000) * output_price, 8)
        return ChatResult(message, Usage(prompt, completion, total, cost), data.get("model", self.config.model), data)

    # -- public ----------------------------------------------------------------------------------

    def chat(self, messages: Iterable[ChatMessage | Mapping[str, Any]], tools: list[dict] | None = None,
             json_mode: bool = False, temperature: float = 0.0, max_tokens: int | None = None) -> ChatResult:
        if not self.config.model:
            raise LLMError("no model configured")
        if self.boundary:
            self.boundary.check_provider(self.config.name)
            self.boundary.check_model(self.config.model)
            self.boundary.check_tokens(max_tokens or 0)
        normalised = [ChatMessage.from_any(m) for m in messages]
        if self.boundary:
            normalised = self.boundary.redact_messages(normalised)
        self._check_circuit()
        body = self._payload(normalised, tools, json_mode, temperature, max_tokens)

        last_error: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                status, data = self.transport("POST", self.config.endpoint(),
                                              self.config.auth_headers(), body, self.config.timeout)
                if status in (429, 500, 502, 503, 504) and attempt < self.config.max_retries:
                    self._sleep(min(8.0, 0.5 * (2 ** attempt)))
                    continue
                result = self._parse(status, data)
                self._failures = 0
                self._opened_at = None
                if self.boundary:
                    self.boundary.add_cost(result.usage.cost_usd)
                return result
            except (LLMRateLimit, LLMServerError, OSError) as error:
                last_error = error
                if attempt < self.config.max_retries:
                    self._sleep(min(8.0, 0.5 * (2 ** attempt)))
                    continue
                self._record_failure()
                break
        raise last_error or LLMError("no response")

    def chat_json(self, messages, **kwargs) -> dict:
        result = self.chat(messages, json_mode=True, **kwargs)
        try:
            return json.loads(result.text or "")
        except json.JSONDecodeError as error:
            raise LLMResponseError(f"response is not JSON: {result.text[:200]!r}") from error

    def as_chat(self):
        """A callable for ``yoraito_core.agent.Agent``."""
        def chat(messages, tools=None):
            return self.chat(messages, tools=tools)
        return chat

    def get_llm_call(self, system: str = "", temperature: float = 0.0):
        """A simple ``(system, user) -> str`` callable, for a tool that just needs text.

        The system prompt is the default; pass another to override it per call. For JSON, use
        ``get_json_call`` or call :meth:`chat_json` directly.
        """
        def call(user: str, system_override: str | None = None) -> str:
            messages = [
                ChatMessage(role="system", content=system_override if system_override is not None else system),
                ChatMessage(role="user", content=user),
            ]
            return self.chat(messages, temperature=temperature).text
        return call

    def get_json_call(self, system: str = "", temperature: float = 0.0):
        """A simple ``(system, user) -> dict`` callable for structured extraction."""
        def call(user: str, system_override: str | None = None) -> dict:
            messages = [
                ChatMessage(role="system", content=system_override if system_override is not None else system),
                ChatMessage(role="user", content=user),
            ]
            return self.chat_json(messages, temperature=temperature)
        return call

"""An adapter for LiteLLM, so provider breadth comes from open source, not from us.

The HTTP client in :mod:`yoraito_core.llm` stays the default because it has no extra dependency.
When a product needs one model name per provider, or providers we have not written an adapter for,
install the ``llm`` extra and use this class. The interface and the returned :class:`ChatResult`
are identical, so the agent and the tools do not change.

    from yoraito_core.llm_litellm import LiteLLMClient
    llm = LiteLLMClient("anthropic/claude-sonnet-4")
    agent = Agent(llm.as_chat(), registry)

The constructor accepts ``completion`` for tests and for a custom LiteLLM instance.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from .llm import ChatMessage, ChatResult, ToolCallRequest, Usage


def _get(value: Any, name: str, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _messages(messages) -> list[dict]:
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


class LiteLLMClient:
    def __init__(self, model: str, completion: Callable | None = None, **kwargs: Any) -> None:
        self.model = model
        self._completion = completion
        self.kwargs = kwargs

    @property
    def completion(self) -> Callable:
        if self._completion is None:
            try:
                import litellm
            except ImportError as error:
                raise ImportError("LiteLLMClient needs litellm: pip install 'yoraito-core[llm]'") from error
            self._completion = litellm.completion
        return self._completion

    def chat(self, messages, tools: list[dict] | None = None, json_mode: bool = False,
             temperature: float = 0.0, max_tokens: int | None = None) -> ChatResult:
        normalised = [ChatMessage.from_any(message) for message in messages]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": _messages(normalised),
            "temperature": temperature,
            **self.kwargs,
        }
        if tools:
            payload["tools"] = tools
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if max_tokens:
            payload["max_tokens"] = max_tokens

        response = self.completion(**payload)
        choice = (_get(response, "choices", []) or [{}])[0]
        message = _get(choice, "message", {}) or {}
        calls = []
        for call in (_get(message, "tool_calls", []) or []):
            function = _get(call, "function", {}) or {}
            raw = _get(function, "arguments", "{}")
            try:
                arguments = json.loads(raw) if isinstance(raw, str) else (raw or {})
            except json.JSONDecodeError:
                arguments = {}
            calls.append(ToolCallRequest(id=str(_get(call, "id", "")), name=str(_get(function, "name", "")),
                                         arguments=arguments))
        usage = _get(response, "usage", {}) or {}
        prompt = int(_get(usage, "prompt_tokens", 0) or 0)
        completion = int(_get(usage, "completion_tokens", 0) or 0)
        hidden = _get(response, "_hidden_params", {}) or {}
        cost = float(_get(hidden, "response_cost", 0) or 0)
        return ChatResult(
            ChatMessage(role="assistant", content=_get(message, "content"), tool_calls=calls),
            Usage(prompt, completion, prompt + completion, cost),
            str(_get(response, "model", self.model) or self.model),
        )

    def as_chat(self):
        def chat(messages, tools=None):
            return self.chat(messages, tools=tools)
        return chat
